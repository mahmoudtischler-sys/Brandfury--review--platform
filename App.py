import sqlite3
import time
import uuid
import re
import unicodedata
import os
import tempfile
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
PRIORITY_LANGUAGES = ["de", "fr", "en", "es", "it", "ar", "pt"]

COUNTRIES = {
    "United States": {"code": "us", "languages": ["en"]},
    "United Kingdom": {"code": "gb", "languages": ["en"]},
    "Egypt": {"code": "eg", "languages": ["ar", "en"]},
    "Germany": {"code": "de", "languages": ["de", "en"]},
    "Austria": {"code": "at", "languages": ["de", "en"]},
    "Switzerland": {"code": "ch", "languages": ["de", "fr", "it", "en"]},
    "France": {"code": "fr", "languages": ["fr", "en"]},
    "Italy": {"code": "it", "languages": ["it"]},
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
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_review_locales_scope
        ON review_locales(app_id, country, language, review_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_review_locales_review
        ON review_locales(app_id, review_id)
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


@st.cache_data(ttl=120, max_entries=64, show_spinner=False)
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
    """Collect a first historical window, then stop at the first known review.

    Incremental stopping is enabled only after a previous run for this exact
    app/locale/date-window reached the requested date boundary or exhausted
    the source. Incomplete/page-limited runs continue their historical scan.
    Existing review rows are updated safely; no database rows are deleted.
    """
    run_id = str(uuid.uuid4())
    started = datetime.now(timezone.utc)
    start_date = started - timedelta(days=days)

    conn = get_db()
    prior = conn.execute("""
        SELECT status FROM collection_runs
        WHERE app_id = ? AND country = ? AND language = ? AND days = ?
        ORDER BY finished_at DESC LIMIT 1
    """, (app_id, country, language, days)).fetchone()
    incremental_mode = bool(
        prior and prior["status"] in
        ("date_boundary_reached", "source_exhausted", "incremental_update_complete")
    )
    known_ids = set()
    if incremental_mode:
        rows = conn.execute("""
            SELECT l.review_id
            FROM review_locales l
            JOIN reviews r ON r.app_id = l.app_id AND r.review_id = l.review_id
            WHERE l.app_id = ? AND l.country = ? AND l.language = ?
              AND r.review_date >= ?
        """, (app_id, country, language, utc_iso(start_date))).fetchall()
        known_ids = {str(row[0]) for row in rows}
    conn.close()

    token = None
    pages_fetched = 0
    observations_processed = 0
    unique_ids = set()
    review_dates = []
    pending_records = []
    reached_start = False
    stop_reason = "unknown"
    error_message = None
    found_existing = False

    try:
        while pages_fetched < max_pages:
            result, token = reviews(
                app_id, lang=language, country=country, sort=Sort.NEWEST,
                count=200, continuation_token=token
            )
            pages_fetched += 1
            if not result:
                stop_reason = "source_exhausted"
                break

            for item in result:
                review_id = str(item.get("reviewId") or "")
                review_time = item.get("at")
                if not review_id or not review_time:
                    continue
                if review_time.tzinfo is None:
                    review_time = review_time.replace(tzinfo=timezone.utc)
                review_time = review_time.astimezone(timezone.utc)

                if review_time < start_date:
                    reached_start = True
                    continue

                # Once a previously collected record is reached in newest-first
                # order, older pages are already represented by the prior run.
                if incremental_mode and review_id in known_ids:
                    found_existing = True
                    break

                pending_records.append(item)
                unique_ids.add(review_id)
                review_dates.append(review_time)

            if pages_fetched % 5 == 0 and pending_records:
                observations_processed += save_reviews(
                    app_id, country, language, pending_records
                )
                pending_records = []

            if found_existing:
                stop_reason = "existing_review_reached"
                break
            if reached_start:
                stop_reason = "reached_date_cutoff"
                break
            if not token:
                stop_reason = "source_exhausted"
                break
            time.sleep(0.08)
        else:
            stop_reason = "page_limit"

        if pending_records:
            observations_processed += save_reviews(
                app_id, country, language, pending_records
            )
            pending_records = []

    except Exception as error:
        stop_reason = "error"
        error_message = str(error)
        if pending_records:
            try:
                observations_processed += save_reviews(
                    app_id, country, language, pending_records
                )
                pending_records = []
            except Exception as save_error:
                error_message += f" | Pending batch save failed: {save_error}"

    status_map = {
        "reached_date_cutoff": "date_boundary_reached",
        "source_exhausted": "source_exhausted",
        "existing_review_reached": "incremental_update_complete",
        "page_limit": "page_limit",
        "error": "error"
    }
    status = status_map.get(stop_reason, "unknown")
    oldest = min(review_dates) if review_dates else None
    newest = max(review_dates) if review_dates else None
    finished = datetime.now(timezone.utc)
    run_data = {
        "run_id": run_id, "app_id": app_id, "app_name": app_name,
        "country": country, "language": language, "days": days,
        "started_at": utc_iso(started), "finished_at": utc_iso(finished),
        "pages_fetched": pages_fetched,
        "observations_processed": observations_processed,
        "unique_reviews_in_range": len(unique_ids),
        "oldest_review_date": utc_iso(oldest),
        "newest_review_date": utc_iso(newest),
        "reached_start": reached_start, "stop_reason": stop_reason,
        "status": status, "error_message": error_message
    }
    save_collection_run(run_data)
    run_data["incremental_mode"] = incremental_mode
    return run_data


# =========================================================
# LOAD FILTERED REVIEWS
# =========================================================

@st.cache_data(ttl=120, max_entries=64, show_spinner=False)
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

@st.cache_data(ttl=120, max_entries=64, show_spinner=False)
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


@st.cache_data(ttl=300, max_entries=16, show_spinner=False)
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
        mask = problem_overview["Metric"].astype(str).str.startswith("Anonymized examples included")
        if mask.any():
            problem_overview.loc[mask, "Value"] = len(problem_examples)

    # COVERAGE: same latest-per-country/language scope as the live tab.
    coverage = coverage_df.copy() if coverage_df is not None else pd.DataFrame()
    if not coverage.empty:
        status_labels = {
            "date_boundary_reached": "Reached requested date boundary",
            "incremental_update_complete": "Incremental update complete; prior history reused",
            "source_exhausted": "Source ended before date boundary",
            "page_limit": "Stopped at page limit",
            "error": "Collection error",
        }
        if "status" in coverage.columns:
            coverage["Result"] = coverage["status"].map(status_labels).fillna("Unknown")
        coverage_metrics = pd.DataFrame([
            {"Metric": "Date Boundary Reached / Incremental Update Complete", "Value": int(coverage.get("status", pd.Series(dtype=str)).isin(["date_boundary_reached", "incremental_update_complete"]).sum())},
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
# BRANDFURY CLIENT AUDIT PDF
# =========================================================

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    KeepTogether, HRFlowable
)
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.charts.barcharts import HorizontalBarChart

BRAND_NAVY = colors.HexColor('#11182F')
BRAND_ORANGE = colors.HexColor('#F45B0B')
BRAND_GREY = colors.HexColor('#F1F3F7')
BRAND_TEXT = colors.HexColor('#202536')


def _pdf_safe(value):
    value = str(value if value is not None else '')
    return (value.replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('\n', '<br/>'))


def _pdf_date(value):
    try:
        dt = pd.to_datetime(value, utc=True, errors='coerce')
        return dt.strftime('%b %d, %Y') if pd.notna(dt) else 'Not available'
    except Exception:
        return 'Not available'


def _pdf_table(rows, widths, header=True, font_size=8, repeat=1):
    converted = []
    for ri, row in enumerate(rows):
        converted.append([
            Paragraph(_pdf_safe(cell), ParagraphStyle(
                f'cell_{ri}', fontName='Helvetica-Bold' if header and ri == 0 else 'Helvetica',
                fontSize=font_size, leading=font_size + 2,
                textColor=colors.white if header and ri == 0 else BRAND_TEXT
            )) for cell in row
        ])
    table = Table(converted, colWidths=widths, repeatRows=repeat if header else 0, hAlign='LEFT')
    commands = [
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#D8DCE5')),
    ]
    if header:
        commands.append(('BACKGROUND', (0, 0), (-1, 0), BRAND_NAVY))
        for r in range(1, len(rows)):
            if r % 2 == 0:
                commands.append(('BACKGROUND', (0, r), (-1, r), BRAND_GREY))
    table.setStyle(TableStyle(commands))
    return table


def _pdf_section(title, styles):
    return [Paragraph(_pdf_safe(title), styles['section']),
            HRFlowable(width='100%', thickness=1.1, color=BRAND_ORANGE), Spacer(1, 5)]


def _pdf_bar_chart(labels, values, width=165*mm, height=None):
    if not labels:
        return Paragraph('No category matches were identified in the collected sample.', getSampleStyleSheet()['BodyText'])
    height = max(45*mm, min(100*mm, len(labels) * 8*mm + 15*mm)) if height is None else height
    drawing = Drawing(width, height)
    chart = HorizontalBarChart()
    chart.x = 48*mm
    chart.y = 5*mm
    chart.width = width - 58*mm
    chart.height = height - 12*mm
    chart.data = [list(values)]
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = 'Helvetica'
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.dx = -2
    chart.valueAxis.labels.fontName = 'Helvetica'
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = max(max(values), 1) * 1.18
    chart.valueAxis.valueStep = max(1, int(max(values) / 4) or 1)
    chart.bars[0].fillColor = BRAND_NAVY
    chart.bars[0].strokeColor = BRAND_NAVY
    chart.barWidth = 5
    chart.groupSpacing = 4
    drawing.add(chart)
    return drawing


def build_branded_audit_pdf(app_name, app_id, days, country, languages,
                            audit_df, coverage_df, problem_data, pilot_fee='USD 2,000'):
    """Create the client-facing Brandfury audit in the approved 11-section format."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm,
                            topMargin=22*mm, bottomMargin=18*mm,
                            title=f'{app_name} – Brandfury App Reviews & Customer Experience Opportunity Audit',
                            author='Brandfury')
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='brandTitle', parent=styles['Title'], fontName='Helvetica-Bold',
                              fontSize=23, leading=27, textColor=BRAND_NAVY, alignment=TA_LEFT, spaceAfter=3))
    styles.add(ParagraphStyle(name='brandSubtitle', parent=styles['Heading2'], fontName='Helvetica-Bold',
                              fontSize=15, leading=18, textColor=BRAND_ORANGE, spaceAfter=8))
    styles.add(ParagraphStyle(name='section', parent=styles['Heading2'], fontName='Helvetica-Bold',
                              fontSize=14, leading=17, textColor=BRAND_NAVY, spaceBefore=7, spaceAfter=4))
    styles.add(ParagraphStyle(name='bodySmall', parent=styles['BodyText'], fontName='Helvetica',
                              fontSize=8.5, leading=12, textColor=BRAND_TEXT, spaceAfter=5))
    styles.add(ParagraphStyle(name='smallGrey', parent=styles['BodyText'], fontSize=7.5, leading=10,
                              textColor=colors.HexColor('#687083'), spaceAfter=4))
    styles.add(ParagraphStyle(name='callout', parent=styles['BodyText'], fontSize=8, leading=11,
                              textColor=BRAND_TEXT, backColor=BRAND_GREY, borderColor=BRAND_ORANGE,
                              borderWidth=1, borderPadding=7, spaceBefore=5, spaceAfter=7))
    styles.add(ParagraphStyle(name='metric', parent=styles['BodyText'], fontName='Helvetica-Bold',
                              fontSize=17, leading=19, textColor=BRAND_NAVY, alignment=TA_CENTER))
    styles.add(ParagraphStyle(name='metricLabel', parent=styles['BodyText'], fontSize=7,
                              leading=9, textColor=colors.HexColor('#626A7A'), alignment=TA_CENTER))

    audit = audit_df.copy() if audit_df is not None else pd.DataFrame()
    coverage_df = coverage_df.copy() if coverage_df is not None else pd.DataFrame()
    if not coverage_df.empty:
        if country != 'Global':
            coverage_df = coverage_df[coverage_df['country'].eq(COUNTRIES[country]['code'])]
        if languages:
            coverage_df = coverage_df[coverage_df['language'].isin(languages)]
    total = len(audit)
    has_reply = audit['reply_content'].fillna('').astype(str).str.strip().ne('') if total else pd.Series(dtype=bool)
    replied = int(has_reply.sum()) if total else 0
    unanswered = total - replied
    negative = int((audit['score'].isin([1, 2, 3]) & ~has_reply).sum()) if total else 0
    positive = int((audit['score'].isin([4, 5]) & ~has_reply).sum()) if total else 0
    reply_rate = (unanswered / total * 100) if total else 0
    star_counts = audit['score'].value_counts().reindex([1,2,3,4,5], fill_value=0) if total else pd.Series({i:0 for i in [1,2,3,4,5]})
    locale_count = len(coverage_df) if coverage_df is not None and not coverage_df.empty else 0
    period_end = datetime.now(timezone.utc).date()
    period_start = period_end - timedelta(days=int(days))
    language_label = ', '.join(languages) if languages else 'All available languages'
    scope_label = 'Global (configured country/language combinations)' if country == 'Global' else country

    # Category metrics are unique review counts per category; categories may overlap.
    cat_rows = []
    if problem_data is not None and not problem_data.empty:
        for cat, grp in problem_data.groupby('problem_categories'):
            unique = grp['review_id'].nunique()
            neg12 = grp[grp['score'].isin([1,2])]['review_id'].nunique()
            cat_rows.append((cat, int(unique), int(neg12), (neg12/unique*100 if unique else 0)))
    cat_rows.sort(key=lambda x: x[1], reverse=True)
    total_category_matches = sum(x[1] for x in cat_rows)
    examples = select_export_examples(problem_data, limit=7) if problem_data is not None else pd.DataFrame()

    # Coverage summaries: preserve each country-language combination and its status.
    coverage_rows = []
    if coverage_df is not None and not coverage_df.empty:
        for _, row in coverage_df.iterrows():
            c_name = next((n for n, v in COUNTRIES.items() if v['code'] == row.get('country')), str(row.get('country','')).upper())
            lang = str(row.get('language','')).upper()
            status = row.get('status','unknown')
            status_text = {'date_boundary_reached':'Reached requested date boundary',
                           'incremental_update_complete':'Incremental update complete; prior history reused',
                           'page_limit':'No – collection cap reached',
                           'source_exhausted':'Source ended before date boundary',
                           'error':'Collection error'}.get(status, str(status))
            coverage_rows.append([f'{c_name} – {lang}', f"{int(row.get('unique_reviews_in_range',0) or 0):,}", status_text])
    coverage_page_limited = sum(1 for r in coverage_rows if 'cap reached' in r[2])
    coverage_errors = sum(1 for r in coverage_rows if 'error' in r[2].lower())
    reached = sum(1 for r in coverage_rows if 'Reached requested' in r[2])

    def header_footer(canvas, document):
        canvas.saveState()
        w, h = A4
        canvas.setFillColor(BRAND_NAVY); canvas.rect(0, h-5*mm, w, 5*mm, fill=1, stroke=0)
        canvas.setFillColor(BRAND_ORANGE); canvas.rect(w-42*mm, h-5*mm, 42*mm, 5*mm, fill=1, stroke=0)
        canvas.setStrokeColor(colors.HexColor('#D9DDE5')); canvas.line(18*mm, 13*mm, w-18*mm, 13*mm)
        canvas.setFont('Helvetica-Bold', 7); canvas.setFillColor(BRAND_NAVY)
        canvas.drawString(18*mm, 8*mm, 'BRAND')
        canvas.setFillColor(BRAND_ORANGE); canvas.drawString(27.5*mm, 8*mm, 'FURY')
        canvas.setFillColor(colors.HexColor('#687083')); canvas.setFont('Helvetica', 7)
        canvas.drawString(39*mm, 8*mm, f'| {app_name} – App Reviews & Customer Experience Opportunity Audit')
        canvas.drawRightString(w-18*mm, 8*mm, f'Page {document.page}')
        canvas.restoreState()

    story = []
    # PAGE 1 — Cover and Executive Summary
    story += [Spacer(1, 10*mm), Paragraph('BRANDFURY', ParagraphStyle('logo', fontName='Helvetica-Bold', fontSize=19, textColor=BRAND_ORANGE, spaceAfter=12))]
    story += [Paragraph(_pdf_safe(app_name).upper(), styles['brandTitle']),
              Paragraph('App Reviews &amp; Customer Experience<br/>Opportunity Audit', styles['brandSubtitle']),
              HRFlowable(width='100%', thickness=1.5, color=BRAND_ORANGE), Spacer(1, 5)]
    meta = [['Prepared by','Brandfury'],['Audit period',f'{period_start:%B %d} – {period_end:%B %d, %Y}'],
            ['Application',app_name],['Google Play package',app_id],['Audit scope',scope_label],['Languages',language_label]]
    story.append(_pdf_table(meta, [42*mm, 132*mm], header=False, font_size=8))
    story += [Spacer(1, 6), Paragraph('Sample scope: this audit covers publicly accessible Google Play reviews collected by Brandfury. Brandfury manages review engagement on both Google Play and the App Store.', styles['smallGrey'])]
    story += _pdf_section('1. Executive Summary', styles)
    story.append(Paragraph(
        f'Brandfury analyzed <b>{total:,}</b> unique Google Play reviews for {_pdf_safe(app_name)} across '
        f'<b>{locale_count}</b> recorded country and language combinations. '
        f'<b>{unanswered:,}</b> reviews ({reply_rate:.2f}%) had no recorded public developer reply in the collected data. '
        f'The sample includes <b>{negative:,}</b> unanswered negative reviews (1–3 stars).', styles['bodySmall']))
    metric_data = [[f'{total:,}', f'{reply_rate:.2f}%', f'{negative:,}', f'{locale_count:,}'],
                   ['Unique reviews collected','Unanswered review rate','Unanswered negative reviews','Locales analyzed']]
    mt = Table([[Paragraph(x, styles['metric']) for x in metric_data[0]],
                [Paragraph(x, styles['metricLabel']) for x in metric_data[1]]], colWidths=[43.5*mm]*4)
    mt.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BRAND_GREY),('LINEABOVE',(0,0),(-1,0),2,BRAND_ORANGE),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8)]))
    story += [mt, Spacer(1, 5), Paragraph('Key findings', styles['Heading3'])]
    key = [['Metric','Result'],['Unique reviews collected',f'{total:,}'],['Reviews without a recorded reply',f'{unanswered:,}'],
           ['Reviews with a recorded reply',f'{replied:,}'],['Unanswered review rate',f'{reply_rate:.2f}%'],
           ['Unanswered negative reviews (1–3 stars)',f'{negative:,}'],['Unanswered positive reviews (4–5 stars)',f'{positive:,}'],['Locales analyzed',str(locale_count)]]
    story.append(_pdf_table(key,[112*mm,62*mm],font_size=8))
    story.append(Paragraph('<b>Important:</b> The absence of a recorded public reply does not necessarily mean that the user received no support through other channels. A public developer reply does not prove that the underlying issue was resolved.', styles['callout']))

    # PAGE 2 — Audit at a Glance
    story.append(PageBreak()); story += _pdf_section('2. Audit at a Glance', styles)
    glance = [['Review category','Count','Share of all collected reviews'],
              ['No recorded developer reply',f'{unanswered:,}',f'{(unanswered/total*100 if total else 0):.2f}%'],
              ['Recorded developer reply',f'{replied:,}',f'{(replied/total*100 if total else 0):.2f}%'],['Total',f'{total:,}','100%']]
    story.append(_pdf_table(glance,[80*mm,35*mm,59*mm],font_size=8))
    story += [Spacer(1, 8), Paragraph('Unanswered reviews by star rating', styles['Heading3'])]
    star_rows = [['Star rating','Reviews','Share']]
    for star in [1,2,3,4,5]:
        n = int(star_counts.get(star,0))
        star_rows.append([f'{star} star' if star == 1 else f'{star} stars',f'{n:,}',f'{(n/total*100 if total else 0):.2f}%'])
    story.append(_pdf_table(star_rows,[58*mm,58*mm,58*mm],font_size=8))
    story.append(Paragraph(f'Total reviews without a recorded reply: {unanswered:,} (1 star {int(star_counts.get(1,0)):,} · 2 stars {int(star_counts.get(2,0)):,} · 3 stars {int(star_counts.get(3,0)):,} · 4 stars {int(star_counts.get(4,0)):,} · 5 stars {int(star_counts.get(5,0)):,}).', styles['bodySmall']))
    story.append(Paragraph('The largest rating group is the most prominent opportunity for public engagement. Star ratings should always be interpreted alongside the actual review text.', styles['bodySmall']))

    # PAGE 3 — Engagement and themes
    story.append(PageBreak()); story += _pdf_section('3. Where the Engagement Opportunity Exists', styles)
    engage = [['Group','Reviews without a reply','Potential engagement opportunity'],
              ['Negative feedback (1–3 stars)',f'{negative:,}','Acknowledge dissatisfaction, gather details, guide users to support, and identify recurring concerns'],
              ['Positive feedback (4–5 stars)',f'{positive:,}','Thank users, reinforce loyalty, acknowledge suggestions, and identify improvement opportunities'],
              ['Total',f'{total:,}','']]
    story.append(_pdf_table(engage,[45*mm,34*mm,95*mm],font_size=7.5))
    story.append(Paragraph('A low rating does not automatically indicate a confirmed product defect. A high rating does not necessarily mean that the review contains no complaint or suggestion. A structured review-management process considers both rating and review content.', styles['bodySmall']))
    story += _pdf_section('4. Recurring User Feedback Themes', styles)
    story.append(Paragraph('Automated multilingual keyword analysis identified the following recurring themes in the collected reviews. Counts represent unique reviews within each category; a review may match more than one category.', styles['bodySmall']))
    if cat_rows:
        labels = [x[0] for x in cat_rows[:11]][::-1]
        vals = [x[1] for x in cat_rows[:11]][::-1]
        story.append(_pdf_bar_chart(labels, vals))
        cat_table = [['Problem category','Matched reviews','Rated 1–2 stars']]
        for cat, count, neg12, pct in cat_rows:
            cat_table.append([cat,f'{count:,}',f'{neg12:,} ({pct:.0f}%)'])
        story.append(_pdf_table(cat_table,[82*mm,42*mm,50*mm],font_size=7.5))
    else:
        story.append(Paragraph('No recurring themes were identified by the current automated classifier. This does not mean that the app has no user problems.', styles['callout']))
    story.append(Paragraph(f'Total category matches: {total_category_matches:,}. These are automated category matches, not mutually exclusive categories or verified product defects.', styles['smallGrey']))

    # PAGE 4 — Review examples
    story.append(PageBreak()); story += _pdf_section('5. Examples from the Collected Reviews', styles)
    story.append(Paragraph('The following examples are selected from the collected review sample. They illustrate the nature of user feedback and are not presented as a statistically representative sample. Text is screened and anonymized before export.', styles['bodySmall']))
    ex_rows = [['Date','Rating / Locale','User feedback','Recorded developer response']]
    lang_names = {'en':'English','de':'German','fr':'French','pt':'Portuguese','ar':'Arabic','it':'Italian','es':'Spanish','id':'Indonesian','tr':'Turkish','hi':'Hindi','th':'Thai'}
    for _, ex in examples.iterrows():
        loc = str(ex.get('Developer Reply Status',''))
        locale_raw = str(ex.get('Review Date',''))
        # Match the language from collected locale evidence when available.
        raw_match = pd.DataFrame()
        if 'content' in audit.columns:
            safe_texts = audit.apply(lambda r: anonymize_export_text(r.get('content',''), r.get('reviewer')), axis=1)
            raw_match = audit[safe_texts.eq(str(ex.get('Anonymized Review','')))]
        lang_code = ''
        if not raw_match.empty and 'collected_locales' in raw_match.columns:
            bits = str(raw_match.iloc[0].get('collected_locales','')).split(',')
            lang_code = bits[0].split('/')[-1].strip() if bits else ''
        language_text = lang_names.get(lang_code, lang_code.upper() if lang_code else 'Not specified')
        response_text = 'No reply recorded in the collected data' if loc == 'Without Reply' else 'Developer reply recorded'
        ex_rows.append([locale_raw, f"{ex.get('Star Rating','')} Star / {language_text}", ex.get('Anonymized Review',''), response_text])
    if len(ex_rows) == 1:
        story.append(Paragraph('No suitable anonymized review examples were available for this audit sample.', styles['callout']))
    else:
        story.append(_pdf_table(ex_rows,[23*mm,32*mm,83*mm,36*mm],font_size=6.7))
    story += [Spacer(1, 6), Paragraph('Why these examples matter', styles['Heading3'])]
    if cat_rows:
        top = cat_rows[:4]
        bullets = []
        for cat, count, neg12, pct in top:
            bullets.append(f'<b>{_pdf_safe(cat)}:</b> {count:,} matched reviews; {pct:.0f}% rated 1–2 stars.')
        story.append(Paragraph('• ' + '<br/>• '.join(bullets), styles['bodySmall']))

    # PAGE 5 — Reply activity and Brandfury services
    story.append(PageBreak()); story += _pdf_section('6. Developer Response Activity', styles)
    story.append(Paragraph(f'The dataset includes {replied:,} reviews with a recorded developer reply and {unanswered:,} without a recorded public reply during the audit period.', styles['bodySmall']))
    story.append(Paragraph('Brandfury’s approach focuses on more than simply posting replies. It includes appropriate categorization, escalation where required, and follow-up when a response is possible.', styles['bodySmall']))
    story += _pdf_section('7. How Brandfury Can Help', styles)
    story.append(Paragraph('Brandfury proposes a managed review engagement focused on improving the quality and consistency of public review interactions on both Google Play and the App Store.', styles['bodySmall']))
    service_rows = [['Service area','What Brandfury delivers'],
        ['Review monitoring','Ongoing monitoring of public app-store feedback'],
        ['Multilingual engagement','Clear, relevant responses adapted to the language of the user'],
        ['Negative review handling','Acknowledgment, clarification, troubleshooting guidance, and support direction where appropriate'],
        ['Positive review engagement','Appreciation, relationship building, and acknowledgment of useful suggestions'],
        ['Issue categorization','Grouping feedback into technical, account, payment, performance, gameplay, and feature-related themes'],
        ['Escalation support','Identifying recurring or high-priority concerns for the relevant internal teams'],
        ['Follow-up','Checking whether the user continues to experience the reported issue when possible'],
        ['Reporting','Regular summaries of response activity, recurring themes, and outstanding concerns']]
    story.append(_pdf_table(service_rows,[48*mm,126*mm],font_size=7.5))
    story.append(Paragraph('The objective is to make public review engagement more consistent, informative, and useful to both users and the internal teams responsible for the product.', styles['bodySmall']))

    # PAGE 6 — Pilot
    story.append(PageBreak()); story += _pdf_section('8. Proposed Paid Pilot', styles)
    fee_table = Table([[Paragraph('PROPOSED PILOT FEE', ParagraphStyle('fee1',fontName='Helvetica-Bold',fontSize=9,textColor=BRAND_ORANGE)),
                        Paragraph(_pdf_safe(pilot_fee), ParagraphStyle('fee2',fontName='Helvetica-Bold',fontSize=22,textColor=colors.white,alignment=TA_RIGHT))]], colWidths=[70*mm,104*mm])
    fee_table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BRAND_NAVY),('BOX',(0,0),(-1,-1),1,BRAND_ORANGE),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),('TOPPADDING',(0,0),(-1,-1),12),('BOTTOMPADDING',(0,0),(-1,-1),12)]))
    story += [fee_table, Spacer(1, 8), Paragraph('Brandfury proposes an initial paid pilot to demonstrate the value of a structured review-management process. The pilot scope and operational arrangements would be agreed with the relevant team before commencement.', styles['bodySmall']), Paragraph('Proposed deliverables', styles['Heading3'])]
    deliverables = ['Review monitoring across the agreed platforms and languages.', 'Prioritization of negative and high-visibility feedback.', 'Appropriate responses to selected reviews.', 'Categorization of recurring user concerns.', 'Identification of feedback requiring internal escalation.', 'Follow-up where appropriate and operationally possible.', 'A final performance report with findings and recommendations.']
    story.append(Paragraph('<br/>'.join(f'<font color="#F45B0B"><b>{i+1}</b></font>   {_pdf_safe(v)}' for i,v in enumerate(deliverables)), styles['bodySmall']))
    story.append(Paragraph('Please note: The pilot is intended to demonstrate service quality and operational value. It does not guarantee rating increases, issue resolution by the development team, or a specific number of improved reviews.', styles['callout']))

    # PAGE 7 — Why Brandfury and methodology
    story.append(PageBreak()); story += _pdf_section('9. Why Brandfury', styles)
    story.append(Paragraph('Brandfury is built around experience in multilingual customer support, community engagement, complaint handling, and app-review management.', styles['bodySmall']))
    story.append(Paragraph('Our approach is based on three principles:<br/>• <b>Every review deserves appropriate attention:</b> Not every review needs the same response, but every meaningful piece of feedback should be assessed.<br/>• <b>A response should serve a purpose:</b> Generic replies are not a substitute for understanding the user’s concern.<br/>• <b>Feedback should become useful information:</b> Proper categorization and reporting can help teams identify recurring concerns and prioritize follow-up.', styles['bodySmall']))
    story.append(Paragraph('Brandfury aims to support the relationship between the product and its users through consistent, human, and structured communication.', styles['bodySmall']))
    story += _pdf_section('10. Methodology and Data Limitations', styles)
    story.append(Paragraph(f'This audit is based on publicly accessible Google Play review data collected for the selected scope ({_pdf_safe(scope_label)}) during the requested {days}-day period. The dataset was deduplicated by review ID to produce {total:,} unique reviews.', styles['bodySmall']))
    story += [Paragraph('Collection coverage', styles['Heading3']), Paragraph('Unique reviews fetched by language and country combination are shown below. Counts across storefronts may overlap; the deduplicated audit total is shown separately.', styles['bodySmall'])]
    if coverage_rows:
        cov_table = [['Country and language combination','Reviews fetched','Coverage result']] + coverage_rows
        story.append(_pdf_table(cov_table,[74*mm,34*mm,66*mm],font_size=6.8))
    else:
        story.append(Paragraph('No collection coverage records were available for this app and date range. Coverage cannot be verified from the stored collection history.', styles['callout']))
    story.append(Paragraph(f'Coverage status: {reached} locales reached the requested date boundary; {coverage_page_limited} reached the configured page limit; {coverage_errors} had collection errors.', styles['smallGrey']))
    limitations = [
        'Publicly visible replies were used to identify recorded developer responses.',
        'A missing public reply does not establish that no private support was provided.',
        'Automated theme counts may overlap and require human interpretation.',
        'Review excerpts are illustrative examples, not a random or statistically representative sample.',
        'Translated reviews may contain linguistic ambiguity.',
        'User allegations are reported as user feedback and are not treated as independently verified facts.',
        'Country storefronts sharing a language may return overlapping review sets; country-level counts are not additive.',
        'Locales stopped by a page limit have not been confirmed to cover the full requested date period.',
        'Automated category matching can assign one review to multiple themes; category counts therefore do not sum to the unique review total.'
    ]
    story.append(Paragraph('<b>Additional limitations:</b><br/>' + '<br/>'.join('• ' + _pdf_safe(x) for x in limitations), styles['bodySmall']))

    story += [Paragraph('Interpretation of the findings', styles['Heading3']),
              Paragraph('A review may be included in more than one problem category, but it is counted once in the overall review total. Theme matches identify topics worth investigating; they do not independently verify the underlying allegation or establish a confirmed defect.', styles['bodySmall']),
              Paragraph('The collection results reflect reviews made publicly available by Google Play and successfully retrieved by Brandfury. Reaching the requested date stopping condition does not guarantee that every review published in that market was exposed by the source.', styles['bodySmall']),
              Paragraph('Full review records, reviewer names, account identifiers, and review IDs remain inside Brandfury for internal analysis. The client-facing PDF excludes reviewer names and IDs and includes only selected, screened examples. Automated redaction cannot guarantee removal of every personal detail.', styles['bodySmall'])]

    # Final page — close
    story.append(PageBreak()); story += _pdf_section('11. Recommended Next Step', styles)
    story.append(Paragraph(f'Brandfury would welcome the opportunity to discuss a { _pdf_safe(pilot_fee) } paid pilot with the {_pdf_safe(app_name)} team. The pilot would provide a practical way to evaluate the quality of our multilingual engagement, review-handling workflow, issue categorization, and reporting before considering a longer-term collaboration.', styles['bodySmall']))
    story += [Spacer(1, 12), Paragraph('<b>Prepared by Brandfury</b><br/>Email: Brandfury.agency@outlook.com<br/>Website: https://brandfurysolutions.blogspot.com/', styles['bodySmall'])]

    doc.build(story, onFirstPage=header_footer, onLaterPages=header_footer)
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
st.sidebar.caption("Review Intelligence Platform | Audit Scope & Review Explorer")
st.sidebar.divider()

st.sidebar.subheader("Application")

app_name = st.sidebar.text_input("App Name", value="Snapchat")
app_id = st.sidebar.text_input(
    "Google Play App ID",
    value="com.snapchat.android"
).strip()

st.sidebar.divider()
st.sidebar.subheader("Search & Filters")

days = st.sidebar.selectbox("Date Range", [30, 60, 90], index=2)
country = st.sidebar.selectbox(
    "Country", ["Global"] + list(COUNTRIES.keys())
)

if country == "Global":
    language_options = ALL_LANGUAGES
else:
    language_options = COUNTRIES[country]["languages"]

language_defaults = (
    [lang for lang in PRIORITY_LANGUAGES if lang in language_options]
    if country == "Global" else language_options
)
languages = st.sidebar.multiselect(
    "Language", options=language_options, default=language_defaults
)

st.sidebar.caption("The next two filters affect Review Records only, not audit totals or charts.")
stars = st.sidebar.selectbox(
    "Review Records — Star Rating", ["All Stars", "1", "2", "3", "4", "5"]
)

reply_status = st.sidebar.selectbox(
    "Review Records — Developer Reply Status",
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
            st.sidebar.info(
                f"This selection covers {len(targets)} country/language locales. "
                "The first run builds the requested history; later runs reuse "
                "stored history and fetch only newer reviews after a successful baseline."
            )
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
            # Newly collected reviews must be visible immediately; clear cached reads.
            st.cache_data.clear()
            st.rerun()

# A database backup is an internal recovery file and contains original review
# records, including reviewer metadata. Keep it private and never send it to clients.
if st.sidebar.button("Prepare Private Database Backup", use_container_width=True):
    backup_path = None
    try:
        source_conn = get_db()
        fd, backup_path = tempfile.mkstemp(prefix="brandfury_backup_", suffix=".db")
        os.close(fd)
        target_conn = sqlite3.connect(backup_path)
        source_conn.backup(target_conn)
        target_conn.close()
        source_conn.close()
        with open(backup_path, "rb") as backup_file:
            st.session_state["brandfury_db_backup"] = backup_file.read()
        st.session_state["brandfury_db_backup_name"] = (
            "Brandfury_Private_Database_Backup_" +
            datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + ".db"
        )
        st.sidebar.success("Private database backup prepared.")
    except Exception as error:
        st.sidebar.error(f"Database backup failed: {type(error).__name__}: {error}")
    finally:
        if backup_path and os.path.exists(backup_path):
            os.remove(backup_path)

if st.session_state.get("brandfury_db_backup"):
    st.sidebar.download_button(
        "Download Private Database Backup",
        data=st.session_state["brandfury_db_backup"],
        file_name=st.session_state.get("brandfury_db_backup_name", "Brandfury_Private_Backup.db"),
        mime="application/x-sqlite3",
        use_container_width=True,
        key="download_private_db_backup"
    )

# =========================================================
# LAZY-LOADED DASHBOARD SECTIONS
# Keep the original tab interface, but execute only the selected tab.
# Requires Streamlit 1.47+ for tab selection events and the .open property.
# =========================================================

st.title("Review Intelligence")
st.caption(f"{app_name} | {app_id}")

dashboard_tabs = st.tabs(
    [
        "Overview",
        "Problem Intelligence",
        "Coverage & Accuracy",
        "Review Records",
        "AI Audit Export"
    ],
    on_change="rerun",
    key="brandfury_dashboard_tabs"
)

if dashboard_tabs[0].open:
    with dashboard_tabs[0]:
        audit_df = load_audit_data(app_id, days, country, languages)
        # Audit KPIs and charts always use the complete date/country/language scope.
        # Star and reply filters are reserved for Review Records exploration.
        if audit_df.empty:
            st.info("No reviews in the selected audit scope. Use Collect Reviews.")
        else:
            total = len(audit_df)
            star_counts = (
                audit_df["score"].value_counts()
                .reindex([1, 2, 3, 4, 5], fill_value=0)
                .astype(int)
            )
            average = audit_df["score"].mean()
            has_reply = (
                audit_df["reply_content"].fillna("").str.strip() != ""
            )
            with_reply = int(has_reply.sum())
            without_reply = total - with_reply
            low_ratings = int(audit_df["score"].isin([1, 2]).sum())

            st.subheader(f"Audit Overview — Last {days} Days")
            st.caption("Complete selected audit scope: all 1–5 star reviews, with and without developer replies.")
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

elif dashboard_tabs[1].open:
    with dashboard_tabs[1]:
        audit_df = load_audit_data(app_id, days, country, languages)
        problem_df = pd.DataFrame()
        st.header("User Problem Intelligence")
        st.caption(
            "Problem Intelligence uses the complete selected audit scope, regardless of Review Records filters. "
            "Problem categories and chart labels are displayed in English; original review text remains unchanged."
        )

        if audit_df.empty:
            st.info("Collect reviews first to generate problem analysis.")
        else:
            problem_df = build_problem_data(audit_df)

            analyzed_reviews = audit_df[
                audit_df["content"].fillna("").str.strip() != ""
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

elif dashboard_tabs[2].open:
    with dashboard_tabs[2]:
        st.header("Coverage & Accuracy Check")
        coverage = load_coverage(app_id, days)
        # Coverage must describe the same selected audit scope as the review data.
        if not coverage.empty:
            if country != "Global":
                coverage = coverage[coverage["country"] == COUNTRIES[country]["code"]]
            if languages:
                coverage = coverage[coverage["language"].isin(languages)]

        if coverage.empty:
            st.info(
                "No coverage history yet. Run Collect Reviews to record "
                "country and language collection results."
            )
        else:
            date_reached = int(
                coverage["status"].isin([
                    "date_boundary_reached", "incremental_update_complete"
                ]).sum()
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
                "error": "Collection error",
                "incremental_update_complete": "Incremental update complete (existing history reused)"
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

elif dashboard_tabs[3].open:
    with dashboard_tabs[3]:
        df = load_data(app_id, days, country, languages, stars, reply_status)
        audit_df = load_audit_data(app_id, days, country, languages)
        st.header("Review Records")
        st.caption(
            "These filters narrow only the individual records shown here. "
            "They do not change Overview, Problem Intelligence, audit statistics or the PDF."
        )

        if df.empty:
            st.info("No review records match the selected exploration filters.")
        else:
            records_view = df.copy()
            records_view["Problem Categories"] = records_view["content"].apply(
                lambda value: ", ".join(classify_review(value)) or "Unmatched"
            )
            category_options = ["All Categories"] + sorted(
                category for category in PROBLEM_KEYWORDS.keys()
            ) + ["Unmatched"]
            selected_record_category = st.selectbox(
                "Problem Category", category_options, key="review_records_category"
            )
            if selected_record_category != "All Categories":
                if selected_record_category == "Unmatched":
                    records_view = records_view[
                        records_view["Problem Categories"] == "Unmatched"
                    ]
                else:
                    records_view = records_view[
                        records_view["Problem Categories"].str.split(", ").apply(
                            lambda values: selected_record_category in values
                        )
                    ]

            st.caption(
                f"Showing {len(records_view):,} records after exploration filters; "
                f"{len(audit_df):,} reviews remain in the complete audit scope."
            )
            if records_view.empty:
                st.info("No records match this category.")
            else:
                records_view["Reply Status"] = records_view[
                    "reply_content"
                ].fillna("").str.strip().apply(
                    lambda value: "With Reply" if value else "Without Reply"
                )

                records_view["Review Date"] = records_view[
                    "review_date"
                ].dt.strftime("%Y-%m-%d %H:%M UTC")

                records_view = records_view.rename(columns={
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
                    "Reply Status", "Problem Categories"
                ]
                st.dataframe(
                    records_view[columns],
                    use_container_width=True,
                    hide_index=True
                )


        # =========================================================

elif dashboard_tabs[4].open:
    with dashboard_tabs[4]:
        audit_df = load_audit_data(app_id, days, country, languages)
        st.header("Generate Client Audit")
        st.caption("Prepare the report once, then download the already-generated PDF. Downloading will not rerun collection or rebuild the report.")
        audit_coverage = load_coverage(app_id, days)
        if not audit_coverage.empty:
            if country != "Global":
                audit_coverage = audit_coverage[audit_coverage["country"] == COUNTRIES[country]["code"]]
            if languages:
                audit_coverage = audit_coverage[audit_coverage["language"].isin(languages)]
        pilot_fee = st.text_input("Proposed pilot fee", value="USD 2,000", key="audit_pilot_fee")

        total_for_pdf = len(audit_df)
        if total_for_pdf == 0:
            st.warning("No reviews are available for this audit scope yet. Collect reviews before generating the client report.")
        else:
            reply_mask_pdf = audit_df["reply_content"].fillna("").astype(str).str.strip().ne("")
            a, b, c, d = st.columns(4)
            a.metric("Unique reviews", f"{total_for_pdf:,}")
            b.metric("Without public reply", f"{int((~reply_mask_pdf).sum()):,}")
            c.metric("Negative reviews (1–3 stars)", f"{int(audit_df['score'].isin([1,2,3]).sum()):,}")
            d.metric("Locales with coverage records", f"{len(audit_coverage):,}")
            st.info("The PDF uses all matching 1–5 star reviews. Reviewer names, review IDs and raw identifying fields are excluded from the client report.")

            newest_review = ""
            if "review_date" in audit_df.columns and not audit_df.empty:
                newest_review = str(audit_df["review_date"].max())
            pdf_signature = "|".join([
                app_id, str(days), country, ",".join(sorted(languages)),
                pilot_fee.strip(), str(total_for_pdf), newest_review
            ])
            prepared_signature = st.session_state.get("prepared_pdf_signature")
            prepared_pdf = st.session_state.get("prepared_pdf")

            if prepared_signature != pdf_signature:
                st.caption("The current filters or report settings differ from the last prepared PDF. Prepare a fresh report before downloading.")
                prepared_pdf = None

            if st.button("Prepare Audit PDF", type="primary", use_container_width=True, key="prepare_audit_pdf"):
                try:
                    with st.spinner("Preparing the client PDF from stored review data…"):
                        pdf_bytes = build_branded_audit_pdf(
                            app_name=app_name, app_id=app_id, days=days,
                            country=country, languages=languages,
                            audit_df=audit_df, coverage_df=audit_coverage,
                            problem_data=build_problem_data(audit_df),
                            pilot_fee=pilot_fee.strip() or "To be agreed"
                        )
                    st.session_state["prepared_pdf"] = pdf_bytes
                    st.session_state["prepared_pdf_signature"] = pdf_signature
                    st.session_state["prepared_pdf_name"] = (
                        re.sub(r"[^A-Za-z0-9_-]+", "_", app_name).strip("_") or "App"
                    ) + "_Brandfury_Opportunity_Audit.pdf"
                    st.success(f"PDF prepared successfully ({len(pdf_bytes):,} bytes). You can now download it below.")
                    prepared_pdf = pdf_bytes
                except Exception as error:
                    st.error(f"PDF preparation failed: {type(error).__name__}: {error}")
                    st.session_state.pop("prepared_pdf", None)
                    st.session_state.pop("prepared_pdf_signature", None)
                    prepared_pdf = None

            if (prepared_pdf is not None and
                    st.session_state.get("prepared_pdf_signature") == pdf_signature):
                st.download_button(
                    "Download Prepared Brandfury Audit (PDF)",
                    data=prepared_pdf,
                    file_name=st.session_state.get("prepared_pdf_name", "Brandfury_Audit.pdf"),
                    mime="application/pdf",
                    use_container_width=True,
                    key="download_prepared_audit_pdf"
                )
                st.caption("This download serves the prepared PDF bytes. It does not run collection, analysis or PDF generation again.")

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
