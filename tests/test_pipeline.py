import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ai_insights import (
    VALID_SQL_VIEWS,
    generate_insights,
    query_analytical_snapshots,
    verify_view_citations,
    write_insight_outputs,
)
from generate_data import generate_erp_dataset
from sql_pipeline import build_star_schema, export_powerbi_tables

BASE_DIR = Path(__file__).resolve().parent.parent
SCHEMA_SQL = BASE_DIR / "schema.sql"


class TestCommercialDDPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.raw_csv = self.tmp_dir / "raw.csv"
        self.db_path = self.tmp_dir / "cdd.db"
        self.out_dir = self.tmp_dir / "output"
        self.pbi_dir = self.tmp_dir / "powerbi_data"

        self.gen_stats = generate_erp_dataset(self.raw_csv, num_rows=3500, seed=42)
        self.rec_stats = build_star_schema(self.raw_csv, self.db_path, SCHEMA_SQL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_star_schema_reconciles_row_counts_and_zero_revenue_delta(self) -> None:
        self.assertTrue(self.rec_stats["reconciled"])
        self.assertEqual(self.rec_stats["row_delta"], 0)
        self.assertAlmostEqual(self.rec_stats["revenue_delta_eur"], 0.0, places=2)
        self.assertAlmostEqual(self.rec_stats["gross_profit_delta_eur"], 0.0, places=2)
        self.assertGreater(self.rec_stats["dirty_values_cleaned"], 50)

        conn = sqlite3.connect(str(self.db_path))
        try:
            date_cnt = conn.execute("SELECT COUNT(*) FROM dim_date").fetchone()[0]
            # 2024 is leap year (366) + 2025 (365) + 2026 (365) = 1096 continuous days
            self.assertEqual(date_cnt, 1096)
            countries = {r[0] for r in conn.execute("SELECT DISTINCT country FROM dim_customer").fetchall()}
            self.assertEqual(countries, {"Sweden", "Germany", "Norway", "Finland", "Denmark"})
        finally:
            conn.close()

    def test_sql_views_expose_three_commercial_dd_anomalies(self) -> None:
        snapshots = query_analytical_snapshots(self.db_path)

        # Anomaly 1: Enterprise Automotive margin erosion driven by discounting
        worst = snapshots["worst_margin_segment"]
        self.assertIsNotNone(worst)
        self.assertEqual(worst["segment"], "Enterprise Automotive")
        self.assertLess(worst["margin_delta_bps"], -300.0)
        self.assertGreater(worst["discount_delta_pts"], 5.0)

        # Anomaly 2: Recurring SaaS & Calibration is fastest-growing family with high margin
        top_fam = snapshots["top_growth_family"]
        self.assertIsNotNone(top_fam)
        self.assertEqual(top_fam["product_family"], "Recurring SaaS & Calibration")
        self.assertGreater(top_fam["total_growth_pct"], 50.0)
        self.assertGreater(top_fam["end_margin_pct"], 65.0)

        # Anomaly 3: Finland experiences elevated churn vs other countries
        worst_churn = snapshots["worst_churn_country"]
        self.assertIsNotNone(worst_churn)
        self.assertEqual(worst_churn["country"], "Finland")
        self.assertGreater(worst_churn["customer_churn_pct"], snapshots["avg_other_churn_pct"])

    def test_ai_insights_citation_gate_and_powerbi_assets(self) -> None:
        # Citation verifier rejects hallucinated SQL view names
        bad = verify_view_citations("Claimed margin drop [View: v_fake_table].")
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["invalid_views"], ["v_fake_table"])

        # End-to-end insight generation & export (deterministic offline mode)
        snapshots = query_analytical_snapshots(self.db_path)
        insights, engine = generate_insights(snapshots, api_key="")
        self.assertIn("deterministic", engine)
        self.assertEqual(len(insights), 5)
        for it in insights:
            self.assertIn(it["source_view"], VALID_SQL_VIEWS)
            chk = verify_view_citations(it["finding"])
            self.assertTrue(chk["passed"], f"Citation failed for {it['insight_id']}: {chk}")

        exported_csvs = export_powerbi_tables(self.db_path, self.pbi_dir)
        self.assertEqual(len(exported_csvs), 9)
        paths = write_insight_outputs(insights, snapshots, engine, self.out_dir, self.pbi_dir)
        for p in paths.values():
            self.assertTrue(p.exists())
        self.assertIn("Enterprise Automotive", paths["preview_dashboard_html"].read_text(encoding="utf-8"))

        # Validate Power BI theme JSON parses cleanly
        theme_path = BASE_DIR / "powerbi" / "nordic_consulting_theme.json"
        theme_data = json.loads(theme_path.read_text(encoding="utf-8"))
        self.assertIn("dataColors", theme_data)
        self.assertEqual(theme_data["dataColors"][0], "#0F2537")


if __name__ == "__main__":
    unittest.main()
