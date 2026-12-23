import io
import re
import time
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from collections import Counter

import pandas as pd
import streamlit as st

try:
    from lingua import Language, LanguageDetectorBuilder
    LANGUAGE_DETECTOR = LanguageDetectorBuilder.from_all_languages().build()
    AUDIT_LANGUAGE_DETECTOR = LanguageDetectorBuilder.from_languages(
        Language.ENGLISH,
        Language.FRENCH,
        Language.ARABIC,
        Language.SPANISH,
        Language.PORTUGUESE
    ).build()
    LANGUAGE_DETECTION_AVAILABLE = True
except Exception:
    LANGUAGE_DETECTOR = None
    AUDIT_LANGUAGE_DETECTOR = None
    LANGUAGE_DETECTION_AVAILABLE = False
import matplotlib.pyplot as plt
from google_play_scraper import Sort, app as gp_app, reviews as gp_reviews
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, Image as RLImage, KeepTogether
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

try:
    from spellchecker import SpellChecker
    SPELLCHECKER_AVAILABLE = True
except Exception:
    SpellChecker = None
    SPELLCHECKER_AVAILABLE = False

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    ARABIC_SUPPORT = True
except Exception:
    ARABIC_SUPPORT = False

st.set_page_config(
    page_title="Brandfury Review Intelligence",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

LANGUAGES = {
    "English": "en",
    "Spanish": "es",
    "German": "de",
    "Arabic": "ar",
    "Portuguese": "pt",
    "French": "fr",
}
# One explicit source market per language. Google Play review retrieval is
# market-dependent, so these are source-market samples, not a worldwide census.
LANGUAGE_SOURCE_MARKETS = {
    "en": "us",
    "es": "es",
    "de": "de",
    "ar": "eg",
    "pt": "pt",
    "fr": "fr",
}
AUDIT_DAYS = 60
MAX_PAGES_PER_LOCALE = 50
PAGE_SIZE = 100
APP_VERSION = "1.2.8"
BRAND_EMAIL = "Brandfury.agency@outlook.com"
BRAND_WEBSITE = "https://brandfurysolutions.blogspot.com/"
BRAND_WHATSAPP = "https://wa.me/351928305852"
BRAND_LOGO_PATH = str(Path(__file__).parent / "assets" / "Brandfury Logo.png")
NAVY = "#111827"
ORANGE = "#ff5a00"
PALE = "#f3f4f6"


st.markdown("""
<style>
.block-container {padding-top: 1.4rem; padding-bottom: 2rem; max-width: 1440px;}
.brand-title {font-size:2rem;font-weight:750;letter-spacing:-.04em;margin-bottom:0}
.brand-sub {color:#64748b;margin-top:.2rem}
.metric-card {border:1px solid rgba(120,120,120,.22);border-radius:12px;padding:14px 16px}
.small-muted {color:#64748b;font-size:.85rem}
section[data-testid="stSidebar"] {min-width: 260px;}
</style>
""", unsafe_allow_html=True)

header_logo, header_title = st.columns([1, 4])
with header_logo:
    if Path(BRAND_LOGO_PATH).exists():
        st.image(BRAND_LOGO_PATH, use_container_width=True)
with header_title:
    st.markdown('<div class="brand-title">/ REVIEW INTELLIGENCE</div>', unsafe_allow_html=True)
    st.markdown('<div class="brand-sub">Google Play review audits · Client-ready reporting</div>', unsafe_allow_html=True)
st.divider()

# --------------------------- State -----------------------------------------
DEFAULTS = {
    "audit_df": None,
    "audit_meta": None,
    "locale_results": [],
    "analysis": None,
    "pdf_bytes": None,
    "docx_bytes": None,
    "excel_bytes": None,
    "csv_bytes": None,
    "audit_id": None,
    "audit_running": False,
    "last_error": None,
    "timings": {},
}
for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value

# --------------------------- Helpers ---------------------------------------
def utc_now():
    return datetime.now(timezone.utc)

def safe_text(value):
    if value is None:
        return ""
    return str(value).strip()

def normalise_app_name(value):
    """Create a conservative comparison key for entered and Play Store names."""
    return re.sub(r"[^a-z0-9]+", "", safe_text(value).casefold())

def resolve_play_store_app(package_id, language="en", country="us"):
    """Resolve a package ID to Google Play metadata before collecting reviews."""
    details = gp_app(package_id, lang=language, country=country)
    resolved_id = safe_text(details.get("appId"))
    resolved_name = safe_text(details.get("title"))
    if not resolved_id or resolved_id.casefold() != package_id.casefold():
        raise ValueError(
            f"Google Play returned package ID '{resolved_id or 'missing'}' instead of '{package_id}'."
        )
    if not resolved_name:
        raise ValueError("Google Play did not return an application title for this package ID.")
    return details

DETECTED_LANGUAGE_NAMES = {
    "ar": "Arabic", "de": "German", "en": "English", "es": "Spanish",
    "fr": "French", "pt": "Portuguese", "it": "Italian", "nl": "Dutch",
    "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian", "pl": "Polish",
    "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish",
    "el": "Greek", "he": "Hebrew", "hi": "Hindi", "id": "Indonesian",
    "ja": "Japanese", "ko": "Korean", "zh-cn": "Chinese (Simplified)",
    "th": "Thai", "vi": "Vietnamese", "cs": "Czech", "ro": "Romanian",
    "hu": "Hungarian", "fa": "Persian", "ur": "Urdu", "bn": "Bengali",
    "et": "Estonian", "ca": "Catalan",
    "af": "Afrikaans", "so": "Somali", "hr": "Croatian", "tl": "Filipino (Tagalog)",
    "cy": "Welsh", "sq": "Albanian",
}

def detect_review_language(review_text, collection_language):
    """Detect review language while avoiding forced classifications."""
    text_value = safe_text(review_text).strip()

    if not LANGUAGE_DETECTION_AVAILABLE or LANGUAGE_DETECTOR is None or not text_value:
        return "und", "Undetermined", 0.0, "Unable to detect"

    try:
        all_scores = LANGUAGE_DETECTOR.compute_language_confidence_values(text_value)
        if not all_scores:
            return "und", "Undetermined", 0.0, "Unable to detect"

        best = all_scores[0]
        code = str(best.language.iso_code_639_1).split(".")[-1].lower()
        selected_scores = all_scores

        audit_codes = {"en", "fr", "ar", "es", "pt"}

        if code in audit_codes and AUDIT_LANGUAGE_DETECTOR is not None:
            audit_scores = AUDIT_LANGUAGE_DETECTOR.compute_language_confidence_values(text_value)
            if audit_scores:
                audit_code = str(audit_scores[0].language.iso_code_639_1).split(".")[-1].lower()
                if audit_code == code:
                    selected_scores = audit_scores

        best = selected_scores[0]
        confidence = float(best.value)
        second_probability = float(selected_scores[1].value) if len(selected_scores) > 1 else 0.0
        margin = confidence - second_probability

        if len(text_value) < 20:
            minimum_confidence = 0.60
            minimum_margin = 0.25
        else:
            minimum_confidence = 0.65
            minimum_margin = 0.20

        if confidence < minimum_confidence or margin < minimum_margin:
            return "und", "Undetermined", round(confidence, 3), "Unable to detect"

        code = str(best.language.iso_code_639_1).split(".")[-1].lower()
        name = best.language.name.title().replace("_", " ")
        collection_code = str(collection_language).lower().split("-")[0]
        match = "Match" if code == collection_code else "Mismatch"

        return code, name, round(confidence, 3), match

    except Exception:
        return "und", "Undetermined", 0.0, "Unable to detect"

def enrich_review_languages(df):
    """Add detected-language fields without changing source-market fields."""
    if df.empty:
        for column in ("detected_language", "detected_language_name", "language_detection_confidence", "language_match"):
            df[column] = pd.Series(dtype="object")
        return df
    detected = [detect_review_language(row.get("review_text", ""), row.get("language", ""))
                for _, row in df.iterrows()]
    df = df.copy()
    df["detected_language"] = [item[0] for item in detected]
    df["detected_language_name"] = [item[1] for item in detected]
    df["language_detection_confidence"] = [item[2] for item in detected]
    df["language_match"] = [item[3] for item in detected]
    return df

def normalise_review(raw, country, language):
    at = raw.get("at")
    if isinstance(at, datetime):
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        else:
            at = at.astimezone(timezone.utc)
    else:
        at = None
    reply_at = raw.get("repliedAt")
    if isinstance(reply_at, datetime):
        if reply_at.tzinfo is None:
            reply_at = reply_at.replace(tzinfo=timezone.utc)
        else:
            reply_at = reply_at.astimezone(timezone.utc)
    review_id = safe_text(raw.get("reviewId"))
    text_value = safe_text(raw.get("content"))
    if not review_id:
        review_id = hashlib.sha1(
            f"{country}|{language}|{at}|{raw.get('userName')}|{text_value}".encode("utf-8", "ignore")
        ).hexdigest()
    return {
        "review_id": review_id,
        "country": country.upper(),
        "language": language,
        "date_utc": at,
        "rating": raw.get("score"),
        "review_text": text_value,
        "thumbs_up": raw.get("thumbsUpCount", 0) or 0,
        "reviewer": safe_text(raw.get("userName")),
        "developer_reply": safe_text(raw.get("replyContent")),
        "developer_reply_date_utc": reply_at,
        "has_developer_reply": bool(safe_text(raw.get("replyContent"))) or reply_at is not None,
        "app_version": safe_text(raw.get("reviewCreatedVersion")),
    }

def collect_locale(package_id, country, language, cutoff, progress_callback=None):
    """Collect at most 50 API pages, each requested as a 100-review page."""
    token = None
    seen = set()
    rows = []
    pages = 0
    status = "complete"
    error = ""
    old_page_seen = False
    oldest_seen = None
    newest_seen = None
    older_boundary_count = 0

    while pages < MAX_PAGES_PER_LOCALE:
        attempt = 0
        batch = None
        while attempt < 3:
            try:
                batch, token = gp_reviews(
                    package_id,
                    lang=language,
                    country=country.lower(),
                    sort=Sort.NEWEST,
                    count=PAGE_SIZE,
                    continuation_token=token,
                )
                break
            except Exception as exc:
                attempt += 1
                if attempt >= 3:
                    status = "failed" if not rows else "partial"
                    error = f"{type(exc).__name__}: {exc}"
                    batch = None
                    break
                time.sleep(min(2 ** attempt, 6))
        if batch is None:
            break
        pages += 1
        if not batch:
            break

        page_old_count = 0
        for raw in batch:
            row = normalise_review(raw, country, language)
            rid = row["review_id"]
            if rid in seen:
                continue
            seen.add(rid)
            if row["date_utc"] is None:
                continue
            review_date = row["date_utc"]
            if newest_seen is None or review_date > newest_seen:
                newest_seen = review_date
            if oldest_seen is None or review_date < oldest_seen:
                oldest_seen = review_date
            if review_date < cutoff:
                page_old_count += 1
                older_boundary_count += 1
                continue
            rows.append(row)

        if progress_callback:
            progress_callback(pages, len(rows), status)

        # Google returns newest-first. Once the page contains older reviews,
        # subsequent pages should not be needed for a rolling-window audit.
        if page_old_count:
            # The page contains reviews older than the rolling window. Since
            # retrieval is newest-first, all eligible reviews on this boundary
            # page have already been retained; stop without calling this a failure.
            old_page_seen = True
            break
        if token is None:
            break
        time.sleep(0.15)

    if status in ("failed", "partial"):
        pass
    elif old_page_seen:
        status = "cutoff_reached"
    elif pages >= MAX_PAGES_PER_LOCALE and token is not None:
        status = "page_limit_reached"
    elif status == "complete" and not rows:
        status = "no_reviews"
    return rows, {
        "country": country.upper(),
        "language": language,
        "pages": pages,
        "reviews": len(rows),
        "status": status,
        "error": error,
        "cutoff": cutoff.isoformat(),
        "oldest_review_seen": oldest_seen.isoformat() if oldest_seen else "",
        "newest_review_seen": newest_seen.isoformat() if newest_seen else "",
        "older_boundary_reviews": older_boundary_count,
    }

# Lightweight, explainable keyword categories. Not an AI classifier.
THEMES = {
    "Crashes & stability": ["crash", "crashes", "crashing", "keeps closing", "se cierra", "absturz", "plantage", "ferme", "fecha", "تعطل", "يتوقف"],
    "Performance & speed": ["slow", "lag", "loading", "freeze", "freezes", "lent", "lento", "langsam", "بطيء", "تحميل"],
    "Login & account": ["login", "log in", "sign in", "password", "account", "connexion", "inicio de sesión", "anmeldung", "تسجيل الدخول"],
    "Payments & subscriptions": ["payment", "paid", "subscription", "refund", "billing", "pago", "paiement", "zahlung", "اشتراك", "دفع"],
    "Bugs & errors": ["bug", "error", "오류", "problem", "issue", "erreur", "fehler", "fallo", "مشكلة", "خطأ"],
    "Features & requests": ["please add", "feature", "would like", "wish", "option", "add a", "ajouter", "añadir", "hinzufügen", "أضيفوا"],
    "Usability & interface": ["hard to use", "confusing", "interface", "design", "ui", "difficult", "compliqué", "difícil", "صعب", "واجهة"],
}
POSITIVE_WORDS = ["great", "excellent", "love", "amazing", "perfect", "good app", "genial", "excelente", "super", "toll", "ممتاز", "رائع"]
NEGATIVE_WORDS = ["bad", "terrible", "worst", "hate", "useless", "broken", "awful", "malo", "pésimo", "schlecht", "nul", "سيء", "فاشل"]

def classify_review(row):
    text = (safe_text(row.get("review_text"))).lower()
    rating = row.get("rating")
    if isinstance(rating, (int, float)):
        if rating <= 2:
            sentiment = "Negative"
        elif rating == 3:
            sentiment = "Neutral"
        else:
            sentiment = "Positive"
    else:
        pos = sum(w in text for w in POSITIVE_WORDS)
        neg = sum(w in text for w in NEGATIVE_WORDS)
        sentiment = "Positive" if pos > neg else "Negative" if neg > pos else "Unclassified"
    themes = [name for name, words in THEMES.items() if any(w in text for w in words)]
    return sentiment, themes

def build_analysis(df):
    start = time.perf_counter()
    if df.empty:
        result = {"summary": {}, "markets": pd.DataFrame(), "languages": pd.DataFrame(),
                  "detected_languages": pd.DataFrame(), "ratings": pd.DataFrame(),
                  "sentiments": pd.DataFrame(), "themes": pd.DataFrame()}
        return result, time.perf_counter() - start
    work = df.copy()
    classified = work.apply(classify_review, axis=1)
    work["sentiment"] = [x[0] for x in classified]
    work["themes"] = [x[1] for x in classified]
    valid_ratings = pd.to_numeric(work["rating"], errors="coerce").dropna()
    n = len(work)
    responded = int(work["has_developer_reply"].fillna(False).astype(bool).sum())
    summary = {
        "total": n,
        "average_rating": float(valid_ratings.mean()) if len(valid_ratings) else None,
        "one_two": int((pd.to_numeric(work["rating"], errors="coerce") <= 2).sum()),
        "negative_pct": float((work["sentiment"] == "Negative").mean() * 100),
        "positive_pct": float((work["sentiment"] == "Positive").mean() * 100),
        "neutral_pct": float((work["sentiment"] == "Neutral").mean() * 100),
        "responded": responded,
        "unanswered": n - responded,
        "response_pct": responded / n * 100 if n else 0,
        "unanswered_pct": (n - responded) / n * 100 if n else 0,
        "responded_pct": responded / n * 100 if n else 0,
        "star_counts": {str(star): int((pd.to_numeric(work["rating"], errors="coerce") == star).sum()) for star in range(1, 6)},
    }
    ratings = work["rating"].value_counts().reindex([1, 2, 3, 4, 5], fill_value=0).rename_axis("rating").reset_index(name="reviews")
    ratings["share_pct"] = ratings["reviews"].apply(lambda value: value / n * 100 if n else 0)
    sentiments = work["sentiment"].value_counts().rename_axis("sentiment").reset_index(name="reviews")
    markets = work.groupby(["country", "language"], dropna=False).agg(
        reviews=("review_id", "count"),
        average_rating=("rating", "mean"),
        developer_replies=("has_developer_reply", "sum"),
    ).reset_index()
    markets["reply_coverage_pct"] = markets["developer_replies"] / markets["reviews"] * 100
    languages = work.groupby("language", dropna=False).agg(
        reviews=("review_id", "count"),
        average_rating=("rating", "mean"),
        developer_replies=("has_developer_reply", "sum"),
        source_markets=("country", lambda values: ", ".join(sorted(set(values.dropna().astype(str))))),
    ).reset_index()
    languages["reply_coverage_pct"] = languages["developer_replies"] / languages["reviews"] * 100
    detected_languages = work.groupby("detected_language_name", dropna=False).size().reset_index(name="reviews")
    detected_languages = detected_languages.rename(columns={"detected_language_name": "detected_language"})
    detected_languages["share_pct"] = detected_languages["reviews"] / n * 100
    detected_languages = detected_languages.sort_values("reviews", ascending=False)
    theme_counter = Counter()
    for values in work["themes"]:
        theme_counter.update(values)
    themes = pd.DataFrame(theme_counter.most_common(), columns=["theme", "reviews"])
    result = {"summary": summary, "markets": markets, "languages": languages,
              "detected_languages": detected_languages, "ratings": ratings,
              "sentiments": sentiments, "themes": themes, "classified": work}
    return result, time.perf_counter() - start

def select_representative_examples(df, max_examples=30):
    """Select examples across all available ratings, rotating across markets."""
    if df is None or df.empty or max_examples <= 0:
        return pd.DataFrame(columns=list(df.columns) if df is not None else [])

    work = df.copy()
    work["_rating_num"] = pd.to_numeric(work.get("rating"), errors="coerce")
    work = work[work["_rating_num"].between(1, 5)].copy()
    if work.empty:
        return work.drop(columns=["_rating_num"], errors="ignore")

    per_rating = max(1, max_examples // 5)
    selected = []
    for rating in range(1, 6):
        group = work[work["_rating_num"] == rating].copy()
        if group.empty:
            continue
        if "date_utc" in group.columns:
            group = group.sort_values("date_utc", ascending=False, na_position="last")

        # Round-robin through source markets so one large market does not
        # dominate the examples for a given star rating.
        market_col = "country" if "country" in group.columns else None
        if market_col:
            buckets = [part for _, part in group.groupby(market_col, sort=True, dropna=False)]
        else:
            buckets = [group]
        chosen = []
        while buckets and len(chosen) < per_rating:
            remaining = []
            for bucket in buckets:
                if len(chosen) < per_rating and not bucket.empty:
                    chosen.append(bucket.iloc[0])
                    bucket = bucket.iloc[1:]
                if not bucket.empty:
                    remaining.append(bucket)
            buckets = remaining
        selected.extend(chosen)

    result = pd.DataFrame(selected)
    if "_rating_num" in result.columns:
        result = result.drop(columns=["_rating_num"])
    return result.head(max_examples).reset_index(drop=True)


def make_chart_bytes(df, x, y, title, xlabel="", ylabel="Reviews", kind="bar"):
    fig, ax = plt.subplots(figsize=(7.2, 3.3), dpi=130)
    if df.empty:
        ax.text(.5, .5, "No data available", ha="center", va="center")
        ax.set_axis_off()
    elif kind == "pie":
        ax.pie(df[y], labels=df[x], autopct="%1.0f%%", startangle=90,
               colors=["#ff5a00", "#172554", "#f59e0b", "#64748b", "#cbd5e1"])
        ax.axis("equal")
    else:
        ax.bar(df[x].astype(str), df[y], color="#ff5a00")
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.tick_params(axis="x", rotation=25)
        ax.grid(axis="y", alpha=.2)
    ax.set_title(title, loc="left", fontweight="bold")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf

def format_date(value):
    if pd.isna(value) or value is None:
        return "Unknown"
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    return value.strftime("%Y-%m-%d")

def client_coverage_label(status):
    """Translate internal collection states into client-safe wording."""
    labels = {
        "cutoff_reached": "60-day window reached",
        "page_limit_reached": "50-page request cap reached",
        "complete": "Available pages collected",
        "no_reviews": "No in-window reviews returned",
        "partial": "Partially collected",
        "failed": "Collection unavailable",
    }
    return labels.get(str(status or "").lower(), "Status unavailable")

def utc_timestamp(value):
    """Format an aware or naive UTC datetime with an explicit UTC marker."""
    if value is None or pd.isna(value):
        return "Unknown"
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if getattr(value, "tzinfo", None) is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%d %H:%M:%S UTC")

def shape_text(text):
    text = safe_text(text)
    if ARABIC_SUPPORT and re.search(r"[\u0600-\u06FF]", text):
        try:
            return get_display(arabic_reshaper.reshape(text))
        except Exception:
            return text
    return text

def register_pdf_font():
    # Matplotlib ships DejaVu Sans in most Python environments; it supports
    # broad Unicode coverage. Arabic shaping is applied separately if installed.
    try:
        from matplotlib import font_manager
        font_path = font_manager.findfont("DejaVu Sans")
        if font_path and "DejaVuSans" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("DejaVuSans", font_path))
            return "DejaVuSans"
    except Exception:
        pass
    return "Helvetica"

def generate_pdf(meta, analysis, locale_results):
    """Create the branded, multi-section Brandfury client audit."""
    started = time.perf_counter()
    output = io.BytesIO()
    font_name = register_pdf_font()
    page_w, page_h = A4
    left = right = 17 * mm
    top = 19 * mm
    bottom = 18 * mm
    doc = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=right, leftMargin=left,
        topMargin=top, bottomMargin=bottom,
        title="Brandfury | App Reviews & Customer Experience Audit",
        author="Brandfury",
        subject="Google Play review audit and customer experience analysis",
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="BFTitle", parent=styles["Title"], fontName=font_name,
        fontSize=25, leading=30, textColor=colors.HexColor(NAVY), alignment=TA_LEFT, spaceAfter=5))
    styles.add(ParagraphStyle(name="BFSubtitle", parent=styles["Heading2"], fontName=font_name,
        fontSize=15, leading=19, textColor=colors.HexColor(ORANGE), spaceAfter=7))
    styles.add(ParagraphStyle(name="BFSection", parent=styles["Heading2"], fontName=font_name,
        fontSize=14, leading=18, textColor=colors.HexColor(NAVY), spaceBefore=9, spaceAfter=6,
        borderColor=colors.HexColor(ORANGE), borderWidth=0, borderPadding=0))
    styles.add(ParagraphStyle(name="BFBody", parent=styles["BodyText"], fontName=font_name,
        fontSize=8.5, leading=12, textColor=colors.HexColor("#263244"), spaceAfter=5))
    styles.add(ParagraphStyle(name="BFSmall", parent=styles["BodyText"], fontName=font_name,
        fontSize=7, leading=9, textColor=colors.HexColor("#526078"), spaceAfter=3))
    styles.add(ParagraphStyle(name="BFKPI", parent=styles["BodyText"], fontName=font_name,
        fontSize=18, leading=21, alignment=1, textColor=colors.HexColor(NAVY)))
    styles.add(ParagraphStyle(name="BFKPIlabel", parent=styles["BodyText"], fontName=font_name,
        fontSize=7, leading=9, alignment=1, textColor=colors.HexColor("#64748b")))

    def page_decor(c, d):
        c.saveState()
        if d.page == 1:
            c.setFillColor(colors.HexColor(NAVY))
            c.rect(0, page_h - 8*mm, page_w, 8*mm, fill=1, stroke=0)
            c.setFillColor(colors.HexColor(ORANGE))
            c.rect(page_w - 55*mm, page_h - 8*mm, 55*mm, 8*mm, fill=1, stroke=0)
            if Path(BRAND_LOGO_PATH).exists():
                c.drawImage(BRAND_LOGO_PATH, left, page_h - 57*mm, width=63*mm, height=42*mm,
                            preserveAspectRatio=True, mask='auto', anchor='c')
            c.setStrokeColor(colors.HexColor(ORANGE))
            c.setLineWidth(1.2)
            c.line(left, 15*mm, page_w-right, 15*mm)
            c.setFont("Helvetica-Bold", 6.8)
            c.setFillColor(colors.HexColor(NAVY))
            c.drawString(left, 9*mm, "BRAND")
            c.setFillColor(colors.HexColor(ORANGE))
            c.drawString(left+9*mm, 9*mm, "FURY")
            c.setFillColor(colors.HexColor("#64748b"))
            c.setFont("Helvetica", 6.8)
            c.drawRightString(page_w-right, 9*mm, "Page 1")
        else:
            c.setFillColor(colors.HexColor(NAVY))
            c.rect(0, page_h - 7*mm, page_w, 7*mm, fill=1, stroke=0)
            c.setFillColor(colors.HexColor(ORANGE))
            c.rect(page_w - 38*mm, page_h - 7*mm, 38*mm, 7*mm, fill=1, stroke=0)
            c.setFont("Helvetica-Bold", 8)
            c.setFillColor(colors.HexColor(NAVY))
            c.drawString(left, page_h - 13*mm, "BRANDFURY")
            c.setStrokeColor(colors.HexColor("#d7dce4"))
            c.line(left, 14*mm, page_w-right, 14*mm)
            c.setFont("Helvetica-Bold", 6.8)
            c.setFillColor(colors.HexColor(NAVY))
            c.drawString(left, 9*mm, "BRAND")
            c.setFillColor(colors.HexColor(ORANGE))
            c.drawString(left+9*mm, 9*mm, "FURY")
            c.setFillColor(colors.HexColor("#64748b"))
            c.setFont("Helvetica", 6.8)
            c.drawRightString(page_w-right, 9*mm, f"Page {d.page}")
        c.restoreState()

    summary = analysis["summary"]
    total = int(summary.get("total", 0))
    avg = f"{summary['average_rating']:.2f}/5" if summary.get("average_rating") is not None else "N/A"
    period_start = utc_timestamp(meta["cutoff"])
    period_end = utc_timestamp(meta["generated"])
    story = [Spacer(1, 50*mm)]
    app_label = safe_text(meta.get("application_name")) or safe_text(meta.get("verified_package_id") or meta.get("package_id"))
    story.append(Paragraph(app_label.upper().replace("&", "&amp;"), styles["BFTitle"]))
    story.append(Paragraph("App Reviews &amp; Customer Experience", styles["BFSubtitle"]))
    story.append(Paragraph("OPPORTUNITY AUDIT", styles["BFTitle"]))
    story.append(Spacer(1, 3*mm))
    story.append(Paragraph("Prepared by Brandfury", styles["BFBody"]))
    story.append(Spacer(1, 3*mm))
    cover_rows = [
        [Paragraph("<b>Application</b>", styles["BFBody"]), Paragraph(app_label, styles["BFBody"])],
        [Paragraph("<b>Audit window (UTC)</b>", styles["BFBody"]), Paragraph(f"{period_start} – {period_end}", styles["BFBody"])],
        [Paragraph("<b>Collection started</b>", styles["BFBody"]), Paragraph(period_end, styles["BFBody"])],
        [Paragraph("<b>Google Play package</b>", styles["BFBody"]), Paragraph(safe_text(meta.get("verified_package_id") or meta.get("package_id")), styles["BFBody"])],
        [Paragraph("<b>Review window</b>", styles["BFBody"]), Paragraph("Rolling 60 days", styles["BFBody"])],
        [Paragraph("<b>Source scope</b>", styles["BFBody"]), Paragraph("Selected designated Google Play source markets; market-specific sample, not a worldwide language census.", styles["BFBody"])],
    ]
    cover_table = Table(cover_rows, colWidths=[42*mm, 112*mm])
    cover_table.setStyle(TableStyle([
        ("LINEBELOW", (0,0), (-1,-1), .45, colors.HexColor("#d5dbe5")),
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("LEFTPADDING", (0,0), (-1,-1), 2), ("RIGHTPADDING", (0,0), (-1,-1), 4),
        ("TOPPADDING", (0,0), (-1,-1), 6), ("BOTTOMPADDING", (0,0), (-1,-1), 6),
    ]))
    story.append(cover_table)
    story.append(Spacer(1, 5*mm))
    story.append(Paragraph("Executive summary", styles["BFSection"]))
    story.append(Paragraph(
        f"This audit reviews <b>{total:,}</b> unique Google Play reviews published within the rolling 60-day window. "
        f"The average rating in the collected sample is <b>{avg}</b>. "
        f"A recorded public developer response was present on <b>{summary.get('responded',0):,}</b> reviews "
        f"({summary.get('responded_pct',0):.1f}%), while <b>{summary.get('unanswered',0):,}</b> "
        f"({summary.get('unanswered_pct',0):.1f}%) had no recorded response in the collected data.", styles["BFBody"]))
    if int(summary.get("responded", 0)) == 0 and total:
        story.append(Paragraph("Data-quality note: no developer-reply metadata was returned by the collection source. Reply coverage is unverified and should not be treated as proof that no public developer replies exist.", styles["BFSmall"]))

    def kpi_card(value, label, accent=False):
        cell = Table([[Paragraph(str(value), styles["BFKPI"])], [Paragraph(label, styles["BFKPIlabel"])]],
                      colWidths=[37*mm], rowHeights=[12*mm, 10*mm])
        cell.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,-1), colors.HexColor(PALE)),
            ("LINEABOVE", (0,0), (-1,0), 2.5, colors.HexColor(ORANGE if accent else NAVY)),
            ("LEFTPADDING", (0,0), (-1,-1), 3), ("RIGHTPADDING", (0,0), (-1,-1), 3),
            ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 2),
        ]))
        return cell
    kpis = Table([[
        kpi_card(f"{total:,}", "Unique reviews"),
        kpi_card(avg, "Average rating", True),
        kpi_card(f"{summary.get('unanswered_pct',0):.1f}%", "No reply metadata"),
        kpi_card(f"{len(locale_results)}", "Source streams", True),
    ]], colWidths=[38.5*mm]*4)
    kpis.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING", (0,0), (-1,-1), 1),
                              ("RIGHTPADDING", (0,0), (-1,-1), 1)]))
    story.append(kpis)
    story.append(Spacer(1, 4*mm))

    story.append(Paragraph("1. Key findings", styles["BFSection"]))
    key_rows = [
        ["Metric", "Result", "Share"],
        ["Reviews with reply metadata", f"{summary.get('responded',0):,}", f"{summary.get('responded_pct',0):.1f}%"],
        ["Reviews without reply metadata", f"{summary.get('unanswered',0):,}", f"{summary.get('unanswered_pct',0):.1f}%"],
        ["Negative reviews (1–2 stars)", f"{summary.get('one_two',0):,}", f"{(summary.get('one_two',0)/total*100 if total else 0):.1f}%"],
    ]
    kt = Table(key_rows, colWidths=[83*mm, 34*mm, 34*mm], repeatRows=1)
    kt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("ALIGN", (1,1), (-1,-1), "RIGHT"), ("TOPPADDING", (0,0), (-1,-1), 6),
        ("BOTTOMPADDING", (0,0), (-1,-1), 6)]))
    story.append(kt)
    story.append(Spacer(1, 3*mm))
    story.append(Paragraph("Developer reply metadata and rating counts", styles["BFSection"]))
    response_rows = [["Response status", "Reviews", "Share"],
        ["With reply metadata", f"{summary.get('responded',0):,}", f"{summary.get('responded_pct',0):.1f}%"],
        ["Without reply metadata", f"{summary.get('unanswered',0):,}", f"{summary.get('unanswered_pct',0):.1f}%"]]
    response_table = Table(response_rows, colWidths=[83*mm, 34*mm, 34*mm], repeatRows=1)
    response_table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("ALIGN", (1,1), (-1,-1), "RIGHT"), ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(response_table)
    if total:
        reply_chart = pd.DataFrame({
            "Response status": ["With reply metadata", "Without reply metadata"],
            "Reviews": [summary.get("responded", 0), summary.get("unanswered", 0)],
        })
        story.append(Spacer(1, 3*mm))
        story.append(RLImage(make_chart_bytes(reply_chart, "Response status", "Reviews",
                                               "Developer reply metadata coverage", ylabel="Reviews"),
                             width=145*mm, height=58*mm))

    story.append(PageBreak())
    story.append(Paragraph("2. Rating distribution", styles["BFSection"]))
    rating_rows = [["Star rating", "Reviews", "% of sample"]]
    for _, row in analysis["ratings"].iterrows():
        rating_rows.append([f"{int(row['rating'])} {'star' if int(row['rating']) == 1 else 'stars'}" if pd.notna(row['rating']) else "Unknown",
                            f"{int(row['reviews']):,}", f"{float(row.get('share_pct',0)):.1f}%"])
    rt = Table(rating_rows, colWidths=[55*mm, 45*mm, 45*mm], repeatRows=1)
    rt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("ALIGN", (1,1), (-1,-1), "RIGHT"), ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(rt)
    story.append(Spacer(1, 3*mm))
    story.append(RLImage(make_chart_bytes(analysis["ratings"], "rating", "reviews", "Review volume by star rating"), width=155*mm, height=65*mm))

    story.append(Paragraph("3. Sentiment overview", styles["BFSection"]))
    story.append(Paragraph("Sentiment is primarily inferred from star ratings: 1–2 stars = negative, 3 stars = neutral, and 4–5 stars = positive. This is a directional indicator, not a semantic assessment of every review.", styles["BFSmall"]))
    if not analysis["sentiments"].empty:
        story.append(RLImage(make_chart_bytes(analysis["sentiments"], "sentiment", "reviews", "Sentiment distribution", kind="pie"), width=125*mm, height=60*mm))

    story.append(Paragraph("4. Language and source-market performance", styles["BFSection"]))
    lang_rows = [["Language", "Source market(s)", "Reviews", "Avg. rating", "Reply %"]]
    for _, row in analysis["languages"].iterrows():
        av = f"{row['average_rating']:.2f}" if pd.notna(row["average_rating"]) else "N/A"
        lang_rows.append([str(row["language"]).upper(), str(row["source_markets"]), f"{int(row['reviews']):,}", av, f"{row['reply_coverage_pct']:.1f}%"])
    if len(lang_rows) == 1:
        lang_rows.append(["No data", "", "0", "N/A", "N/A"])
    lt = Table(lang_rows, colWidths=[20*mm, 40*mm, 25*mm, 30*mm, 30*mm], repeatRows=1)
    lt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 7.2), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(lt)
    if not analysis["languages"].empty:
        language_chart = analysis["languages"].copy()
        story.append(Spacer(1, 2*mm))
        story.append(RLImage(make_chart_bytes(language_chart, "language", "reviews",
                                               "Review volume by selected language", ylabel="Reviews"),
                             width=145*mm, height=58*mm))

    story.append(Paragraph("Detected language in review text", styles["BFSection"]))
    story.append(Paragraph("This is an automated estimate of the language actually written in each review, independent of the Google Play collection locale. Reviews are assigned a language only when the automated detector has sufficient confidence. Short or ambiguous reviews may remain undetermined.", styles["BFSmall"]))
    detected_rows = [["Detected language", "Reviews", "Share"]]
    for _, row in analysis.get("detected_languages", pd.DataFrame()).iterrows():
        detected_rows.append([str(row["detected_language"]), f"{int(row['reviews']):,}", f"{row['share_pct']:.1f}%"])
    if len(detected_rows) == 1:
        detected_rows.append(["No data", "0", "0.0%"])
    detected_table = Table(detected_rows, colWidths=[75*mm, 35*mm, 35*mm], repeatRows=1)
    detected_table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 7.5), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4)]))
    story.append(detected_table)

    story.append(Paragraph("5. Recurring customer feedback themes", styles["BFSection"]))
    story.append(Paragraph("Themes are identified using transparent keyword matching. A review may match more than one theme; theme totals therefore do not necessarily sum to the total review count.", styles["BFSmall"]))
    if analysis["themes"].empty:
        story.append(Paragraph("No recurring themes matched the current keyword rules.", styles["BFBody"]))
    else:
        theme_rows = [["Theme", "Matching reviews"]] + [[str(r["theme"]), f"{int(r['reviews']):,}"] for _, r in analysis["themes"].head(15).iterrows()]
        tt = Table(theme_rows, colWidths=[105*mm, 40*mm], repeatRows=1)
        tt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
            ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
            ("FONTSIZE", (0,0), (-1,-1), 7.5), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
            ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
            ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
        story.append(tt)
        story.append(Spacer(1, 2*mm))
        story.append(RLImage(make_chart_bytes(analysis["themes"].head(8), "theme", "reviews",
                                               "Most frequently detected feedback themes", ylabel="Reviews"),
                             width=145*mm, height=58*mm))

    story.append(Paragraph("6. Representative review examples", styles["BFSection"]))
    classified = analysis.get("classified", pd.DataFrame())
    examples = select_representative_examples(classified, max_examples=15)
    if examples.empty:
        story.append(Paragraph("No review examples were available in the collected sample.", styles["BFBody"]))
    else:
        for _, row in examples.iterrows():
            review = shape_text(row.get("review_text", ""))
            review = review.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            rating_value = int(row.get("rating", 0))
            star_label = "star" if rating_value == 1 else "stars"
            story.append(KeepTogether([
                Paragraph(f"<b>{row.get('country','')} / {row.get('language','')} · {rating_value} {star_label} · {format_date(row.get('date_utc'))}</b>", styles["BFSmall"]),
                Paragraph(review or "(No written review text supplied)", styles["BFBody"]), Spacer(1, 1.5*mm)]))

    story.append(Paragraph("7. Developer response coverage", styles["BFSection"]))
    if int(summary.get("responded", 0)) == 0 and total:
        reply_note = (f"The collection returned no developer-reply metadata for any of the {total:,} collected reviews. "
                      "This result is unverified and should not be interpreted as confirmation that the developer has not replied publicly; reply availability can vary in the source data.")
    else:
        reply_note = (f"The collected records contain {summary.get('responded',0):,} reviews with a recorded developer response "
                      f"and {summary.get('unanswered',0):,} without one. The absence of a public reply in this dataset does not establish that the customer received no support through other channels; a reply also does not establish that the reported issue was resolved.")
    story.append(Paragraph(reply_note, styles["BFBody"]))

    story.append(Paragraph("8. Collection coverage and methodology", styles["BFSection"]))
    status_rows = [["Source market", "Language", "Reviews", "Coverage"]]
    for item in locale_results:
        status_rows.append([str(item.get("country", "")), str(item.get("language", "")),
                            f"{int(item.get('reviews', 0)):,}",
                            client_coverage_label(item.get("status"))])
    if len(status_rows) == 1:
        status_rows.append(["—", "—", "0", "No data returned"])
    stt = Table(status_rows, colWidths=[31*mm, 25*mm, 22*mm, 67*mm], repeatRows=1)
    stt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 7), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(stt)
    story.append(Spacer(1, 3*mm))
    total_window_reviews = sum(int(x.get("reviews", 0) or 0) for x in locale_results)
    story.append(Paragraph(
        f"The audit processed {len(locale_results)} selected language/source-market streams. The stream-level counts total {total_window_reviews:,} in-window records before global review-ID deduplication; the executive total reflects the final unique reviews retained for analysis.", styles["BFSmall"]))
    market_names = {"en": "English=US", "es": "Spanish=Spain", "de": "German=Germany", "ar": "Arabic=Egypt", "pt": "Portuguese=Portugal", "fr": "French=France"}
    selected_market_text = ", ".join(market_names.get(code, code.upper()) for code in meta.get("languages", []))
    story.append(Paragraph(
        "Methodology: newest-first Google Play review retrieval, rolling 60-day cutoff, up to 50 pages per language stream, and global deduplication by review ID. "
        f"Selected designated source markets: {selected_market_text}. "
        "The source language field records the collection locale; detected language is estimated separately from the review text. Short or ambiguous text may be marked undetermined, and automated language detection can be imperfect. Results represent the selected source-market samples and are not worldwide language totals. Google Play availability, pagination, throttling and locale behavior may affect completeness. Sentiment and theme labels are analytical indicators and should be validated against the underlying review text.", styles["BFSmall"]))

    story.append(Paragraph("9. Contact Brandfury", styles["BFSection"]))
    contact = (f'Email: <link href="mailto:{BRAND_EMAIL}" color="{ORANGE}">{BRAND_EMAIL}</link><br/>'
               f'WhatsApp: <link href="{BRAND_WHATSAPP}" color="{ORANGE}">+351 928 305 852</link><br/>'
               f'Website: <link href="{BRAND_WEBSITE}" color="{ORANGE}">brandfurysolutions.blogspot.com</link>')
    story.append(Paragraph(contact, styles["BFBody"]))
    story.append(Paragraph("BRANDFURY · BEYOND REVIEWS. BEYOND REPLIES. BETTER CUSTOMER EXPERIENCES.", styles["BFSmall"]))

    doc.build(story, onFirstPage=page_decor, onLaterPages=page_decor)
    output.seek(0)
    return output.getvalue(), time.perf_counter() - started


