-- =============================================================================
-- Automated Commercial Due Diligence (CDD) — SQLite Star Schema & Views
-- Demonstrates: Star Schema modeling, foreign keys, CTEs & Window Functions
-- =============================================================================

PRAGMA foreign_keys = ON;

DROP VIEW IF EXISTS v_product_family_performance;
DROP VIEW IF EXISTS v_customer_retention_cohorts;
DROP VIEW IF EXISTS v_segment_margin_bridge;
DROP VIEW IF EXISTS v_customer_concentration;
DROP VIEW IF EXISTS v_monthly_kpis;

DROP TABLE IF EXISTS fact_sales;
DROP TABLE IF EXISTS dim_product;
DROP TABLE IF EXISTS dim_customer;
DROP TABLE IF EXISTS dim_date;

-- -----------------------------------------------------------------------------
-- DIMENSION TABLES
-- -----------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_key     INTEGER PRIMARY KEY,         -- YYYYMMDD
    full_date    TEXT NOT NULL UNIQUE,        -- YYYY-MM-DD
    year         INTEGER NOT NULL,
    quarter      TEXT NOT NULL,               -- Q1..Q4
    year_quarter TEXT NOT NULL,               -- 2024-Q1
    month        INTEGER NOT NULL,
    year_month   TEXT NOT NULL,               -- 2024-01
    month_name   TEXT NOT NULL
);

CREATE TABLE dim_customer (
    customer_id   TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    segment       TEXT NOT NULL,
    country       TEXT NOT NULL,
    account_tier  TEXT NOT NULL,
    cohort_year   INTEGER NOT NULL
);

CREATE TABLE dim_product (
    product_id              TEXT PRIMARY KEY,
    product_name            TEXT NOT NULL,
    product_family          TEXT NOT NULL,
    is_recurring            INTEGER NOT NULL CHECK (is_recurring IN (0, 1)),
    standard_list_price_eur REAL NOT NULL,
    standard_unit_cost_eur  REAL NOT NULL
);

-- -----------------------------------------------------------------------------
-- FACT TABLE
-- -----------------------------------------------------------------------------
CREATE TABLE fact_sales (
    order_line_id       TEXT PRIMARY KEY,
    order_id            TEXT NOT NULL,
    date_key            INTEGER NOT NULL REFERENCES dim_date(date_key),
    customer_id         TEXT NOT NULL REFERENCES dim_customer(customer_id),
    product_id          TEXT NOT NULL REFERENCES dim_product(product_id),
    quantity            INTEGER NOT NULL CHECK (quantity > 0),
    unit_list_price_eur REAL NOT NULL,
    discount_pct        REAL NOT NULL,
    gross_revenue_eur   REAL NOT NULL,
    discount_amount_eur REAL NOT NULL,
    net_revenue_eur     REAL NOT NULL,
    cogs_eur            REAL NOT NULL,
    gross_profit_eur    REAL NOT NULL
);

CREATE INDEX idx_fact_sales_date_key    ON fact_sales(date_key);
CREATE INDEX idx_fact_sales_customer_id ON fact_sales(customer_id);
CREATE INDEX idx_fact_sales_product_id  ON fact_sales(product_id);

-- -----------------------------------------------------------------------------
-- ANALYTICAL VIEW 1: Monthly Revenue, Gross Margin %, Discount & YoY Growth
-- -----------------------------------------------------------------------------
CREATE VIEW v_monthly_kpis AS
WITH monthly AS (
    SELECT
        d.year_month,
        d.year,
        d.quarter,
        COUNT(DISTINCT f.order_id) AS orders_count,
        COUNT(*) AS order_lines,
        ROUND(SUM(f.gross_revenue_eur), 2) AS gross_revenue_eur,
        ROUND(SUM(f.discount_amount_eur), 2) AS discount_amount_eur,
        ROUND(SUM(f.net_revenue_eur), 2) AS net_revenue_eur,
        ROUND(SUM(f.cogs_eur), 2) AS cogs_eur,
        ROUND(SUM(f.gross_profit_eur), 2) AS gross_profit_eur,
        ROUND(SUM(CASE WHEN p.is_recurring = 1 THEN f.net_revenue_eur ELSE 0 END), 2) AS recurring_revenue_eur
    FROM fact_sales f
    JOIN dim_date d    ON f.date_key = d.date_key
    JOIN dim_product p ON f.product_id = p.product_id
    GROUP BY d.year_month, d.year, d.quarter
)
SELECT
    year_month,
    year,
    quarter,
    orders_count,
    order_lines,
    gross_revenue_eur,
    discount_amount_eur,
    net_revenue_eur,
    cogs_eur,
    gross_profit_eur,
    recurring_revenue_eur,
    ROUND(100.0 * gross_profit_eur / NULLIF(net_revenue_eur, 0), 2) AS gross_margin_pct,
    ROUND(100.0 * discount_amount_eur / NULLIF(gross_revenue_eur, 0), 2) AS avg_discount_pct,
    ROUND(100.0 * recurring_revenue_eur / NULLIF(net_revenue_eur, 0), 2) AS recurring_share_pct,
    LAG(net_revenue_eur, 12) OVER (ORDER BY year_month) AS prev_year_revenue_eur,
    ROUND(
        100.0 * (net_revenue_eur - LAG(net_revenue_eur, 12) OVER (ORDER BY year_month))
        / NULLIF(LAG(net_revenue_eur, 12) OVER (ORDER BY year_month), 0),
        2
    ) AS yoy_revenue_growth_pct,
    ROUND(
        AVG(net_revenue_eur) OVER (ORDER BY year_month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW),
        2
    ) AS rolling_3m_revenue_eur
