# Power BI 2-Page Dashboard Blueprint (MBB / Nordic Consulting Style)

> **Locale tip for Swedish Windows:** All CSV files use dot (`.`) as decimal separator. In Power BI's **Power Query** (`Transformera data`), if decimal columns import as text, right-click the column header → **Ändra typ → Använd nationella inställningar → Decimaltal → Engelska (USA)**.

## 2-Minute Import Checklist
1. Open **Power BI Desktop** → **Start → Hämta data → Text/CSV** (*Get Data → Text/CSV*).
2. Load from `powerbi/data/`:
   - Star Schema: `fact_sales.csv`, `dim_date.csv`, `dim_customer.csv`, `dim_product.csv`
   - SQL Views & AI Insights: `v_segment_margin_bridge.csv`, `v_customer_concentration.csv`, `v_customer_retention_cohorts.csv`, `ai_insights.csv`
3. Open **Visa → Teman → Bläddra efter teman** (*View → Themes → Browse for themes*) → select `powerbi/nordic_consulting_theme.json`.
4. Create relationships in **Modellvyn** (`dim_*` → `fact_sales`) and add measures from `powerbi/DAX_measures.md`.

---

## Page 1: Executive Overview & AI Insights
- **Top bar (navy banner text box):** Title *"Commercial Due Diligence — Target Overview"* + **Dynamic Card** bound to `[Executive CDD Headline]`.
- **Top KPI Row (4 Cards):**
  1. `Net Revenue`
  2. `Revenue YoY %`
  3. `Gross Margin %`
  4. `Recurring Revenue Share %`
- **Left-Main (60% width):**
  - *Top:* **Clustered Column Chart** — Axis: `dim_date[year_month]`, Values: `[Net Revenue]`, Legend: `dim_product[product_family]`.
  - *Bottom:* **Matrix** — Rows: `dim_product[product_family]`, Values: `[Net Revenue]`, `[Revenue YoY %]`, `[Gross Margin %]`.
- **Right Panel (40% width):**
  - **Table Visual** from `ai_insights.csv` showing `severity`, `headline`, `so_what_recommendation`, and `source_view` (enable *Radbrytning* / Word Wrap on values!).
- **Top Slicers:** `dim_date[year]`, `dim_customer[country]`, `dim_customer[segment]`.

---

## Page 2: Margin Erosion, Discounting & Customer Concentration Deep Dive
- **Top Left (50%):** **Combo Chart** (`v_segment_margin_bridge`) — Axis: `segment`, Column: `weighted_discount_pct`, Line: `gross_margin_pct`, Legend/Small Multiples: `year`.
- **Top Right (50%):** **Table with Conditional Formatting** (`v_customer_retention_cohorts`) — `country`, `activity_year`, `prior_year_customers`, `retained_customers`, `customer_retention_pct`, `customer_churn_pct` (apply red background rule when `≥ 20%`).
- **Bottom Full Width:** **Pareto Chart** (`v_customer_concentration`, filter `revenue_rank ≤ 25`) — Column: `net_revenue_eur`, Line: `cumulative_revenue_share_pct` + KPI Card `[Top 10 Customer Share %]`.