def make_excel(df, locale_results, analysis, meta=None):
    out = io.BytesIO()
    export_df = df.copy()
    for col in ["date_utc", "developer_reply_date_utc"]:
        if col in export_df:
            export_df[col] = export_df[col].astype(str)
    summary = analysis.get("summary", {})
    summary_rows = [
        ["Metric", "Value", "Share"],
        ["Unique reviews", summary.get("total", 0), "100%"],
        ["Average rating", summary.get("average_rating"), ""],
        ["Reviews with reply metadata", summary.get("responded", 0), f"{summary.get('responded_pct',0):.1f}%"],
        ["Reviews without reply metadata", summary.get("unanswered", 0), f"{summary.get('unanswered_pct',0):.1f}%"],
    ]
    for _, row in analysis.get("ratings", pd.DataFrame()).iterrows():
        summary_rows.append([f"{int(row['rating'])}-star reviews", int(row["reviews"]), f"{float(row.get('share_pct',0)):.1f}%"])
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        pd.DataFrame(summary_rows[1:], columns=summary_rows[0]).to_excel(writer, sheet_name="Executive summary", index=False)
        export_df.to_excel(writer, sheet_name="Reviews", index=False)
        pd.DataFrame(locale_results).to_excel(writer, sheet_name="Collection", index=False)
        if meta:
            metadata_rows = [
                ["Application name", safe_text(meta.get("application_name"))],
                ["Google Play package ID", safe_text(meta.get("verified_package_id") or meta.get("package_id"))],
                ["Audit window start (UTC)", utc_timestamp(meta.get("cutoff"))],
                ["Audit collection start (UTC)", utc_timestamp(meta.get("generated"))],
                ["Audit window days", AUDIT_DAYS],
                ["Supported languages", ", ".join(meta.get("languages", []))],
                ["Maximum pages per language stream", MAX_PAGES_PER_LOCALE],
                ["Page size requested", PAGE_SIZE],
            ]
            pd.DataFrame(metadata_rows, columns=["Field", "Value"]).to_excel(writer, sheet_name="Audit metadata", index=False)
        analysis["languages"].to_excel(writer, sheet_name="Languages", index=False)
        analysis["markets"].to_excel(writer, sheet_name="Source markets", index=False)
        analysis["ratings"].to_excel(writer, sheet_name="Ratings", index=False)
        analysis["sentiments"].to_excel(writer, sheet_name="Sentiment", index=False)
        analysis["themes"].to_excel(writer, sheet_name="Themes", index=False)
    out.seek(0)
    return out.getvalue()




