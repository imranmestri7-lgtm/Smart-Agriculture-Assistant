"""
AgriSmart - Feature Upgrade 11, Phase 3: Smart Soil Health Alerts & Dashboard Integration Tests
Covers:
- Unauthenticated (401) and invalid parameter / range (400/404) handling across all Phase 3 endpoints
- Alert generation from actual recorded soil data: Low N, Low P, Low K, Abnormal pH, Low & High Organic Carbon,
  Multi-parameter Nutrient Imbalance
- Untested/missing optional parameters (electrical_conductivity=None) never generate alerts
- Duplicate alert prevention across repeated syncs and Notification Center generation
- Alerts never auto-resolve without explicit user resolution OR valid newer Normal soil test data
- Notification Center integration (?category=soil), read/unread sync, and alert resolution
- Soil retesting reminders (default 180d & configurable 90d), explanation, complete & postpone actions
- Notification preferences (soil_alerts toggle + soil_retest_interval_days)
- Strict farmer-level data isolation (farmer 1 vs farmer 2)
- Dashboard Summary API empty state and populated state
"""

from datetime import date, timedelta
import unittest

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token


class TestSoilHealthPhase3(unittest.TestCase):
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
        cur.execute("DELETE FROM smart_soil_alerts WHERE farmer_id IN (%s, %s)", (self.farmer1_id, self.farmer2_id))
        cur.execute(
            """
            DELETE FROM notifications
            WHERE user_id IN (%s, %s)
              AND (unique_key LIKE 'soilalert_%%' OR unique_key LIKE 'soilretest_%%' OR category = 'soil')
            """,
            (self.farmer1_id, self.farmer2_id),
        )
        cur.execute("DELETE FROM soil_recommendation_history WHERE farmer_id IN (%s, %s)", (self.farmer1_id, self.farmer2_id))
        cur.execute("DELETE FROM soil_test_records WHERE farmer_id IN (%s, %s)", (self.farmer1_id, self.farmer2_id))
        cur.execute(
            """
            UPDATE notification_preferences
            SET soil_alerts = 1, soil_retest_interval_days = 180
            WHERE user_id IN (%s, %s)
            """,
            (self.farmer1_id, self.farmer2_id),
        )
        conn.commit()
        cur.close()
        conn.close()

    def _get_farm_id(self, headers):
        res = self.client.get("/api/farms", headers=headers)
        farms = res.get_json().get("farms", [])
        self.assertGreater(len(farms), 0)
        return farms[0]["id"]

    def _create_record(self, headers, **overrides):
        farm_id = overrides.pop("farm_id", self._get_farm_id(headers))
        payload = {
            "farm_id": farm_id,
            "soil_type": "black",
            "soil_ph": 6.8,
            "nitrogen_level": 340.0,
            "phosphorus_level": 22.0,
            "potassium_level": 210.0,
            "organic_carbon": 0.62,
            "electrical_conductivity": None,
            "testing_date": date.today().strftime("%Y-%m-%d"),
            "laboratory_name": "KVK Soil Lab",
        }
        payload.update(overrides)
        return self.client.post("/api/soil-health/records", headers=headers, json=payload)

    def test_01_authentication_and_validation(self):
        """Phase 3 endpoints enforce JWT auth (401) and validate inputs cleanly (400/404)."""
        for method, url in [
            ("GET", "/api/soil-health/alerts"),
            ("POST", "/api/soil-health/alerts/sync"),
            ("PATCH", "/api/soil-health/alerts/1/resolve"),
            ("PATCH", "/api/soil-health/alerts/1/read"),
            ("PATCH", "/api/soil-health/reminders/1/complete"),
            ("PATCH", "/api/soil-health/reminders/1/postpone"),
            ("GET", "/api/soil-health/dashboard-summary"),
        ]:
            r = self.client.open(url, method=method, json={})
            self.assertEqual(r.status_code, 401, f"{method} {url} must require JWT auth")

        r_bad_status = self.client.get("/api/soil-health/alerts?status=invalid", headers=self.headers1)
        self.assertEqual(r_bad_status.status_code, 400)

        r_bad_kind = self.client.get("/api/soil-health/alerts?kind=bogus", headers=self.headers1)
        self.assertEqual(r_bad_kind.status_code, 400)

        r_bad_farm = self.client.get("/api/soil-health/alerts?farm_id=abc", headers=self.headers1)
        self.assertEqual(r_bad_farm.status_code, 400)

        r_missing_alert = self.client.patch("/api/soil-health/alerts/999999/resolve", headers=self.headers1)
        self.assertEqual(r_missing_alert.status_code, 404)

        r_missing_rem = self.client.patch("/api/soil-health/reminders/999999/complete", headers=self.headers1)
        self.assertEqual(r_missing_rem.status_code, 404)

        for bad_days in [0, -3, 91, "abc", True]:
            r_bad_postpone = self.client.patch(
                "/api/soil-health/reminders/1/postpone",
                headers=self.headers1,
                json={"days": bad_days},
            )
            self.assertEqual(r_bad_postpone.status_code, 400, f"Expected 400 for days={bad_days}")

    def test_02_empty_dashboard_summary_with_no_records(self):
        """Dashboard summary reports no fabricated data when farmer has zero soil records."""
        r = self.client.get("/api/soil-health/dashboard-summary", headers=self.headers1)
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertFalse(d["has_records"])
        self.assertIsNone(d["latest_testing_date"])
        self.assertIsNone(d["overall_soil_status"])
        self.assertEqual(d["attention_nutrients"], [])
        self.assertEqual(d["active_alerts_count"], 0)
        self.assertEqual(d["upcoming_retest_reminders_count"], 0)
        self.assertEqual(d["retest_interval_days"], 180)
        self.assertTrue(d["soil_alerts_enabled"])

    def test_03_alert_generation_low_high_abnormal_and_no_untested_alerts(self):
        """Generate alerts for Low N/P/K, Abnormal pH, Low & High OC, Imbalance; skip null EC."""
        # Case A: Low N, Low P, Low K, Acidic Low pH, Low OC, null EC
        r_post = self._create_record(
            self.headers1,
            soil_ph=5.2,
            nitrogen_level=160.0,
            phosphorus_level=4.2,
            potassium_level=65.0,
            organic_carbon=0.25,
            electrical_conductivity=None,
            testing_date=date.today().strftime("%Y-%m-%d"),
        )
        self.assertEqual(r_post.status_code, 201)

        r_alerts = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1)
        self.assertEqual(r_alerts.status_code, 200)
        data = r_alerts.get_json()
        params = {a["parameter"]: a for a in data["alerts"]}

        for expected_param in ("nitrogen_level", "phosphorus_level", "potassium_level", "soil_ph", "organic_carbon", "nutrient_imbalance"):
            self.assertIn(expected_param, params, f"Missing alert for {expected_param}")
            self.assertIn(params[expected_param]["severity"], ("Low", "Medium", "High"))
            self.assertTrue(params[expected_param]["title"])
            self.assertTrue(params[expected_param]["description"])
            self.assertTrue(params[expected_param]["recommended_action"])
            self.assertTrue(params[expected_param]["created_at"])

        self.assertNotIn("electrical_conductivity", params, "Untested EC=None must NEVER generate an alert")
        self.assertEqual(params["nitrogen_level"]["severity"], "High")  # < 180
        self.assertEqual(params["phosphorus_level"]["severity"], "High")  # < 5
        self.assertEqual(params["soil_ph"]["severity"], "High")  # < 5.5
        self.assertEqual(params["nutrient_imbalance"]["severity"], "High")

        # Case B: High OC (> 0.75) + Alkaline pH (> 7.5) alerts
        r_post_high = self._create_record(
            self.headers1,
            soil_ph=8.6,
            nitrogen_level=320.0,
            phosphorus_level=22.0,
            potassium_level=200.0,
            organic_carbon=0.92,
            electrical_conductivity=None,
            testing_date=date.today().strftime("%Y-%m-%d"),
        )
        self.assertEqual(r_post_high.status_code, 201)

        r_alerts2 = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1)
        params2 = {a["parameter"]: a for a in r_alerts2.get_json()["alerts"]}
        self.assertIn("organic_carbon", params2)
        self.assertIn("High Organic Carbon", params2["organic_carbon"]["title"])
        self.assertIn("soil_ph", params2)
        self.assertIn("Alkaline", params2["soil_ph"]["title"])

    def test_04_duplicate_prevention_and_explicit_vs_data_driven_resolution(self):
        """Repeated syncs never duplicate alerts; explicit resolve stays resolved until valid newer normal/abnormal record arrives."""
        r_first = self._create_record(
            self.headers1,
            soil_ph=5.4,
            nitrogen_level=190.0,
            phosphorus_level=20.0,
            potassium_level=210.0,
            organic_carbon=0.60,
            testing_date=(date.today() - timedelta(days=5)).strftime("%Y-%m-%d"),
        )
        self.assertEqual(r_first.status_code, 201)

        # Repeated syncs produce zero duplicates
        s1 = self.client.post("/api/soil-health/alerts/sync", headers=self.headers1)
        self.assertEqual(s1.status_code, 200)
        self.assertEqual(s1.get_json()["sync_result"]["created"], 0)
        count_before = s1.get_json()["counts"]["active_alerts"]
        self.assertEqual(count_before, 3)  # nitrogen_level, soil_ph, nutrient_imbalance

        # Notification Center has matching soil notifications without duplicates
        r_notif = self.client.get("/api/notifications?category=soil", headers=self.headers1)
        self.assertEqual(r_notif.status_code, 200)
        soil_notifs = r_notif.get_json()["notifications"]
        self.assertEqual(len(soil_notifs), 3)

        # Re-sync after explicit resolve does NOT reopen resolved alert for the same unchanged test record
        alerts = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1).get_json()["alerts"]
        ph_alert = next(a for a in alerts if a["parameter"] == "soil_ph")
        r_res = self.client.patch(f"/api/soil-health/alerts/{ph_alert['id']}/resolve", headers=self.headers1)
        self.assertEqual(r_res.status_code, 200)
        self.assertEqual(r_res.get_json()["new_status"], "resolved")

        s2 = self.client.post("/api/soil-health/alerts/sync", headers=self.headers1)
        self.assertEqual(s2.status_code, 200)
        after_res_alerts = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1).get_json()["alerts"]
        self.assertNotIn("soil_ph", [a["parameter"] for a in after_res_alerts])

        # Uploading a valid NEWER Normal record resolves remaining active nitrogen & imbalance alerts
        r_normal = self._create_record(
            self.headers1,
            soil_ph=6.8,
            nitrogen_level=350.0,
            phosphorus_level=20.0,
            potassium_level=210.0,
            organic_carbon=0.62,
            testing_date=date.today().strftime("%Y-%m-%d"),
        )
        self.assertEqual(r_normal.status_code, 201)
        active_after_normal = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1).get_json()["alerts"]
        self.assertEqual(len(active_after_normal), 0)

    def test_05_read_unread_sync_with_notification_center(self):
        """Marking soil alerts read/unread synchronizes linked notifications in Notification Center."""
        self._create_record(
            self.headers1,
            soil_ph=6.8,
            nitrogen_level=150.0,
            phosphorus_level=22.0,
            potassium_level=220.0,
            organic_carbon=0.60,
        )
        alerts = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1).get_json()["alerts"]
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertFalse(alert["is_read"])

        r_read = self.client.patch(
            f"/api/soil-health/alerts/{alert['id']}/read",
            headers=self.headers1,
            json={"is_read": True},
        )
        self.assertEqual(r_read.status_code, 200)
        self.assertTrue(r_read.get_json()["is_read"])

        notif_list = self.client.get("/api/notifications?category=soil", headers=self.headers1).get_json()["notifications"]
        matched_notif = next(n for n in notif_list if n["id"] == alert["notification_id"])
        self.assertTrue(bool(matched_notif["is_read"]))

        # Unread toggle
        r_unread = self.client.patch(
            f"/api/soil-health/alerts/{alert['id']}/read",
            headers=self.headers1,
            json={"is_read": False},
        )
        self.assertEqual(r_unread.status_code, 200)
        self.assertFalse(r_unread.get_json()["is_read"])

    def test_06_retest_reminders_configurable_interval_postpone_and_complete(self):
        """Retesting reminders respect 180d default & custom 90d interval, avoid duplicates, postpone & complete."""
        # Record tested 190 days ago -> overdue under default 180d cycle
        old_date = (date.today() - timedelta(days=190)).strftime("%Y-%m-%d")
        r_old = self._create_record(self.headers1, testing_date=old_date)
        self.assertEqual(r_old.status_code, 201)

        rem_resp = self.client.get("/api/soil-health/alerts?kind=retest_reminder&status=active", headers=self.headers1).get_json()
        self.assertEqual(len(rem_resp["reminders"]), 1)
        rem = rem_resp["reminders"][0]
        self.assertEqual(rem["severity"], "Medium")  # 10 days overdue (<30)
        self.assertIn("180-day review cycle", rem["retest_reason"])

        # Re-sync creates no duplicate reminder
        s_dup = self.client.post("/api/soil-health/alerts/sync", headers=self.headers1).get_json()
        self.assertEqual(s_dup["sync_result"]["reminders_created"], 0)

        # Postpone by 21 days -> stays postponed across sync
        r_postpone = self.client.patch(
            f"/api/soil-health/reminders/{rem['id']}/postpone",
            headers=self.headers1,
            json={"days": 21},
        )
        self.assertEqual(r_postpone.status_code, 200)
        self.assertEqual(r_postpone.get_json()["new_status"], "postponed")

        s_after_p = self.client.post("/api/soil-health/alerts/sync", headers=self.headers1).get_json()
        self.assertEqual(s_after_p["counts"]["active_reminders"], 0)
        self.assertEqual(s_after_p["counts"]["postponed_reminders"], 1)

        # Complete reminder explicitly
        r_comp = self.client.patch(f"/api/soil-health/reminders/{rem['id']}/complete", headers=self.headers1)
        self.assertEqual(r_comp.status_code, 200)
        self.assertEqual(r_comp.get_json()["new_status"], "completed")

        # Configure interval to 90 days and add a record from 95 days ago on Farmer 2
        r_pref = self.client.put(
            "/api/notifications/preferences",
            headers=self.headers2,
            json={"soil_alerts": True, "soil_retest_interval_days": 90},
        )
        self.assertEqual(r_pref.status_code, 200)
        d95 = (date.today() - timedelta(days=95)).strftime("%Y-%m-%d")
        self._create_record(self.headers2, testing_date=d95)
        f2_rem = self.client.get("/api/soil-health/alerts?kind=retest_reminder&status=active", headers=self.headers2).get_json()["reminders"]
        self.assertEqual(len(f2_rem), 1)
        self.assertIn("90-day review cycle", f2_rem[0]["retest_reason"])

    def test_07_notification_preferences_toggle_and_dashboard_summary(self):
        """Disabling soil_alerts suppresses soil alert generation without breaking other notification settings."""
        r_pref_bad = self.client.put(
            "/api/notifications/preferences",
            headers=self.headers1,
            json={"soil_retest_interval_days": 10},
        )
        self.assertEqual(r_pref_bad.status_code, 400)

        r_disable = self.client.put(
            "/api/notifications/preferences",
            headers=self.headers1,
            json={"soil_alerts": False, "soil_retest_interval_days": 270},
        )
        self.assertEqual(r_disable.status_code, 200)

        r_get_pref = self.client.get("/api/notifications/preferences", headers=self.headers1).get_json()["preferences"]
        self.assertFalse(r_get_pref["soil_alerts"])
        self.assertEqual(r_get_pref["soil_retest_interval_days"], 270)
        self.assertTrue(r_get_pref["weather_alerts"])  # Other categories untouched

        self._create_record(self.headers1, nitrogen_level=120.0, soil_ph=5.2)
        sync_res = self.client.post("/api/soil-health/alerts/sync", headers=self.headers1).get_json()["sync_result"]
        self.assertEqual(sync_res["status"], "skipped")
        self.assertEqual(sync_res["reason"], "soil_alerts_disabled")

        # Re-enable and verify dashboard summary reflects actual DB metrics
        self.client.put(
            "/api/notifications/preferences",
            headers=self.headers1,
            json={"soil_alerts": True, "soil_retest_interval_days": 180},
        )
        dash = self.client.get("/api/soil-health/dashboard-summary", headers=self.headers1).get_json()
        self.assertTrue(dash["has_records"])
        self.assertEqual(dash["overall_soil_status"], "Needs Attention")
        self.assertGreaterEqual(dash["active_alerts_count"], 2)
        attn_keys = {x["key"] for x in dash["attention_nutrients"]}
        self.assertIn("nitrogen_level", attn_keys)
        self.assertIn("soil_ph", attn_keys)

    def test_08_strict_farmer_data_isolation(self):
        """Farmer 2 cannot view, filter, resolve, postpone, or complete Farmer 1's soil alerts or summary."""
        f1_farm = self._get_farm_id(self.headers1)
        old_date = (date.today() - timedelta(days=190)).strftime("%Y-%m-%d")
        self._create_record(
            self.headers1,
            farm_id=f1_farm,
            nitrogen_level=140.0,
            testing_date=old_date,
        )
        f1_alerts = self.client.get("/api/soil-health/alerts?kind=alert&status=active", headers=self.headers1).get_json()["alerts"]
        f1_rems = self.client.get("/api/soil-health/alerts?kind=retest_reminder&status=active", headers=self.headers1).get_json()["reminders"]
        self.assertGreaterEqual(len(f1_alerts), 1)
        self.assertEqual(len(f1_rems), 1)

        a_id = f1_alerts[0]["id"]
        r_id = f1_rems[0]["id"]

        # Cross-farmer actions must return 404
        self.assertEqual(self.client.patch(f"/api/soil-health/alerts/{a_id}/resolve", headers=self.headers2).status_code, 404)
        self.assertEqual(self.client.patch(f"/api/soil-health/alerts/{a_id}/read", headers=self.headers2, json={"is_read": True}).status_code, 404)
        self.assertEqual(self.client.patch(f"/api/soil-health/reminders/{r_id}/complete", headers=self.headers2).status_code, 404)
        self.assertEqual(self.client.patch(f"/api/soil-health/reminders/{r_id}/postpone", headers=self.headers2, json={"days": 7}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/soil-health/alerts?farm_id={f1_farm}", headers=self.headers2).status_code, 404)

        # Farmer 2 dashboard summary remains empty
        dash2 = self.client.get("/api/soil-health/dashboard-summary", headers=self.headers2).get_json()
        self.assertFalse(dash2["has_records"])
        self.assertEqual(dash2["active_alerts_count"], 0)
        self.assertEqual(dash2["upcoming_retest_reminders_count"], 0)


if __name__ == "__main__":
    unittest.main()
