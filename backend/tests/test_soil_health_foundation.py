"""
AgriSmart - Feature Upgrade 11, Phase 1: Smart Soil Health Foundation Tests
Covers:
- Soil test record creation (valid required + optional fields, farm ownership check)
- Record retrieval (list with filters, single record detail)
- Record updating and deletion
- Validation of numeric ranges, soil types, future dates, missing/malformed inputs
- Unauthorized request rejection (401)
- Multi-tenant farmer data isolation (404 across farmers)
- Summary endpoint with real recorded metrics & clean empty state without fabricated values
"""

from datetime import date, timedelta
import unittest

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token


class TestSoilHealthFoundation(unittest.TestCase):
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
        cur.execute(
            "DELETE FROM soil_test_records WHERE farmer_id IN (%s, %s)",
            (self.farmer1_id, self.farmer2_id),
        )
        conn.commit()
        cur.close()
        conn.close()

    def _get_farmer1_farm_id(self):
        res = self.client.get("/api/farms", headers=self.headers1)
        farms = res.get_json().get("farms", [])
        self.assertGreater(len(farms), 0)
        return farms[0]["id"]

    def _get_farmer2_farm_id(self):
        res = self.client.get("/api/farms", headers=self.headers2)
        farms = res.get_json().get("farms", [])
        if farms:
            return farms[0]["id"]
        # Create a farm for farmer 2 if absent
        created = self.client.post(
            "/api/farms",
            headers=self.headers2,
            json={"farm_name": "Farmer 2 Soil Plot", "location": "Pune", "total_area": 3.0, "area_unit": "acre"},
        )
        return created.get_json()["farm"]["id"]

    def test_01_unauthorized_requests_rejected(self):
        """All soil health endpoints must require valid JWT Bearer authentication."""
        endpoints = [
            ("GET", "/api/soil-health/records"),
            ("POST", "/api/soil-health/records"),
            ("GET", "/api/soil-health/records/1"),
            ("PUT", "/api/soil-health/records/1"),
            ("DELETE", "/api/soil-health/records/1"),
            ("GET", "/api/soil-health/summary"),
        ]
        for method, path in endpoints:
            res = self.client.open(path, method=method, json={})
            self.assertEqual(res.status_code, 401, f"{method} {path} should return 401")
            self.assertIn("application/json", res.content_type)

    def test_02_create_list_get_update_delete_lifecycle(self):
        """Verify full CRUD lifecycle and persisted numeric precision for farmer 1."""
        farm_id = self._get_farmer1_farm_id()
        today_str = date.today().strftime("%Y-%m-%d")

        # 1. Create
        create_res = self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": farm_id,
                "soil_type": "Black Cotton Soil",
                "soil_ph": 7.45,
                "nitrogen_level": 240.5,
                "phosphorus_level": 38.25,
                "potassium_level": 310.0,
                "organic_carbon": 0.62,
                "electrical_conductivity": 0.45,
                "testing_date": today_str,
                "laboratory_name": "MPKV Soil Lab Rahuri",
                "notes": "Pre-Kharif composite sample",
            },
        )
        self.assertEqual(create_res.status_code, 201)
        created = create_res.get_json()["record"]
        rec_id = created["id"]
        self.assertEqual(created["soil_type"], "black")
        self.assertEqual(created["soil_ph"], 7.45)
        self.assertEqual(created["nitrogen_level"], 240.5)
        self.assertEqual(created["electrical_conductivity"], 0.45)
        self.assertEqual(created["farm_id"], farm_id)
        self.assertIsNotNone(created["farm_name"])

        # 2. List with farm filter
        list_res = self.client.get(f"/api/soil-health/records?farm_id={farm_id}", headers=self.headers1)
        self.assertEqual(list_res.status_code, 200)
        list_data = list_res.get_json()
        self.assertEqual(list_data["count"], 1)
        self.assertEqual(list_data["records"][0]["id"], rec_id)

        # 3. Single get
        get_res = self.client.get(f"/api/soil-health/records/{rec_id}", headers=self.headers1)
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(get_res.get_json()["record"]["laboratory_name"], "MPKV Soil Lab Rahuri")

        # 4. Update (also testing optional fields cleared)
        upd_res = self.client.put(
            f"/api/soil-health/records/{rec_id}",
            headers=self.headers1,
            json={
                "farm_id": farm_id,
                "soil_type": "loamy",
                "soil_ph": 6.85,
                "nitrogen_level": 280.0,
                "phosphorus_level": 44.0,
                "potassium_level": 295.0,
                "organic_carbon": 0.78,
                "electrical_conductivity": None,
                "testing_date": today_str,
                "laboratory_name": "",
                "notes": "Updated report values",
            },
        )
        self.assertEqual(upd_res.status_code, 200)
        updated = upd_res.get_json()["record"]
        self.assertEqual(updated["soil_type"], "loamy")
        self.assertEqual(updated["soil_ph"], 6.85)
        self.assertIsNone(updated["electrical_conductivity"])
        self.assertIsNone(updated["laboratory_name"])
        self.assertEqual(updated["notes"], "Updated report values")

        # 5. Delete
        del_res = self.client.delete(f"/api/soil-health/records/{rec_id}", headers=self.headers1)
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(del_res.get_json()["deleted_id"], rec_id)

        # Confirm gone
        after_get = self.client.get(f"/api/soil-health/records/{rec_id}", headers=self.headers1)
        self.assertEqual(after_get.status_code, 404)

    def test_03_validation_of_invalid_and_missing_values(self):
        """Reject out-of-range pH/NPK/OC/EC, unknown soil type, bad/future dates, missing fields."""
        today_str = date.today().strftime("%Y-%m-%d")
        future_str = (date.today() + timedelta(days=5)).strftime("%Y-%m-%d")

        base = {
            "soil_type": "black",
            "soil_ph": 7.0,
            "nitrogen_level": 200,
            "phosphorus_level": 30,
            "potassium_level": 250,
            "organic_carbon": 0.6,
            "testing_date": today_str,
        }

        invalid_cases = [
            {**base, "soil_ph": 15.2},            # > 14
            {**base, "soil_ph": -0.5},            # < 0
            {**base, "nitrogen_level": -10},      # negative N
            {**base, "phosphorus_level": 1500},   # > 1000
            {**base, "potassium_level": "abc"},   # non-numeric
            {**base, "organic_carbon": 25.0},     # > 20%
            {**base, "electrical_conductivity": -1.0},  # negative EC
            {**base, "soil_type": "volcanic_moon_dust"},  # unsupported type
            {**base, "testing_date": future_str}, # future date
            {**base, "testing_date": "19-12-2026"},  # invalid format
            {"soil_type": "black", "testing_date": today_str},  # missing NPK/pH/OC
        ]

        for payload in invalid_cases:
            res = self.client.post("/api/soil-health/records", headers=self.headers1, json=payload)
            self.assertEqual(res.status_code, 400, f"Expected 400 for payload: {payload}")
            data = res.get_json()
            self.assertEqual(data["status"], "error")
            self.assertTrue(len(data["message"]) > 0)

    def test_04_farmer_data_isolation(self):
        """Farmer 1 and Farmer 2 records and farm associations are strictly isolated."""
        f1_farm = self._get_farmer1_farm_id()
        f2_farm = self._get_farmer2_farm_id()
        today_str = date.today().strftime("%Y-%m-%d")

        # Farmer 1 cannot create a record attached to Farmer 2's farm
        bad_create = self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": f2_farm,
                "soil_type": "red",
                "soil_ph": 6.5,
                "nitrogen_level": 180,
                "phosphorus_level": 22,
                "potassium_level": 210,
                "organic_carbon": 0.55,
                "testing_date": today_str,
            },
        )
        self.assertEqual(bad_create.status_code, 404)

        # Create record for Farmer 1
        c1 = self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": f1_farm,
                "soil_type": "black",
                "soil_ph": 7.2,
                "nitrogen_level": 220,
                "phosphorus_level": 35,
                "potassium_level": 280,
                "organic_carbon": 0.65,
                "testing_date": today_str,
            },
        )
        self.assertEqual(c1.status_code, 201)
        rec_id = c1.get_json()["record"]["id"]

        # Farmer 2 cannot list, view, update, or delete Farmer 1's record
        list2 = self.client.get("/api/soil-health/records", headers=self.headers2).get_json()
        self.assertEqual(list2["count"], 0)

        self.assertEqual(self.client.get(f"/api/soil-health/records/{rec_id}", headers=self.headers2).status_code, 404)
        self.assertEqual(
            self.client.put(
                f"/api/soil-health/records/{rec_id}",
                headers=self.headers2,
                json={
                    "soil_type": "red",
                    "soil_ph": 6.5,
                    "nitrogen_level": 100,
                    "phosphorus_level": 20,
                    "potassium_level": 200,
                    "organic_carbon": 0.5,
                    "testing_date": today_str,
                },
            ).status_code,
            404,
        )
        self.assertEqual(self.client.delete(f"/api/soil-health/records/{rec_id}", headers=self.headers2).status_code, 404)

        # Farmer 2 summary remains empty
        sum2 = self.client.get("/api/soil-health/summary", headers=self.headers2).get_json()
        self.assertFalse(sum2["has_records"])
        self.assertEqual(sum2["summary"]["total_records"], 0)

    def test_05_summary_endpoint_real_calculations_and_empty_state(self):
        """Verify summary calculates averages strictly from real records and stays null when empty."""
        # Empty state
        empty_sum = self.client.get("/api/soil-health/summary", headers=self.headers1)
        self.assertEqual(empty_sum.status_code, 200)
        es = empty_sum.get_json()
        self.assertFalse(es["has_records"])
        self.assertEqual(es["summary"]["total_records"], 0)
        self.assertIsNone(es["summary"]["averages"])
        self.assertIsNone(es["summary"]["latest_record"])

        f1_farm = self._get_farmer1_farm_id()
        d1 = (date.today() - timedelta(days=10)).strftime("%Y-%m-%d")
        d2 = date.today().strftime("%Y-%m-%d")

        self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": f1_farm,
                "soil_type": "black",
                "soil_ph": 7.0,
                "nitrogen_level": 200.0,
                "phosphorus_level": 30.0,
                "potassium_level": 300.0,
                "organic_carbon": 0.60,
                "electrical_conductivity": 0.40,
                "testing_date": d1,
            },
        )
        self.client.post(
            "/api/soil-health/records",
            headers=self.headers1,
            json={
                "farm_id": f1_farm,
                "soil_type": "loamy",
                "soil_ph": 8.0,
                "nitrogen_level": 300.0,
                "phosphorus_level": 50.0,
                "potassium_level": 400.0,
                "organic_carbon": 0.80,
                "electrical_conductivity": None,
                "testing_date": d2,
            },
        )

        res = self.client.get("/api/soil-health/summary", headers=self.headers1)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["has_records"])
        s = data["summary"]
        self.assertEqual(s["total_records"], 2)
        self.assertEqual(s["farms_tested"], 1)
        self.assertEqual(s["latest_testing_date"], d2)
        self.assertEqual(s["averages"]["soil_ph"], 7.5)
        self.assertEqual(s["averages"]["nitrogen_level"], 250.0)
        self.assertEqual(s["averages"]["phosphorus_level"], 40.0)
        self.assertEqual(s["averages"]["potassium_level"], 350.0)
        self.assertEqual(s["averages"]["organic_carbon"], 0.7)
        self.assertEqual(s["averages"]["electrical_conductivity"], 0.4)
        self.assertEqual(s["latest_record"]["testing_date"], d2)
        self.assertEqual(sorted(s["soil_types_recorded"]), ["black", "loamy"])


if __name__ == "__main__":
    unittest.main()