def proofread_word_document(doc, protected_paragraphs=None):
    """Correct likely English spelling errors in report-authored prose only.

    Customer review text and developer replies are explicitly protected. The
    checker deliberately avoids short words, numbers, identifiers, acronyms,
    and mixed-case product names to reduce false corrections.
    """
    if not SPELLCHECKER_AVAILABLE:
        return 0
    spell = SpellChecker(language="en")
    protected_ids = {id(p._p) for p in (protected_paragraphs or [])}
    protected_words = {
        "brandfury", "googleplay", "whatsapp",
        "appfollow", "sprinklr", "ios", "android", "api", "sla", "kpi",
        "url", "urls", "csv", "pdf", "docx", "xlsx", "id", "ids",
        "multilingual", "gameplay", "matchmaking", "scorecards",
        # Approved British-English and technical report vocabulary.
        "summarises", "summarise", "deduplication", "deduplicate",
    }
    corrected = 0
    token_pattern = re.compile(r"(?<![A-Za-z])([A-Za-z]{4,})(?![A-Za-z])")

    for paragraph in doc.paragraphs:
        if id(paragraph._p) in protected_ids:
            continue
        # Package identifiers are exact technical strings. Never spellcheck
        # the paragraph containing them (e.g. the mixed-case token "mShop").
        if re.search(r"(?i)\bpackage\s+id\s*:", paragraph.text):
            continue
        # Do not modify paragraphs containing hyperlinks or field codes.
        if paragraph._p.xpath('.//w:hyperlink | .//w:fldChar'):
            continue
        for run in paragraph.runs:
            original = run.text
            if not original or not re.search(r"[A-Za-z]{4,}", original):
                continue
            def replace_word(match):
                nonlocal corrected
                word = match.group(1)
                lower = word.lower()
                if (lower in protected_words or word.isupper() or
                        (word[0].isupper() and word[1:].islower()) or
                        any(ch.isdigit() for ch in word)):
                    return word
                candidate = spell.correction(lower)
                if candidate and candidate != lower:
                    # Only apply a correction when the original is absent
                    # from the English dictionary and the replacement is.
                    if lower not in spell and candidate in spell:
                        corrected += 1
                        return candidate
                return word
            run.text = token_pattern.sub(replace_word, original)
    return corrected


