
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pandas as pd
import streamlit as st
from google_play_scraper import Sort, reviews


# ==========================================
# BRAND FURY REVIEW INTELLIGENCE
# ==========================================

st.set_page_config(
    page_title="Brandfury Review Intelligence",
    page_icon="📊",
    layout="wide"
)

DB_PATH = "brandfury_platform.db"

COUNTRIES = {
    "United States": {"code": "us", "languages": ["en"]},
    "United Kingdom": {"code": "gb", "languages": ["en"]},
    "Egypt": {"code": "eg", "languages": ["ar", "en"]},
    "Germany": {"code": "de", "languages": ["de", "en"]},
    "Austria": {"code": "at", "languages": ["de", "en"]},
    "Switzerland": {"code": "ch", "languages": ["de", "fr", "it", "en"]},
    "France": {"code": "fr", "languages": ["fr", "en"]},
    "Canada": {"code": "ca", "languages": ["en", "fr"]},
    "Brazil": {"code": "br", "languages": ["pt"]},
    "Portugal": {"code": "pt", "languages": ["pt"]},
    "Spain": {"code": "es", "languages": ["es"]},
    "Mexico": {"code": "mx", "languages": ["es"]},
    "Saudi Arabia": {"code": "sa", "languages": ["ar", "en"]},
    "United Arab Emirates": {"code": "ae", "languages": ["ar", "en"]},
    "India": {"code": "in", "languages": ["en", "hi"]},
    "Indonesia": {"code": "id", "languages": ["id"]},
    "Turkey": {"code": "tr", "languages": ["tr"]},
    "Thailand": {"code": "th", "languages": ["th"]},
    "Australia": {"code": "au", "languages": ["en"]},
}

ALL_LANGUAGES = sorted({
    lang
    for country in COUNTRIES.values()
    for lang in country["languages"]
})


# ==========================================
# DATABASE
# ==========================================

