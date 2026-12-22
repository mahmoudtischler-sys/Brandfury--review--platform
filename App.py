import io
import re
import time
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from collections import Counter

import pandas as pd
import streamlit as st
import matplotlib.pyplot as plt
from google_play_scraper import Sort, reviews as gp_reviews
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
APP_VERSION = "1.2.3"
BRAND_EMAIL = "Brandfury.agency@outlook.com"
BRAND_WEBSITE = "https://brandfurysolutions.blogspot.com/"
BRAND_WHATSAPP = "https://wa.me/351928305852"
_APP_DIR = Path(__file__).parent
_LOGO_CANDIDATES = [
    _APP_DIR / "assets" / "Brandfury Logo.png",
    _APP_DIR / "brandfury-logo.png",
    _APP_DIR / "Brandfury Logo.png",
]
BRAND_LOGO_PATH = str(next((p for p in _LOGO_CANDIDATES if p.exists()), _LOGO_CANDIDATES[0]))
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
    if isinstance(reply_at, pd.Timestamp):
        reply_at = reply_at.to_pydatetime()
    if isinstance(reply_at, str) and reply_at.strip():
        try:
            reply_at = datetime.fromisoformat(reply_at.replace("Z", "+00:00"))
        except ValueError:
            reply_at = None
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
        # Some Play records contain a reply timestamp even when reply text is blank.
        "has_developer_reply": bool(safe_text(raw.get("replyContent"))) or reply_at is not None,
        "app_version": safe_text(raw.get("reviewCreatedVersion")),
    }

def collect_locale(package_id, country, language, cutoff, progress_callback=None, audit_as_of=None):
    """Collect newest-first Google Play pages inside a fixed UTC audit window."""
    audit_as_of = audit_as_of or utc_now()
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    else:
        cutoff = cutoff.astimezone(timezone.utc)
    if audit_as_of.tzinfo is None:
        audit_as_of = audit_as_of.replace(tzinfo=timezone.utc)
    else:
        audit_as_of = audit_as_of.astimezone(timezone.utc)

    token = None
    seen = set()
    rows = []
    pages = 0
    status = "complete"
    error = ""
    old_page_seen = False
    source_exhausted = False
    oldest_seen = None
    newest_seen = None
    older_boundary_count = 0
    future_boundary_count = 0

    while pages < MAX_PAGES_PER_LOCALE:
        attempt = 0
        batch = None
        while attempt < 3:
            try:
                batch, next_token = gp_reviews(
                    package_id,
                    lang=language,
                    country=country.lower(),
                    sort=Sort.NEWEST,
                    count=PAGE_SIZE,
                    continuation_token=token,
                )
                token = next_token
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
            source_exhausted = True
            break

        page_old_count = 0
        for raw in batch:
            row = normalise_review(raw, country, language)
            rid = row["review_id"]
            if rid in seen:
                continue
            seen.add(rid)
            review_date = row["date_utc"]
            if review_date is None:
                continue
            if newest_seen is None or review_date > newest_seen:
                newest_seen = review_date
            if oldest_seen is None or review_date < oldest_seen:
                oldest_seen = review_date
            if review_date > audit_as_of:
                future_boundary_count += 1
                continue
            if review_date < cutoff:
                page_old_count += 1
                older_boundary_count += 1
                continue
            rows.append(row)

        if progress_callback:
            progress_callback(pages, len(rows), status)

        # The source is requested newest-first. Once older-than-window records
        # appear, all eligible records on that boundary page have been retained.
        if page_old_count:
            old_page_seen = True
            break
        if token is None:
            source_exhausted = True
            break
        time.sleep(0.15)

    if status in ("failed", "partial"):
        pass
    elif old_page_seen:
        status = "cutoff_reached"
    elif pages >= MAX_PAGES_PER_LOCALE and token is not None:
        status = "page_limit_reached"
    elif not rows:
        status = "no_reviews"
    elif source_exhausted:
        status = "source_exhausted"
    return rows, {
        "country": country.upper(),
        "language": language,
        "pages": pages,
        "reviews": len(rows),
        "status": status,
        "error": error,
        "cutoff": cutoff.isoformat(),
        "audit_as_of": audit_as_of.isoformat(),
        "oldest_review_seen": oldest_seen.isoformat() if oldest_seen else "",
        "newest_review_seen": newest_seen.isoformat() if newest_seen else "",
        "older_boundary_reviews": older_boundary_count,
        "future_boundary_reviews": future_boundary_count,
    }