def make_word_report(meta, df, locale_results, analysis):
    """Build a fully editable Word client report using native text and tables."""
    doc = Document()
    protected_review_paragraphs = []
    section = doc.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.75)
    section.right_margin = Inches(0.75)

    navy = "111827"
    orange = "FF5A00"
    grey = "64748B"

    styles = doc.styles
    styles['Normal'].font.name = 'Arial'
    styles['Normal'].font.size = Pt(9)
    styles['Normal'].font.color.rgb = RGBColor(38, 50, 68)
    styles['Normal'].paragraph_format.space_after = Pt(5)
    for style_name, size, color in [('Title', 26, navy), ('Heading 1', 16, navy), ('Heading 2', 12, orange)]:
        stl = styles[style_name]
        stl.font.name = 'Arial'
        stl.font.size = Pt(size)
        stl.font.bold = True
        stl.font.color.rgb = RGBColor.from_string(color)

    def shade(cell, fill):
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement('w:shd')
        shd.set(qn('w:fill'), fill)
        tc_pr.append(shd)

    def set_cell_text(cell, value, bold=False, color=None, size=8):
        cell.text = ''
        para = cell.paragraphs[0]
        para.paragraph_format.space_after = Pt(2)
        run = para.add_run('' if value is None else str(value))
        run.bold = bold
        run.font.name = 'Arial'
        run.font.size = Pt(size)
        if color:
            run.font.color.rgb = RGBColor.from_string(color)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

    def add_table(headers, rows):
        table = doc.add_table(rows=1, cols=len(headers))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.style = 'Table Grid'
        for i, header in enumerate(headers):
            set_cell_text(table.rows[0].cells[i], header, True, 'FFFFFF', 8)
            shade(table.rows[0].cells[i], navy)
        for row in rows:
            cells = table.add_row().cells
            for i, value in enumerate(row):
                set_cell_text(cells[i], value, size=8)
        doc.add_paragraph().paragraph_format.space_after = Pt(1)
        return table

    # Header and footer
    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = header.add_run('BRANDFURY  |  REVIEW INTELLIGENCE')
    run.bold = True
    run.font.name = 'Arial'
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor.from_string(orange)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr = footer.add_run('BRANDFURY  ·  BEYOND REVIEWS. BEYOND REPLIES. BETTER CUSTOMER EXPERIENCES.')
    fr.font.name = 'Arial'; fr.font.size = Pt(7); fr.font.color.rgb = RGBColor.from_string(grey)

    if Path(BRAND_LOGO_PATH).exists():
        try:
            para = doc.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.LEFT
            para.add_run().add_picture(BRAND_LOGO_PATH, width=Inches(1.65))
        except Exception:
            pass

    app_label = safe_text(meta.get('application_name')) or safe_text(meta.get('verified_package_id') or meta.get('package_id')) or 'Google Play application'
    title = doc.add_paragraph(style='Title')
    title.add_run(app_label.upper())
    sub = doc.add_paragraph()
    r = sub.add_run('APP REVIEWS & CUSTOMER EXPERIENCE AUDIT')
    r.bold = True; r.font.size = Pt(13); r.font.color.rgb = RGBColor.from_string(orange)
    doc.add_paragraph('Prepared by Brandfury')
    doc.add_paragraph(f"Google Play package ID: {safe_text(meta.get('verified_package_id') or meta.get('package_id'))}")
    cutoff = meta.get('cutoff')
    generated = meta.get('generated')
    if cutoff and generated:
        doc.add_paragraph(f"Audit window (UTC): {utc_timestamp(cutoff)} – {utc_timestamp(generated)} (rolling 60 days)")
        doc.add_paragraph(f"Collection started: {utc_timestamp(generated)}")
    doc.add_page_break()

    summary = analysis.get('summary', {})
    doc.add_heading('1. Executive overview', level=1)
    total = int(summary.get('total', len(df)))
    avg = summary.get('average_rating')
    avg_text = f'{avg:.2f}/5' if avg is not None else 'N/A'
    metrics = [
        ('Unique reviews', f'{total:,}'),
        ('Average rating', avg_text),
        ('Reviews with reply metadata', f"{int(summary.get('responded', 0)):,} ({summary.get('responded_pct', 0):.1f}%)"),
        ('Reviews without reply metadata', f"{int(summary.get('unanswered', 0)):,} ({summary.get('unanswered_pct', 0):.1f}%)"),
        ('1–2 star reviews', f"{int(summary.get('one_two', 0)):,}"),
    ]
    add_table(['Metric', 'Result'], metrics)
    doc.add_paragraph('This report summarises the reviews collected from the selected Google Play source markets during the defined audit period. Review text and tables in this document are editable.')
    if int(summary.get('responded', 0)) == 0 and total:
        doc.add_paragraph('Data-quality note: no developer-reply metadata was returned by the collection source. Reply coverage is therefore unverified and should not be treated as proof that no public developer replies exist.')

    doc.add_heading('2. Market and language performance', level=1)
    market_df = analysis.get('markets', pd.DataFrame())
    if not market_df.empty:
        rows = []
        for _, row in market_df.iterrows():
            rows.append([row.get('country', ''), row.get('language', ''), int(row.get('reviews', 0)),
                         f"{float(row.get('average_rating', 0)):.2f}" if pd.notna(row.get('average_rating')) else 'N/A',
                         int(row.get('developer_replies', 0)), f"{float(row.get('reply_coverage_pct', 0)):.1f}%"])
        add_table(['Market', 'Language', 'Reviews', 'Avg. rating', 'Reply metadata', 'Metadata coverage'], rows)
    else:
        doc.add_paragraph('No market-level data available.')

    detected_df = analysis.get("detected_languages", pd.DataFrame())
    doc.add_heading("Detected-language breakdown", level=2)

    if not detected_df.empty:
        detected_rows = []
        for _, detected_row in detected_df.iterrows():
            detected_rows.append([
                safe_text(detected_row.get("detected_language", "Undetermined")),
                int(detected_row.get("reviews", 0)),
                f"{float(detected_row.get('share_pct', 0)):.1f}%"
            ])
        add_table(["Detected language", "Reviews", "Share"], detected_rows)
    else:
        doc.add_paragraph("No detected-language data available.")

    doc.add_heading('3. Rating distribution', level=1)
    ratings = analysis.get('ratings', pd.DataFrame())
    if not ratings.empty:
        add_table(['Rating', 'Reviews', 'Share'], [[f"{int(r.rating)} {'star' if int(r.rating) == 1 else 'stars'}", int(r.reviews), f"{float(r.share_pct):.1f}%"] for r in ratings.itertuples()])

    doc.add_heading('4. Sentiment overview', level=1)
    sentiments = analysis.get('sentiments', pd.DataFrame())
    if not sentiments.empty:
        add_table(['Sentiment', 'Reviews'], [[str(r.sentiment), int(r.reviews)] for r in sentiments.itertuples()])

    doc.add_heading('5. Recurring themes', level=1)
    themes = analysis.get('themes', pd.DataFrame())
    if not themes.empty:
        add_table(['Theme', 'Review mentions'], [[str(r.theme), int(r.reviews)] for r in themes.itertuples()])
    else:
        doc.add_paragraph('No recurring themes were identified by the current keyword-based classification.')

    # Visual analysis: charts are embedded as crisp images; all supporting
    # figures and tables remain editable in Word.
    doc.add_heading('6. Visual performance dashboard', level=1)
    doc.add_paragraph('The charts below provide a visual summary of the collected review sample. The underlying figures are also available in the editable tables and Excel export.')
    chart_specs = []
    if not ratings.empty:
        chart_specs.append((ratings.rename(columns={'rating': 'Star rating', 'reviews': 'Reviews'}), 'Star rating', 'Reviews', 'Rating distribution', 'bar'))
    if not sentiments.empty:
        chart_specs.append((sentiments.rename(columns={'sentiment': 'Sentiment', 'reviews': 'Reviews'}), 'Sentiment', 'Reviews', 'Sentiment breakdown', 'pie'))
    if not market_df.empty:
        market_chart = market_df.copy()
        market_chart['market_language'] = market_chart['country'].astype(str).str.upper() + ' / ' + market_chart['language'].astype(str).str.lower()
        chart_specs.append((market_chart.rename(columns={'reviews': 'Reviews'}), 'market_language', 'Reviews', 'Review volume by source market', 'bar'))
    if not themes.empty:
        theme_chart = themes.head(7).copy().rename(columns={'theme': 'Theme', 'reviews': 'Mentions'})
        chart_specs.append((theme_chart, 'Theme', 'Mentions', 'Most frequent review themes', 'bar'))
    if chart_specs:
        for chart_index, (chart_df, x_col, y_col, chart_title, chart_kind) in enumerate(chart_specs):
            if chart_index in (2,):
                doc.add_page_break()
            chart_image = make_chart_bytes(chart_df, x_col, y_col, chart_title,
                                           xlabel=x_col.replace('_', ' ').title(),
                                           ylabel=y_col, kind=chart_kind)
            para = doc.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            para.add_run().add_picture(chart_image, width=Inches(6.15))
    reply_chart = pd.DataFrame({
        'Response status': ['With reply metadata', 'Without reply metadata'],
        'Reviews': [int(summary.get('responded', 0)), int(summary.get('unanswered', 0))],
    })
    reply_image = make_chart_bytes(reply_chart, 'Response status', 'Reviews',
                                   'Developer reply metadata coverage', ylabel='Collected reviews', kind='bar')
    para = doc.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    para.add_run().add_picture(reply_image, width=Inches(6.15))
    doc.add_paragraph('Interpretation: reply metadata coverage reflects only reply information returned in the collected Google Play sample; it does not measure support delivered through other channels.')

    doc.add_heading('7. Review examples', level=1)
    doc.add_paragraph('The examples below retain the full review text and are editable. Reviewer display names are omitted from this client report.')
    examples = select_representative_examples(df, max_examples=30)
    if examples.empty:
        doc.add_paragraph('No review examples were available in the collected dataset.')
    else:
        for idx, row in enumerate(examples.itertuples(index=False), 1):
            date_value = getattr(row, 'date_utc', None)
            date_text = date_value.strftime('%d %b %Y') if hasattr(date_value, 'strftime') else safe_text(date_value)
            rating_value = safe_text(getattr(row, 'rating', ''))
            star_label = 'star' if rating_value == '1' else 'stars'
            country = safe_text(getattr(row, 'country', ''))
            language = safe_text(getattr(row, 'language', ''))
            detected_language = safe_text(getattr(row, 'detected_language_name', 'Undetermined'))
            doc.add_heading(f"Example {idx} · {rating_value} {star_label} · {country} / source {language} · detected {detected_language} · {date_text}", level=2)
            review_text = safe_text(getattr(row, 'review_text', '')) or '[No written review text]'
            review_para = doc.add_paragraph(review_text)
            protected_review_paragraphs.append(review_para)
            reply_text = safe_text(getattr(row, 'developer_reply', ''))
            if reply_text:
                p = doc.add_paragraph()
                label = p.add_run('Developer reply: '); label.bold = True; label.font.color.rgb = RGBColor.from_string(orange)
                p.add_run(reply_text)
                protected_review_paragraphs.append(p)
            else:
                p = doc.add_paragraph()
                label = p.add_run('Developer reply: '); label.bold = True
                p.add_run('No reply metadata returned')
                protected_review_paragraphs.append(p)

    doc.add_heading('8. Developer response analysis', level=1)
    if int(summary.get('responded', 0)) == 0 and total:
        doc.add_paragraph(f"The collection returned no developer-reply metadata for any of the {total:,} collected reviews. This result is unverified and should not be interpreted as confirmation that the developer has not replied publicly; reply availability can vary in the source data.")
    else:
        doc.add_paragraph(f"{int(summary.get('responded', 0)):,} of {total:,} collected reviews have a recorded developer reply ({summary.get('responded_pct', 0):.1f}%). {int(summary.get('unanswered', 0)):,} have no recorded reply in the collected data.")

    doc.add_heading('9. Collection methodology and coverage', level=1)
    locale_rows = []
    for item in locale_results:
        locale_rows.append([str(item.get('country', '')).upper(), str(item.get('language', '')).lower(),
                            int(item.get('reviews', 0) or 0), int(item.get('pages', 0) or 0),
                            client_coverage_label(item.get('status'))])
    if locale_rows:
        add_table(['Source market', 'Language', 'Reviews', 'Pages requested', 'Coverage'], locale_rows)
    doc.add_paragraph('Methodology: newest-first Google Play review retrieval, rolling 60-day cutoff, up to 50 pages per language stream, and deduplication by review ID. The source language field records the collection locale; detected language is estimated separately from the review text. Short or ambiguous text may be marked undetermined, and automated language detection can be imperfect. Results represent selected source-market samples and are not worldwide language totals. Google Play availability, pagination, throttling and locale behavior may affect completeness. Sentiment and theme labels are analytical indicators and should be validated against the underlying review text.')

    doc.add_heading('10. Brandfury opportunities and proposed support', level=1)
    negative_count = int(summary.get('one_two', 0))
    negative_share = (negative_count / total * 100) if total else 0
    reply_pct = float(summary.get('responded_pct', 0) or 0)
    doc.add_paragraph(
        f'The collected sample points to a clear customer-experience opportunity: {negative_count:,} reviews '
        f'({negative_share:.1f}%) are rated 1–2 stars. Reply metadata was returned for {int(summary.get("responded", 0)):,} reviews; '
        f'this does not establish whether customers received support through other channels.'
    )
    opportunity_rows = [
        ['Opportunity', 'What the audit indicates', 'How Brandfury can support'],
        ['Multilingual review engagement', f'Reviews were collected across {len(locale_results)} selected source-market/language streams.', 'Monitor and triage reviews in the selected languages; prepare consistent, locally appropriate response drafts.'],
        ['Review response visibility', f'{int(summary.get("responded", 0)):,} reviews returned developer-reply metadata in the collected sample.', 'Validate reply visibility, prioritise reviews without a visible response, prepare empathetic drafts, route account-specific cases to approved support channels, and track response coverage.'],
        ['Product feedback intelligence', f'The most frequently detected themes include: {", ".join(themes.head(3)["theme"].astype(str).tolist()) if not themes.empty else "themes requiring further review"}.', 'Cluster recurring complaints, separate bugs from usability feedback and feature requests, and deliver evidence-based trend reports to product and community teams.'],
        ['Early issue escalation', 'Reviewers may report access, onboarding, performance, payment, usability or product-specific problems.', 'Flag emerging spikes, capture representative examples and escalate reproducible or high-impact reports to the client’s designated support, technical and product contacts.'],
        ['Ongoing reputation measurement', 'The audit provides a 60-day baseline across the selected source markets.', 'Provide recurring scorecards tracking review volume, rating mix, themes, response coverage and changes after product updates.'],
    ]
    add_table(opportunity_rows[0], opportunity_rows[1:])
    doc.add_heading('Recommended starting engagement', level=2)
    doc.add_paragraph('A practical first step would be a 30-day review engagement pilot: establish response guidelines and escalation rules, triage the highest-priority unanswered reviews, deliver multilingual response drafts for the client team to approve, and provide a weekly insight summary. Scope, service levels, access permissions and response approval remain subject to agreement with the client.')
    doc.add_heading('Potential Brandfury deliverables', level=2)
    for item in [
        'Daily or agreed-frequency monitoring of Google Play reviews across the selected languages.',
        'Priority queues for 1–2 star reviews, urgent access issues and recurring complaints.',
        'Human-reviewed, multilingual response drafts aligned with the client’s tone and support policies.',
        'Issue tagging, trend analysis and escalation summaries for product and customer-support teams.',
        'Weekly and monthly reporting on sentiment, themes, rating movement and public reply coverage.',
    ]:
        doc.add_paragraph(item, style='List Bullet')
    doc.add_paragraph('Brandfury provides review operations, customer-experience analysis and feedback coordination. It does not independently resolve product defects, account-specific cases, payment disputes or service availability issues; those require investigation and action by the client’s authorised teams.')

    doc.add_heading('11. Contact Brandfury', level=1)

    def add_hyperlink(paragraph, label, url):
        # Create a real Word hyperlink relationship (not merely colored text).
        part = paragraph.part
        relationship_id = part.relate_to(
            url,
            'http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink',
            is_external=True,
        )
        hyperlink = OxmlElement('w:hyperlink')
        hyperlink.set(qn('r:id'), relationship_id)
        run = OxmlElement('w:r')
        run_properties = OxmlElement('w:rPr')
        color = OxmlElement('w:color')
        color.set(qn('w:val'), orange)
        run_properties.append(color)
        underline = OxmlElement('w:u')
        underline.set(qn('w:val'), 'single')
        run_properties.append(underline)
        run.append(run_properties)
        text = OxmlElement('w:t')
        text.text = label
        run.append(text)
        hyperlink.append(run)
        paragraph._p.append(hyperlink)

    p = doc.add_paragraph('Email: ')
    add_hyperlink(p, BRAND_EMAIL, f'mailto:{BRAND_EMAIL}')
    p = doc.add_paragraph('WhatsApp: ')
    add_hyperlink(p, '+351 928 305 852', BRAND_WHATSAPP)
    p = doc.add_paragraph('Website: ')
    add_hyperlink(p, 'brandfurysolutions.blogspot.com', BRAND_WEBSITE)
    doc.add_paragraph('BRANDFURY · BEYOND REVIEWS. BEYOND REPLIES. BETTER CUSTOMER EXPERIENCES.')

    # Final proofreading pass: only report-authored prose is checked.
    # Original customer reviews and developer replies remain untouched.
    proofread_word_document(doc, protected_review_paragraphs)

    output = io.BytesIO()
    doc.save(output)
    output.seek(0)
    return output.getvalue()

