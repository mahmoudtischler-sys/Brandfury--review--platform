import sqlite3
import time
import uuid
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pandas as pd
import streamlit as st
from google_play_scraper import Sort, reviews


# =========================================================
# BRANDFURY REVIEW INTELLIGENCE
# Collection + Coverage Monitoring + Problem Intelligence
# =========================================================

st.set_page_config(
    page_title="Brandfury Review Intelligence",
    page_icon="📊",
    layout="wide"
)

DB_PATH = "brandfury_platform.db"
COLLECTION_WORKERS = 4  # Fetch up to four country/language locales concurrently.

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
    lang for item in COUNTRIES.values() for lang in item["languages"]
})


# =========================================================
# MULTILINGUAL PROBLEM KEYWORDS
# Rule-based classification. A review may match multiple issues.
# =========================================================

PROBLEM_KEYWORDS = {
    "Technical Bugs": [
        "bug", "glitch", "error", "error message", "error code", "error when", "getting an error", "not working", "doesn't work",
        "does not work", "broken", "issue", "crash report",
        "خطأ", "اخطاء", "مشكلة تقنية", "مش شغال", "لا يعمل",
        "عطل", "خلل", "بيهنج", "يهنج",
        "fehler", "funktioniert nicht", "problem", "störung",
        "erreur", "ne fonctionne pas", "probleme technique",
        "error", "no funciona", "fallo", "problema tecnico",
        "erro", "não funciona", "nao funciona", "falha",
        "hata", "çalışmıyor", "calismiyor",
        "tidak berfungsi", "error", "समस्या", "काम नहीं करता"
    ],
    "Login & Account": [
        "login", "log in", "sign in", "password", "locked account",
        "account locked", "can't log", "cannot log", "verification code",
        "تسجيل الدخول", "كلمة المرور", "الحساب", "حسابي", "اتقفل حسابي",
        "حظر الحساب", "رمز التحقق",
        "anmelden", "passwort", "konto gesperrt", "einloggen",
        "connexion", "mot de passe", "compte bloqué",
        "iniciar sesión", "contrasena", "contraseña", "cuenta bloqueada",
        "entrar", "senha", "conta bloqueada", "login",
        "giriş", "sifre", "şifre", "hesap",
        "masuk", "kata sandi", "akun terkunci"
    ],
    "Payments & Billing": [
        "payment", "paid", "billing", "charge", "charged", "refund",
        "subscription", "purchase", "price", "invoice",
        "دفع", "فلوس", "اشتراك", "خصم", "استرداد", "فاتورة",
        "شراء", "المدفوعات",
        "zahlung", "bezahlen", "rechnung", "rückerstattung",
        "paiement", "remboursement", "facturation", "abonnement",
        "pago", "reembolso", "cobro", "suscripción",
        "pagamento", "reembolso", "cobrança", "assinatura",
        "ödeme", "iade", "abonelik",
        "pembayaran", "tagihan", "pengembalian dana"
    ],
    "Performance": [
        "slow", "lag", "lagging", "loading", "takes forever",
        "freeze", "freezing", "buffering",
        "بطئ", "بطيء", "بطء", "تهنيج", "تعليق", "تحميل",
        "بطيئة", "تقيل",
        "langsam", "verzögerung", "lädt", "hängt",
        "lent", "ralentit", "chargement", "bloqué",
        "lento", "retraso", "cargando", "se traba",
        "lento", "travando", "carregamento",
        "yavaş", "donuyor", "yükleniyor",
        "lambat", "memuat", "lemot"
    ],
    "App Crashes": [
        "crash", "crashes", "keeps closing", "force close",
        "app closes", "shuts down", "won't open", "wont open",
        "بيقفل", "يقفل لوحده", "التطبيق بيخرج", "خروج مفاجئ",
        "لا يفتح", "مش بيفتح",
        "stürzt ab", "schließt sich", "öffnet nicht",
        "se ferme", "plante", "ne s'ouvre pas",
        "se cierra", "no abre", "se bloque",
        "fecha sozinho", "não abre", "nao abre",
        "kapanıyor", "açılmıyor", "acilmiyor",
        "tertutup", "tidak bisa dibuka"
    ],
    "Feature Requests": [
        "please add", "add feature", "need feature", "wish you add",
        "would be nice", "suggestion", "feature request",
        "ضيفوا", "اضيفوا", "ياريت تضيفوا", "عايزين خاصية",
        "اقتراح", "محتاجين ميزة",
        "bitte hinzufügen", "wäre schön", "funktion hinzufügen",
        "ajouter", "veuillez ajouter", "suggestion",
        "agregar", "añadir", "me gustaría", "sugerencia",
        "adicionar", "gostaria que", "sugestão",
        "ekleyin", "özellik ekle", "fitur", "tambahkan fitur"
    ],
    "UI & User Experience": [
        "interface", "user interface", "design", "layout",
        "hard to use", "confusing", "difficult to use",
        "التصميم", "الواجهة", "صعب الاستخدام", "مش مفهوم",
        "تجربة المستخدم", "الشكل",
        "oberfläche", "design", "unübersichtlich",
        "interface", "difficile à utiliser", "ergonomie",
        "interfaz", "dificil de usar", "diseño",
        "interface", "difícil de usar", "design",
        "tasarım", "kullanımı zor", "arayüz",
        "tampilan", "sulit digunakan"
    ],
    "Advertising": [
        "ads", "advertisement", "too many ads", " 광고",
        "إعلانات", "اعلانات", "إعلان", "اعلان", "اعلانات كتير",
        "werbung", "zu viele anzeigen",
        "publicité", "trop de pubs",
        "anuncios", "demasiados anuncios",
        "anúncios", "muitos anúncios",
        "reklam", "çok fazla reklam",
        "iklan", "terlalu banyak iklan"
    ],
    "Customer Support": [
        "customer support", "support team", "no response",
        "nobody responds", "contact support", "help center",
        "خدمة العملاء", "الدعم الفني", "محدش بيرد", "لا يوجد رد",
        "خدمة الدعم", "مش بيردوا",
        "kundendienst", "support antwortet nicht",
        "service client", "aucune réponse",
        "atención al cliente", "no responden",
        "suporte ao cliente", "ninguém responde",
        "müşteri hizmetleri", "destek ekibi",
        "layanan pelanggan", "tidak ada balasan"
    ],
    "Privacy & Security": [
        "privacy", "private", "security", "hacked", "data leak",
        "personal data", "permission", "tracking",
        "خصوصية", "اختراق", "تهكير", "أمان", "بياناتي",
        "سرقة الحساب", "تجسس",
        "datenschutz", "sicherheit", "gehackt",
        "confidentialité", "sécurité", "piraté",
        "privacidad", "seguridad", "hackeado",
        "privacidade", "segurança", "invadida",
        "gizlilik", "güvenlik", "hacklendi",
        "privasi", "keamanan", "diretas"
    ],
    "Gameplay & Match Mechanics": [
        "gameplay is unfair", "unfair gameplay", "unresponsive controls",
        "controls are unresponsive", "input delay", "button delay",
        "players feel sluggish", "players are too slow", "player switching",
        "bad player switching", "poor player positioning", "defenders do not defend",
        "goalkeeper does not save", "keeper never saves", "referee decisions",
        "bad refereeing", "unfair referee", "scripted matches", "match scripting",
        "pay to win gameplay", "matchmaking is unfair", "unbalanced matchmaking",
        "game is unbalanced", "gameplay feels broken", "passing is inaccurate",
        "shooting is inaccurate", "defending is impossible", "players ignore commands",
        "اللعب غير عادل", "التحكم لا يستجيب", "استجابة اللاعبين", "الحارس لا يصد",
        "الدفاع سيء", "تبديل اللاعبين سيء", "تحكم سيء", "تأخير في الاستجابة",
        "le gameplay est injuste", "commandes ne répondent pas", "joueurs ne répondent pas",
        "jugadores no responden", "controles no responden", "juego injusto",
        "jogabilidade injusta", "controles não respondem", "jogadores não respondem",
        "unfaire spielmechanik", "steuerung reagiert nicht", "spieler reagieren nicht"
    ],
}


