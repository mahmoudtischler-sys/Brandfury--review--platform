# Brandfury Review Intelligence

A temporary, session-based Google Play review audit generator. It collects reviews for the latest 60 days, analyses the results, and exports PDF, Excel, and CSV reports.

## Fixed rules

- Rolling 60-day audit window.
- Exactly six supported languages: English (`en`), Spanish (`es`), German (`de`), Arabic (`ar`), Portuguese (`pt`), and French (`fr`).
- Maximum 50 review-page requests per country/language locale.
- Newest-first collection.
- No permanent database or audit archive.

## Files

- `app.py` — complete Streamlit application.
- `requirements.txt` — Python dependencies.

## Run locally

Python 3.10–3.12 is recommended.

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
streamlit run app.py
```

Open the local URL printed by Streamlit.

## Deploy to Streamlit Community Cloud

1. Create a new GitHub repository.
2. Upload `app.py`, `requirements.txt`, and this `README.md`.
3. Visit https://share.streamlit.io/ and connect the repository.
4. Select the repository, branch, and `app.py` as the main file.
5. Deploy.

No secrets or external API credentials are required for the Google Play collection workflow.

## Run an audit

1. Enter the Google Play package ID (for example, `com.example.app`).
2. Enter comma-separated two-letter country codes (for example, `us,de,fr`).
3. Select one or more of the six supported languages.
4. Select **Start audit**.
5. Wait for each locale's actual collection status to complete.
6. Use the left navigation to inspect the audit.
7. Open Export centre, generate the PDF, and download PDF, Excel, and CSV.

## Important limitations and accuracy notes

- Data is held in Streamlit session state only. Refreshing, closing the browser session, or a server restart can clear it. Download your files before leaving.
- Collection is synchronous within the Streamlit session. Progress is displayed as locale/page work completes, but the browser may not accept other interactions until the collection run finishes. The app intentionally uses conservative sequential locale collection to reduce throttling and duplicate work.
- Each page request asks Google Play for up to 100 reviews; the application makes no more than 50 page requests per locale. Actual returned page sizes and continuation behaviour are controlled by Google Play and `google-play-scraper`.
- Google Play may throttle requests, return incomplete locale data, or change its response behaviour. The app reports failed, partial, and page-limit outcomes rather than claiming complete coverage.
- Sentiment is primarily based on star rating (1–2 negative, 3 neutral, 4–5 positive). Theme classification is keyword-assisted and is not an AI model or verified root-cause analysis.
- Arabic text support in PDF output depends on the installed Unicode font and shaping packages. The application uses DejaVu Sans where available and applies Arabic shaping when the optional packages are available. Review the generated PDF before client delivery.
- A review page limit is a request cap, not a guarantee that exactly 5,000 reviews exist or can be retrieved for every locale.

## Testing checklist

Before client use, test with a small public package ID and one country/language first:
- Confirm the package ID and locale are valid.
- Confirm dates are within the rolling 60-day cutoff.
- Confirm navigation does not start collection again.
- Confirm partial market results remain available after another locale fails.
- Generate and open the PDF, especially Arabic and accented-language text.
- Download and open Excel and CSV.
- Test on the deployed Streamlit Community Cloud instance, not only locally.

This project has not been executed against live Google Play data in the generation environment. Perform the above validation before using reports commercially.