# Lightweight, explainable keyword categories. Not an AI classifier.
THEMES = {
    "Crashes & stability": ["crash", "crashes", "crashing", "keeps closing", "se cierra", "absturz", "plantage", "ferme", "fecha", "تعطل", "يتوقف"],
    "Performance & speed": ["slow", "lag", "loading", "freeze", "freezes", "lent", "lento", "langsam", "بطيء", "تحميل"],
    "Login & account": ["login", "log in", "sign in", "password", "account", "connexion", "inicio de sesión", "anmeldung", "تسجيل الدخول"],
    "Payments & subscriptions": ["payment", "paid", "subscription", "refund", "billing", "pago", "paiement", "zahlung", "اشتراك", "دفع"],
    "Bugs & errors": ["bug", "error", " 오류", "problem", "issue", "erreur", "fehler", "fallo", "مشكلة", "خطأ"],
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
        summary = {
            "total": 0, "average_rating": None, "one_two": 0,
            "negative_pct": 0.0, "positive_pct": 0.0, "neutral_pct": 0.0,
            "responded": 0, "unanswered": 0, "response_pct": 0.0,
            "unanswered_pct": 0.0, "responded_pct": 0.0,
            "star_counts": {str(star): 0 for star in range(1, 6)},
        }
        result = {
            "summary": summary,
            "markets": pd.DataFrame(columns=["country", "language", "reviews", "average_rating", "developer_replies", "reply_coverage_pct"]),
            "languages": pd.DataFrame(columns=["language", "reviews", "average_rating", "developer_replies", "source_markets", "reply_coverage_pct"]),
            "ratings": pd.DataFrame(columns=["rating", "reviews", "share_pct"]),
            "sentiments": pd.DataFrame(columns=["sentiment", "reviews"]),
            "themes": pd.DataFrame(columns=["theme", "reviews"]),
            "classified": pd.DataFrame(columns=list(df.columns) + ["sentiment", "themes"]),
        }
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
    theme_counter = Counter()
    for values in work["themes"]:
        theme_counter.update(values)
    themes = pd.DataFrame(theme_counter.most_common(), columns=["theme", "reviews"])
    result = {"summary": summary, "markets": markets, "languages": languages, "ratings": ratings,
              "sentiments": sentiments, "themes": themes, "classified": work}
    return result, time.perf_counter() - start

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
    period_start = meta["cutoff"].strftime("%d %B %Y")
    period_end = meta.get("audit_as_of", meta["generated"]).strftime("%d %B %Y")
    story = [Spacer(1, 50*mm)]
    app_label = safe_text(meta.get("application_name")) or safe_text(meta.get("package_id"))
    story.append(Paragraph(app_label.upper().replace("&", "&amp;"), styles["BFTitle"]))
    story.append(Paragraph("App Reviews &amp; Customer Experience", styles["BFSubtitle"]))
    story.append(Paragraph("OPPORTUNITY AUDIT", styles["BFTitle"]))
    story.append(Spacer(1, 3*mm))
    story.append(Paragraph("Prepared by Brandfury", styles["BFBody"]))
    story.append(Spacer(1, 3*mm))
    cover_rows = [
        [Paragraph("<b>Application</b>", styles["BFBody"]), Paragraph(app_label, styles["BFBody"])],
        [Paragraph("<b>Audit period</b>", styles["BFBody"]), Paragraph(f"{period_start} – {period_end} (UTC)", styles["BFBody"])],
        [Paragraph("<b>Google Play package</b>", styles["BFBody"]), Paragraph(safe_text(meta.get("package_id")), styles["BFBody"])],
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
        kpi_card(f"{summary.get('unanswered_pct',0):.1f}%", "No recorded reply"),
        kpi_card(f"{len(locale_results)}", "Source streams", True),
    ]], colWidths=[38.5*mm]*4)
    kpis.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING", (0,0), (-1,-1), 1),
                              ("RIGHTPADDING", (0,0), (-1,-1), 1)]))
    story.append(kpis)
    story.append(Spacer(1, 4*mm))

    story.append(Paragraph("1. Key findings", styles["BFSection"]))
    key_rows = [
        ["Metric", "Result", "Share"],
        ["Reviews with developer replies", f"{summary.get('responded',0):,}", f"{summary.get('responded_pct',0):.1f}%"],
        ["Reviews without recorded replies", f"{summary.get('unanswered',0):,}", f"{summary.get('unanswered_pct',0):.1f}%"],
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
    story.append(Paragraph("Developer reply coverage and rating counts", styles["BFSection"]))
    response_rows = [["Response status", "Reviews", "Share"],
        ["With recorded developer reply", f"{summary.get('responded',0):,}", f"{summary.get('responded_pct',0):.1f}%"],
        ["Without recorded developer reply", f"{summary.get('unanswered',0):,}", f"{summary.get('unanswered_pct',0):.1f}%"]]
    response_table = Table(response_rows, colWidths=[83*mm, 34*mm, 34*mm], repeatRows=1)
    response_table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor(PALE)]),
        ("ALIGN", (1,1), (-1,-1), "RIGHT"), ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(response_table)

    story.append(PageBreak())
    story.append(Paragraph("2. Rating distribution", styles["BFSection"]))
    rating_rows = [["Star rating", "Reviews", "% of sample"]]
    for _, row in analysis["ratings"].iterrows():
        rating_rows.append([f"{int(row['rating'])} star" if pd.notna(row['rating']) else "Unknown",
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

    story.append(Paragraph("6. Negative feedback sample", styles["BFSection"]))
    classified = analysis.get("classified", pd.DataFrame())
    if not classified.empty:
        negatives = classified[classified["sentiment"] == "Negative"].sort_values(["rating", "date_utc"], ascending=[True, False]).head(10)
    else:
        negatives = pd.DataFrame()
    if negatives.empty:
        story.append(Paragraph("No negative reviews were available in the collected sample.", styles["BFBody"]))
    else:
        for _, row in negatives.iterrows():
            review = shape_text(row.get("review_text", ""))[:450]
            review = review.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            story.append(KeepTogether([
                Paragraph(f"<b>{row.get('country','')} / {row.get('language','')} · {row.get('rating','')} stars · {format_date(row.get('date_utc'))}</b>", styles["BFSmall"]),
                Paragraph(review or "(No review text supplied)", styles["BFBody"]), Spacer(1, 1.5*mm)]))

    story.append(Paragraph("7. Developer response coverage", styles["BFSection"]))
    story.append(Paragraph(
        f"The collected records contain {summary.get('responded',0):,} reviews with a recorded developer response "
        f"and {summary.get('unanswered',0):,} without one. The absence of a public reply in this dataset does not establish that the customer received no support through other channels; a reply also does not establish that the reported issue was resolved.", styles["BFBody"]))

    story.append(Paragraph("8. Collection coverage and methodology", styles["BFSection"]))
    client_coverage_labels = {
        "complete": "Collection completed",
        "source_exhausted": "Available source reviews collected",
        "cutoff_reached": "60-day audit boundary reached",
        "page_limit_reached": "Configured sample allowance used; additional reviews may exist",
        "no_reviews": "No eligible reviews returned",
        "partial": "Coverage is partial; see review count",
        "failed": "Source data could not be retrieved",
    }
    status_rows = [["Source market", "Language", "Pages", "Reviews", "Coverage"]]
    for item in locale_results:
        raw_status = str(item.get("status", "unknown"))
        status_rows.append([str(item.get("country", "")), str(item.get("language", "")),
                            str(item.get("pages", 0)), str(item.get("reviews", 0)),
                            client_coverage_labels.get(raw_status, "Coverage recorded")])
    if len(status_rows) == 1:
        status_rows.append(["—", "—", "0", "0", "No collection results"])
    stt = Table(status_rows, colWidths=[27*mm, 24*mm, 18*mm, 23*mm, 53*mm], repeatRows=1)
    stt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor(NAVY)),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 7), ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#d5dbe5")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story.append(stt)
    cap_count = sum(1 for x in locale_results if x.get("status") == "page_limit_reached")
    incomplete_count = sum(1 for x in locale_results if x.get("status") in ("failed", "partial"))
    no_review_count = sum(1 for x in locale_results if x.get("status") == "no_reviews")
    story.append(Spacer(1, 3*mm))
    coverage_note = (
        f"Coverage note: {len(locale_results)} source streams were assessed. "
        f"{cap_count} stream(s) reached the configured sampling allowance; "
        f"{incomplete_count} stream(s) have incomplete retrieval; "
        f"{no_review_count} stream(s) returned no eligible reviews. "
        "The review counts and page totals above define the observed sample."
    )
    story.append(Paragraph(coverage_note, styles["BFSmall"]))
    market_names = {"en": "English=US", "es": "Spanish=Spain", "de": "German=Germany", "ar": "Arabic=Egypt", "pt": "Portuguese=Portugal", "fr": "French=France"}
    selected_market_text = ", ".join(market_names.get(code, code.upper()) for code in meta.get("languages", []))
    story.append(Paragraph(
        "Methodology: newest-first Google Play review retrieval within a fixed UTC interval, up to 50 pages per language stream, and global deduplication by review ID. "
        f"Selected designated source markets: {selected_market_text}. "
        "Results represent the selected source-market samples and are not worldwide language totals. Google Play availability, pagination, throttling and locale behavior may affect completeness. Sentiment and theme labels are analytical indicators and should be validated against the underlying review text.", styles["BFSmall"]))

    story.append(Paragraph("9. Contact Brandfury", styles["BFSection"]))
    contact = (f'Email: <link href="mailto:{BRAND_EMAIL}" color="{ORANGE}">{BRAND_EMAIL}</link><br/>'
               f'WhatsApp: <link href="{BRAND_WHATSAPP}" color="{ORANGE}">+351 928 305 852</link><br/>'
               f'Website: <link href="{BRAND_WEBSITE}" color="{ORANGE}">brandfurysolutions.blogspot.com</link>')
    story.append(Paragraph(contact, styles["BFBody"]))
    story.append(Paragraph("BRANDFURY · BEYOND REVIEWS. BEYOND REPLIES. BETTER CUSTOMER EXPERIENCES.", styles["BFSmall"]))

    doc.build(story, onFirstPage=page_decor, onLaterPages=page_decor)
    output.seek(0)
    return output.getvalue(), time.perf_counter() - started


