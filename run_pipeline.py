from __future__ import annotations

import argparse
import time
from pathlib import Path

from ai_insights import (
    generate_insights,
    load_dotenv,
    query_analytical_snapshots,
    verify_view_citations,
    write_insight_outputs,
)
from generate_data import generate_erp_dataset
from sql_pipeline import build_star_schema, export_powerbi_tables


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    load_dotenv(base_dir / ".env")

    parser = argparse.ArgumentParser(
        description="Run the end-to-end Commercial Due Diligence pipeline (Raw ERP -> SQL Star Schema -> AI Insights -> Power BI)."
    )
    parser.add_argument("--rows", type=int, default=30000, help="Synthetic ERP order lines to generate (default: 30000)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible findings")
    args = parser.parse_args()

    t0 = time.perf_counter()
    raw_csv = base_dir / "data" / "raw_erp_orders.csv"
    db_path = base_dir / "data" / "cdd.db"
    schema_sql = base_dir / "schema.sql"
    output_dir = base_dir / "output"
    pbi_data_dir = base_dir / "powerbi" / "data"

    print("=== [1/4] Generating synthetic B2B ERP order lines ===")
    gen = generate_erp_dataset(raw_csv, num_rows=args.rows, seed=args.seed)
    print(
        f"  Generated {gen['rows_generated']:,} rows | {gen['customers_total']} customers | "
        f"Net Revenue: EUR {gen['total_net_revenue_eur']:,.2f}"
    )

    print("=== [2/4] Cleaning & loading SQLite Star Schema + CTE/Window views ===")
    rec = build_star_schema(raw_csv, db_path, schema_sql)
    print(
        f"  Rows: {rec['raw_rows']:,} -> {rec['sql_rows']:,} (delta={rec['row_delta']}) | "
        f"Revenue delta: EUR {rec['revenue_delta_eur']:+.2f} | "
        f"Dirty strings cleaned: {rec['dirty_values_cleaned']:,} | "
        f"Reconciled: {'PASS' if rec['reconciled'] else 'FAIL'}"
    )
    exported = export_powerbi_tables(db_path, pbi_data_dir)
    print(f"  Exported {len(exported)} Star Schema & view CSVs -> {pbi_data_dir}")

    print("=== [3/4] Running AI 'So What?' synthesis & SQL citation verification ===")
    snapshots = query_analytical_snapshots(db_path)
    insights, engine = generate_insights(snapshots)
    all_verified = all(
        verify_view_citations(it["finding"])["passed"] for it in insights
    )
    print(
        f"  Generated {len(insights)} insights | Engine: {engine} | "
        f"Citation Gate: {'PASS' if all_verified else 'FAIL'}"
    )

    print("=== [4/4] Writing executive outputs & Power BI insights feed ===")
    paths = write_insight_outputs(insights, snapshots, engine, output_dir, pbi_data_dir)
    elapsed = time.perf_counter() - t0
    print(f"\nPipeline finished in {elapsed:.2f}s:")
    for label, p in paths.items():
        print(f"  - {label}: {p}")


if __name__ == "__main__":
    main()