def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def initialize_db():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS reviews (
            app_id TEXT NOT NULL,
            review_id TEXT NOT NULL,
            reviewer TEXT,
            content TEXT,
            score INTEGER,
            thumbs_up INTEGER,
            review_date TEXT,
            app_version TEXT,
            reply_content TEXT,
            reply_date TEXT,
            PRIMARY KEY (app_id, review_id)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS review_locales (
            app_id TEXT NOT NULL,
            review_id TEXT NOT NULL,
            country TEXT NOT NULL,
            language TEXT NOT NULL,
            PRIMARY KEY (app_id, review_id, country, language)
        )
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_review_date
        ON reviews(app_id, review_date)
    """)

    conn.commit()
    conn.close()


initialize_db()


# ==========================================
# DATE HELPERS
# ==========================================

def utc_iso(value):
    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc).isoformat()


def parse_date(value):
    if not value:
        return None

    result = pd.to_datetime(value, utc=True, errors="coerce")
    return result


# ==========================================
# SAVE REVIEWS
# ==========================================

def save_reviews(app_id, country, language, records):
    conn = get_db()
    saved = 0

    for item in records:
        review_id = str(item.get("reviewId") or "")

        if not review_id:
            continue

        review_date = utc_iso(item.get("at"))
        reply_date = utc_iso(item.get("repliedAt"))
        reply = item.get("replyContent")

        conn.execute("""
            INSERT INTO reviews (
                app_id, review_id, reviewer, content, score,
                thumbs_up, review_date, app_version,
                reply_content, reply_date
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(app_id, review_id)
            DO UPDATE SET
                reviewer = excluded.reviewer,
                content = excluded.content,
                score = excluded.score,
                thumbs_up = excluded.thumbs_up,
                review_date = excluded.review_date,
                app_version = excluded.app_version,
                reply_content = CASE
                    WHEN excluded.reply_content IS NOT NULL
                    AND TRIM(excluded.reply_content) != ''
                    THEN excluded.reply_content
                    ELSE reviews.reply_content
                END,
                reply_date = CASE
                    WHEN excluded.reply_content IS NOT NULL
                    AND TRIM(excluded.reply_content) != ''
                    THEN excluded.reply_date
                    ELSE reviews.reply_date
                END
        """, (
            app_id,
            review_id,
            item.get("userName"),
            item.get("content"),
            item.get("score"),
            item.get("thumbsUpCount"),
            review_date,
            item.get("reviewCreatedVersion"),
            reply,
            reply_date
        ))

        conn.execute("""
            INSERT OR IGNORE INTO review_locales
            (app_id, review_id, country, language)
            VALUES (?, ?, ?, ?)
        """, (app_id, review_id, country, language))

        saved += 1

    conn.commit()
    conn.close()
    return saved


# ==========================================
# GOOGLE PLAY COLLECTION
# ==========================================

def collect_reviews(app_id, country, language, days, max_pages):
    start_date = datetime.now(timezone.utc) - timedelta(days=days)

    token = None
    page = 0
    collected = 0
    reached_start = False

    progress = st.progress(0)

    while page < max_pages and not reached_start:
        try:
            result, token = reviews(
                app_id,
                lang=language,
                country=country,
                sort=Sort.NEWEST,
                count=200,
                continuation_token=token
            )

            if not result:
                break

            valid_records = []

            for item in result:
                review_time = item.get("at")

                if not review_time:
                    continue

                if review_time.tzinfo is None:
                    review_time = review_time.replace(
                        tzinfo=timezone.utc
                    )

                review_time = review_time.astimezone(timezone.utc)

                if review_time < start_date:
                    reached_start = True
                    continue

                valid_records.append(item)

            if valid_records:
                collected += save_reviews(
                    app_id,
                    country,
                    language,
                    valid_records
                )

            page += 1
            progress.progress(min(page / max_pages, 1.0))

            if not token:
                break

            time.sleep(0.15)

        except Exception as error:
            st.error(
                f"Collection error ({country}/{language}): {error}"
            )
            break

    progress.empty()
    return collected


# ==========================================
# LOAD FILTERED DATA
# ==========================================

def load_data(app_id, days, country, languages, stars, reply_status):
    conn = get_db()

    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=days)
    ).isoformat()

    conditions = [
        "r.app_id = ?",
        "r.review_date >= ?",
        "r.score BETWEEN 1 AND 5"
    ]

    params = [app_id, cutoff]

    if stars != "All Stars":
        conditions.append("r.score = ?")
        params.append(int(stars))

    if reply_status == "With Reply":
        conditions.append(
            "r.reply_content IS NOT NULL "
            "AND TRIM(r.reply_content) != ''"
        )

    elif reply_status == "Without Reply":
        conditions.append(
            "(r.reply_content IS NULL "
            "OR TRIM(r.reply_content) = '')"
        )

    if country != "Global" or languages:
        locale_conditions = []

        if country != "Global":
            locale_conditions.append("country = ?")
            params.append(COUNTRIES[country]["code"])

        if languages:
            placeholders = ",".join("?" for _ in languages)
            locale_conditions.append(
                f"language IN ({placeholders})"
            )
            params.extend(languages)

        locale_sql = " AND ".join(locale_conditions)

        conditions.append(f"""
            EXISTS (
                SELECT 1
                FROM review_locales l
                WHERE l.app_id = r.app_id
                AND l.review_id = r.review_id
                AND {locale_sql}
            )
        """)

    query = """
        SELECT r.*
        FROM reviews r
        WHERE """ + " AND ".join(conditions) + """
        ORDER BY r.review_date DESC
    """

    df = pd.read_sql_query(query, conn, params=params)
    conn.close()

    if not df.empty:
        df["review_date"] = pd.to_datetime(
            df["review_date"], utc=True, errors="coerce"
        )

    return df


# ==========================================
# LOGIN
# ==========================================

def login():
    try:
        password = st.secrets.get(
            "BRANDFURY_APP_PASSWORD", ""
        )
    except Exception:
        password = ""

    if not password:
        st.error(
            "Set BRANDFURY_APP_PASSWORD in Streamlit Secrets."
        )
        st.stop()

    if st.session_state.get("authenticated"):
        return

    st.title("Brandfury")
    st.subheader("Review Intelligence Platform")

    entered = st.text_input("Access Password", type="password")

    if st.button("Login"):
        if entered == password:
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Incorrect password.")

    st.stop()


login()


# ==========================================
# SIDEBAR
# ==========================================

st.sidebar.title("BRANDFURY")
st.sidebar.caption("Review Intelligence Platform")

st.sidebar.divider()

st.sidebar.subheader("Application")

app_name = st.sidebar.text_input(
    "App Name",
    value="Snapchat"
)

app_id = st.sidebar.text_input(
    "Google Play App ID",
    value="com.snapchat.android"
).strip()

st.sidebar.divider()
st.sidebar.subheader("Search & Filters")

days = st.sidebar.selectbox(
    "Date Range",
    [30, 60, 90],
    index=0
)

country_options = ["Global"] + list(COUNTRIES.keys())

country = st.sidebar.selectbox(
    "Country",
    country_options
)

if country == "Global":
    language_options = ALL_LANGUAGES
else:
    language_options = COUNTRIES[country]["languages"]

languages = st.sidebar.multiselect(
    "Language",
    options=language_options,
    default=language_options
)

star_options = [
    "All Stars", "1", "2", "3", "4", "5"
]

stars = st.sidebar.selectbox(
    "Star Rating",
    star_options
)

reply_status = st.sidebar.selectbox(
    "Developer Reply Status",
    ["All Reviews", "With Reply", "Without Reply"]
)

st.sidebar.divider()
st.sidebar.subheader("Collection Settings")

max_pages = st.sidebar.number_input(
    "Maximum Pages per Locale",
    min_value=1,
    max_value=500,
    value=100,
    step=10
)

if st.sidebar.button(
    "Collect Reviews",
    use_container_width=True
):
    if not app_id:
        st.sidebar.error("Enter an App ID.")
    else:
        if country == "Global":
            targets = [
                (data["code"], lang)
                for data in COUNTRIES.values()
                for lang in data["languages"]
                if lang in languages
            ]
        else:
            targets = [
                (COUNTRIES[country]["code"], lang)
                for lang in languages
            ]

        if not targets:
            st.sidebar.warning(
                "Select at least one language."
            )
        else:
            total = 0

            st.header("Collecting Reviews")

            for country_code, lang in targets:
                st.write(
                    f"Collecting: {country_code.upper()} / {lang}"
                )

                total += collect_reviews(
                    app_id,
                    country_code,
                    lang,
                    days,
                    int(max_pages)
                )

            st.success(
                f"Collection completed. "
                f"{total:,} review observations processed."
            )

            st.rerun()


# ==========================================
# DASHBOARD
# ==========================================

st.title("Review Intelligence")
st.caption(f"{app_name} | {app_id}")

df = load_data(
    app_id,
    days,
    country,
    languages,
    stars,
    reply_status
)

if df.empty:
    st.info(
        "No matching reviews found. "
        "Use Collect Reviews in the sidebar."
    )
    st.stop()


# ==========================================
# METRICS
# ==========================================

total = len(df)

star_counts = (
    df["score"]
    .value_counts()
    .reindex([1, 2, 3, 4, 5], fill_value=0)
    .astype(int)
)

average = df["score"].mean()

has_reply = (
    df["reply_content"].fillna("").str.strip() != ""
)

with_reply = int(has_reply.sum())
without_reply = total - with_reply

low_ratings = int(
    df["score"].isin([1, 2]).sum()
)

st.subheader(f"Overview — Last {days} Days")

c1, c2, c3, c4 = st.columns(4)

c1.metric("Total Reviews", f"{total:,}")
c2.metric("1–2 Star Reviews", f"{low_ratings:,}")
c3.metric("With Reply", f"{with_reply:,}")
c4.metric("Average Rating", f"{average:.2f} / 5")


# ==========================================
# STAR DISTRIBUTION
# ==========================================

st.subheader("Star Rating Distribution")

star_table = pd.DataFrame({
    "Star Rating": [
        "1 Star", "2 Stars", "3 Stars",
        "4 Stars", "5 Stars"
    ],
    "Reviews": [
        int(star_counts[i]) for i in [1, 2, 3, 4, 5]
    ]
})

star_table["Percentage"] = (
    star_table["Reviews"] / total * 100
).round(2)

st.dataframe(
    star_table,
    use_container_width=True,
    hide_index=True
)

st.bar_chart(
    star_table.set_index("Star Rating")["Reviews"]
)


# ==========================================
# REPLY ANALYTICS
# ==========================================

st.subheader("Developer Reply Analysis")

reply_table = pd.DataFrame({
    "Reply Status": ["With Reply", "Without Reply"],
    "Reviews": [with_reply, without_reply]
})

st.dataframe(
    reply_table,
    use_container_width=True,
    hide_index=True
)


# ==========================================
# DATA VALIDATION
# ==========================================

st.subheader("Data Validation")

star_total = int(star_counts.sum())

if star_total == total:
    st.success(
        f"Star distribution verified: "
        f"{star_total:,} = {total:,}"
    )
else:
    st.error(
        "Star distribution mismatch. "
        "Do not use these figures in a client report."
    )

if with_reply + without_reply == total:
    st.success(
        "Reply status totals verified."
    )
else:
    st.error(
        "Reply status totals do not match total reviews."
    )


# ==========================================
# REVIEW RECORDS
# ==========================================

st.subheader("Review Records")

display_df = df.copy()

display_df["reply_status"] = display_df[
    "reply_content"
].fillna("").str.strip().apply(
    lambda value: "With Reply" if value else "Without Reply"
)

display_df["review_date"] = display_df[
    "review_date"
].dt.strftime("%Y-%m-%d %H:%M UTC")

display_df = display_df.rename(columns={
    "review_id": "Review ID",
    "reviewer": "Reviewer",
    "content": "Review",
    "score": "Stars",
    "review_date": "Review Date",
    "app_version": "App Version",
    "reply_content": "Developer Reply",
    "reply_date": "Reply Date",
    "reply_status": "Reply Status"
})

columns = [
    "Review ID",
    "Reviewer",
    "Review",
    "Stars",
    "Review Date",
    "App Version",
    "Developer Reply",
    "Reply Status"
]

st.dataframe(
    display_df[columns],
    use_container_width=True,
    hide_index=True
)


# ==========================================
# EXPORTS
# ==========================================

st.subheader("Export Reports")

export_df = display_df[columns].copy()

csv_data = export_df.to_csv(
    index=False
).encode("utf-8-sig")

st.download_button(
    "Download CSV",
    data=csv_data,
    file_name=f"{app_name}_reviews.csv",
    mime="text/csv"
)

excel_buffer = BytesIO()

with pd.ExcelWriter(
    excel_buffer,
    engine="openpyxl"
) as writer:
    export_df.to_excel(
        writer,
        index=False,
        sheet_name="Reviews"
    )

st.download_button(
    "Download Excel",
    data=excel_buffer.getvalue(),
    file_name=f"{app_name}_reviews.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


# ==========================================
# FOOTER
# ==========================================

st.divider()

st.caption(
    "Brandfury Review Intelligence | "
    "Google Play public review data"
)

st.caption(
    "Global means all configured country/language combinations, "
    "not every review worldwide. Collection limits and source "
    "availability may affect coverage."
)

st.warning(
    "This initial version uses local SQLite storage. "
    "Persistent database hosting must be configured before "
    "commercial production use."
)
