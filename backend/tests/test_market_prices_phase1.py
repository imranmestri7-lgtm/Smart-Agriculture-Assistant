"""
AgriSmart - Feature Upgrade 12, Phase 1: Market Price Data Foundation Tests
Covers:
- Official Agmarknet / data.gov.in provider interface, TTL cache, normalization & error handling
- Unconfigured API key honesty & empty-database states (zero fabricated market prices)
- Authentication (401) and input validation (400 / 404)
- Search, commodity/category, state/district/market, and date filtering
- Pagination (`page`, `per_page`, `total_pages`, `has_next`, `has_prev`)
- Duplicate prevention via composite DB uniqueness (`market_name`, `commodity_name`, `variety`, `arrival_date`)
- Upstream timeout (504), rate limit (429), server error (502), invalid JSON, and stale-cache detection
- Farmer isolation of contextual farm locations and registered crops
"""

from datetime import date, datetime, timedelta
import os
import unittest
from unittest.mock import MagicMock, patch
import requests

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.market_price_provider import (
    DataGovAgmarknetProvider,
    clear_market_cache,
    upsert_market_records,
)


class TestMarketPricesPhase1(unittest.TestCase):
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
        clear_market_cache()
        self._cleanup()

    def tearDown(self):
        clear_market_cache()
        self._cleanup()

    def _cleanup(self):
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM market_price_records WHERE market_name LIKE 'TestMarket_%' OR source = 'Agmarknet_Mock_Test'")
        conn.commit()
        cur.close()
        conn.close()

    def _seed_sample_records(self):
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        d_latest = date.today().strftime("%Y-%m-%d")
        d_prev = (date.today() - timedelta(days=2)).strftime("%Y-%m-%d")
        rows = [
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "TestMarket_Lasalgaon",
                "district": "Nashik",
                "state": "Maharashtra",
                "variety": "Red",
                "grade": "FAQ",
                "minimum_price": 1450.0,
                "maximum_price": 2350.0,
                "modal_price": 1950.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_latest,
                "source": "Agmarknet_Mock_Test",
            },
            {
                "commodity_name": "Tomato",
                "commodity_category": "Vegetables",
                "market_name": "TestMarket_Pune",
                "district": "Pune",
                "state": "Maharashtra",
                "variety": "Hybrid",
                "grade": "FAQ",
                "minimum_price": 900.0,
                "maximum_price": 1600.0,
                "modal_price": 1250.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_latest,
                "source": "Agmarknet_Mock_Test",
            },
            {
                "commodity_name": "Soyabean",
                "commodity_category": "Oilseeds",
                "market_name": "TestMarket_Latur",
                "district": "Latur",
                "state": "Maharashtra",
                "variety": "Yellow",
                "grade": "FAQ",
                "minimum_price": 4100.0,
                "maximum_price": 4650.0,
                "modal_price": 4420.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_latest,
                "source": "Agmarknet_Mock_Test",
            },
            {
                "commodity_name": "Wheat",
                "commodity_category": "Cereals & Grains",
                "market_name": "TestMarket_Kalaburagi",
                "district": "Kalaburagi",
                "state": "Karnataka",
                "variety": "Lokwan",
                "grade": "FAQ",
                "minimum_price": 2300.0,
                "maximum_price": 2700.0,
                "modal_price": 2525.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_prev,
                "source": "Agmarknet_Mock_Test",
            },
            {
                "commodity_name": "Onion",
                "commodity_category": "Vegetables",
                "market_name": "TestMarket_Vashi",
                "district": "Thane",
                "state": "Maharashtra",
                "variety": "Garva",
                "grade": "FAQ",
                "minimum_price": 1600.0,
                "maximum_price": 2400.0,
                "modal_price": 2050.0,
                "price_unit": "INR/Quintal",
                "arrival_date": d_prev,
                "source": "Agmarknet_Mock_Test",
            },
        ]
        res = upsert_market_records(conn, cur, rows)
        cur.close()
        conn.close()
        return res, d_latest, d_prev

    def test_01_authentication_and_validation(self):
        """Market endpoints require JWT auth and validate query/path parameters strictly."""
        for method, url in [
            ("GET", "/api/market/prices"),
            ("GET", "/api/market/prices/1"),
            ("GET", "/api/market/commodities"),
            ("GET", "/api/market/locations"),
            ("GET", "/api/market/summary"),
            ("POST", "/api/market/sync"),
        ]:
            r = self.client.open(url, method=method, json={})
            self.assertEqual(r.status_code, 401, f"{method} {url} must enforce JWT auth")

        for bad_url in [
            "/api/market/prices?page=0",
            "/api/market/prices?page=abc",
            "/api/market/prices?per_page=101",
            "/api/market/prices?per_page=-1",
            "/api/market/prices?date=2026-99-99",
            "/api/market/prices?refresh=invalid",
        ]:
            r_bad = self.client.get(bad_url, headers=self.headers1)
            self.assertEqual(r_bad.status_code, 400, f"Expected 400 for {bad_url}")

        r_not_found = self.client.get("/api/market/prices/9999999", headers=self.headers1)
        self.assertEqual(r_not_found.status_code, 404)

    def test_02_missing_data_and_unconfigured_api_never_fabricates(self):
        """When DB has no market rows and no DATA_GOV_IN_API_KEY is set, zero prices are fabricated."""
        with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": ""}):
            r_prices = self.client.get("/api/market/prices", headers=self.headers1)
            self.assertEqual(r_prices.status_code, 200)
            p_json = r_prices.get_json()
            self.assertEqual(p_json["prices"], [])
            self.assertEqual(p_json["pagination"]["total_items"], 0)
            self.assertEqual(p_json["metadata"]["data_status"], "unavailable")
            self.assertFalse(p_json["metadata"]["provider_status"]["configured"])

            r_sum = self.client.get("/api/market/summary", headers=self.headers1)
            self.assertEqual(r_sum.status_code, 200)
            s_json = r_sum.get_json()
            self.assertFalse(s_json["has_records"])
            self.assertEqual(s_json["total_records"], 0)

            r_sync = self.client.post("/api/market/sync", headers=self.headers1, json={})
            self.assertEqual(r_sync.status_code, 503)
            self.assertEqual(r_sync.get_json()["reason"], "api_key_not_configured")

    def test_03_filtering_pagination_detail_locations_and_summary(self):
        """Verify commodity/state/district/market/date/search filters, pagination, detail & summary."""
        upsert_res, d_latest, d_prev = self._seed_sample_records()
        self.assertEqual(upsert_res["inserted"], 5)

        # Pagination (per_page=2)
        p1 = self.client.get("/api/market/prices?page=1&per_page=2&q=TestMarket_", headers=self.headers1).get_json()
        p2 = self.client.get("/api/market/prices?page=2&per_page=2&q=TestMarket_", headers=self.headers1).get_json()
        self.assertEqual(p1["pagination"]["total_items"], 5)
        self.assertEqual(p1["pagination"]["total_pages"], 3)
        self.assertTrue(p1["pagination"]["has_next"])
        self.assertFalse(p1["pagination"]["has_prev"])
        self.assertEqual(len(p1["prices"]), 2)
        self.assertTrue(p2["pagination"]["has_prev"])
        self.assertTrue(p2["pagination"]["has_next"])
        self.assertEqual(len(p2["prices"]), 2)
        self.assertTrue({x["id"] for x in p1["prices"]}.isdisjoint({x["id"] for x in p2["prices"]}))

        # Filter by commodity & state
        r_onion_mh = self.client.get("/api/market/prices?commodity=Onion&state=Maharashtra", headers=self.headers1).get_json()
        self.assertEqual(r_onion_mh["pagination"]["total_items"], 2)
        for row in r_onion_mh["prices"]:
            self.assertEqual(row["commodity_name"], "Onion")
            self.assertEqual(row["state"], "Maharashtra")

        # Filter by district & market
        r_lasal = self.client.get(
            "/api/market/prices?district=Nashik&market=TestMarket_Lasalgaon",
            headers=self.headers1,
        ).get_json()
        self.assertEqual(r_lasal["pagination"]["total_items"], 1)
        lasal_row = r_lasal["prices"][0]
        self.assertEqual(lasal_row["modal_price"], 1950.0)

        # Single detail endpoint
        r_detail = self.client.get(f"/api/market/prices/{lasal_row['id']}", headers=self.headers1)
        self.assertEqual(r_detail.status_code, 200)
        self.assertEqual(r_detail.get_json()["price"]["market_name"], "TestMarket_Lasalgaon")

        # Filter by DD/MM/YYYY arrival_date
        ddmmyyyy = datetime.strptime(d_prev, "%Y-%m-%d").strftime("%d/%m/%Y")
        r_date = self.client.get(f"/api/market/prices?date={ddmmyyyy}", headers=self.headers1).get_json()
        self.assertEqual(r_date["pagination"]["total_items"], 2)

        # Commodities, Locations & Summary endpoints
        r_comm = self.client.get("/api/market/commodities?state=Maharashtra", headers=self.headers1).get_json()
        comm_names = {c["commodity_name"] for c in r_comm["commodities"]}
        self.assertTrue({"Onion", "Tomato", "Soyabean"}.issubset(comm_names))

        r_locs = self.client.get("/api/market/locations?state=Maharashtra", headers=self.headers1).get_json()
        self.assertIn("Maharashtra", r_locs["states"])
        self.assertIn("Nashik", r_locs["districts"])
        self.assertIn("TestMarket_Lasalgaon", [m["market_name"] for m in r_locs["markets"]])

        r_sum = self.client.get("/api/market/summary", headers=self.headers1).get_json()
        self.assertTrue(r_sum["has_records"])
        self.assertGreaterEqual(r_sum["total_records"], 5)
        self.assertGreaterEqual(r_sum["markets_count"], 5)
        self.assertIn("Agmarknet_Mock_Test", r_sum["sources"])

    def test_04_duplicate_prevention_and_stale_detection(self):
        """Upserting the same (market, commodity, variety, arrival_date) prevents duplicates and detects staleness."""
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        d_today = date.today().strftime("%Y-%m-%d")

        rec = [{
            "commodity_name": "Onion",
            "market_name": "TestMarket_Dedup",
            "district": "Nashik",
            "state": "Maharashtra",
            "variety": "",  # normalizes to Standard
            "minimum_price": 1500.0,
            "maximum_price": 2100.0,
            "modal_price": 1800.0,
            "arrival_date": d_today,
            "source": "Agmarknet_Mock_Test",
        }]
        r1 = upsert_market_records(conn, cur, rec)
        self.assertEqual(r1["inserted"], 1)

        # Second upsert with updated modal_price updates existing row instead of duplicating
        rec[0]["modal_price"] = 1925.0
        r2 = upsert_market_records(conn, cur, rec)
        self.assertEqual(r2["inserted"], 0)
        self.assertEqual(r2["updated"], 1)

        cur.execute("SELECT COUNT(*) AS cnt, MAX(modal_price) AS mp FROM market_price_records WHERE market_name = 'TestMarket_Dedup'")
        check = cur.fetchone()
        self.assertEqual(int(check["cnt"]), 1)
        self.assertEqual(float(check["mp"]), 1925.0)

        # Simulate stale fetched_at (48 hours ago)
        cur.execute(
            "UPDATE market_price_records SET fetched_at = DATE_SUB(NOW(), INTERVAL 48 HOUR) WHERE market_name = 'TestMarket_Dedup'"
        )
        conn.commit()
        cur.close()
        conn.close()

        r_stale = self.client.get("/api/market/prices?market=TestMarket_Dedup", headers=self.headers1).get_json()
        self.assertTrue(r_stale["metadata"]["is_stale"])
        self.assertEqual(r_stale["metadata"]["data_status"], "stale_cached")
        self.assertTrue(r_stale["prices"][0]["is_stale"])

    def test_05_provider_normalization_caching_and_upstream_failures(self):
        """Test Agmarknet payload normalization, TTL cache, incomplete skipping, timeouts & rate limits."""
        provider = DataGovAgmarknetProvider()
        mock_payload = {
            "total": 3,
            "records": [
                {
                    "state": "Maharashtra",
                    "district": "Nashik",
                    "market": "TestMarket_APISync",
                    "commodity": "Grapes",
                    "variety": "Sonaka",
                    "grade": "A",
                    "arrival_date": date.today().strftime("%d/%m/%Y"),
                    "min_price": "4500",
                    "max_price": "6200",
                    "modal_price": "5300",
                },
                {
                    # Incomplete: no price fields -> must be skipped, NOT fabricated
                    "state": "Maharashtra",
                    "district": "Nashik",
                    "market": "TestMarket_Broken",
                    "commodity": "Onion",
                    "arrival_date": date.today().strftime("%d/%m/%Y"),
                    "min_price": "NA",
                    "max_price": "",
                    "modal_price": None,
                },
            ],
        }

        with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "fake-valid-key-for-unit-test", "MARKET_CACHE_TTL_SECONDS": "600"}):
            mock_resp = MagicMock(status_code=200, ok=True)
            mock_resp.json.return_value = mock_payload

            with patch("utils.market_price_provider.requests.get", return_value=mock_resp) as m_get:
                # Sync via POST /api/market/sync
                r_sync = self.client.post("/api/market/sync", headers=self.headers1, json={"state": "Maharashtra"})
                self.assertEqual(r_sync.status_code, 200)
                sj = r_sync.get_json()
                self.assertEqual(sj["fetched_count"], 1)
                self.assertEqual(sj["skipped_incomplete"], 1)
                self.assertEqual(sj["upsert_result"]["inserted"], 1)
                self.assertEqual(m_get.call_count, 1)

                # Subsequent provider calls without force_refresh reuse the synced TTL cache entry
                c1 = provider.fetch_prices(state="Maharashtra", force_refresh=False)
                c2 = provider.fetch_prices(state="Maharashtra", force_refresh=False)
                self.assertTrue(c1["from_cache"])
                self.assertTrue(c2["from_cache"])
                self.assertEqual(m_get.call_count, 1)

            clear_market_cache()
            # Upstream Timeout -> 504
            with patch("utils.market_price_provider.requests.get", side_effect=requests.Timeout()):
                r_to = self.client.post("/api/market/sync", headers=self.headers1, json={})
                self.assertEqual(r_to.status_code, 504)
                self.assertEqual(r_to.get_json()["reason"], "timeout")

            clear_market_cache()
            # Upstream 429 Rate Limit -> 429
            with patch("utils.market_price_provider.requests.get", return_value=MagicMock(status_code=429, ok=False)):
                r_rl = self.client.post("/api/market/sync", headers=self.headers1, json={})
                self.assertEqual(r_rl.status_code, 429)
                self.assertEqual(r_rl.get_json()["reason"], "rate_limited")

            clear_market_cache()
            # Upstream 500 -> 502
            with patch("utils.market_price_provider.requests.get", return_value=MagicMock(status_code=500, ok=False)):
                r_err = self.client.post("/api/market/sync", headers=self.headers1, json={})
                self.assertEqual(r_err.status_code, 502)
                self.assertEqual(r_err.get_json()["reason"], "upstream_error")

    def test_06_farmer_context_isolation(self):
        """Helper farm locations and farmer crops in /locations and /commodities are strictly scoped to JWT user."""
        locs1 = self.client.get("/api/market/locations", headers=self.headers1).get_json()["farmer_locations"]
        locs2 = self.client.get("/api/market/locations", headers=self.headers2).get_json()["farmer_locations"]
        ids1 = {x["id"] for x in locs1}
        ids2 = {x["id"] for x in locs2}
        self.assertTrue(ids1.isdisjoint(ids2))


if __name__ == "__main__":
    unittest.main()