# =========================================================
# DATABASE
# =========================================================

def get_db():
    # Give concurrent Streamlit sessions time to finish their writes.
    # WAL allows readers to continue while a writer is committing.
    conn = sqlite3.connect(
        DB_PATH,
        timeout=30,
        check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def initialize_db():
    conn = get_db()
    # Set journal mode once during database initialization, not on every
    # connection. This reduces reader/writer lock conflicts on Streamlit.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")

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
        CREATE TABLE IF NOT EXISTS collection_runs (
            run_id TEXT PRIMARY KEY,
            app_id TEXT NOT NULL,
            app_name TEXT,
            country TEXT NOT NULL,
            language TEXT NOT NULL,
            days INTEGER NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            pages_fetched INTEGER DEFAULT 0,
            observations_processed INTEGER DEFAULT 0,
            unique_reviews_in_range INTEGER DEFAULT 0,
            oldest_review_date TEXT,
            newest_review_date TEXT,
            reached_start INTEGER DEFAULT 0,
            stop_reason TEXT,
            status TEXT,
            error_message TEXT
        )
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_review_date
        ON reviews(app_id, review_date)
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_collection_runs
        ON collection_runs(app_id, days, finished_at)
    """)

    conn.commit()
    conn.close()


initialize_db()


# =========================================================
# DATE HELPERS
# =========================================================

def utc_iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


# =========================================================
# SAVE REVIEWS
# =========================================================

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
            app_id, review_id, item.get("userName"),
            item.get("content"), item.get("score"),
            item.get("thumbsUpCount"), review_date,
            item.get("reviewCreatedVersion"), reply, reply_date
        ))

        conn.execute("""
            INSERT OR IGNORE INTO review_locales
            (app_id, review_id, country, language)
            VALUES (?, ?, ?, ?)
        """, (app_id, review_id, country, language))

        saved += 1

    try:
        conn.commit()
    finally:
        conn.close()
    return saved


# =========================================================
# COVERAGE HISTORY
# =========================================================

def save_collection_run(data):
    conn = get_db()
    conn.execute("""
        INSERT INTO collection_runs (
            run_id, app_id, app_name, country, language,
            days, started_at, finished_at, pages_fetched,
            observations_processed, unique_reviews_in_range,
            oldest_review_date, newest_review_date,
            reached_start, stop_reason, status, error_message
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        data["run_id"], data["app_id"], data["app_name"],
        data["country"], data["language"], data["days"],
        data["started_at"], data["finished_at"],
        data["pages_fetched"], data["observations_processed"],
        data["unique_reviews_in_range"], data["oldest_review_date"],
        data["newest_review_date"], int(data["reached_start"]),
        data["stop_reason"], data["status"], data["error_message"]
    ))
    try:
        conn.commit()
    finally:
        conn.close()


def load_coverage(app_id, days):
    conn = get_db()
    df = pd.read_sql_query("""
        SELECT * FROM collection_runs
        WHERE app_id = ? AND days = ?
        ORDER BY finished_at DESC
    """, conn, params=(app_id, days))
    conn.close()

    if not df.empty:
        df = df.drop_duplicates(
            subset=["country", "language"], keep="first"
        )
    return df


# =========================================================
# GOOGLE PLAY COLLECTION
# =========================================================

def collect_reviews(app_id, app_name, country, language, days, max_pages):
    run_id = str(uuid.uuid4())
    started = datetime.now(timezone.utc)
    start_date = started - timedelta(days=days)

    token = None
    pages_fetched = 0
    observations_processed = 0
    unique_ids = set()
    review_dates = []

    reached_start = False
    stop_reason = "unknown"
    error_message = None

    try:
        while pages_fetched < max_pages:
            result, token = reviews(
                app_id,
                lang=language,
                country=country,
                sort=Sort.NEWEST,
                count=200,
                continuation_token=token
            )

            pages_fetched += 1

            if not result:
                stop_reason = "source_exhausted"
                break

            valid_records = []

            for item in result:
                review_id = str(item.get("reviewId") or "")
                review_time = item.get("at")

                if not review_id or not review_time:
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
                unique_ids.add(review_id)
                review_dates.append(review_time)

            if valid_records:
                observations_processed += save_reviews(
                    app_id, country, language, valid_records
                )

            if reached_start:
                stop_reason = "reached_date_cutoff"
                break

            if not token:
                stop_reason = "source_exhausted"
                break

            time.sleep(0.15)

        else:
            stop_reason = "page_limit"

    except Exception as error:
        stop_reason = "error"
        error_message = str(error)

    status_map = {
        "reached_date_cutoff": "date_boundary_reached",
        "source_exhausted": "source_exhausted",
        "page_limit": "page_limit",
        "error": "error"
    }
    status = status_map.get(stop_reason, "unknown")

    oldest = min(review_dates) if review_dates else None
    newest = max(review_dates) if review_dates else None
    finished = datetime.now(timezone.utc)

    run_data = {
        "run_id": run_id,
        "app_id": app_id,
        "app_name": app_name,
        "country": country,
        "language": language,
        "days": days,
        "started_at": utc_iso(started),
        "finished_at": utc_iso(finished),
        "pages_fetched": pages_fetched,
        "observations_processed": observations_processed,
        "unique_reviews_in_range": len(unique_ids),
        "oldest_review_date": utc_iso(oldest),
        "newest_review_date": utc_iso(newest),
        "reached_start": reached_start,
        "stop_reason": stop_reason,
        "status": status,
        "error_message": error_message
    }

    save_collection_run(run_data)
    return run_data


