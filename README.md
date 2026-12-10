# GreenLoop — Community Waste Pickup & Recycling Operations

GreenLoop is now a server-rendered web application built with **Flask, HTML and CSS**. Streamlit has been removed from the application runtime. SQLite, Pandas, NumPy, the business-rule services, Excel utilities and tests are retained.

## Run locally

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. The first run creates `data/greenloop.db` and seeds the Green Valley demo community. Demo pickup tasks and collection activity are populated daily (including Sundays) from 1 Dec 2026 through 31 Dec 2027, so changing the dashboard date shows sample activity throughout that period. Existing collection logs and non-pending task outcomes are preserved when the calendar is backfilled.

Demo logins: `admin / admin123` (supervisor), `ravi / ravi123` (worker), `suresh / suresh123`, `lakshmi / lakshmi123`, `anil / anil123`, `meena / meena123`.

## Project structure

- `app.py` — Flask routes, authentication and page controllers
- `templates/` — HTML templates
- `static/style.css` — responsive application styling
- `db.py`, `seed.py` — SQLite schema and demo data
- `services.py` — business rules and reporting queries
- `excel_utils.py` — Excel templates, validation, import and export helpers
- `charts.py` — chart generation utilities
- `tests/` — service tests

## Notes

The new web shell includes login, role-aware navigation, dashboard KPIs, operational data views, common master-data creation forms, collection logging, missed-pickup history and report selection. The legacy Streamlit-specific widgets have been replaced by HTML forms and tables. The Excel page is a migration placeholder; the existing Excel helper module remains available for wiring into a dedicated upload/download flow.

Run tests with `python -m pytest -q tests`.