def make_excel(df, locale_results, analysis):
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
        ["Reviews with developer replies", summary.get("responded", 0), f"{summary.get('responded_pct',0):.1f}%"],
        ["Reviews without recorded replies", summary.get("unanswered", 0), f"{summary.get('unanswered_pct',0):.1f}%"],
    ]
    for _, row in analysis.get("ratings", pd.DataFrame()).iterrows():
        summary_rows.append([f"{int(row['rating'])}-star reviews", int(row["reviews"]), f"{float(row.get('share_pct',0)):.1f}%"])
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        pd.DataFrame(summary_rows[1:], columns=summary_rows[0]).to_excel(writer, sheet_name="Executive summary", index=False)
        export_df.to_excel(writer, sheet_name="Reviews", index=False)
        pd.DataFrame(locale_results).to_excel(writer, sheet_name="Collection", index=False)
        analysis["languages"].to_excel(writer, sheet_name="Languages", index=False)
        analysis["markets"].to_excel(writer, sheet_name="Source markets", index=False)
        analysis["ratings"].to_excel(writer, sheet_name="Ratings", index=False)
        analysis["sentiments"].to_excel(writer, sheet_name="Sentiment", index=False)
        analysis["themes"].to_excel(writer, sheet_name="Themes", index=False)
    out.seek(0)
    return out.getvalue()


