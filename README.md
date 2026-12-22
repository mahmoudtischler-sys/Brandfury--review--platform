# Brandfury Review Intelligence

## Purpose

A temporary-session Google Play review audit tool for preparing client-facing Brandfury reports. It collects, deduplicates, analyses and exports a rolling 60-day review sample. It does not maintain a permanent review database or customer account archive.

## Supported languages and designated source markets

| Language | Code | Google Play source market |
|---|---|---|
| English | `en` | United States (`us`) |
| Spanish | `es` | Spain (`es`) |
| German | `de` | Germany (`de`) |
| Arabic | `ar` | Egypt (`eg`) |
| Portuguese | `pt` | Portugal (`pt`) |
| French | `fr` | France (`fr`) |

The six languages above are the only supported languages. Each is collected from its designated source market. Google Play review retrieval is market-dependent, so these are source-market samples, not worldwide language totals.

## Fixed collection rules

- Rolling 60-day review window, calculated at the start of each audit.
- Newest-first collection.
- Maximum 50 pages per selected language/source-market stream, requesting up to 100 reviews per page.
- Global deduplication by Google Play review ID across all selected streams.
- Successful streams are retained if another stream fails or is partial.
- Collection states are distinguished: completed, no in-window reviews, page limit reached, partial, or failed.
- Reaching the 50-page cap is disclosed as a coverage limitation, not labelled as a failed request.
- Collection status is shown once per source-market/language pair.

## Client report and exports

The branded PDF includes an executive summary, audit period and package details, review and reply KPIs, 1–5-star counts and shares, sentiment indicators, language/source-market performance, recurring themes, representative negative feedback, collection coverage, methodology limitations, and clickable Brandfury contact links. The Brandfury logo asset is included in `assets/`.

The Excel workbook contains an executive summary, individual review records, collection status, language/source-market performance, rating distribution, sentiment, and themes. CSV contains the individual review records.

## Run locally

1. Use Python 3.10 or newer.
2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Start the app:

   ```bash
   streamlit run app.py
   ```

4. Enter the Google Play package ID, choose one or more of the six supported languages (all six are selected by default), and start the audit.

## Session and performance behavior

- Review data and generated exports remain in Streamlit session memory only. Download them before refreshing or closing the session.
- Switching dashboard sections does not recollect reviews or change the dataset.
- PDF generation is performed once after collection and cached in session state. Downloading an existing PDF does not recollect reviews or regenerate it.
- Excel and CSV are prepared on request from the current in-memory audit.
- Collection is synchronous and may take time. Google Play throttling, pagination, availability, and locale behavior can affect duration and completeness.

## Validation boundary

The source is syntax-compiled and the PDF generator is tested with synthetic review data. A live Google Play collection and hosted Streamlit deployment have not been verified as part of this package.
