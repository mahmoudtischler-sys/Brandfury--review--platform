import io
import re
import time
import hashlib
from pathlib import Path
from xml.sax.saxutils import escape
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
APP_VERSION = "1.1.0"
BRAND_LOGO = Path(__file__).parent / "brandfury-logo.png"
BRAND_NAVY = "#111A35"
BRAND_ORANGE = "#FF5A1F"

st.markdown("""
<style>
.block-container {padding-top: 1.4rem; padding-bottom: 2rem; max-width: 1440px;}
.brand-title {font-size:2rem;font-weight:750;letter-spacing:-.04em;margin-bottom:0}
.brand-sub {color:#64748b;margin-top:.2rem}
.metric-card {border:1px solid rgba(120,120,120,.22);border-radius:12px;padding:14px 16px}
.small-muted {color:#64748b;font-size:.85rem}
section[data-testid="stSidebar"] {min-width: 260px;}
.brand-accent {color:#ff5a1f;font-weight:800;}
</style>
""", unsafe_allow_html=True)

if BRAND_LOGO.exists():
    st.image(str(BRAND_LOGO), width=250)
st.markdown('<div class="brand-title">BRANDFURY <span style="color:#64748b">/ REVIEW INTELLIGENCE</span></div>', unsafe_allow_html=True)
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
        "has_developer_reply": bool(safe_text(raw.get("replyContent"))),
        "app_version": safe_text(raw.get("reviewCreatedVersion")),
    }