def normalise_locale_results(results):
    """Return exactly one useful status record per country/language stream.

    Prefer real collection evidence (pages/reviews) over empty placeholder
    records, then prefer the more informative terminal status.
    """
    rank = {"failed": 0, "partial": 1, "no_reviews": 2, "complete": 3, "cutoff_reached": 4, "page_limit_reached": 5}
    unique = {}
    for item in results:
        country = str(item.get("country", "")).strip().upper()
        language = str(item.get("language", "")).strip().lower()
        if not country or not language:
            continue
        key = (country, language)
        candidate = dict(item)
        pages = int(candidate.get("pages") or 0)
        reviews = int(candidate.get("reviews") or 0)
        has_error = bool(str(candidate.get("error") or "").strip())
        score = (1 if pages > 0 or reviews > 0 or has_error else 0,
                 pages, reviews, rank.get(candidate.get("status"), -1))
        old = unique.get(key)
        if old is None:
            unique[key] = candidate
        else:
            old_pages = int(old.get("pages") or 0)
            old_reviews = int(old.get("reviews") or 0)
            old_error = bool(str(old.get("error") or "").strip())
            old_score = (1 if old_pages > 0 or old_reviews > 0 or old_error else 0,
                         old_pages, old_reviews, rank.get(old.get("status"), -1))
            if score > old_score:
                unique[key] = candidate
    return [unique[key] for key in sorted(unique)]

