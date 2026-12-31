"""
AgriSmart - Feature Upgrade 12, Phase 2: Mandi Market Comparison & Historical Analytics Tests
Covers:
- Authentication (401) & parameter / date-range validation (400) across Phase 2 endpoints
- Multi-market comparison: highest, lowest, absolute & % spread, arrival-date mismatch warnings, neutral non-predictive disclaimer
- Strict unit compatibility (rejects arithmetic comparisons when units mix e.g. INR/Quintal vs INR/Kg)
- Strict variety compatibility (blocks apples-to-oranges arithmetic when multiple varieties mix without filter)
- Historical price tracking across 7d, 30d, 90d/3m, all & custom date range + pagination + empty states
- Price trend series (actual recorded dates only, zero fabricated missing-date points)
- Analytics formulas: high, low, avg, latest, previous diff, % change & period notes
- Market-wise summaries
"""

from datetime import date, timedelta
import unittest

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.market_price_provider import upsert_market_records


class TestMarketPricesPhase2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = flask_app.test_client()
        cls.farmer1_id = 1
        cls.farmer2_id = 11
        cls.token1 = create_access_token(cls.farmer1_id)
        cls.token2 = create_access_token(cls.farmer2_id)
        cls.headers1 = {"Authorization": f"Bearer {cls.token1}", "Content-Type": "application/json"}
        cls.headers2 = {"Authorization": f"Bearer {cls.token2}", "Content-Type": "application/json"}

    def setUp(self):
        self._cleanup()

    def tearDown(self):
        self._cleanup()

    def _cleanup(self):
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM market_price_records WHERE market_name LIKE 'P2Market_%' OR source = 'P2_Mock_Source'")
        conn.commit()
        cur.close()
        conn.close()

    def _seed_onion_series(self):
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        d0 = date.today()
        d_2 = (d0 - timedelta(days=2)).strftime("%Y-%m-%d")
        d_5 = (d0 - timedelta(days=5)).strftime("%Y-%m-%d")
        d_20 = (d0 - timedelta(days=20)).strftime("%Y-%m-%d")
        d_65 = (d0 - timedelta(days=65)).strftime("%Y-%m-%d")
        rows = [
            # Lasalgaon (Red, INR/Quintal): 1500 -> 1800 -> 2000 (+200 / +11.11% vs d_2)
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "P2Market_Lasalgaon",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "minimum_price": 1200.0,
                "maximum_price": 1900.0,
                "modal_price": 1500.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_20,
                "source": "P2_Mock_Source",
            },
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "P2Market_Lasalgaon",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "minimum_price": 1400.0,
                "maximum_price": 2100.0,
                "modal_price": 1800.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_2,
                "source": "P2_Mock_Source",
            },
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "P2Market_Lasalgaon",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "minimum_price": 1600.0,
                "maximum_price": 2400.0,
                "modal_price": 2000.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d0.strftime("%Y-%m-%d"),
                "source": "P2_Mock_Source",
            },
            # Pune (Red, INR/Quintal) arriving d_5 -> differs from d0 (mismatch detection)
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "P2Market_Pune",
                "district": "Pune",
                "state": "Maharashtra",
                "variety": "Red",
                "minimum_price": 1300.0,
                "maximum_price": 1950.0,
                "modal_price": 1600.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_5,
                "source": "P2_Mock_Source",
            },
            # Old 65-day record outside 30d window, inside 90d
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "P2Market_Lasalgaon",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "minimum_price": 1000.0,
                "maximum_price": 1500.0,
                "modal_price": 1200.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_65,
                "source": "P2_Mock_Source",
            },
        ]
        upsert_market_records(conn, cur, rows)
        cur.close()
        conn.close()
        return d0.strftime("%Y-%m-%d"), d_2, d_5, d_20, d_65

    def test_01_authentication_and_date_validation(self):
        """Phase 2 endpoints require JWT auth (401) and validate inputs cleanly (400)."""
        for url in [
            "/api/market/compare?commodity=Onion",
            "/api/market/history?commodity=Onion",
            "/api/market/trends?commodity=Onion",
            "/api/market/analytics?commodity=Onion",
            "/api/market/market-summaries?commodity=Onion",
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 401, f"{url} must require JWT auth")

        for bad_url in [
            "/api/market/compare",
            "/api/market/compare?commodity=all",
            "/api/market/compare?commodity=Onion&date=2026-99-99",
            "/api/market/history?period=bogus",
            "/api/market/history?period=custom",
            "/api/market/history?period=custom&start_date=2026-12-20&end_date=2026-12-10",
            "/api/market/trends?period=custom&start_date=bad&end_date=2026-12-10",
            "/api/market/history?page=0",
            "/api/market/history?per_page=150",
        ]:
            r = self.client.get(bad_url, headers=self.headers1)
            self.assertEqual(r.status_code, 400, f"Expected 400 for {bad_url}")

    def test_02_empty_states_never_fabricate_history_or_comparisons(self):
        """Missing historical or comparison data returns empty structured results with zero synthetic rows."""
        r_cmp = self.client.get("/api/market/compare?commodity=NonExistentCropXYZ", headers=self.headers1)
        self.assertEqual(r_cmp.status_code, 200)
        d_cmp = r_cmp.get_json()
        self.assertFalse(d_cmp["has_data"])
        self.assertFalse(d_cmp["comparable"])
        self.assertEqual(d_cmp["markets"], [])
        self.assertIsNone(d_cmp["comparison_summary"])

        r_hist = self.client.get("/api/market/history?commodity=NonExistentCropXYZ&period=30d", headers=self.headers1)
        self.assertEqual(r_hist.status_code, 200)
        d_hist = r_hist.get_json()
        self.assertFalse(d_hist["has_data"])
        self.assertEqual(d_hist["history"], [])

        r_an = self.client.get("/api/market/analytics?commodity=NonExistentCropXYZ&period=30d", headers=self.headers1)
        self.assertEqual(r_an.status_code, 200)
        self.assertFalse(r_an.get_json()["has_data"])
        self.assertIsNone(r_an.get_json()["analytics"])

    def test_03_multi_market_comparison_spread_percentage_and_date_mismatch(self):
        """Compare Red Onion across Lasalgaon & Pune; verify highest/lowest/diff/% diff & date mismatch warning."""
        d0, _, d_5, _, _ = self._seed_onion_series()
        r = self.client.get(
            "/api/market/compare?commodity=Onion&variety=Red&unit=INR/Quintal&markets=P2Market_Lasalgaon,P2Market_Pune",
            headers=self.headers1,
        )
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["comparable"])
        self.assertTrue(data["has_date_mismatch"])
        self.assertEqual(data["date_span_days"], 5)
        self.assertEqual(data["arrival_dates"], [d_5, d0])

        summary = data["comparison_summary"]
        self.assertEqual(summary["highest_market"]["market_name"], "P2Market_Lasalgaon")
        self.assertEqual(summary["highest_market"]["modal_price"], 2000.0)
        self.assertEqual(summary["lowest_market"]["market_name"], "P2Market_Pune")
        self.assertEqual(summary["lowest_market"]["modal_price"], 1600.0)
        self.assertEqual(summary["price_difference"], 400.0)
        self.assertEqual(summary["percentage_difference"], 25.0)  # (2000 - 1600) / 1600 * 100
        self.assertIn("not a recommendation", data["disclaimer"].lower())

    def test_04_incompatible_units_and_varieties_never_compared(self):
        """Reject numeric differential calculations across mixed price units or mixed varieties."""
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        d0 = date.today().strftime("%Y-%m-%d")
        upsert_market_records(conn, cur, [
            {
                "commodity_name": "P2MixedCrop",
                "market_name": "P2Market_A",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "modal_price": 2000.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d0,
                "source": "P2_Mock_Source",
            },
            {
                "commodity_name": "P2MixedCrop",
                "market_name": "P2Market_B",
                "district": "Pune",
                "state": "Maharashtra",
                "variety": "Red",
                "modal_price": 25.0,
                "price_unit": "INR/Kg",
                "arrival_date": d0,
                "source": "P2_Mock_Source",
            },
            {
                "commodity_name": "P2MixedVarietyCrop",
                "market_name": "P2Market_C",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "White",
                "modal_price": 2100.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d0,
                "source": "P2_Mock_Source",
            },
            {
                "commodity_name": "P2MixedVarietyCrop",
                "market_name": "P2Market_D",
                "district": "Pune",
                "state": "Maharashtra",
                "variety": "Red",
                "modal_price": 2400.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d0,
                "source": "P2_Mock_Source",
            },
        ])
        cur.close()
        conn.close()

        # Mixed units must NOT calculate spread or average
        r_units = self.client.get("/api/market/compare?commodity=P2MixedCrop", headers=self.headers1).get_json()
        self.assertFalse(r_units["comparable"])
        self.assertEqual(r_units["incompatibility_reason"], "incompatible_units")
        self.assertIsNone(r_units["comparison_summary"])

        r_an_units = self.client.get("/api/market/analytics?commodity=P2MixedCrop&period=30d", headers=self.headers1).get_json()
        self.assertFalse(r_an_units["unit_compatible"])
        self.assertIsNone(r_an_units["analytics"])
        self.assertEqual(r_an_units["trend_series"], [])

        # Narrowing to 1 unit makes analytics compatible cleanly
        r_an_fixed = self.client.get(
            "/api/market/analytics?commodity=P2MixedCrop&unit=INR/Quintal&period=30d",
            headers=self.headers1,
        ).get_json()
        self.assertTrue(r_an_fixed["unit_compatible"])
        self.assertEqual(r_an_fixed["analytics"]["latest_modal_price"], 2000.0)

        # Mixed varieties must NOT calculate spread unless variety selected
        r_var = self.client.get("/api/market/compare?commodity=P2MixedVarietyCrop", headers=self.headers1).get_json()
        self.assertFalse(r_var["comparable"])
        self.assertEqual(r_var["incompatibility_reason"], "incompatible_varieties")
        self.assertEqual(set(r_var["available_varieties"]), {"Red", "White"})

    def test_05_historical_filtering_trends_analytics_and_market_summaries(self):
        """Verify 7d/30d/90d/custom windows, real-date-only trend points, averages, % change & summaries."""
        d0, d_2, d_5, d_20, d_65 = self._seed_onion_series()

        # 7d window on Lasalgaon only includes d_2 (1800) & d0 (2000) -> avg=1900, diff=+200, pct=+11.11%
        r_7d = self.client.get(
            "/api/market/analytics?commodity=Onion&market=P2Market_Lasalgaon&period=7d",
            headers=self.headers1,
        ).get_json()
        self.assertTrue(r_7d["unit_compatible"])
        an = r_7d["analytics"]
        self.assertEqual(an["records_analyzed"], 2)
        self.assertEqual(an["highest_modal_price"], 2000.0)
        self.assertEqual(an["lowest_modal_price"], 1800.0)
        self.assertEqual(an["average_modal_price"], 1900.0)
        self.assertEqual(an["latest_modal_price"], 2000.0)
        self.assertEqual(an["previous_modal_price"], 1800.0)
        self.assertEqual(an["price_change"], 200.0)
        self.assertEqual(an["percentage_change"], 11.11)
        self.assertEqual(an["comparison_period_note"], f"{d_2} vs {d0}")
        self.assertIn("do not predict or guarantee future", r_7d["disclaimer"].lower())

        # Trend points must contain ONLY recorded dates (2 points for Lasalgaon 7d, no fabricated empty days)
        r_tr = self.client.get(
            "/api/market/trends?commodity=Onion&market=P2Market_Lasalgaon&period=7d",
            headers=self.headers1,
        ).get_json()
        self.assertEqual([pt["date"] for pt in r_tr["trend_series"]], [d_2, d0])

        # 30d history across both markets should include 4 records (d0, d_2, d_5, d_20), excluding d_65
        r_30d = self.client.get(
            "/api/market/history?commodity=Onion&variety=Red&period=30d&page=1&per_page=2",
            headers=self.headers1,
        ).get_json()
        self.assertEqual(r_30d["pagination"]["total_items"], 4)
        self.assertEqual(r_30d["pagination"]["total_pages"], 2)
        self.assertEqual(len(r_30d["history"]), 2)

        # 90d period includes d_65 too (total 5)
        r_90d = self.client.get(
            "/api/market/history?commodity=Onion&variety=Red&period=90d",
            headers=self.headers1,
        ).get_json()
        self.assertEqual(r_90d["pagination"]["total_items"], 5)

        # Custom date range exact inclusive filter
        r_cust = self.client.get(
            f"/api/market/history?commodity=Onion&variety=Red&period=custom&start_date={d_5}&end_date={d_2}",
            headers=self.headers1,
        ).get_json()
        self.assertEqual(r_cust["pagination"]["total_items"], 2)

        # Market-wise summaries across 30d
        r_ms = self.client.get(
            "/api/market/market-summaries?commodity=Onion&variety=Red&period=30d",
            headers=self.headers1,
        ).get_json()
        ms_map = {m["market_name"]: m for m in r_ms["market_summaries"]}
        self.assertIn("P2Market_Lasalgaon", ms_map)
        self.assertIn("P2Market_Pune", ms_map)
        self.assertEqual(ms_map["P2Market_Lasalgaon"]["entries_count"], 3)
        self.assertEqual(ms_map["P2Market_Lasalgaon"]["avg_modal_price"], round((1500 + 1800 + 2000) / 3, 2))
        self.assertEqual(ms_map["P2Market_Pune"]["entries_count"], 1)


if __name__ == "__main__":
    unittest.main()
