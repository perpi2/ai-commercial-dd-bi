from __future__ import annotations

import csv
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

_CANONICAL_LOOKUP: Dict[str, str] = {
    "sweden": "Sweden",
    "germany": "Germany",
    "norway": "Norway",
    "finland": "Finland",
    "denmark": "Denmark",
    "enterprise automotive": "Enterprise Automotive",
    "industrial manufacturing": "Industrial Manufacturing",
    "energy & infrastructure": "Energy & Infrastructure",
    "precision medtech": "Precision MedTech",
    "hardware systems": "Hardware Systems",
    "aftermarket spare parts": "Aftermarket Spare Parts",
    "recurring saas & calibration": "Recurring SaaS & Calibration",
}

_MONTH_NAMES = (
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

EXPORT_OBJECTS: Tuple[str, ...] = (
    "dim_date",
    "dim_customer",
    "dim_product",
    "fact_sales",
    "v_monthly_kpis",
    "v_customer_concentration",
    "v_segment_margin_bridge",
    "v_customer_retention_cohorts",
    "v_product_family_performance",
)


def clean_dimension_value(raw: str) -> str:
    """Normalize messy ERP whitespace/casing into canonical display labels."""
    s = " ".join((raw or "").strip().split())
    return _CANONICAL_LOOKUP.get(s.lower(), s)


def _generate_full_calendar(start_year: int = 2024, end_year: int = 2026) -> List[Tuple[Any, ...]]:
    """Generate an unbroken daily calendar dimension for Power BI DAX time intelligence."""
    cur = date(start_year, 1, 1)
    end = date(end_year, 12, 31)
    rows: List[Tuple[Any, ...]] = []
    while cur <= end:
        q = (cur.month - 1) // 3 + 1
        rows.append(
            (
                int(cur.strftime("%Y%m%d")),
                cur.isoformat(),
                cur.year,
                f"Q{q}",
                f"{cur.year}-Q{q}",
                cur.month,
                cur.strftime("%Y-%m"),
                _MONTH_NAMES[cur.month],
            )
        )
        cur += timedelta(days=1)
    return rows


def build_star_schema(
    raw_csv: Path,
    db_path: Path,
    schema_sql_path: Path,
) -> Dict[str, Any]:
    """Clean raw ERP CSV, build SQLite Star Schema + views, and verify exact reconciliation."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    customers: Dict[str, Tuple[Any, ...]] = {}
    products: Dict[str, Tuple[Any, ...]] = {}
    facts: List[Tuple[Any, ...]] = []
    dirty_values_cleaned = 0
    raw_net_rev = 0.0
    raw_gp = 0.0

    with raw_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_seg = row["segment"]
            raw_ctry = row["country"]
            clean_seg = clean_dimension_value(raw_seg)
            clean_ctry = clean_dimension_value(raw_ctry)
            if raw_seg != clean_seg:
                dirty_values_cleaned += 1
            if raw_ctry != clean_ctry:
                dirty_values_cleaned += 1

            cid = row["customer_id"].strip()
            if cid not in customers:
                customers[cid] = (
                    cid,
                    row["customer_name"].strip(),
                    clean_seg,
                    clean_ctry,
                    row["account_tier"].strip(),
                    int(row["cohort_year"]),
                )

            pid = row["product_id"].strip()
            if pid not in products:
                products[pid] = (
                    pid,
                    row["product_name"].strip(),
                    clean_dimension_value(row["product_family"]),
                    int(row["is_recurring"]),
                    float(row["unit_list_price_eur"]),
                    round(float(row["cogs_eur"]) / int(row["quantity"]), 2),
                )

            d_key = int(row["order_date"].strip().replace("-", ""))
            gross_rev = float(row["gross_revenue_eur"])
            disc_amt = float(row["discount_amount_eur"])
            net_rev = float(row["net_revenue_eur"])
            cogs = float(row["cogs_eur"])
            gp = float(row["gross_profit_eur"])

            raw_net_rev += net_rev
            raw_gp += gp

            facts.append(
                (
                    row["order_line_id"].strip(),
                    row["order_id"].strip(),
                    d_key,
                    cid,
                    pid,
                    int(row["quantity"]),
                    float(row["unit_list_price_eur"]),
                    float(row["discount_pct"]),
                    gross_rev,
                    disc_amt,
                    net_rev,
                    cogs,
                    gp,
                )
            )

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(schema_sql_path.read_text(encoding="utf-8"))
        conn.executemany(
            "INSERT INTO dim_date VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            _generate_full_calendar(2024, 2026),
        )
        conn.executemany(
            "INSERT INTO dim_customer VALUES (?, ?, ?, ?, ?, ?)",
            list(customers.values()),
        )
        conn.executemany(
            "INSERT INTO dim_product VALUES (?, ?, ?, ?, ?, ?)",
            list(products.values()),
        )
        conn.executemany(
            "INSERT INTO fact_sales VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            facts,
        )
        conn.commit()

        sql_rows, sql_net_rev, sql_gp = conn.execute(
            "SELECT COUNT(*), ROUND(SUM(net_revenue_eur), 2), ROUND(SUM(gross_profit_eur), 2) FROM fact_sales"
        ).fetchone()
    finally:
        conn.close()

    raw_rows = len(facts)
    raw_net_rev_r = round(raw_net_rev, 2)
    raw_gp_r = round(raw_gp, 2)
    row_delta = sql_rows - raw_rows
    rev_delta = round(float(sql_net_rev) - raw_net_rev_r, 2)
    gp_delta = round(float(sql_gp) - raw_gp_r, 2)

    return {
        "db_path": str(db_path),
        "raw_rows": raw_rows,
        "sql_rows": sql_rows,
        "row_delta": row_delta,
        "raw_net_revenue_eur": raw_net_rev_r,
        "sql_net_revenue_eur": float(sql_net_rev),
        "revenue_delta_eur": rev_delta,
        "raw_gross_profit_eur": raw_gp_r,
        "sql_gross_profit_eur": float(sql_gp),
        "gross_profit_delta_eur": gp_delta,
        "dirty_values_cleaned": dirty_values_cleaned,
        "customers_loaded": len(customers),
        "products_loaded": len(products),
        "reconciled": (row_delta == 0 and abs(rev_delta) <= 0.01 and abs(gp_delta) <= 0.01),
    }


def export_powerbi_tables(db_path: Path, powerbi_data_dir: Path) -> List[Path]:
    """Export all Star Schema tables and analytical SQL views to clean CSVs for Power BI Desktop."""
    powerbi_data_dir.mkdir(parents=True, exist_ok=True)
    exported: List[Path] = []
    conn = sqlite3.connect(str(db_path))
    try:
        for obj_name in EXPORT_OBJECTS:
            cur = conn.execute(f"SELECT * FROM {obj_name}")
            cols = [desc[0] for desc in cur.description]
            out_path = powerbi_data_dir / f"{obj_name}.csv"
            with out_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(cols)
                writer.writerows(cur.fetchall())
            exported.append(out_path)
    finally:
        conn.close()
    return exported