def normalise_locale_results(results):
    """Return exactly one useful status record per country/language stream.

    Prefer real collection evidence (pages/reviews) over empty placeholder
    records, then prefer the more informative terminal status.
    """
    rank = {"failed": 0, "partial": 1, "no_reviews": 2, "complete": 3, "source_exhausted": 4, "cutoff_reached": 5, "page_limit_reached": 6}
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
        application_name = st.text_input("Application name", placeholder="e.g. Snapchat")
        package_id = st.text_input("Google Play package ID", placeholder="com.example.app")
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
    languages = [LANGUAGES[name] for name in selected_language_names]
    if not clean_package or not re.fullmatch(r"[A-Za-z0-9._-]+", clean_package):
        st.error("Enter a valid Google Play package ID.")
    elif not languages:
        st.error("Select at least one language.")
    else:
        # A new audit deliberately replaces the previous in-memory audit.
        for key in ["audit_df", "audit_meta", "locale_results", "analysis", "pdf_bytes",
                    "excel_bytes", "csv_bytes", "audit_id", "last_error"]:
            st.session_state[key] = None if key in ["audit_df", "audit_meta", "analysis", "audit_id", "last_error"] else []
        st.session_state.audit_running = True
        collection_started = utc_now()
        audit_as_of = collection_started
        cutoff = audit_as_of - timedelta(days=AUDIT_DAYS)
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
                rows, result = collect_locale(clean_package, country, language, cutoff, update_locale, audit_as_of)
                collected.extend(rows)
                locale_results.append(result)
            except Exception as exc:
                locale_results.append({
                    "country": country.upper(), "language": language, "pages": 0,
                    "reviews": 0, "status": "failed", "error": f"{type(exc).__name__}: {exc}"
                })
            completed += 1
            progress.progress(completed / total_locales, text=f"Completed {completed}/{total_locales} locales")
        collection_seconds = time.perf_counter() - started
        collection_completed = utc_now()
        locale_results = normalise_locale_results(locale_results)
        # Render one consolidated status table only after all streams finish.
        # This avoids stale/duplicate placeholder messages from successive runs.
        detail_box.dataframe(
            pd.DataFrame(locale_results, columns=["country", "language", "pages", "reviews", "status", "error"]),
            use_container_width=True, hide_index=True
        )
        raw_locale_review_count = len(collected)
        df = pd.DataFrame(collected)
        duplicate_review_ids = 0
        out_of_window_reviews = 0
        if not df.empty:
            duplicate_review_ids = int(df["review_id"].duplicated().sum())
            df = df.drop_duplicates(subset=["review_id"]).reset_index(drop=True)
            before_window_filter = len(df)
            df = df[df["date_utc"].notna()].copy()
            df = df[(df["date_utc"] >= cutoff) & (df["date_utc"] <= audit_as_of)].copy()
            out_of_window_reviews = before_window_filter - len(df)
        analysis, analysis_seconds = build_analysis(df)
        st.session_state.audit_df = df
        st.session_state.audit_meta = {
            "package_id": clean_package,
            "application_name": application_name.strip() or clean_package,
            "countries": sorted({LANGUAGE_SOURCE_MARKETS[language].upper() for language in languages}),
            "source_markets": {language: LANGUAGE_SOURCE_MARKETS[language] for language in languages},
            "languages": languages,
            "locale_combinations": len(locale_plan),
            "raw_locale_reviews": raw_locale_review_count,
            "duplicate_overlap": duplicate_review_ids,
            "out_of_window_reviews": out_of_window_reviews,
            "cutoff": cutoff,
            "audit_as_of": audit_as_of,
            "generated": collection_completed,
            "collection_started": collection_started,
            "collection_completed": collection_completed,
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
    st.caption(f"Application: **{meta.get('application_name', meta['package_id'])}** · Package: `{meta['package_id']}` · Generated {meta['generated'].strftime('%Y-%m-%d %H:%M UTC')} · Audit window: {AUDIT_DAYS} days")
    a, b, c, d = st.columns(4)
    a.metric("Total reviews", f"{summary['total']:,}")
    b.metric("Average rating", f"{summary['average_rating']:.2f}/5" if summary["average_rating"] is not None else "N/A")
    c.metric("Negative (1–2 stars)", f"{summary['one_two']:,}")
    d.metric("Developer reply coverage", f"{summary['response_pct']:.1f}%")
    e, f, g = st.columns(3)
    e.metric("Reviews with developer replies", f"{summary['responded']:,}", f"{summary['responded_pct']:.1f}% of reviews")
    f.metric("Reviews without recorded replies", f"{summary['unanswered']:,}", f"{summary['unanswered_pct']:.1f}% of reviews")
    g.metric("Total review replies", f"{summary['responded']:,}", f"{summary['responded_pct']:.1f}% of reviews")
    st.markdown("#### Rating breakdown")
    star_columns = st.columns(5)
    for star, column in zip(range(1, 6), star_columns):
        star_count = int(summary.get("star_counts", {}).get(str(star), 0))
        star_share = star_count / summary["total"] * 100 if summary["total"] else 0
        column.metric(f"{star} star", f"{star_count:,}", f"{star_share:.1f}%")
    rating_display = analysis["ratings"].copy()
    rating_display["rating"] = rating_display["rating"].map(lambda value: f"{int(value)} star" if pd.notna(value) else "Unknown")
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
        st.info(f"The selected language streams returned {meta['raw_locale_reviews']:,} rows; {meta['duplicate_overlap']:,} repeated review IDs were removed and {meta.get('out_of_window_reviews', 0):,} out-of-window records were excluded, leaving {summary['total']:,} unique in-window reviews. Each stream uses one disclosed source market; results are not worldwide language totals.")
    st.caption(f"Collection: {st.session_state.timings.get('collection_seconds', 0):.1f}s · Analysis: {st.session_state.timings.get('analysis_seconds', 0):.2f}s")
    if st.session_state.last_error:
        st.error(st.session_state.last_error)
    if st.session_state.pdf_bytes:
        st.download_button(
            "Download client-ready PDF audit",
            data=st.session_state.pdf_bytes,
            file_name=f"brandfury_audit_{meta['package_id']}_{st.session_state.audit_id}.pdf",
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
    st.dataframe(analysis["languages"], use_container_width=True, hide_index=True)
    if not analysis["languages"].empty:
        st.image(make_chart_bytes(analysis["languages"], "language", "reviews", "Reviews by language"), width="stretch")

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
        display_cols = ["country", "language", "date_utc", "rating", "review_text", "has_developer_reply"]
        st.dataframe(negatives[display_cols].sort_values("date_utc", ascending=False),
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
    st.subheader("Internal collection diagnostics")
    st.caption("Technical source details are retained here for audit verification; the client PDF uses plain-language coverage descriptions.")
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
        st.success("All source streams completed before reaching the page cap.")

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
                file_name=f"brandfury_audit_{meta['package_id']}_{st.session_state.audit_id}.pdf",
                mime="application/pdf",
                key="download_pdf",
            )
            if "pdf_seconds" in st.session_state.timings:
                st.caption(f"PDF generation time: {st.session_state.timings['pdf_seconds']:.2f}s. Downloading uses the existing PDF bytes.")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Prepare Excel", key="prepare_excel"):
                try:
                    st.session_state.excel_bytes = make_excel(df, locale_results, analysis)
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
st.caption("Brandfury Review Intelligence · Temporary in-session audit · No permanent review database")
