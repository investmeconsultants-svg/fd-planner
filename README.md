# Sri Lanka FD planner (online)

- `docs/index.html` is the page everyone opens (served by GitHub Pages).
- `update_rates.py` reads the bank pages and writes `docs/rates.json`.
- The workflow (create it as `.github/workflows/update-rates.yml`, content in `update-rates.yml`) runs the reader every hour.
- Bank addresses live in `banks.json`. If a bank shows "-", open `docs/debug_rows.txt` on the site and send it to Claude.