# --------------------------- Sidebar inputs --------------------------------
with st.sidebar:
    st.header("New audit")
    with st.form("audit_setup", clear_on_submit=False):
        application_name = st.text_input("Application name", placeholder="e.g. Amazon Shopping")
        package_id = st.text_input("Google Play App ID (package ID)", placeholder="com.example.app")
        selected_language_names = st.multiselect(
            "Languages to audit",
            options=list(LANGUAGES.keys()),
            default=list(LANGUAGES.keys()),
        )
        submitted = st.form_submit_button("Start audit", type="primary", use_container_width=True)
    st.caption("Collection is language-first: one designated source market per selected language.")
    st.caption("Source markets: English–US · Spanish–Spain · German–Germany · Arabic–Egypt · Portuguese–Portugal · French–France")
    st.caption("Fixed audit window: 60 days · Maximum: 50 pages per language stream")
    st.caption("Important: these are source-market samples, not a worldwide census of each language.")
    st.divider()
    st.warning("Temporary session only. Download your results before refreshing or closing this page.")

if submitted:
    clean_package = package_id.strip()
    requested_name = application_name.strip()
    languages = [LANGUAGES[name] for name in selected_language_names]
    if not clean_package or not re.fullmatch(r"[A-Za-z0-9._-]+", clean_package):
        st.error("Enter a valid Google Play package ID.")
    elif not languages:
        st.error("Select at least one language.")
    else:
        # Clear previous results and exports before resolving the new package.
        # This prevents stale KONAMI data/reports remaining visible if a new
        # package ID is invalid or does not match the entered application name.
        for key in ["audit_df", "audit_meta", "locale_results", "analysis", "pdf_bytes", "docx_bytes",
                    "excel_bytes", "csv_bytes", "audit_id", "last_error"]:
            st.session_state[key] = None if key in ["audit_df", "audit_meta", "analysis", "audit_id", "last_error"] else []
        st.session_state.timings = {}
        st.session_state.audit_running = False

        # The package ID selects the data; the application-name field is only
        # a label. Resolve the package against Google Play and reject mismatches
        # before any review collection can begin.
        try:
            app_details = resolve_play_store_app(clean_package, language="en", country="us")
        except Exception as lookup_exc:
            first_country = LANGUAGE_SOURCE_MARKETS[languages[0]]
            first_language = languages[0]
            try:
                app_details = resolve_play_store_app(
                    clean_package, language=first_language, country=first_country
                )
            except Exception as fallback_exc:
                st.error(
                    "Google Play could not verify this package ID, so the audit was not started. "
                    f"Primary lookup: {type(lookup_exc).__name__}: {lookup_exc}. "
                    f"Fallback lookup: {type(fallback_exc).__name__}: {fallback_exc}. "
                    "Check the package ID and try again."
                )
                app_details = None

        if app_details is not None:
            verified_name = safe_text(app_details.get("title"))
            if requested_name and normalise_app_name(requested_name) != normalise_app_name(verified_name):
                st.error(
                    f"Application mismatch — package ID '{clean_package}' resolves on Google Play to "
                    f"'{verified_name}', not '{requested_name}'. No reviews were collected. "
                    "Correct the application name or package ID, then start the audit again."
                )
                app_details = None

        if app_details is not None:
            st.success(
                f"Verified Google Play application: **{safe_text(app_details.get('title'))}** "
                f"(`{clean_package}`). Starting review collection."
            )
            st.session_state.audit_running = True
            generated = utc_now()
            cutoff = generated - timedelta(days=AUDIT_DAYS)
            locale_plan = [(LANGUAGE_SOURCE_MARKETS[language], language) for language in languages]
            total_locales = len(locale_plan)
            collected = []
            locale_results = []
            progress = st.progress(0, text="Preparing collection…")
            status_box = st.empty()
            detail_box = st.empty()
            completed = 0
            started = time.perf_counter()
            for country, language in locale_plan:
                status_box.info(f"Collecting {country.upper()} · {language} ({completed + 1}/{total_locales})")
                current_progress = st.progress(0, text=f"{country.upper()} / {language}: starting")
                def update_locale(pages, count, status):
                    current_progress.progress(
                        min(pages / MAX_PAGES_PER_LOCALE, 1.0),
                        text=f"{country.upper()} / {language}: fetched page {pages} · {count} in-window reviews"
                    )
                try:
                    rows, result = collect_locale(clean_package, country, language, cutoff, update_locale)
                    collected.extend(rows)
                    locale_results.append(result)
                    # Replace the interim page counter with a definitive, client-safe
                    # completion message once the 60-day boundary has been evaluated.
                    current_progress.progress(
                        1.0,
                        text=f"{country.upper()} / {language}: {client_coverage_label(result['status'])} · {result['reviews']:,} reviews"
                    )
                except Exception as exc:
                    locale_results.append({
                        "country": country.upper(), "language": language, "pages": 0,
                        "reviews": 0, "status": "failed", "error": f"{type(exc).__name__}: {exc}"
                    })
                completed += 1
                progress.progress(completed / total_locales, text=f"Completed {completed}/{total_locales} locales")
            collection_seconds = time.perf_counter() - started
            locale_results = normalise_locale_results(locale_results)
            # Render one consolidated status table only after all streams finish.
            # This avoids stale/duplicate placeholder messages from successive runs.
            detail_box.dataframe(
                pd.DataFrame(locale_results, columns=["country", "language", "pages", "reviews", "status", "error"]),
                use_container_width=True, hide_index=True
            )
            raw_locale_review_count = len(collected)
            df = pd.DataFrame(collected)
            if not df.empty:
                df = df.drop_duplicates(subset=["review_id"]).reset_index(drop=True)
                df = df[df["date_utc"].notna()].copy()
                df = df[df["date_utc"] >= cutoff].copy()
            df = enrich_review_languages(df)
            analysis, analysis_seconds = build_analysis(df)
            st.session_state.audit_df = df
            st.session_state.audit_meta = {
                "package_id": clean_package,
                "application_name": safe_text(app_details.get("title")) or clean_package,
                "requested_application_name": requested_name,
                "verified_package_id": safe_text(app_details.get("appId")),
                "countries": sorted({LANGUAGE_SOURCE_MARKETS[language].upper() for language in languages}),
                "source_markets": {language: LANGUAGE_SOURCE_MARKETS[language] for language in languages},
                "languages": languages,
                "locale_combinations": len(locale_plan),
                "raw_locale_reviews": raw_locale_review_count,
                "duplicate_overlap": max(0, raw_locale_review_count - len(df)),
                "cutoff": cutoff,
                "generated": generated,
                "audit_window_start_utc": cutoff.isoformat(),
                "audit_collection_start_utc": generated.isoformat(),
                "collection_seconds": collection_seconds,
            }
            st.session_state.locale_results = locale_results
            st.session_state.analysis = analysis
            st.session_state.audit_id = hashlib.sha1(
                f"{clean_package}|{generated.isoformat()}".encode()
            ).hexdigest()[:12]
            st.session_state.timings = {
                "collection_seconds": collection_seconds,
                "analysis_seconds": analysis_seconds,
            }
            # Prepare the PDF once at the end of collection so the download is
            # immediately available on the Executive overview; do not recollect data.
            if not df.empty:
                try:
                    pdf_bytes, pdf_seconds = generate_pdf(st.session_state.audit_meta, analysis, locale_results)
                    st.session_state.pdf_bytes = pdf_bytes
                    st.session_state.timings["pdf_seconds"] = pdf_seconds
                except Exception as pdf_exc:
                    st.session_state.pdf_bytes = None
                    st.session_state.last_error = f"PDF generation failed: {type(pdf_exc).__name__}: {pdf_exc}"
            st.session_state.audit_running = False
            progress.empty()
            failed_streams = sum(x.get("status") in ("failed", "partial") for x in locale_results)
            limited_streams = sum(x.get("status") == "page_limit_reached" for x in locale_results)
            if failed_streams:
                status_box.warning(f"Collection finished with {failed_streams} failed or partial stream(s). {len(df):,} unique in-window reviews retained from available results.")
            elif limited_streams:
                status_box.warning(f"Collection finished; {limited_streams} stream(s) reached the 50-page cap. {len(df):,} unique in-window reviews retained.")
            else:
                status_box.success(f"Collection finished. {len(df):,} unique in-window reviews collected.")
            if df.empty:
                st.warning("No in-window reviews were collected. Check the package ID, countries, languages, or locale availability.")

    # --------------------------- Main navigation -------------------------------
