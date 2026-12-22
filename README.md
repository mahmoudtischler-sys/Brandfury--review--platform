# Brandfury Review Intelligence

Client-ready Google Play review audit and reporting application built with Streamlit.

## What it does

- Collects public Google Play reviews within a rolling 60-day audit window.
- Supports exactly six languages: English (`en`), Spanish (`es`), German (`de`), Arabic (`ar`), Portuguese (`pt`), and French (`fr`).
- Uses one declared source market per language: US, Spain, Germany, Egypt, Portugal, and France respectively. German collection is Germany only.
- Requests reviews newest-first, with a maximum of 50 pages per selected language/source-market stream.
- Deduplicates reviews globally by review ID across streams.
- Preserves successful streams if another stream fails or is incomplete.
- Separates cutoff reached, source exhausted, no reviews, failed/partial collection, and page-limit conditions.
- Provides executive metrics, star-rating distribution, reply coverage, market/language performance, sentiment indicators, negative feedback, and recurring keyword themes.
- Exports a branded PDF audit, an Excel workbook, and CSV review data.

## Collection methodology and limitations

Google Play review retrieval is market-dependent. The six streams are samples from their named source markets, not a worldwide census of people writing in each language. The audit includes reviews dated within the 60 days preceding collection. A maximum of 50 page requests is allowed per stream. Google Play availability, pagination, throttling, and locale coverage may affect completeness. A missing recorded public developer reply does not establish that the company provided no private customer support. Sentiment is primarily inferred from star ratings; recurring themes are keyword-assisted indicators, not verified root-cause analysis.

## Repository files

- `App.py` — Streamlit application (capital A; keep this exact filename).
- `requirements.txt` — Python dependencies.
- `README.md` — setup and methodology.
- `brandfury-logo.png` — Brandfury logo used in the interface and PDF report.

## Run locally

1. Install Python 3.10 or newer.
2. Open a terminal in the project folder.
3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Start the application (note the capital A):

   ```bash
   streamlit run App.py
   ```

5. Enter a Google Play package ID, choose one or more of the six supported languages, and start the audit.

## Session and data handling

Audit data and prepared exports are held in Streamlit session memory only. The application does not create user accounts or a permanent review database. Download PDF, Excel, and CSV outputs before refreshing or closing the session. Changing sidebar navigation does not start a new collection. A new audit replaces the previous in-memory audit.

## Brandfury contact

- Website: https://brandfurysolutions.blogspot.com/
- Email: Brandfury.agency@outlook.com
- WhatsApp: +351 928 305 852