FROM monthly
ORDER BY year_month;

-- -----------------------------------------------------------------------------
-- ANALYTICAL VIEW 2: Customer Concentration & Pareto Curve (Top 10 / Long Tail)
-- -----------------------------------------------------------------------------
CREATE VIEW v_customer_concentration AS
WITH cust_rev AS (
    SELECT
        c.customer_id,
        c.customer_name,
        c.segment,
        c.country,
        c.account_tier,
        COUNT(DISTINCT f.order_id) AS orders_count,
        ROUND(SUM(f.gross_revenue_eur), 2) AS gross_revenue_eur,
        ROUND(SUM(f.discount_amount_eur), 2) AS discount_amount_eur,
        ROUND(SUM(f.net_revenue_eur), 2) AS net_revenue_eur,
        ROUND(SUM(f.gross_profit_eur), 2) AS gross_profit_eur
    FROM fact_sales f
    JOIN dim_customer c ON f.customer_id = c.customer_id
    GROUP BY c.customer_id, c.customer_name, c.segment, c.country, c.account_tier
),
ranked AS (
    SELECT
        *,
        ROW_NUMBER() OVER (ORDER BY net_revenue_eur DESC, customer_id ASC) AS revenue_rank,
        SUM(net_revenue_eur) OVER () AS total_company_revenue_eur,
        SUM(net_revenue_eur) OVER (
            ORDER BY net_revenue_eur DESC, customer_id ASC
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_revenue_eur
    FROM cust_rev
)
SELECT
    revenue_rank,
    customer_id,
    customer_name,
    segment,
    country,
    account_tier,
    orders_count,
    net_revenue_eur,
    gross_profit_eur,
    ROUND(100.0 * gross_profit_eur / NULLIF(net_revenue_eur, 0), 2) AS gross_margin_pct,
    ROUND(100.0 * discount_amount_eur / NULLIF(gross_revenue_eur, 0), 2) AS avg_discount_pct,
    ROUND(100.0 * net_revenue_eur / NULLIF(total_company_revenue_eur, 0), 2) AS revenue_share_pct,
    ROUND(100.0 * cumulative_revenue_eur / NULLIF(total_company_revenue_eur, 0), 2) AS cumulative_revenue_share_pct,
    CASE
        WHEN revenue_rank <= 10 THEN 'Top 10'
        WHEN revenue_rank <= 25 THEN 'Top 11-25'
        ELSE 'Long Tail'
    END AS pareto_bucket
FROM ranked
ORDER BY revenue_rank;

-- -----------------------------------------------------------------------------
-- ANALYTICAL VIEW 3: Price / Volume / Discount & Margin Bridge by Segment
-- -----------------------------------------------------------------------------
CREATE VIEW v_segment_margin_bridge AS
WITH seg_year AS (
    SELECT
        c.segment,
        d.year,
        SUM(f.quantity) AS units_sold,
        ROUND(SUM(f.gross_revenue_eur), 2) AS gross_revenue_eur,
        ROUND(SUM(f.discount_amount_eur), 2) AS discount_amount_eur,
        ROUND(SUM(f.net_revenue_eur), 2) AS net_revenue_eur,
        ROUND(SUM(f.cogs_eur), 2) AS cogs_eur,
        ROUND(SUM(f.gross_profit_eur), 2) AS gross_profit_eur
    FROM fact_sales f
    JOIN dim_customer c ON f.customer_id = c.customer_id
    JOIN dim_date d     ON f.date_key = d.date_key
    GROUP BY c.segment, d.year
),
metrics AS (
    SELECT
        *,
        ROUND(gross_revenue_eur / NULLIF(units_sold, 0), 2) AS avg_list_price_eur,
        ROUND(net_revenue_eur / NULLIF(units_sold, 0), 2) AS avg_realized_price_eur,
        ROUND(100.0 * discount_amount_eur / NULLIF(gross_revenue_eur, 0), 2) AS weighted_discount_pct,
        ROUND(100.0 * gross_profit_eur / NULLIF(net_revenue_eur, 0), 2) AS gross_margin_pct
    FROM seg_year
)
SELECT
    segment,
    year,
    units_sold,
    gross_revenue_eur,
    net_revenue_eur,
    cogs_eur,
    gross_profit_eur,
    avg_list_price_eur,
    avg_realized_price_eur,
    weighted_discount_pct,
    gross_margin_pct,
    LAG(gross_margin_pct) OVER (PARTITION BY segment ORDER BY year) AS prev_year_margin_pct,
    ROUND(
        (gross_margin_pct - LAG(gross_margin_pct) OVER (PARTITION BY segment ORDER BY year)) * 100.0,
        0
    ) AS margin_bps_change,
    ROUND(
        weighted_discount_pct - LAG(weighted_discount_pct) OVER (PARTITION BY segment ORDER BY year),
        2
    ) AS discount_pts_change,
    ROUND(
        100.0 * (net_revenue_eur - LAG(net_revenue_eur) OVER (PARTITION BY segment ORDER BY year))
        / NULLIF(LAG(net_revenue_eur) OVER (PARTITION BY segment ORDER BY year), 0),
        2
    ) AS yoy_revenue_growth_pct
FROM metrics
ORDER BY segment, year;

-- -----------------------------------------------------------------------------
-- ANALYTICAL VIEW 4: Customer Retention, Churn & NRR by Country
-- -----------------------------------------------------------------------------
CREATE VIEW v_customer_retention_cohorts AS
WITH cust_year AS (
    SELECT
        c.country,
        f.customer_id,
        d.year AS activity_year,
        ROUND(SUM(f.net_revenue_eur), 2) AS rev_eur
    FROM fact_sales f
    JOIN dim_customer c ON f.customer_id = c.customer_id
    JOIN dim_date d     ON f.date_key = d.date_key
    GROUP BY c.country, f.customer_id, d.year
)
SELECT
    prev.country,
    prev.activity_year + 1 AS activity_year,
    COUNT(DISTINCT prev.customer_id) AS prior_year_customers,
    COUNT(DISTINCT curr.customer_id) AS retained_customers,
    ROUND(100.0 * COUNT(DISTINCT curr.customer_id) / NULLIF(COUNT(DISTINCT prev.customer_id), 0), 2) AS customer_retention_pct,
    ROUND(100.0 * (1.0 - (1.0 * COUNT(DISTINCT curr.customer_id) / NULLIF(COUNT(DISTINCT prev.customer_id), 0))), 2) AS customer_churn_pct,
    ROUND(SUM(prev.rev_eur), 2) AS prior_year_revenue_eur,
    ROUND(SUM(COALESCE(curr.rev_eur, 0)), 2) AS retained_customer_revenue_eur,
    ROUND(100.0 * SUM(COALESCE(curr.rev_eur, 0)) / NULLIF(SUM(prev.rev_eur), 0), 2) AS net_revenue_retention_pct
FROM cust_year prev
LEFT JOIN cust_year curr
    ON  prev.customer_id = curr.customer_id
    AND prev.activity_year + 1 = curr.activity_year
WHERE prev.activity_year < (SELECT MAX(activity_year) FROM cust_year)
GROUP BY prev.country, prev.activity_year
ORDER BY prev.activity_year + 1, customer_churn_pct DESC;

-- -----------------------------------------------------------------------------
-- ANALYTICAL VIEW 5: Product Family Mix, Recurring Share & Growth
-- -----------------------------------------------------------------------------
CREATE VIEW v_product_family_performance AS
WITH prod_year AS (
    SELECT
        p.product_family,
        p.is_recurring,
        d.year,
        SUM(f.quantity) AS units_sold,
        ROUND(SUM(f.net_revenue_eur), 2) AS net_revenue_eur,
        ROUND(SUM(f.gross_profit_eur), 2) AS gross_profit_eur
    FROM fact_sales f
    JOIN dim_product p ON f.product_id = p.product_id
    JOIN dim_date d    ON f.date_key = d.date_key
    GROUP BY p.product_family, p.is_recurring, d.year
)
SELECT
    product_family,
    is_recurring,
    year,
    units_sold,
    net_revenue_eur,
    gross_profit_eur,
    ROUND(100.0 * gross_profit_eur / NULLIF(net_revenue_eur, 0), 2) AS gross_margin_pct,
    ROUND(100.0 * net_revenue_eur / NULLIF(SUM(net_revenue_eur) OVER (PARTITION BY year), 0), 2) AS revenue_share_pct,
    ROUND(
        100.0 * (net_revenue_eur - LAG(net_revenue_eur) OVER (PARTITION BY product_family ORDER BY year))
        / NULLIF(LAG(net_revenue_eur) OVER (PARTITION BY product_family ORDER BY year), 0),
        2
    ) AS yoy_revenue_growth_pct
FROM prod_year
ORDER BY year, net_revenue_eur DESC;
