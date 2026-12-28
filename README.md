# CWCCC accounts reporting

Password-protected Streamlit app that reports on the financial data in the private
repository <https://github.com/Chappel-and-Wakes-Colne-Cricket-Club/accounts>.

**Open the app:** <https://cwccc-accounts-report.streamlit.app/>

<img src="images/qr_code.png" alt="QR code linking to https://cwccc-accounts-report.streamlit.app/" width="200">

## Run

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -r requirements.txt
.venv/bin/streamlit run app.py
```

## Secrets

`.streamlit/secrets.toml` (never commit it) holds:

| key             | use                                                      |
|-----------------|----------------------------------------------------------|
| `github_pat`    | read-only token used to fetch the accounts repo          |
| `user_password` | password users enter to open the app                     |
| `github_repo`   | optional, defaults to `Chappel-and-Wakes-Colne-Cricket-Club/accounts` |
| `github_branch` | optional, defaults to the repo's default branch          |

On Streamlit Community Cloud, paste the same keys into the app's Secrets settings.

## Data updates

Data is fetched from `github_branch` (or the repo's default branch if it isn't set) through the GitHub API and cached for an
hour. **Refresh data from GitHub** in the sidebar fetches the latest commit straight away.
The sidebar shows which commit is loaded.

## Tabs

- **Overview**: headline figures for the latest year against the year before, plus this season's takings.
- **Income & expenditure**: the full account with year-on-year change, charts by line, bar trading note.
- **Balance sheet**: balance sheet, asset mix, fixed assets note.
- **Weekly takings**: PayPal/Zettle weekly totals, with filters by date and category, a season-on-season cumulative chart and the `totals_YYYY.csv` figures.
- **Online payments**: Stripe's balance export (`stripe/unified_payments.csv`) by year, programme and month: gross, refunds, fees, net and payouts to the bank.
- **Files**: browse or download any file in the repo, including new CSVs (e.g. banking, stripe).

New year columns (e.g. `2026`) in the annual summary CSVs are picked up automatically.

## Licence

MIT – see [LICENSE](LICENSE).
