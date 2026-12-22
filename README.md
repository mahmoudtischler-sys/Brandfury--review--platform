# Brandfury Review Intelligence

## Language-first Google Play audit

This build collects one Google Play source-market stream per selected language:

| Language | Code | Source market |
|---|---|---|
| English | `en` | United States (`us`) |
| Spanish | `es` | Spain (`es`) |
| German | `de` | Germany (`de`) |
| Arabic | `ar` | Egypt (`eg`) |
| Portuguese | `pt` | Portugal (`pt`) |
| French | `fr` | France (`fr`) |

**Important methodology note:** Google Play review retrieval is market-dependent. These are samples from the designated source markets, not a worldwide census of everyone writing in each language. Reports label source markets explicitly and aggregate the principal comparison by language. Do not describe the results as global language totals.

## Fixed collection limits

- Rolling 60-day window.
- Newest-first collection.
- Maximum 50 review pages per selected language stream (up to 100 reviews requested per page).
- Only the six supported languages above.
- Duplicate review IDs are removed across streams.
- A failed or incomplete stream does not discard successful streams.

## Run locally

1. Install Python 3.10 or newer.
2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Start Streamlit:

   ```bash
   streamlit run app.py
   ```

4. Enter the Google Play package ID, select languages, and start the audit.

## Outputs and session behavior

- Executive overview, language performance, ratings, sentiment, negative feedback, themes, developer responses, and collection status.
- PDF, Excel, and CSV exports.
- Data and generated exports are held in Streamlit session memory only. Download the files before refreshing or closing the session.
- Collection uses synchronous requests. The app shows per-language progress, but the page remains occupied while collection runs. Google Play throttling or availability can affect duration and completeness.

## Validation

The Python file has been syntax-compiled. A live Google Play collection and hosted Streamlit deployment have not been verified as part of this build.