def collect_locale(package_id, country, language, cutoff, progress_callback=None):
    """Collect newest-first, stopping only at the 60-day boundary, exhaustion, or 50 pages."""
    token = None
    seen = set()
    rows = []
    pages = 0
    status = "complete"
    error = ""
    cutoff_reached = False
    exhausted = False
    while pages < MAX_PAGES_PER_LOCALE:
        attempt = 0
        batch = None
        while attempt < 3:
            try:
                batch, next_token = gp_reviews(
                    package_id, lang=language, country=country.lower(),
                    sort=Sort.NEWEST, count=PAGE_SIZE, continuation_token=token,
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
            exhausted = True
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
            if row["date_utc"] < cutoff:
                page_old_count += 1
                continue
            rows.append(row)
        if progress_callback:
            progress_callback(pages, len(rows), status)
        # The API is requested newest-first. Seeing any older-than-cutoff row
        # means the stream has reached the audit boundary; do not fetch older pages.
        if page_old_count:
            cutoff_reached = True
            break
        if token is None:
            exhausted = True
            break
        if pages < MAX_PAGES_PER_LOCALE:
            time.sleep(0.2)
    if status not in ("failed", "partial"):
        if cutoff_reached:
            status = "cutoff_reached"
        elif pages >= MAX_PAGES_PER_LOCALE and token is not None:
            status = "page_limit_reached"
        elif not rows:
            status = "no_reviews"
        elif exhausted:
            status = "source_exhausted"
        else:
            status = "complete"
    return rows, {
        "country": country.upper(), "language": language, "pages": pages,
        "reviews": len(rows), "status": status, "error": error,
        "cutoff_reached": cutoff_reached, "source_exhausted": exhausted,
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
    try:
        numeric_rating = float(rating)
    except (TypeError, ValueError):
        numeric_rating = None
    if numeric_rating is not None and 1 <= numeric_rating <= 5:
        if numeric_rating <= 2:
            sentiment = "Negative"
        elif numeric_rating == 3:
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
                  "ratings": pd.DataFrame(), "sentiments": pd.DataFrame(), "themes": pd.DataFrame()}
        return result, time.perf_counter() - start
    work = df.copy()
    classified = work.apply(classify_review, axis=1)
    work["sentiment"] = [x[0] for x in classified]
    work["themes"] = [x[1] for x in classified]
    numeric_ratings = pd.to_numeric(work["rating"], errors="coerce")
    valid_ratings = numeric_ratings.dropna()
    n = len(work)
    replied_flags = work["has_developer_reply"].fillna(False).astype(bool)
    responded = int(replied_flags.sum())
    star_counts = {star: int((numeric_ratings == star).sum()) for star in range(1, 6)}
    summary = {
        "total": n,
        "average_rating": float(valid_ratings.mean()) if len(valid_ratings) else None,
        "one_two": star_counts[1] + star_counts[2],
        "negative_pct": float((work["sentiment"] == "Negative").mean() * 100),
        "positive_pct": float((work["sentiment"] == "Positive").mean() * 100),
        "neutral_pct": float((work["sentiment"] == "Neutral").mean() * 100),
        "responded": responded,
        "unanswered": n - responded,
        "response_pct": responded / n * 100 if n else 0,
        "unanswered_pct": (n - responded) / n * 100 if n else 0,
        "star_counts": star_counts,
    }
    ratings = pd.DataFrame([{"rating": star, "reviews": star_counts[star],
                             "percentage": star_counts[star] / n * 100 if n else 0}
                            for star in range(1, 6)])
    sentiments = work["sentiment"].value_counts().rename_axis("sentiment").reset_index(name="reviews")
    sentiments["percentage"] = sentiments["reviews"] / n * 100
    markets = work.groupby(["country", "language"], dropna=False).agg(
        reviews=("review_id", "count"), average_rating=("rating", "mean"),
        developer_replies=("has_developer_reply", "sum"),
    ).reset_index()
    markets["reply_coverage_pct"] = markets["developer_replies"] / markets["reviews"] * 100
    languages = work.groupby("language", dropna=False).agg(
        reviews=("review_id", "count"), average_rating=("rating", "mean"),
        developer_replies=("has_developer_reply", "sum"),
        source_markets=("country", lambda values: ", ".join(sorted(set(values.dropna().astype(str))))),
    ).reset_index()
    languages["reply_coverage_pct"] = languages["developer_replies"] / languages["reviews"] * 100
    theme_counter = Counter()
    for values in work["themes"]:
        theme_counter.update(values)
    themes = pd.DataFrame(theme_counter.most_common(), columns=["theme", "reviews"])
    if not themes.empty:
        themes["percentage"] = themes["reviews"] / n * 100
    result = {"summary": summary, "markets": markets, "languages": languages,
              "ratings": ratings, "sentiments": sentiments, "themes": themes, "classified": work}
    return result, time.perf_counter() - start

def make_chart_bytes(df, x, y, title, xlabel="", ylabel="Reviews", kind="bar"):
    fig, ax = plt.subplots(figsize=(7.2, 3.3), dpi=130)
    if df.empty:
        ax.text(.5, .5, "No data available", ha="center", va="center")
        ax.set_axis_off()
    elif kind == "pie":
        ax.pie(df[y], labels=df[x], autopct="%1.0f%%", startangle=90)
        ax.axis("equal")
    else:
        ax.bar(df[x].astype(str), df[y])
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
    start = time.perf_counter()
    output = io.BytesIO()
    font_name = register_pdf_font()
    doc = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=17*mm, leftMargin=17*mm,
        topMargin=17*mm, bottomMargin=20*mm, title="Brandfury Review Audit"
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="BrandTitle", parent=styles["Title"], fontName=font_name,
                              fontSize=25, leading=30, textColor=colors.HexColor("#172554"), alignment=TA_LEFT))
    styles.add(ParagraphStyle(name="Section", parent=styles["Heading2"], fontName=font_name,
                              textColor=colors.HexColor("#FF5A1F"), spaceBefore=10, spaceAfter=7))
    styles.add(ParagraphStyle(name="BodyUnicode", parent=styles["BodyText"], fontName=font_name,
                              fontSize=8.5, leading=12))
    styles.add(ParagraphStyle(name="SmallUnicode", parent=styles["BodyText"], fontName=font_name,
                              fontSize=7, leading=9))
    story = []
    summary = analysis["summary"]
    story.append(Spacer(1, 10*mm))
    if BRAND_LOGO.exists():
        story.append(RLImage(str(BRAND_LOGO), width=82*mm, height=21.4*mm, kind="proportional"))
    else:
        story.append(Paragraph("BRANDFURY", styles["BrandTitle"]))
    story.append(Paragraph("GOOGLE PLAY REVIEW AUDIT", styles["Heading1"]))
    story.append(Spacer(1, 8*mm))
    story.append(Paragraph(f"<b>Application package:</b> {meta['package_id']}", styles["BodyUnicode"]))
    story.append(Paragraph(f"<b>Audit window:</b> {meta['cutoff'].strftime('%d %b %Y')} – {meta['generated'].strftime('%d %b %Y')} (UTC)", styles["BodyUnicode"]))
    story.append(Paragraph(f"<b>Language source markets:</b> {', '.join(f'{lang.upper()}={market.upper()}' for lang, market in meta['source_markets'].items())}", styles["BodyUnicode"]))
    story.append(Paragraph(f"<b>Languages:</b> {', '.join(meta['languages'])}", styles["BodyUnicode"]))
    story.append(Spacer(1, 12*mm))
    story.append(Paragraph("Prepared for client review by Brandfury.", styles["Italic"]))
    story.append(Spacer(1, 4*mm))
    story.append(Paragraph('<link href="https://brandfurysolutions.blogspot.com/" color="#FF5A1F">brandfurysolutions.blogspot.com</link>  ·  <link href="mailto:Brandfury.agency@outlook.com" color="#FF5A1F">Brandfury.agency@outlook.com</link>  ·  <link href="https://wa.me/351928305852" color="#FF5A1F">WhatsApp +351 928 305 852</link>', styles["SmallUnicode"]))
    story.append(PageBreak())

    story.append(Paragraph("1. Executive summary", styles["Section"]))
    avg = f"{summary['average_rating']:.2f}/5" if summary["average_rating"] is not None else "Not available"
    story.append(Paragraph(
        f"This audit contains <b>{summary['total']:,}</b> reviews collected within the rolling 60-day window. "
        f"The average rating across collected reviews is <b>{avg}</b>. "
        f"<b>{summary['negative_pct']:.1f}%</b> were classified as negative using star ratings, "
        f"and developer response coverage was <b>{summary['response_pct']:.1f}%</b>.",
        styles["BodyUnicode"]))
    story.append(Spacer(1, 4*mm))
    kpi_data = [
        ["Total reviews", "Average rating", "1–2 star reviews", "Reply coverage"],
        [f"{summary['total']:,}", avg, f"{summary['one_two']:,}", f"{summary['response_pct']:.1f}%"],
    ]
    table = Table(kpi_data, colWidths=[42*mm]*4)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#eaf0ff")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.HexColor("#334155")),
        ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8),
        ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#cbd5e1")),
        ("ALIGN", (0,0), (-1,-1), "CENTER"),
        ("TOPPADDING", (0,0), (-1,-1), 8),
        ("BOTTOMPADDING", (0,0), (-1,-1), 8),
    ]))
    story.append(table)
    story.append(Spacer(1, 4*mm))
    star_rows = [["Star rating", "Reviews", "% of total"]]
    for star in range(1, 6):
        count = summary["star_counts"].get(star, 0)
        star_rows.append([f"{star} star", f"{count:,}", f"{(count / summary['total'] * 100) if summary['total'] else 0:.1f}%"])
    star_rows.append(["Total", f"{summary['total']:,}", "100.0%" if summary["total"] else "0.0%"])
    star_table = Table(star_rows, colWidths=[50*mm, 45*mm, 45*mm])
    star_table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#111A35")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("TEXTCOLOR", (0,1), (-1,-1), colors.HexColor("#111A35")),
        ("FONTNAME", (0,0), (-1,-1), font_name), ("FONTSIZE", (0,0), (-1,-1), 8),
        ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#cbd5e1")),
        ("ALIGN", (1,0), (-1,-1), "CENTER"),
        ("BACKGROUND", (0,-1), (-1,-1), colors.HexColor("#fff1eb")),
        ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5),
    ]))
    story.append(star_table)
    story.append(Spacer(1, 3*mm))
    story.append(Paragraph(
        f"Developer replies: <b>{summary['responded']:,} ({summary['response_pct']:.1f}%)</b> · "
        f"No recorded public developer reply: <b>{summary['unanswered']:,} ({summary['unanswered_pct']:.1f}%)</b>.",
        styles["BodyUnicode"]))

    story.append(Paragraph("2. Rating distribution", styles["Section"]))
    rating_chart = make_chart_bytes(analysis["ratings"], "rating", "reviews", "Reviews by star rating")
    story.append(RLImage(rating_chart, width=165*mm, height=76*mm))

    story.append(Paragraph("3. Sentiment overview", styles["Section"]))
    sentiment_chart = make_chart_bytes(analysis["sentiments"], "sentiment", "reviews", "Review sentiment", kind="pie")
    story.append(RLImage(sentiment_chart, width=145*mm, height=70*mm))

    story.append(Paragraph("4. Language performance", styles["Section"]))
    market_rows = [["Language", "Source market", "Reviews", "Avg. rating", "Reply coverage"]]
    for _, row in analysis["languages"].iterrows():
        avg_market = f"{row['average_rating']:.2f}" if pd.notna(row["average_rating"]) else "N/A"
        market_rows.append([str(row["language"]), str(row["source_markets"]), str(int(row["reviews"])),
                            avg_market, f"{row['reply_coverage_pct']:.1f}%"])
    if len(market_rows) == 1:
        market_rows.append(["No language data", "", "", "", ""])
    market_table = Table(market_rows, repeatRows=1, colWidths=[25*mm, 30*mm, 25*mm, 30*mm, 42*mm])
    market_table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#eaf0ff")),
        ("FONTNAME", (0,0), (-1,-1), font_name), ("FONTSIZE", (0,0), (-1,-1), 7.5),
        ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("TOPPADDING", (0,0), (-1,-1), 6), ("BOTTOMPADDING", (0,0), (-1,-1), 6),
    ]))
    story.append(market_table)

    story.append(Paragraph("5. Recurring feedback themes", styles["Section"]))
    if analysis["themes"].empty:
        story.append(Paragraph("No recurring themes were identified by the configured keyword rules.", styles["BodyUnicode"]))
    else:
        for _, row in analysis["themes"].head(12).iterrows():
            story.append(Paragraph(f"• {row['theme']}: {int(row['reviews'])} matching reviews", styles["BodyUnicode"]))

    story.append(Paragraph("6. Developer response coverage", styles["Section"]))
    story.append(Paragraph(
        f"Developer responses were present on {summary['responded']:,} reviews; "
        f"{summary['unanswered']:,} reviews had no recorded developer response.",
        styles["BodyUnicode"]))

    story.append(Paragraph("7. Representative negative reviews", styles["Section"]))
    classified = analysis["classified"]
    negatives = classified[classified["sentiment"] == "Negative"].sort_values(
        ["rating", "date_utc"], ascending=[True, False]
    ).head(12)
    if negatives.empty:
        story.append(Paragraph("No negative reviews were available in the collected dataset.", styles["BodyUnicode"]))
    else:
        for _, row in negatives.iterrows():
            review_text = shape_text(row["review_text"])[:650]
            story.append(KeepTogether([
                Paragraph(f"<b>{row['country']} / {row['language']} · {row['rating']} stars · {format_date(row['date_utc'])}</b>", styles["SmallUnicode"]),
                Paragraph(escape(review_text), styles["BodyUnicode"]),
                Spacer(1, 2*mm),
            ]))

    story.append(Paragraph("8. Collection coverage and methodology", styles["Section"]))
    coverage_rows = [["Source market", "Language", "Pages", "Reviews", "Status"]]
    for item in locale_results:
        coverage_rows.append([item["country"], item["language"], str(item["pages"]),
                              str(item["reviews"]), item["status"]])
    coverage = Table(coverage_rows, repeatRows=1, colWidths=[27*mm, 25*mm, 20*mm, 22*mm, 55*mm])
    coverage.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#eaf0ff")),
        ("FONTNAME", (0,0), (-1,-1), font_name), ("FONTSIZE", (0,0), (-1,-1), 7),
        ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
    ]))
    story.append(coverage)
    story.append(Spacer(1, 3*mm))
    story.append(Paragraph(
        "Methodology: Reviews were requested newest-first from one designated Google Play source market per language "
        "(English=US, Spanish=Spain, German=Germany, Arabic=Egypt, Portuguese=Portugal, French=France). "
        "These are source-market samples and must not be described as a worldwide language census. "
        "The audit window is the 60 days preceding collection. A maximum of 50 review-page requests "
        "was permitted per language stream. Sentiment is primarily derived from star ratings. Feedback themes "
        "are keyword-assisted indicators and should be interpreted as directional, not as verified root causes. "
        "Google Play availability, pagination, throttling and locale coverage may affect completeness.",
        styles["SmallUnicode"]))
    def page_footer(canvas, document):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#FF5A1F"))
        canvas.setLineWidth(1.2)
        canvas.line(17*mm, 14*mm, A4[0]-17*mm, 14*mm)
        canvas.setFont(font_name, 7)
        canvas.setFillColor(colors.HexColor("#475569"))
        canvas.drawString(17*mm, 9*mm, "BRANDFURY  ·  Review Intelligence")
        canvas.drawRightString(A4[0]-17*mm, 9*mm, f"Page {document.page}  ·  brandfurysolutions.blogspot.com")
        canvas.linkURL("https://brandfurysolutions.blogspot.com/", (A4[0]-90*mm, 6*mm, A4[0]-17*mm, 12*mm), relative=0, thickness=0)
        canvas.restoreState()
    doc.build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    output.seek(0)
    return output.getvalue(), time.perf_counter() - start

