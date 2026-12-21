# Automated Commercial Due Diligence Pipeline (`ai-commercial-dd-bi`)

An end-to-end **SQL → AI → Power BI** portfolio project demonstrating how modern strategy & M&A teams turn messy B2B ERP/CRM order data into a reconciled Star Schema, verified executive `"So What?"` insights, and an executive Power BI dashboard.

## Power BI & Automated HTML Dashboard Previews

### Power BI Executive Overview (Custom Nordic Consulting Theme + DAX)
![Power BI Executive Overview](docs/powerbi_executive_overview.png)

### Automated HTML Preview — Margin Bridge, Retention Cohorts & Top 10 Pareto
![Margin Bridge, Pareto and Churn](docs/html_margin_pareto_churn.png)

## Architecture
```text
+-----------------------+     +----------------------------+     +----------------------------+
|  generate_data.py     | --> |  sql_pipeline.py           | --> |  ai_insights.py            |
|  30,000 ERP order     |     |  SQLite Star Schema        |     |  Gemini REST API +         |
|  lines (2024–2026)    |     |  (dim_date/cust/prod +     |     |  deterministic fallback    |
|  + 3 hidden anomalies |     |   fact_sales, delta = 0.0) |     |  [View: v_*] citation gate |
+-----------------------+     |  5 CTE / Window SQL views  |     +-------------+--------------+
                              +-------------+--------------+                   |
                                            |                                  v
                                            v                    +----------------------------+
                              +----------------------------+     |  output/                   |
                              |  powerbi/                  |     |   - ai_insights.csv        |
                              |   - data/*.csv (9 tables)  |     |   - executive_summary.md   |
                              |   - nordic_consulting_     |     |   - preview_dashboard.html |
                              |     theme.json             |     +----------------------------+
                              |   - DAX_measures.md        |
                              |   - DASHBOARD_BLUEPRINT.md |
                              +----------------------------+
```

## Key Technical Highlights
- **Zero External Python Dependencies:** Built entirely on the Python 3.11+ standard library (`sqlite3`, `csv`, `json`, `urllib`, `unittest`).
- **True SQL Star Schema & Analytics (`schema.sql`):**
  - Unbroken 1,096-day `dim_date` calendar (2024–2026) so Power BI `SAMEPERIODLASTYEAR` works out of the box.
  - Cleans dirty ERP casing/whitespace (`"  sweden "` → `"Sweden"`) and asserts exact row-count, net revenue, and gross profit reconciliation (`Delta = 0.00 EUR`).
  - **5 Analytical Views** using CTEs (`WITH`) and Window Functions (`LAG`, `AVG() OVER`, `ROW_NUMBER`, cumulative `SUM() OVER`):
    1. `v_monthly_kpis` — Revenue, Gross Margin %, Discount %, Recurring Mix %, YoY % & 3M rolling average.
    2. `v_customer_concentration` — Rank, share %, cumulative Pareto %, and `Top 10 / Long Tail` buckets.
    3. `v_segment_margin_bridge` — Year-over-year discount escalation (`pp`) vs. Gross Margin erosion (`bps`).
    4. `v_customer_retention_cohorts` — Logo retention, churn %, and Net Revenue Retention (NRR %) by country.
    5. `v_product_family_performance` — Mix shift & YoY growth across Hardware, Aftermarket, and Recurring SaaS.
- **3 Injected Commercial DD Findings for the AI Agent to Uncover:**
  1. **Discount-driven Margin Erosion** in `Enterprise Automotive` (`~7.5%` → `~20.5%+` discounts compressing GM%).
  2. **High-Margin Recurring Growth Engine** in `Recurring SaaS & Calibration` (~78–80% gross margin, accelerating mix).
  3. **Elevated Regional Churn & Concentration** (`Finland` non-key accounts + Top 10 key-account Pareto share).
- **Verified AI Synthesis:** Every generated bullet must cite a real SQL view (`[View: v_segment_margin_bridge]`); invalid citations trigger an automatic deterministic fallback.

## Quick Start
```powershell
python -m unittest discover -s tests -v
python run_pipeline.py
Start-Process .\output\preview_dashboard.html
```

*(Optional)* Copy `.env.example` to `.env` and add `GEMINI_API_KEY` to generate LLM-authored consulting insights via Gemini (`gemini-3.5-flash-lite`); without a key, the pipeline runs in deterministic SQL-grounded mode.

## Load into Power BI Desktop (< 2 Minutes)
1. **Get Data → Text/CSV** (`Hämta data → Text/CSV`) and import the CSVs from `powerbi/data/`.
2. **View → Themes → Browse for themes** (`Visa → Teman → Bläddra efter teman`) and select `powerbi/nordic_consulting_theme.json`.
3. Follow `powerbi/DASHBOARD_BLUEPRINT.md` and copy DAX formulas from `powerbi/DAX_measures.md`!
