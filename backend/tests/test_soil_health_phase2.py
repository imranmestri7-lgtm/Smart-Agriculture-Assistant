"""
AgriSmart - Feature Upgrade 11, Phase 2: Soil Analysis & Crop-Specific Nutrient Tests
Covers:
- Scientific parameter classification (Low, Normal, High, Not tested) across pH, N, P, K, OC, EC
- Crop-specific tolerance differences (e.g. acidic-tolerant Potato vs neutral-preferring Tomato)
- Missing optional parameters (EC = None -> 'Not tested', never assumed or fabricated)
- Crop-specific nutrient recommendations, growth stage & crop plan integration, and history persistence
- Absence of arbitrary chemical fertilizer dosages
- Authentication (401), validation (400), and strict farmer-level data isolation (404 across farmers)
"""

from datetime import date, timedelta
import unittest

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.soil_analysis_engine import analyze_soil_record, generate_crop_nutrient_recommendations


class TestSoilHealthPhase2(unittest.TestCase):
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
        cur.execute("DELETE FROM soil_recommendation_history WHERE farmer_id IN (%s, %s)", (self.farmer1_id, self.farmer2_id))
        cur.execute("DELETE FROM soil_test_records WHERE farmer_id IN (%s, %s)", (self.farmer1_id, self.farmer2_id))
        cur.execute("DELETE FROM crop_plans WHERE user_id IN (%s, %s) AND notes = 'Phase2SoilTestPlan'", (self.farmer1_id, self.farmer2_id))
        conn.commit()
        cur.close()
        conn.close()

    def _get_f1_farm(self):
        res = self.client.get("/api/farms", headers=self.headers1)
        farms = res.get_json().get("farms", [])
        self.assertGreater(len(farms), 0)
        return farms[0]["id"]

    def test_01_authentication_and_input_validation(self):
        """Phase 2 endpoints require JWT auth (401) and reject invalid/missing inputs cleanly (400/404)."""
        for method, url in [
            ("GET", "/api/soil-health/records/1/analysis"),
            ("POST", "/api/soil-health/recommendations"),
            ("GET", "/api/soil-health/recommendations/history"),
            ("GET", "/api/soil-health/status"),
        ]:
            res = self.client.open(url, method=method, json={})
            self.assertEqual(res.status_code, 401, f"{method} {url} must enforce JWT auth")

        # Invalid POST /recommendations inputs
        bad_cases = [
            {},
            {"record_id": "abc", "crop_name": "Wheat"},
            {"record_id": -5, "crop_name": "Wheat"},
            {"record_id": 1, "crop_name": ""},
            {"record_id": 1, "crop_name": "Wheat", "plan_id": "bad"},
        ]
        for payload in bad_cases:
            r = self.client.post("/api/soil-health/recommendations", headers=self.headers1, json=payload)
            self.assertEqual(r.status_code, 400, f"Expected 400 for {payload}, got {r.status_code}")
            self.assertEqual(r.get_json()["status"], "error")

    def test_02_parameter_classification_and_missing_ec_never_fabricated(self):
        """Verify Low/Normal/High ratings, crop-specific pH tolerance, and EC=None -> 'Not tested'."""
        rec_low = {
            "id": 999,
            "soil_type": "red",
            "soil_ph": 5.6,
            "nitrogen_level": 180.0,
            "phosphorus_level": 7.5,
            "potassium_level": 90.0,
            "organic_carbon": 0.35,
            "electrical_conductivity": None,
            "testing_date": date.today().strftime("%Y-%m-%d"),
        }
        # For Tomato (prefers 6.0-7.5), pH 5.6 is Low; for Potato (prefers 5.2-6.8), pH 5.6 is Normal
        a_tomato = analyze_soil_record(rec_low, crop_name="Tomato")
        pm_tomato = {p["key"]: p for p in a_tomato["parameters"]}
        self.assertEqual(pm_tomato["soil_ph"]["status"], "Low")
        self.assertEqual(pm_tomato["nitrogen_level"]["status"], "Low")
        self.assertEqual(pm_tomato["phosphorus_level"]["status"], "Low")
        self.assertEqual(pm_tomato["potassium_level"]["status"], "Low")
        self.assertEqual(pm_tomato["organic_carbon"]["status"], "Low")
        self.assertEqual(pm_tomato["electrical_conductivity"]["status"], "Not tested")
        self.assertIsNone(pm_tomato["electrical_conductivity"]["value"])
        self.assertEqual(a_tomato["overall_status"], "Needs Attention")

        a_potato = analyze_soil_record(rec_low, crop_name="Potato")
        pm_potato = {p["key"]: p for p in a_potato["parameters"]}
        self.assertEqual(pm_potato["soil_ph"]["status"], "Normal")

        # High alkaline & saline test
        rec_high = {
            "id": 998,
            "soil_type": "black",
            "soil_ph": 8.6,
            "nitrogen_level": 620.0,
            "phosphorus_level": 35.0,
            "potassium_level": 340.0,
            "organic_carbon": 0.90,
            "electrical_conductivity": 2.3,
        }
        a_onion = analyze_soil_record(rec_high, crop_name="Onion")
        pm_onion = {p["key"]: p for p in a_onion["parameters"]}
        self.assertEqual(pm_onion["soil_ph"]["status"], "High")
        self.assertEqual(pm_onion["nitrogen_level"]["status"], "High")
        self.assertEqual(pm_onion["phosphorus_level"]["status"], "High")
        self.assertEqual(pm_onion["potassium_level"]["status"], "High")
        self.assertEqual(pm_onion["organic_carbon"]["status"], "High")
        self.assertEqual(pm_onion["electrical_conductivity"]["status"], "High")

    def test_03_crop_recommendations_plan_integration_and_history_api(self):
        """
        End-to-end API flow:
        - Create soil test record without EC
        - Create active crop plan for Farmer 1
        - Call /analysis and /recommendations -> verify crop_plan & stage integration,
          untested EC note, absence of fabricated chemical kg/ha dosages, and history save
        """
        farm_id = self._get_f1_farm()
        today_str = date.today().strftime("%Y-%m-%d")
        sow_str = (date.today() + timedelta(days=10)).strftime("%Y-%m-%d")
        harv_str = (date.today() + timedelta(days=120)).strftime("%Y-%m-%d")

        # Create soil test record (N low, P normal, K normal, OC low, EC None)
        rec_res = self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": farm_id,
                "soil_type": "black",
                "soil_ph": 7.1,
                "nitrogen_level": 195.0,
                "phosphorus_level": 18.0,
                "potassium_level": 240.0,
                "organic_carbon": 0.42,
                "electrical_conductivity": None,
                "testing_date": today_str,
                "laboratory_name": "Nashik Krishi Soil Lab",
            },
        )
        self.assertEqual(rec_res.status_code, 201)
        record_id = rec_res.get_json()["record"]["id"]

        # Create matching crop plan for Soybean
        plan_res = self.client.post(
            "/api/crop-plans",
            headers=self.headers1,
            json={
                "farm_id": farm_id,
                "crop_name": "Soybean",
                "season": "Kharif",
                "planning_year": date.today().year,
                "planned_sowing_date": sow_str,
                "expected_harvest_date": harv_str,
                "land_area": 3.5,
                "area_unit": "Acres",
                "status": "Planned",
                "notes": "Phase2SoilTestPlan",
            },
        )
        self.assertIn(plan_res.status_code, (200, 201))
        plan_id = plan_res.get_json()["plan"]["id"]

        # Analyze single record via API
        ana_res = self.client.get(f"/api/soil-health/records/{record_id}/analysis?crop_name=Soybean", headers=self.headers1)
        self.assertEqual(ana_res.status_code, 200)
        ana_data = ana_res.get_json()["analysis"]
        self.assertEqual(ana_data["status_counts"]["Not tested"], 1)
        self.assertEqual(ana_data["status_counts"]["Low"], 2)  # N and OC
        self.assertGreater(len(ana_data["references"]), 0)

        # Generate crop-specific recommendations
        rec_req = self.client.post(
            "/api/soil-health/recommendations",
            headers=self.headers1,
            json={
                "record_id": record_id,
                "crop_name": "Soybean",
                "plan_id": plan_id,
                "save_history": True,
            },
        )
        self.assertEqual(rec_req.status_code, 200)
        body = rec_req.get_json()
        self.assertIsNotNone(body["history_id"])
        rec_obj = body["recommendation"]
        self.assertEqual(rec_obj["crop_name"], "Soybean")
        self.assertEqual(rec_obj["crop_plan"]["id"], plan_id)
        self.assertEqual(rec_obj["attention_count"], 2)  # N and OC

        # Check legume-specific guidance (Rhizobium) and no chemical dosage claims
        n_item = next(r for r in rec_obj["recommendations"] if r["parameter"] == "nitrogen_level")
        self.assertTrue(any("Rhizobium" in p for p in n_item["practices"]))
        ec_item = next(r for r in rec_obj["recommendations"] if r["parameter"] == "electrical_conductivity")
        self.assertEqual(ec_item["status"], "Not tested")
        self.assertIn("prescribe arbitrary chemical fertilizer dosages", rec_obj["disclaimer"])

        # Recommendation history API
        hist_res = self.client.get(f"/api/soil-health/recommendations/history?record_id={record_id}", headers=self.headers1)
        self.assertEqual(hist_res.status_code, 200)
        self.assertEqual(hist_res.get_json()["count"], 1)

        # Status API
        st_res = self.client.get("/api/soil-health/status", headers=self.headers1)
        self.assertEqual(st_res.status_code, 200)
        st_data = st_res.get_json()
        self.assertTrue(st_data["has_records"])
        self.assertEqual(st_data["latest_record"]["id"], record_id)
        self.assertGreater(len(st_data["farmer_crop_plans"]), 0)

    def test_04_farmer_data_isolation_phase2(self):
        """Farmer 2 cannot analyze or request recommendations on Farmer 1's soil record or plan."""
        farm_id = self._get_f1_farm()
        today_str = date.today().strftime("%Y-%m-%d")

        rec_res = self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": farm_id,
                "soil_type": "loamy",
                "soil_ph": 6.9,
                "nitrogen_level": 310.0,
                "phosphorus_level": 19.0,
                "potassium_level": 210.0,
                "organic_carbon": 0.60,
                "testing_date": today_str,
            },
        )
        record_id = rec_res.get_json()["record"]["id"]

        # Save history for Farmer 1
        self.client.post(
            "/api/soil-health/recommendations",
            headers=self.headers1,
            json={"record_id": record_id, "crop_name": "Wheat", "save_history": True},
        )

        # Farmer 2 blocked cleanly with 404
        self.assertEqual(
            self.client.get(f"/api/soil-health/records/{record_id}/analysis", headers=self.headers2).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/soil-health/recommendations",
                headers=self.headers2,
                json={"record_id": record_id, "crop_name": "Wheat"},
            ).status_code,
            404,
        )
        hist2 = self.client.get("/api/soil-health/recommendations/history", headers=self.headers2).get_json()
        self.assertEqual(hist2["count"], 0)
        st2 = self.client.get("/api/soil-health/status", headers=self.headers2).get_json()
        self.assertFalse(st2["has_records"])
        self.assertIsNone(st2["latest_analysis"])


if __name__ == "__main__":
    unittest.main()