def make_excel(df, locale_results, analysis):
    out = io.BytesIO()
    export_df = df.copy()
    for col in ["date_utc", "developer_reply_date_utc"]:
        if col in export_df:
            export_df[col] = export_df[col].astype(str)
    summary = analysis["summary"]
    summary_rows = [
        ["Metric", "Value"],
        ["Total unique reviews", summary["total"]],
        ["Average rating", summary["average_rating"]],
        ["Reviews with developer reply", summary["responded"]],
        ["Reviews with developer reply (%)", summary["response_pct"]],
        ["Reviews without recorded developer reply", summary["unanswered"]],
        ["Reviews without recorded developer reply (%)", summary["unanswered_pct"]],
    ]
    for star in range(1, 6):
        count = summary["star_counts"].get(star, 0)
        summary_rows.append([f"{star}-star reviews", count])
        summary_rows.append([f"{star}-star reviews (%)", count / summary["total"] * 100 if summary["total"] else 0])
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

# --------------------------- Sidebar inputs --------------------------------
with st.sidebar:
    st.header("New audit")
    with st.form("audit_setup", clear_on_submit=False):
        package_id = st.text_input("Google Play package ID", placeholder="com.example.app")
        selected_language_names = st.multiselect(
            "Languages to audit",
            options=list(LANGUAGES.keys()),
            default=list(LANGUAGES.keys()),
        )
        submitted = st.form_submit_button("Start audit", type="primary", use_container_width=True)
    st.caption("Collection is language-first: one designated source market per selected language.")
    st.caption("Source markets: English–US · Spanish–Spain · German–Germany only · Arabic–Egypt · Portuguese–Portugal · French–France")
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
                    text=f"{country.upper()} / {language}: page {pages}/{MAX_PAGES_PER_LOCALE} · {count} in-window reviews"
                )
            try:
                rows, result = collect_locale(clean_package, country, language, cutoff, update_locale)
                collected.extend(rows)
                locale_results.append(result)
                if result["status"] in ("failed", "partial", "page_limit_reached"):
                    detail_box.warning(f"{country.upper()} / {language}: {result['status']} — {result.get('error') or ('50-page cap reached; results may be incomplete.' if result['status'] == 'page_limit_reached' else result['status'])}")
                else:
                    detail_box.success(f"{country.upper()} / {language}: {result['reviews']} reviews · {result['pages']} pages · {result['status']}")
            except Exception as exc:
                locale_results.append({
                    "country": country.upper(), "language": language, "pages": 0,
                    "reviews": 0, "status": "failed", "error": f"{type(exc).__name__}: {exc}"
                })
            completed += 1
            progress.progress(completed / total_locales, text=f"Completed {completed}/{total_locales} locales")
        collection_seconds = time.perf_counter() - started
        raw_locale_review_count = len(collected)
        df = pd.DataFrame(collected)
        if not df.empty:
            df = df.drop_duplicates(subset=["review_id"]).reset_index(drop=True)
            df = df[df["date_utc"].notna()].copy()
            df = df[df["date_utc"] >= cutoff].copy()
        analysis, analysis_seconds = build_analysis(df)
        st.session_state.audit_df = df
        st.session_state.audit_meta = {
            "package_id": clean_package,
            "countries": sorted({LANGUAGE_SOURCE_MARKETS[language].upper() for language in languages}),
            "source_markets": {language: LANGUAGE_SOURCE_MARKETS[language] for language in languages},
            "languages": languages,
            "locale_combinations": len(locale_plan),
            "raw_locale_reviews": raw_locale_review_count,
            "duplicate_overlap": max(0, raw_locale_review_count - len(df)),
            "cutoff": cutoff,
            "generated": generated,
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
    ["Executive overview", "Market performance", "Rating distribution",
     "Sentiment analysis", "Negative feedback", "Recurring themes",
     "Developer responses", "Collection status", "Export centre"],
    key="navigation",
)