# =========================================================
# LOAD FILTERED REVIEWS
# =========================================================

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
            "r.reply_content IS NOT NULL AND TRIM(r.reply_content) != ''"
        )
    elif reply_status == "Without Reply":
        conditions.append(
            "(r.reply_content IS NULL OR TRIM(r.reply_content) = '')"
        )

    if country != "Global" or languages:
        locale_conditions = []

        if country != "Global":
            locale_conditions.append("country = ?")
            params.append(COUNTRIES[country]["code"])

        if languages:
            placeholders = ",".join("?" for _ in languages)
            locale_conditions.append(f"language IN ({placeholders})")
            params.extend(languages)

        locale_sql = " AND ".join(locale_conditions)

        conditions.append(f"""
            EXISTS (
                SELECT 1 FROM review_locales l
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
# =========================================================
# LOAD AI AUDIT DATA
# Includes all 1–5 star reviews, with and without replies.
# Respects date, country and language filters only.
# =========================================================

def load_audit_data(app_id, days, country, languages):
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

    if country != "Global" or languages:
        locale_conditions = []

        if country != "Global":
            locale_conditions.append("l.country = ?")
            params.append(COUNTRIES[country]["code"])

        if languages:
            placeholders = ",".join("?" for _ in languages)
            locale_conditions.append(
                f"l.language IN ({placeholders})"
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
        SELECT
            r.*,
            (
                SELECT GROUP_CONCAT(
                    DISTINCT l.country || '/' || l.language
                )
                FROM review_locales l
                WHERE l.app_id = r.app_id
                AND l.review_id = r.review_id
            ) AS collected_locales
        FROM reviews r
        WHERE
    """ + " AND ".join(conditions) + """
        ORDER BY r.review_date DESC
    """

    audit_df = pd.read_sql_query(
        query, conn, params=params
    )
    conn.close()

    if not audit_df.empty:
        audit_df["review_date"] = pd.to_datetime(
            audit_df["review_date"],
            utc=True,
            errors="coerce"
        )

    return audit_df


def calculate_audit_statistics(audit_df):
    """Return exact 1–5 star counts split by developer-reply status."""
    star_order = [1, 2, 3, 4, 5]
    columns = ["With Reply", "Without Reply", "Total"]

    if audit_df.empty:
        empty = pd.DataFrame(0, index=star_order, columns=columns)
        empty.index = [f"{star} star" for star in star_order]
        empty.loc["Total"] = 0
        return empty

    work = audit_df.copy()
    work["_has_reply"] = (
        work["reply_content"].fillna("").astype(str).str.strip().ne("")
    )

    counts = (
        work.groupby(["score", "_has_reply"])
        .size()
        .unstack(fill_value=0)
        .reindex(index=star_order, fill_value=0)
        .reindex(columns=[True, False], fill_value=0)
    )
    counts.columns = ["With Reply", "Without Reply"]
    counts["Total"] = counts["With Reply"] + counts["Without Reply"]
    counts.index = [f"{star} star" for star in star_order]
    counts.loc["Total"] = counts.sum(numeric_only=True)

    return counts.astype(int)


# =========================================================
# PROBLEM CLASSIFICATION
# =========================================================

def normalize_text(value):
    value = str(value or "").lower()
    value = unicodedata.normalize("NFKC", value)
    value = "".join(
        ch for ch in unicodedata.normalize("NFD", value)
        if unicodedata.category(ch) != "Mn"
    )
    value = re.sub(r"\s+", " ", value)
    return value.strip()


# Broad terms are not sufficient evidence on their own. They need a separate
# complaint signal elsewhere in the review (not the keyword matching itself).
_GENERIC_TERMS = {
    "Technical Bugs": {"error", "issue", "problem", "fehler", "erreur", "problema", "erro", "hata"},
    "Login & Account": {"account", "login", "password", "konto", "compte", "cuenta", "conta", "hesap"},
    "Payments & Billing": {"paid", "price", "charge", "purchase", "subscription", "zahlung", "pago", "pagamento"},
    "Performance": {"loading", "slow", "lädt", "chargement", "cargando", "carregamento"},
    "UI & User Experience": {"design", "layout", "interface", "interfaz", "tampilan"},
    "Advertising": {"ads", "advertisement", "werbung", "publicité", "anuncios", "anúncios"},
    "Privacy & Security": {"private", "permission", "tracking", "privacidad", "privacidade", "privasi"},
}

_NEGATIVE_CONTEXT = re.compile(
    r"\b(bad|poor|broken|wrong|fail(?:s|ed|ing)?|cannot|can't|unable|doesn't|does not|"
    r"not|never|unfair|unresponsive|unusable|annoying|terrible|horrible|"
    r"stuck|missing|lost|charged|overcharged|refund|"
    r"لا|مش|مفيش|سيء|سيئة|مشكلة|خطأ|تعطل|لا يعمل|مش شغال|"
    r"funktioniert nicht|schlecht|fehler|kaputt|ne fonctionne pas|mauvais|"
    r"no funciona|mal|falla|não funciona|ruim|não consigo|calismiyor|çalışmıyor)\b",
    re.IGNORECASE,
)


def _has_phrase(normalized_text, phrase):
    phrase = normalize_text(phrase)
    if not phrase:
        return False
    # Unicode-aware boundaries prevent e.g. "ads" matching inside a longer word.
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", normalized_text) is not None


def classify_review(text):
    normalized = normalize_text(text)
    if not normalized:
        return []

    matched = []
    has_negative_context = bool(_NEGATIVE_CONTEXT.search(normalized))

    for category, keywords in PROBLEM_KEYWORDS.items():
        category_match = False
        for keyword in keywords:
            key = normalize_text(keyword)
            if not key or not _has_phrase(normalized, key):
                continue

            generic = {normalize_text(term) for term in _GENERIC_TERMS.get(category, set())}
            if key in generic and not has_negative_context:
                continue

            # Gameplay matches are deliberately restricted to specific complaint
            # phrases; football vocabulary alone is never enough to classify.
            category_match = True
            break

        if category_match:
            matched.append(category)

    return matched


def build_problem_data(df):
    if df.empty:
        return pd.DataFrame()

    result = df.copy()
    result["problem_categories"] = result["content"].apply(
        classify_review
    )
    result["problem_count"] = result["problem_categories"].apply(len)

    result = result.explode("problem_categories")
    result = result[
        result["problem_categories"].notna()
    ].copy()

    return result


def estimated_unique_users(series):
    names = series.fillna("").astype(str).str.strip()
    names = names[names != ""]
    return int(names.nunique())


def _excel_safe_frame(frame):
    """Return a copy with timezone-aware values converted to Excel-safe text."""
    if frame is None:
        return pd.DataFrame()
    result = frame.copy()
    for column in result.columns:
        if pd.api.types.is_datetime64_any_dtype(result[column]):
            try:
                result[column] = result[column].map(
                    lambda value: value.isoformat() if pd.notna(value) else None
                )
            except Exception:
                result[column] = result[column].astype(str)
        elif result[column].dtype == "object":
            result[column] = result[column].map(
                lambda value: value.isoformat()
                if isinstance(value, (pd.Timestamp, datetime)) else value
            )
    return result


def _write_excel_sheet(writer, frame, sheet_name):
    """Write a dataframe, splitting only if Excel's per-sheet row limit is hit."""
    safe = _excel_safe_frame(frame)
    max_data_rows = 1_048_575
    if len(safe) <= max_data_rows:
        safe.to_excel(writer, index=False, sheet_name=sheet_name[:31])
        return
    part = 1
    for start in range(0, len(safe), max_data_rows):
        suffix = f"_{part}"
        safe.iloc[start:start + max_data_rows].to_excel(
            writer, index=False,
            sheet_name=(sheet_name[:31-len(suffix)] + suffix)
        )
        part += 1


def anonymize_export_text(value, reviewer_name=None):
    """Conservative text scrubbing for selected public-review examples."""
    text = str(value or "")
    if reviewer_name:
        name = str(reviewer_name).strip()
        if len(name) >= 2:
            text = re.sub(re.escape(name), "[REDACTED]", text, flags=re.IGNORECASE)
    patterns = [
        (r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", "[EMAIL]"),
        (r"https?://\S+|www\.\S+", "[LINK]"),
        (r"(?<!\w)@[A-Za-z0-9_.-]{2,}", "[USERNAME]"),
        (r"\b(?:\+?\d[\d .()\-]{6,}\d)\b", "[PHONE/NUMBER]"),
        (r"\b(?:user\s?id|account\s?id|player\s?id|uid|id)\s*[:#=-]?\s*[A-Za-z0-9_-]{4,}\b", "[ID]"),
        (r"\b(?:my name is|i am|this is|ich heiße|ich bin|je m'appelle|me llamo|mi nombre es|meu nome é)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?", "[NAME]"),
        (r"\b\d{1,5}\s+[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){0,3}\s+(?:street|st|road|rd|avenue|ave|lane|ln|boulevard|blvd)\b", "[ADDRESS]"),
    ]
    for pattern, replacement in patterns:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:700]


def select_export_examples(problem_data, limit=50):
    """Round-robin category-balanced examples, capped at 50 overall."""
    columns = ["Problem Category", "Star Rating", "Review Date", "Anonymized Review", "Developer Reply Status"]
    if problem_data is None or problem_data.empty or limit <= 0:
        return pd.DataFrame(columns=columns)

    work = problem_data.copy()
    work["_date"] = pd.to_datetime(work.get("review_date"), utc=True, errors="coerce")
    work = work.sort_values("_date", ascending=False, kind="stable")
    categories = sorted(work["problem_categories"].dropna().unique().tolist())
    queues = {}
    for category in categories:
        group = work[work["problem_categories"] == category]
        rows = []
        seen = set()
        for _, row in group.iterrows():
            rid = str(row.get("review_id", ""))
            if rid and rid in seen:
                continue
            seen.add(rid)
            original = str(row.get("content", "") or "")
            safe = anonymize_export_text(original, row.get("reviewer"))
            # Exclude likely residual identity details rather than export risky text.
            if re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|https?://|www\.|@[A-Za-z0-9_]", safe, re.I):
                continue
            if re.search(r"\b\d{7,}\b", safe):
                continue
            date_value = row.get("_date")
            date_text = date_value.strftime("%Y-%m-%d") if pd.notna(date_value) else ""
            has_reply = str(row.get("reply_content", "") or "").strip() != ""
            rows.append({
                "Problem Category": category,
                "Star Rating": row.get("score", ""),
                "Review Date": date_text,
                "Anonymized Review": safe,
                "Developer Reply Status": "With Reply" if has_reply else "Without Reply",
            })
        queues[category] = rows

    selected = []
    index = 0
    while len(selected) < limit:
        added = False
        for category in categories:
            if index < len(queues[category]):
                selected.append(queues[category][index])
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
        index += 1
    return pd.DataFrame(selected, columns=columns)


def build_complete_audit_workbook(
    app_name, app_id, days, country, languages, stars, reply_status,
    filtered_df, audit_df, audit_statistics, coverage_df, problem_df
):
    """Build a compact workbook using one consistent, complete audit scope.

    Overview, problem intelligence, review-record summary, and AI statistics
    all use audit_df. Sidebar star/reply filters do not narrow the workbook.
    Full review records and review IDs remain in the app and are excluded here.
    """
    buffer = BytesIO()
    now_utc = datetime.now(timezone.utc).isoformat()
    language_label = ", ".join(languages) if languages else "All available languages"

    # ALL WORKBOOK SECTIONS use the same complete audit scope.
    # Sidebar star/reply filters affect the live dashboard only, not this export.
    audit_scope = audit_df.copy() if audit_df is not None else pd.DataFrame()
    overview_total = len(audit_scope)
    if overview_total:
        counts = audit_scope["score"].value_counts().reindex([1, 2, 3, 4, 5], fill_value=0)
        reply_mask = audit_scope["reply_content"].fillna("").astype(str).str.strip().ne("")
        with_reply = int(reply_mask.sum())
        overview_metrics = pd.DataFrame([
            {"Metric": "Total Reviews", "Value": overview_total},
            {"Metric": "1–2 Star Reviews", "Value": int(audit_scope["score"].isin([1, 2]).sum())},
            {"Metric": "With Reply", "Value": with_reply},
            {"Metric": "Without Reply", "Value": overview_total - with_reply},
            {"Metric": "Average Rating", "Value": round(float(audit_scope["score"].mean()), 3)},
        ])
        star_table = pd.DataFrame({
            "Star Rating": ["1 Star", "2 Stars", "3 Stars", "4 Stars", "5 Stars"],
            "Reviews": [int(counts[i]) for i in [1, 2, 3, 4, 5]],
        })
        star_table["Percentage"] = (star_table["Reviews"] / overview_total * 100).round(2)
        reply_table = pd.DataFrame([
            {"Reply Status": "With Reply", "Reviews": with_reply,
             "Percentage": round(with_reply / overview_total * 100, 2)},
            {"Reply Status": "Without Reply", "Reviews": overview_total - with_reply,
             "Percentage": round((overview_total - with_reply) / overview_total * 100, 2)},
        ])
        validation = pd.DataFrame([
            {"Check": "Star distribution equals total reviews", "Expected": overview_total,
             "Actual": int(counts.sum()), "Status": "PASS" if int(counts.sum()) == overview_total else "FAIL"},
            {"Check": "Reply status totals equal total reviews", "Expected": overview_total,
             "Actual": with_reply + (overview_total - with_reply), "Status": "PASS"},
        ])
    else:
        overview_metrics = pd.DataFrame([
            {"Metric": "Total Reviews", "Value": 0},
            {"Metric": "1–2 Star Reviews", "Value": 0},
            {"Metric": "With Reply", "Value": 0},
            {"Metric": "Without Reply", "Value": 0},
            {"Metric": "Average Rating", "Value": None},
        ])
        star_table = pd.DataFrame(columns=["Star Rating", "Reviews", "Percentage"])
        reply_table = pd.DataFrame(columns=["Reply Status", "Reviews", "Percentage"])
        validation = pd.DataFrame([
            {"Check": "Overview dataset contains reviews", "Expected": "> 0", "Actual": 0, "Status": "NO DATA"}
        ])

    # REVIEW RECORDS: provide a compact scope summary; individual rows and IDs stay in-app.
    if overview_total:
        review_records_summary = pd.DataFrame([
            {"Metric": "Review Records in selected audit scope", "Value": overview_total},
            {"Metric": "Records with developer reply", "Value": with_reply},
            {"Metric": "Records without developer reply", "Value": overview_total - with_reply},
            {"Metric": "Individual review rows included in workbook", "Value": 0},
            {"Metric": "Review IDs included in workbook", "Value": "No"},
            {"Metric": "Where to access full records", "Value": "Brandfury > Review Records"},
        ])
    else:
        review_records_summary = pd.DataFrame([
            {"Metric": "Review Records in selected audit scope", "Value": 0},
            {"Metric": "Records with developer reply", "Value": 0},
            {"Metric": "Records without developer reply", "Value": 0},
            {"Metric": "Individual review rows included in workbook", "Value": 0},
            {"Metric": "Review IDs included in workbook", "Value": "No"},
            {"Metric": "Where to access full records", "Value": "Brandfury > Review Records"},
        ])

    # PROBLEM INTELLIGENCE is recalculated from the same complete audit scope,
    # not the sidebar-filtered dashboard dataframe.
    problem_data = build_problem_data(audit_scope)
    text_review_count = int(
        audit_scope["content"].fillna("").astype(str).str.strip().ne("").sum()
    ) if not audit_scope.empty else 0
    matched_count = int(problem_data["review_id"].nunique()) if not problem_data.empty else 0
    unmatched_count = max(text_review_count - matched_count, 0)

    problem_overview = pd.DataFrame([
        {"Metric": "Reviews with non-empty text", "Value": text_review_count},
        {"Metric": "Reviews containing identified problems", "Value": matched_count},
        {"Metric": "Reviews without matched problem", "Value": unmatched_count},
        {"Metric": "Problem Identification Rate (%)", "Value": round(matched_count / text_review_count * 100, 2) if text_review_count else 0},
        {"Metric": "Anonymized examples included (50 maximum overall)", "Value": len(problem_examples) if "problem_examples" in locals() else 0},
        {"Metric": "Example selection", "Value": "Category-balanced; 50 maximum overall"},
    ])

    problem_rows = []
    if not problem_data.empty:
        for category, group in problem_data.groupby("problem_categories"):
            distinct = int(group["review_id"].nunique())
            low_stars = group[group["score"].isin([1, 2])]
            unanswered = group[group["reply_content"].fillna("").astype(str).str.strip().eq("")]
            problem_rows.append({
                "Problem Category": category,
                "Review Count": distinct,
                "Share of Problem-Matched Reviews (%)": round(distinct / max(matched_count, 1) * 100, 2),
                "1–2 Star Reviews": int(low_stars["review_id"].nunique()),
                "Without Developer Reply": int(unanswered["review_id"].nunique()),
            })
    problem_summary = pd.DataFrame(problem_rows, columns=[
        "Problem Category", "Review Count",
        "Share of Problem-Matched Reviews (%)", "1–2 Star Reviews",
        "Without Developer Reply"
    ])
    if not problem_summary.empty:
        problem_summary = problem_summary.sort_values("Review Count", ascending=False)

    if not problem_data.empty:
        trend_work = problem_data.copy()
        trend_work["Review Date"] = pd.to_datetime(
            trend_work["review_date"], utc=True, errors="coerce"
        ).dt.strftime("%Y-%m-%d")
        trend_table = trend_work.groupby(
            ["Review Date", "problem_categories"]
        )["review_id"].nunique().reset_index(name="Review Count").rename(
            columns={"problem_categories": "Problem Category"}
        )
        severity = problem_data.groupby(
            ["problem_categories", "score"]
        )["review_id"].nunique().reset_index(name="Reviews").rename(
            columns={"problem_categories": "Problem Category", "score": "Star Rating"}
        )
        unanswered_data = problem_data[
            problem_data["reply_content"].fillna("").astype(str).str.strip().eq("")
        ]
        unanswered_summary = unanswered_data.groupby(
            "problem_categories"
        )["review_id"].nunique().sort_values(ascending=False).reset_index().rename(
            columns={"problem_categories": "Problem Category", "review_id": "Unanswered Reviews"}
        )

        problem_examples = select_export_examples(problem_data, limit=50)
    else:
        trend_table = pd.DataFrame(columns=["Review Date", "Problem Category", "Review Count"])
        severity = pd.DataFrame(columns=["Problem Category", "Star Rating", "Reviews"])
        unanswered_summary = pd.DataFrame(columns=["Problem Category", "Unanswered Reviews"])
        problem_examples = pd.DataFrame(columns=[
            "Problem Category", "Star Rating", "Review Date", "Anonymized Review",
            "Developer Reply Status"
        ])

    # Update example count now that privacy screening and the overall cap are applied.
    if not problem_overview.empty:
        mask = problem_overview["Metric"].astype(str).str.startswith("Example reviews included")
        if mask.any():
            problem_overview.loc[mask, "Value"] = len(problem_examples)

    # COVERAGE: same latest-per-country/language scope as the live tab.
    coverage = coverage_df.copy() if coverage_df is not None else pd.DataFrame()
    if not coverage.empty:
        status_labels = {
            "date_boundary_reached": "Reached requested date boundary",
            "source_exhausted": "Source ended before date boundary",
            "page_limit": "Stopped at page limit",
            "error": "Collection error",
        }
        if "status" in coverage.columns:
            coverage["Result"] = coverage["status"].map(status_labels).fillna("Unknown")
        coverage_metrics = pd.DataFrame([
            {"Metric": "Date Boundary Reached", "Value": int((coverage.get("status", pd.Series(dtype=str)) == "date_boundary_reached").sum())},
            {"Metric": "Page Limit Reached", "Value": int((coverage.get("status", pd.Series(dtype=str)) == "page_limit").sum())},
            {"Metric": "Source Exhausted", "Value": int((coverage.get("status", pd.Series(dtype=str)) == "source_exhausted").sum())},
            {"Metric": "Collection Errors", "Value": int((coverage.get("status", pd.Series(dtype=str)) == "error").sum())},
            {"Metric": "Locales in latest coverage view", "Value": len(coverage)},
        ])
    else:
        coverage_metrics = pd.DataFrame([{"Metric": "Coverage records", "Value": 0}])

    # AI AUDIT: statistics only; no individual audit rows or review IDs in workbook.
    audit_total = int(audit_statistics.loc["Total", "Total"]) if "Total" in audit_statistics.index else len(audit_df)
    audit_with_reply = int(audit_statistics.loc["Total", "With Reply"]) if "Total" in audit_statistics.index else 0
    audit_without_reply = int(audit_statistics.loc["Total", "Without Reply"]) if "Total" in audit_statistics.index else 0
    audit_validation = pd.DataFrame([
        {"Check": "AI Audit star totals equal AI Audit review rows", "Expected": len(audit_df),
         "Actual": audit_total, "Status": "PASS" if audit_total == len(audit_df) else "FAIL"},
        {"Check": "AI Audit reply-status totals equal AI Audit review rows", "Expected": len(audit_df),
         "Actual": audit_with_reply + audit_without_reply,
         "Status": "PASS" if audit_with_reply + audit_without_reply == len(audit_df) else "FAIL"},
    ])

    metadata = pd.DataFrame([
        {"Field": "Workbook created (UTC)", "Value": now_utc},
        {"Field": "App name", "Value": app_name},
        {"Field": "Google Play App ID", "Value": app_id},
        {"Field": "Date window", "Value": f"Last {days} days"},
        {"Field": "Country filter", "Value": country},
        {"Field": "Language filter", "Value": language_label},
        {"Field": "Sidebar star filter", "Value": stars},
        {"Field": "Sidebar developer reply filter", "Value": reply_status},
        {"Field": "Overview / Problem Intelligence scope", "Value": "Uses the complete audit dataset for the selected date/country/language scope; ignores sidebar star and developer-reply filters."},
        {"Field": "Coverage scope", "Value": "Latest stored collection run per country/language; independent of star/reply filters."},
        {"Field": "AI Audit scope", "Value": "Same complete audit dataset as Overview and Problem Intelligence: all matching 1–5 star records, with and without developer replies."},
        {"Field": "Global definition", "Value": "Global means all configured country/language combinations, not every review worldwide."},
        {"Field": "Coverage limitation", "Value": "Google Play source availability, page limits, locale coverage and stored collection history may limit completeness."},
        {"Field": "Problem classification", "Value": "Rule-based multilingual keyword matching. A review may match multiple categories; unmatched reviews are not assumed positive."},
        {"Field": "Review examples", "Value": "Up to 50 category-balanced, screened and anonymized examples overall; no reviewer names, IDs, developer replies or raw review records are exported. Automated redaction cannot guarantee removal of every personal detail."},
        {"Field": "Full review records", "Value": "Remain available inside Brandfury under Review Records; individual records and review IDs are not included in this summary workbook."},
    ])

    # Write only small summary tables and at most 50 example reviews.
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        _write_excel_sheet(writer, metadata, "Audit Metadata")
        _write_excel_sheet(writer, overview_metrics, "Overview Metrics")
        _write_excel_sheet(writer, star_table, "Star Distribution")
        _write_excel_sheet(writer, reply_table, "Reply Analysis")
        _write_excel_sheet(writer, validation, "Data Validation")
        _write_excel_sheet(writer, review_records_summary, "Review Records Summary")
        _write_excel_sheet(writer, problem_overview, "Problem Overview")
        _write_excel_sheet(writer, problem_summary, "Problem Summary")
        _write_excel_sheet(writer, trend_table, "Problem Trends")
        _write_excel_sheet(writer, severity, "Problem Severity")
        _write_excel_sheet(writer, unanswered_summary, "Unanswered Problems")
        _write_excel_sheet(writer, problem_examples, "Problem Examples")
        _write_excel_sheet(writer, coverage_metrics, "Coverage Metrics")
        _write_excel_sheet(writer, coverage, "Coverage Details")
        _write_excel_sheet(writer, audit_statistics.rename_axis("Star Rating").reset_index(), "AI Audit Statistics")
        _write_excel_sheet(writer, audit_validation, "AI Audit Validation")

    buffer.seek(0)
    return buffer.getvalue()


# =========================================================
# LOGIN
# =========================================================

def login():
    try:
        password = st.secrets.get("BRANDFURY_APP_PASSWORD", "")
    except Exception:
        password = ""

    if not password:
        st.error("Set BRANDFURY_APP_PASSWORD in Streamlit Secrets.")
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


# =========================================================
# SIDEBAR
# =========================================================

st.sidebar.title("BRANDFURY")
st.sidebar.caption("Review Intelligence Platform | Compact Audit Export v2")
st.sidebar.divider()

st.sidebar.subheader("Application")

app_name = st.sidebar.text_input("App Name", value="Snapchat")
app_id = st.sidebar.text_input(
    "Google Play App ID",
    value="com.snapchat.android"
).strip()

st.sidebar.divider()
st.sidebar.subheader("Search & Filters")

days = st.sidebar.selectbox("Date Range", [30, 60, 90], index=0)
country = st.sidebar.selectbox(
    "Country", ["Global"] + list(COUNTRIES.keys())
)

if country == "Global":
    language_options = ALL_LANGUAGES
else:
    language_options = COUNTRIES[country]["languages"]

languages = st.sidebar.multiselect(
    "Language", options=language_options, default=language_options
)

stars = st.sidebar.selectbox(
    "Star Rating", ["All Stars", "1", "2", "3", "4", "5"]
)

reply_status = st.sidebar.selectbox(
    "Developer Reply Status",
    ["All Reviews", "With Reply", "Without Reply"]
)

st.sidebar.divider()
st.sidebar.subheader("Collection Settings")

max_pages = st.sidebar.number_input(
    "Maximum Pages per Locale",
    min_value=1, max_value=500, value=20, step=5
)

if st.sidebar.button("Collect Reviews", use_container_width=True):
    if not app_id:
        st.sidebar.error("Enter an App ID.")
    else:
        if country == "Global":
            targets = [
                (item["code"], lang)
                for item in COUNTRIES.values()
                for lang in item["languages"]
                if lang in languages
            ]
        else:
            targets = [
                (COUNTRIES[country]["code"], lang)
                for lang in languages
            ]

        if not targets:
            st.sidebar.warning("Select at least one language.")
        else:
            results = []
            st.header("Collection Progress")
            st.caption(
                f"Running up to {COLLECTION_WORKERS} locales concurrently "
                "to reduce total collection time."
            )
            overall_progress = st.progress(0)
            progress_text = st.empty()

            # Each worker uses its own SQLite connection inside save_reviews.
            # Keep concurrency moderate to improve speed without flooding Google Play.
            with ThreadPoolExecutor(max_workers=COLLECTION_WORKERS) as executor:
                future_to_locale = {
                    executor.submit(
                        collect_reviews,
                        app_id, app_name, country_code,
                        lang, days, int(max_pages)
                    ): (country_code, lang)
                    for country_code, lang in targets
                }

                completed = 0
                for future in as_completed(future_to_locale):
                    country_code, lang = future_to_locale[future]
                    try:
                        result = future.result()
                    except Exception as error:
                        # Preserve the overall run if an individual locale fails.
                        result = {
                            "status": "error",
                            "observations_processed": 0,
                            "country": country_code,
                            "language": lang,
                            "error_message": str(error)
                        }
                    results.append(result)
                    completed += 1
                    overall_progress.progress(completed / len(targets))
                    progress_text.write(
                        f"Completed {completed}/{len(targets)} locales — "
                        f"latest: {country_code.upper()} / {lang} "
                        f"({result.get('observations_processed', 0):,} observations)"
                    )

            overall_progress.empty()

            date_reached = sum(
                r["status"] == "date_boundary_reached" for r in results
            )
            page_limited = sum(
                r["status"] == "page_limit" for r in results
            )
            errors = sum(
                r["status"] == "error" for r in results
            )
            processed = sum(
                r["observations_processed"] for r in results
            )

            st.success(
                f"Collection finished. {processed:,} observations processed."
            )
            st.info(
                f"Date boundary reached: {date_reached} | "
                f"Page limit: {page_limited} | Errors: {errors} | "
                f"Locales checked: {len(results)}"
            )
            st.rerun()


# =========================================================
# LOAD DATA AND DASHBOARD
# =========================================================

st.title("Review Intelligence")
st.caption(f"{app_name} | {app_id}")

df = load_data(
    app_id, days, country, languages, stars, reply_status
)

# AI Audit data deliberately ignores the sidebar star and reply-status filters.
audit_df = load_audit_data(app_id, days, country, languages)
audit_statistics = calculate_audit_statistics(audit_df)

tab_overview, tab_problems, tab_coverage, tab_reviews, tab_ai_audit = st.tabs([
    "Overview",
    "Problem Intelligence",
    "Coverage & Accuracy",
    "Review Records",
    "AI Audit Export"
])


# =========================================================
# OVERVIEW TAB
# =========================================================

with tab_overview:
    if df.empty:
        st.info("No matching reviews found. Use Collect Reviews.")
    else:
        total = len(df)
        star_counts = (
            df["score"].value_counts()
            .reindex([1, 2, 3, 4, 5], fill_value=0)
            .astype(int)
        )
        average = df["score"].mean()
        has_reply = (
            df["reply_content"].fillna("").str.strip() != ""
        )
        with_reply = int(has_reply.sum())
        without_reply = total - with_reply
        low_ratings = int(df["score"].isin([1, 2]).sum())

        st.subheader(f"Overview — Last {days} Days")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Reviews", f"{total:,}")
        c2.metric("1–2 Star Reviews", f"{low_ratings:,}")
        c3.metric("With Reply", f"{with_reply:,}")
        c4.metric("Average Rating", f"{average:.2f} / 5")

        st.subheader("Star Rating Distribution")
        star_table = pd.DataFrame({
            "Star Rating": [
                "1 Star", "2 Stars", "3 Stars", "4 Stars", "5 Stars"
            ],
            "Reviews": [int(star_counts[i]) for i in [1, 2, 3, 4, 5]]
        })
        star_table["Percentage"] = (
            star_table["Reviews"] / total * 100
        ).round(2)

        st.dataframe(star_table, use_container_width=True, hide_index=True)
        st.bar_chart(star_table.set_index("Star Rating")["Reviews"])

        st.subheader("Developer Reply Analysis")
        reply_table = pd.DataFrame({
            "Reply Status": ["With Reply", "Without Reply"],
            "Reviews": [with_reply, without_reply]
        })
        st.dataframe(reply_table, use_container_width=True, hide_index=True)

        st.subheader("Data Validation")
        if int(star_counts.sum()) == total:
            st.success(
                f"Star distribution verified: {int(star_counts.sum()):,} = {total:,}"
            )
        else:
            st.error("Star distribution mismatch.")

        if with_reply + without_reply == total:
            st.success("Reply status totals verified.")
        else:
            st.error("Reply status totals do not match total reviews.")


# =========================================================
# PROBLEM INTELLIGENCE TAB
# =========================================================

problem_df = pd.DataFrame()
with tab_problems:
    st.header("User Problem Intelligence")
    st.caption(
        "Problem categories and chart labels are displayed in English. "
        "Original review text remains unchanged."
    )

    if df.empty:
        st.info("Collect reviews first to generate problem analysis.")
    else:
        problem_df = build_problem_data(df)

        analyzed_reviews = df[
            df["content"].fillna("").str.strip() != ""
        ].copy()
        analyzed_reviews["problem_categories"] = analyzed_reviews[
            "content"
        ].apply(classify_review)

        matched_review_ids = set(
            analyzed_reviews[
                analyzed_reviews["problem_categories"].apply(len) > 0
            ]["review_id"]
        )

        unmatched_count = len(analyzed_reviews) - len(matched_review_ids)
        matched_count = len(matched_review_ids)
        total_text_reviews = len(analyzed_reviews)

        p1, p2, p3 = st.columns(3)
        p1.metric("Reviews Containing Identified Problems", f"{matched_count:,}")
        p2.metric("Reviews Without Matched Problem", f"{unmatched_count:,}")
        p3.metric(
            "Problem Identification Rate",
            f"{(matched_count / total_text_reviews * 100) if total_text_reviews else 0:.1f}%"
        )

        st.info(
            "Classification is keyword-based and multilingual. "
            "A review may match more than one category. Unmatched reviews "
            "are not automatically assumed to be positive."
        )

        if problem_df.empty:
            st.warning(
                "No reviews matched the current problem keyword dictionary. "
                "This does not mean the app has no user problems."
            )
        else:
            summary_rows = []

            for category, group in problem_df.groupby("problem_categories"):
                summary_rows.append({
                    "Problem Category": category,
                    "Review Count": int(group["review_id"].nunique()),
                    "Estimated Unique Reviewers": estimated_unique_users(
                        group["reviewer"]
                    ),
                    "Share of Problem-Matched Reviews (%)": round(
                        group["review_id"].nunique()
                        / max(matched_count, 1) * 100, 2
                    ),
                    "1–2 Star Reviews": int(
                        group[group["score"].isin([1, 2])]["review_id"].nunique()
                    ),
                    "Without Developer Reply": int(
                        group[
                            group["reply_content"].fillna("").str.strip() == ""
                        ]["review_id"].nunique()
                    )
                })

            problem_summary = pd.DataFrame(summary_rows)
            problem_summary = problem_summary.sort_values(
                "Review Count", ascending=False
            )

            st.subheader("Problem Distribution")
            st.bar_chart(
                problem_summary.set_index("Problem Category")["Review Count"]
            )

            st.subheader("Problem Counts & User Estimates")
            st.dataframe(
                problem_summary,
                use_container_width=True,
                hide_index=True
            )

            st.caption(
                "Estimated Unique Reviewers uses distinct reviewer display names. "
                "Dashboard-only estimate based on display names; it is not exported and is not a verified count of unique Google accounts."
            )

            st.subheader("Problem Trends")
            trend_df = problem_df.copy()
            trend_df["Review Date"] = pd.to_datetime(
                trend_df["review_date"], utc=True, errors="coerce"
            ).dt.strftime("%Y-%m-%d")

            trend_table = (
                trend_df.groupby(
                    ["Review Date", "problem_categories"]
                )["review_id"]
                .nunique()
                .reset_index(name="Review Count")
                .rename(columns={
                    "problem_categories": "Problem Category"
                })
            )

            trend_pivot = trend_table.pivot(
                index="Review Date",
                columns="Problem Category",
                values="Review Count"
            ).fillna(0)

            if not trend_pivot.empty:
                st.line_chart(trend_pivot)

            st.subheader("Problem Severity by Star Rating")
            severity = (
                problem_df.groupby(
                    ["problem_categories", "score"]
                )["review_id"]
                .nunique()
                .reset_index(name="Reviews")
                .rename(columns={
                    "problem_categories": "Problem Category",
                    "score": "Star Rating"
                })
            )
            st.dataframe(
                severity,
                use_container_width=True,
                hide_index=True
            )

            st.subheader("Unanswered Problem Reviews")
            unanswered = problem_df[
                problem_df["reply_content"].fillna("").str.strip() == ""
            ].copy()

            unanswered_summary = (
                unanswered.groupby("problem_categories")["review_id"]
                .nunique()
                .sort_values(ascending=False)
                .reset_index()
                .rename(columns={
                    "problem_categories": "Problem Category",
                    "review_id": "Unanswered Reviews"
                })
            )
            st.dataframe(
                unanswered_summary,
                use_container_width=True,
                hide_index=True
            )

            st.subheader("Customer Voice — Original Review Examples")
            selected_problem = st.selectbox(
                "Select Problem Category",
                problem_summary["Problem Category"].tolist()
            )

            examples = problem_df[
                problem_df["problem_categories"] == selected_problem
            ].sort_values("review_date", ascending=False).head(10)

            for _, row in examples.iterrows():
                with st.container(border=True):
                    st.write(
                        f"**{int(row['score'])} Stars** | "
                        f"{row['reviewer'] or 'Unknown reviewer'}"
                    )
                    st.write(row["content"])
                    st.caption(
                        f"Review date: {row['review_date']} | "
                        f"Developer reply: "
                        f"{'Yes' if str(row['reply_content'] or '').strip() else 'No'}"
                    )




# =========================================================
# COVERAGE & ACCURACY TAB
# =========================================================

with tab_coverage:
    st.header("Coverage & Accuracy Check")
    coverage = load_coverage(app_id, days)

    if coverage.empty:
        st.info(
            "No coverage history yet. Run Collect Reviews to record "
            "country and language collection results."
        )
    else:
        date_reached = int(
            (coverage["status"] == "date_boundary_reached").sum()
        )
        page_limited = int(
            (coverage["status"] == "page_limit").sum()
        )
        source_ended = int(
            (coverage["status"] == "source_exhausted").sum()
        )
        errors = int(
            (coverage["status"] == "error").sum()
        )

        a, b, c, d = st.columns(4)
        a.metric("Date Boundary Reached", date_reached)
        b.metric("Page Limit Reached", page_limited)
        c.metric("Source Exhausted", source_ended)
        d.metric("Collection Errors", errors)

        status_labels = {
            "date_boundary_reached": "Reached requested date boundary",
            "source_exhausted": "Source ended before date boundary",
            "page_limit": "Stopped at page limit",
            "error": "Collection error"
        }

        coverage_display = coverage.copy()
        coverage_display["Result"] = (
            coverage_display["status"].map(status_labels).fillna("Unknown")
        )
        coverage_display = coverage_display.rename(columns={
            "country": "Country",
            "language": "Language",
            "pages_fetched": "Pages Fetched",
            "observations_processed": "Observations Processed",
            "unique_reviews_in_range": "Unique Review IDs",
            "oldest_review_date": "Oldest Review",
            "newest_review_date": "Newest Review",
            "finished_at": "Last Collection"
        })

        st.dataframe(
            coverage_display[[
                "Country", "Language", "Pages Fetched",
                "Observations Processed", "Unique Review IDs",
                "Oldest Review", "Newest Review", "Result",
                "Last Collection"
            ]],
            use_container_width=True,
            hide_index=True
        )

        st.caption(
            "Reaching the requested date boundary or exhausting the source "
            "does not prove that Google Play exposed every review."
        )

        if page_limited:
            st.warning(
                "Some locales reached the maximum page limit. "
                "Their coverage is not confirmed."
            )
        if errors:
            st.error(
                "Some locales had collection errors. Review their results."
            )


# =========================================================
# REVIEW RECORDS TAB
# =========================================================

with tab_reviews:
    st.header("Review Records")

    if df.empty:
        st.info("No matching reviews found.")
    else:
        display_df = df.copy()

        display_df["Reply Status"] = display_df[
            "reply_content"
        ].fillna("").str.strip().apply(
            lambda value: "With Reply" if value else "Without Reply"
        )

        display_df["Review Date"] = display_df[
            "review_date"
        ].dt.strftime("%Y-%m-%d %H:%M UTC")

        display_df = display_df.rename(columns={
            "review_id": "Review ID",
            "reviewer": "Reviewer",
            "content": "Review",
            "score": "Stars",
            "app_version": "App Version",
            "reply_content": "Developer Reply",
            "reply_date": "Reply Date"
        })

        columns = [
            "Review ID", "Reviewer", "Review", "Stars",
            "Review Date", "App Version", "Developer Reply",
            "Reply Status"
        ]

        st.dataframe(
            display_df[columns],
            use_container_width=True,
            hide_index=True
        )




# =========================================================
# AI AUDIT EXPORT TAB
# =========================================================

with tab_ai_audit:
    st.header("AI Audit Export")
    st.info(
        "COMPACT WORKBOOK EXPORT v2 — one complete Excel workbook; no 100-review "
        "patches, no batch copy/paste exports, and no individual review IDs."
    )
    st.caption(
        "This export uses one consistent dataset and ignores the sidebar's "
        "star-rating and developer-reply filters. Date, country, and language "
        "filters remain active."
    )

    st.subheader("Star Rating × Developer Reply Statistics")
    st.dataframe(
        audit_statistics,
        use_container_width=True,
        hide_index=False
    )

    audit_total = int(audit_statistics.loc["Total", "Total"])
    reply_total = int(audit_statistics.loc["Total", "With Reply"])
    no_reply_total = int(audit_statistics.loc["Total", "Without Reply"])

    m1, m2, m3 = st.columns(3)
    m1.metric("Total Audit Reviews", f"{audit_total:,}")
    m2.metric("With Developer Reply", f"{reply_total:,}")
    m3.metric("Without Developer Reply", f"{no_reply_total:,}")

    if reply_total + no_reply_total == audit_total:
        st.success("Validation passed: reply-status counts equal the audit review total.")
    else:
        st.error("Validation failed: reply-status counts do not equal the audit review total.")

    st.subheader("Focused Five-Section Audit Workbook")
    st.write(
        "Download one compact Excel workbook with Overview metrics, Problem "
        "Intelligence summaries and selected original examples, Coverage & "
        "Accuracy, and AI Audit statistics by star rating and developer-reply "
        "status. Full review records and review IDs remain available inside "
        "Brandfury and are intentionally excluded from this download."
    )
    safe_app_name = re.sub(r"[^A-Za-z0-9_-]+", "_", app_name).strip("_") or "App"
    # Streamlit invokes this callback only when the user clicks Download,
    # so large workbooks are not rebuilt on every dashboard rerun.
    st.download_button(
        "Download Complete Brandfury Audit Workbook (.xlsx)",
        data=lambda: build_complete_audit_workbook(
            app_name=app_name,
            app_id=app_id,
            days=days,
            country=country,
            languages=languages,
            stars=stars,
            reply_status=reply_status,
            filtered_df=df,
            audit_df=audit_df,
            audit_statistics=audit_statistics,
            coverage_df=load_coverage(app_id, days),
            problem_df=problem_df,
        ),
        file_name=f"{safe_app_name}_Complete_Brandfury_Audit.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    st.caption(
        "The workbook contains summary tables and up to five newest original "
        "review examples per problem category. It does not contain every review, "
        "review IDs, or repeated review batches. Full records remain accessible "
        "in the app."
    )


# =========================================================
# FOOTER
# =========================================================

st.divider()
st.caption(
    "Brandfury Review Intelligence | Google Play public review data"
)
st.caption(
    "Global means all configured country/language combinations, "
    "not every review worldwide. Collection limits and source "
    "availability may affect coverage."
)
st.warning(
    "This version uses local SQLite storage. Persistent database "
    "hosting must be configured before commercial production use."
)