if st.session_state.audit_df is None:
    st.info("Start an audit from the sidebar. Collection runs only when you submit the audit form.")
    st.markdown("""
    **What this tool produces**
    - 60-day Google Play review audit
    - Six supported languages
    - Up to 50 review pages per selected language stream
    - Language, rating, sentiment and feedback analysis
    - One clearly disclosed Google Play source market per language
    - Client-ready PDF, Excel and CSV exports
    """)
    st.stop()

df = st.session_state.audit_df
analysis = st.session_state.analysis
meta = st.session_state.audit_meta
locale_results = st.session_state.locale_results

nav = st.sidebar.radio(
    "Audit sections",
    ["Executive overview", "Language performance", "Rating distribution",
     "Sentiment analysis", "Negative feedback", "Recurring themes",
     "Developer responses", "Collection status", "Export centre"],
    key="navigation",
)

summary = analysis["summary"]
if nav == "Executive overview":
    st.subheader("Executive overview")
    st.caption(f"Application: **{meta.get('application_name', (meta.get('verified_package_id') or meta['package_id']))}** · Package ID: `{(meta.get('verified_package_id') or meta['package_id'])}` · Audit window: {utc_timestamp(meta['cutoff'])} – {utc_timestamp(meta['generated'])}")
    a, b, c, d = st.columns(4)
    a.metric("Total reviews", f"{summary['total']:,}")
    b.metric("Average rating", f"{summary['average_rating']:.2f}/5" if summary["average_rating"] is not None else "N/A")
    c.metric("Negative (1–2 stars)", f"{summary['one_two']:,}")
    d.metric("Reply metadata coverage", f"{summary['response_pct']:.1f}%")
    e, f, g = st.columns(3)
    e.metric("Reviews with reply metadata", f"{summary['responded']:,}", f"{summary['responded_pct']:.1f}% of reviews")
    f.metric("Reviews without reply metadata", f"{summary['unanswered']:,}", f"{summary['unanswered_pct']:.1f}% of reviews")
    g.metric("Reviews with reply metadata", f"{summary['responded']:,}", f"{summary['responded_pct']:.1f}% of reviews")
    st.markdown("#### Rating breakdown")
    star_columns = st.columns(5)
    for star, column in zip(range(1, 6), star_columns):
        star_count = int(summary.get("star_counts", {}).get(str(star), 0))
        star_share = star_count / summary["total"] * 100 if summary["total"] else 0
        column.metric(f"{star} star", f"{star_count:,}", f"{star_share:.1f}%")
    rating_display = analysis["ratings"].copy()
    rating_display["rating"] = rating_display["rating"].map(lambda value: f"{int(value)} {'star' if int(value) == 1 else 'stars'}" if pd.notna(value) else "Unknown")
    rating_display["share_pct"] = rating_display["share_pct"].map(lambda value: f"{value:.1f}%")
    st.dataframe(rating_display.rename(columns={"rating": "Rating", "reviews": "Reviews", "share_pct": "Share of total"}), use_container_width=True, hide_index=True)
    st.markdown("#### Sentiment indicators")
    s1, s2, s3 = st.columns(3)
    s1.metric("Negative", f"{summary['negative_pct']:.1f}%")
    s2.metric("Positive", f"{summary['positive_pct']:.1f}%")
    s3.metric("Neutral", f"{summary['neutral_pct']:.1f}%")
    st.markdown("#### Audit coverage")
    st.dataframe(pd.DataFrame(locale_results), use_container_width=True, hide_index=True)
    if meta.get("duplicate_overlap", 0):
        st.info(f"The six language streams returned {meta['raw_locale_reviews']:,} rows; {meta['duplicate_overlap']:,} repeated review IDs were removed, leaving {summary['total']:,} unique reviews. Each stream uses one disclosed source market; results are not worldwide language totals.")
    st.caption(f"Collection: {st.session_state.timings.get('collection_seconds', 0):.1f}s · Analysis: {st.session_state.timings.get('analysis_seconds', 0):.2f}s")
    if st.session_state.last_error:
        st.error(st.session_state.last_error)
    if st.session_state.pdf_bytes:
        st.download_button(
            "Download client-ready PDF audit",
            data=st.session_state.pdf_bytes,
            file_name=f"brandfury_audit_{(meta.get('verified_package_id') or meta['package_id'])}_{st.session_state.audit_id}.pdf",
            mime="application/pdf",
            key="download_pdf_overview",
            type="primary",
            use_container_width=True,
        )
        st.caption(f"PDF prepared in {st.session_state.timings.get('pdf_seconds', 0):.2f}s. You can also find it in Export centre.")
    else:
        st.warning("The PDF is not ready. Open Export centre and select Generate / refresh PDF.")