summary = analysis["summary"]
if nav == "Executive overview":
    st.subheader("Executive overview")
    st.caption(f"Package: `{meta['package_id']}` · Generated {meta['generated'].strftime('%Y-%m-%d %H:%M UTC')} · Audit window: {AUDIT_DAYS} days")
    a, b, c, d = st.columns(4)
    a.metric("Total reviews", f"{summary['total']:,}")
    b.metric("Average rating", f"{summary['average_rating']:.2f}/5" if summary["average_rating"] is not None else "N/A")
    c.metric("1–2 star reviews", f"{summary['one_two']:,}")
    d.metric("Developer reply coverage", f"{summary['response_pct']:.1f}%")
    e, f, g = st.columns(3)
    e.metric("With developer reply", f"{summary['responded']:,}", f"{summary['response_pct']:.1f}%")
    f.metric("Without recorded reply", f"{summary['unanswered']:,}", f"{summary['unanswered_pct']:.1f}%")
    g.metric("Negative reviews", f"{summary['one_two']:,}")
    st.markdown("#### Star-rating distribution")
    star_cols = st.columns(5)
    for index, star in enumerate(range(1, 6)):
        count = summary["star_counts"][star]
        pct = count / summary["total"] * 100 if summary["total"] else 0
        star_cols[index].metric(f"{star} star", f"{count:,}", f"{pct:.1f}%")
    st.markdown("#### Sentiment overview")
    e, f, g = st.columns(3)
    e.metric("Negative", f"{summary['negative_pct']:.1f}%")
    f.metric("Positive", f"{summary['positive_pct']:.1f}%")
    g.metric("Neutral", f"{summary['neutral_pct']:.1f}%")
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
            file_name=f"brandfury_audit_{meta['package_id']}_{st.session_state.audit_id}.pdf",
            mime="application/pdf",
            key="download_pdf_overview",
            type="primary",
            use_container_width=True,
        )
        st.caption(f"PDF prepared in {st.session_state.timings.get('pdf_seconds', 0):.2f}s. You can also find it in Export centre.")
    else:
        st.warning("The PDF is not ready. Open Export centre and select Generate / refresh PDF.")

elif nav == "Market performance":
    st.subheader("Market / language performance")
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
    st.subheader("Collection status")
    st.dataframe(pd.DataFrame(locale_results), use_container_width=True, hide_index=True)
    failed = [x for x in locale_results if x["status"] in ("failed", "partial", "page_limit_reached")]
    if failed:
        st.warning(f"{len(failed)} locale(s) failed, were partial, or reached the 50-page cap. Review the status and error columns before presenting the audit.")
    elif any(x["status"] == "cutoff_reached" for x in locale_results):
        st.success("The 60-day boundary was reached in one or more streams. Those streams stopped as intended.")
    else:
        st.success("All selected streams completed or exhausted their available source reviews without a reported error.")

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
st.markdown("---")
st.markdown('<small>Brandfury · <a href="https://brandfurysolutions.blogspot.com/">Website</a> · <a href="mailto:Brandfury.agency@outlook.com">Brandfury.agency@outlook.com</a> · <a href="https://wa.me/351928305852">WhatsApp +351 928 305 852</a></small>', unsafe_allow_html=True)
st.caption("Brandfury Review Intelligence · Temporary in-session audit · No permanent review database")