elif nav == "Language performance":
    st.subheader("Language performance")
    st.caption("Each language is collected from its designated source market; this is not a worldwide language census.")
    st.markdown("**Collection locale (market / query language)**")
    st.dataframe(analysis["languages"], use_container_width=True, hide_index=True)
    if not analysis["languages"].empty:
        st.image(make_chart_bytes(analysis["languages"], "language", "reviews", "Reviews by collection locale"), width="stretch")
    st.markdown("**Detected language actually used in review text**")
    st.caption("Automated estimates of the language used in review text; short or ambiguous reviews may remain undetermined.")
    st.dataframe(analysis.get("detected_languages", pd.DataFrame()), use_container_width=True, hide_index=True)

elif nav == "Rating distribution":
    st.subheader("Rating distribution")
    st.dataframe(analysis["ratings"], use_container_width=True, hide_index=True)
    st.image(make_chart_bytes(analysis["ratings"], "rating", "reviews", "Reviews by star rating"), width="stretch")

elif nav == "Sentiment analysis":
    st.subheader("Sentiment analysis")
    st.caption("Sentiment is primarily based on star rating: 1–2 negative, 3 neutral, 4–5 positive.")
    st.dataframe(analysis["sentiments"], use_container_width=True, hide_index=True)
    if not analysis["sentiments"].empty:
        st.image(make_chart_bytes(analysis["sentiments"], "sentiment", "reviews", "Sentiment distribution", kind="pie"), width="stretch")

elif nav == "Negative feedback":
    st.subheader("Negative feedback")
    classified = analysis["classified"]
    negatives = classified[classified["sentiment"] == "Negative"].copy()
    st.metric("Negative reviews", f"{len(negatives):,}")
    if negatives.empty:
        st.info("No negative reviews were identified in this dataset.")
    else:
        display_cols = ["country", "language", "detected_language_name", "language_match", "date_utc", "rating", "review_text", "has_developer_reply"]
        review_view = negatives[display_cols].rename(columns={"language": "collection_language", "detected_language_name": "detected_language"})
        st.dataframe(review_view.sort_values("date_utc", ascending=False),
                     use_container_width=True, hide_index=True)

elif nav == "Recurring themes":
    st.subheader("Recurring customer feedback themes")
    st.caption("Keyword-assisted indicators, not verified root-cause analysis.")
    if analysis["themes"].empty:
        st.info("No recurring themes matched the current keyword rules.")
    else:
        st.dataframe(analysis["themes"], use_container_width=True, hide_index=True)
        st.image(make_chart_bytes(analysis["themes"], "theme", "reviews", "Reviews matching feedback themes"), width="stretch")

elif nav == "Developer responses":
    st.subheader("Developer response coverage")
    a, b, c = st.columns(3)
    a.metric("With response", f"{summary['responded']:,}")
    b.metric("Without response", f"{summary['unanswered']:,}")
    c.metric("Coverage", f"{summary['response_pct']:.1f}%")
    st.dataframe(analysis["languages"][["language", "source_markets", "reviews", "developer_replies", "reply_coverage_pct"]],
                 use_container_width=True, hide_index=True)

elif nav == "Collection status":
    st.subheader("Collection status")
    st.dataframe(pd.DataFrame(locale_results), use_container_width=True, hide_index=True)
    cutoff_reached = [x for x in locale_results if x["status"] == "cutoff_reached"]
    limited = [x for x in locale_results if x["status"] == "page_limit_reached"]
    errors = [x for x in locale_results if x["status"] in ("failed", "partial")]
    no_reviews = [x for x in locale_results if x["status"] == "no_reviews"]
    if cutoff_reached:
        st.success(f"{len(cutoff_reached)} source stream(s) reached the 60-day boundary. Older reviews were encountered and excluded; this is a successful completion of the requested audit window, not a collection failure.")
    if limited:
        st.warning(f"{len(limited)} source stream(s) reached the 50-page cap. This is a collection limit, not a failed request; additional reviews may exist beyond the cap.")
    if errors:
        st.error(f"{len(errors)} source stream(s) had a collection error or partial result. Check the error details above.")
    if no_reviews:
        st.info(f"{len(no_reviews)} source stream(s) returned no in-window reviews.")
    if not limited and not errors and not no_reviews and not cutoff_reached:
        st.success("All selected source streams completed within the requested audit window.")

elif nav == "Export centre":
    st.subheader("Export centre")
    st.info("Exports are generated from the current in-memory audit. Download them before refreshing or closing the session.")
    if df.empty:
        st.warning("There are no collected reviews to export.")
    else:
        if st.button("Generate / refresh PDF", type="primary", key="generate_pdf"):
            try:
                with st.spinner("Generating client-ready PDF…"):
                    pdf_bytes, pdf_seconds = generate_pdf(meta, analysis, locale_results)
                st.session_state.pdf_bytes = pdf_bytes
                st.session_state.timings["pdf_seconds"] = pdf_seconds
                st.success(f"PDF generated in {pdf_seconds:.2f} seconds.")
            except Exception as exc:
                st.session_state.pdf_bytes = None
                st.error(f"PDF generation failed: {type(exc).__name__}: {exc}")
        if st.session_state.pdf_bytes:
            st.download_button(
                "Download PDF",
                data=st.session_state.pdf_bytes,
                file_name=f"brandfury_audit_{(meta.get('verified_package_id') or meta['package_id'])}_{st.session_state.audit_id}.pdf",
                mime="application/pdf",
                key="download_pdf",
            )
            if "pdf_seconds" in st.session_state.timings:
                st.caption(f"PDF generation time: {st.session_state.timings['pdf_seconds']:.2f}s. Downloading uses the existing PDF bytes.")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Prepare Excel", key="prepare_excel"):
                try:
                    st.session_state.excel_bytes = make_excel(df, locale_results, analysis, meta)
                    st.success("Excel workbook prepared.")
                except Exception as exc:
                    st.error(f"Excel export failed: {type(exc).__name__}: {exc}")
            if st.session_state.excel_bytes:
                st.download_button(
                    "Download Excel",
                    data=st.session_state.excel_bytes,
                    file_name=f"brandfury_audit_{st.session_state.audit_id}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="download_excel",
                )
        with col2:
            if st.button("Prepare CSV", key="prepare_csv"):
                try:
                    st.session_state.csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
                    st.success("CSV prepared.")
                except Exception as exc:
                    st.error(f"CSV export failed: {type(exc).__name__}: {exc}")
            if st.session_state.csv_bytes:
                st.download_button(
                    "Download CSV",
                    data=st.session_state.csv_bytes,
                    file_name=f"brandfury_reviews_{st.session_state.audit_id}.csv",
                    mime="text/csv",
                    key="download_csv",
                )
        st.divider()
        st.markdown("**Editable Word report**")
        st.caption("A fully editable .docx report with selectable review text, editable tables and Brandfury styling.")
        if st.button("Prepare Word report", key="prepare_word"):
            try:
                with st.spinner("Preparing editable Word report…"):
                    st.session_state.docx_bytes = make_word_report(meta, df, locale_results, analysis)
                st.success("Editable Word report prepared.")
            except Exception as exc:
                st.session_state.docx_bytes = None
                st.error(f"Word export failed: {type(exc).__name__}: {exc}")
        if st.session_state.docx_bytes:
            st.download_button(
                "Download editable Word report",
                data=st.session_state.docx_bytes,
                file_name=f"brandfury_audit_{st.session_state.audit_id}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                key="download_word",
            )

st.divider()
st.caption("Brandfury Review Intelligence · Temporary in-session audit · No permanent review database")
