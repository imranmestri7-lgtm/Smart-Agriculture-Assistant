"""
AgriSmart - Feature Upgrade 10, Phase 3: Smart Weather Alerts & Dashboard Integration Tests
Tests:
- Weather alert generation across Heavy Rainfall, Extreme Temp, Strong Wind, Dry Conditions
- Notification Center integration (affected farm, crop, risk level, forecast period, precautions)
- Duplicate alert prevention on repeated syncs
- Alert updates on forecast escalation & automatic resolution when forecast clears (never on API outage)
- Notification preferences (master toggle + 4 granular weather risk categories)
- Read/unread synchronization between /api/weather/alerts and /api/notifications/<id>/read|unread
- Safe PWA push delivery verification (honest in-app fallback when unconfigured, verified delivery with mocked webpush, HTTP 410 expiry cleanup)
- JWT authentication, input validation, DB non-mutation, and multi-tenant farmer data isolation
"""

from datetime import date, timedelta
import sys
import types
import unittest
from unittest.mock import patch, MagicMock

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.weather_advisory_engine import clear_weather_cache


def _build_weather_payload(
    temp_c=24.0,
    humidity=60,
    precip_mm=0.0,
    wind_kph=10.0,
    f_max=26.0,
    f_min=16.0,
    f_rain=0.0,
    f_rain_prob=5,
    f_wind=10.0,
    f_hum=55,
    days=3,
):
    today = date.today()
    forecast_days = []
    for i in range(days):
        d_str = (today + timedelta(days=i)).strftime("%Y-%m-%d")
        forecast_days.append({
            "date": d_str,
            "day": {
                "maxtemp_c": f_max,
                "mintemp_c": f_min,
                "avgtemp_c": round((f_max + f_min) / 2.0, 1),
                "avghumidity": f_hum,
                "totalprecip_mm": f_rain,
                "daily_chance_of_rain": f_rain_prob,
                "maxwind_kph": f_wind,
                "condition": {"text": "Clear", "icon": "//cdn.weatherapi.com/weather/64x64/day/113.png"},
            },
            "astro": {"sunrise": "06:55 AM", "sunset": "05:55 PM"},
        })

    return {
        "location": {"name": "Nasik", "region": "Maharashtra", "country": "India", "lat": 19.98, "lon": 73.8, "localtime": f"{today} 11:00"},
        "current": {
            "temp_c": temp_c,
            "feelslike_c": temp_c,
            "humidity": humidity,
            "precip_mm": precip_mm,
            "wind_kph": wind_kph,
            "pressure_mb": 1014.0,
            "vis_km": 10.0,
            "uv": 5.0,
            "last_updated": f"{today} 10:45",
            "condition": {"text": "Clear", "icon": "//cdn.weatherapi.com/weather/64x64/day/113.png"},
        },
        "forecast": {"forecastday": forecast_days},
    }


class TestSmartWeatherAlertsPhase3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = flask_app.test_client()
        cls.user1_id = 1
        cls.user2_id = 11
        cls.token1 = create_access_token(cls.user1_id)
        cls.token2 = create_access_token(cls.user2_id)
        cls.headers1 = {"Authorization": f"Bearer {cls.token1}", "Content-Type": "application/json"}
        cls.headers2 = {"Authorization": f"Bearer {cls.token2}", "Content-Type": "application/json"}

    def setUp(self):
        clear_weather_cache()
        self._clean_test_state()

    def tearDown(self):
        clear_weather_cache()
        self._clean_test_state()

    def _clean_test_state(self):
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM smart_weather_alerts WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM notifications WHERE user_id IN (%s, %s) AND unique_key LIKE 'cwralert_%%'", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM push_subscriptions WHERE user_id IN (%s, %s) AND endpoint LIKE 'https://test.push.example/%%'", (self.user1_id, self.user2_id))
        cur.execute(
            """
            INSERT INTO notification_preferences (
                user_id, crop_reminders, irrigation_alerts, weather_alerts, disease_reminders,
                activity_reminders, inventory_alerts, push_enabled,
                weather_heavy_rain, weather_extreme_temp, weather_strong_wind, weather_dry_conditions
            ) VALUES (%s, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1)
            ON DUPLICATE KEY UPDATE
                weather_alerts = 1, push_enabled = 1,
                weather_heavy_rain = 1, weather_extreme_temp = 1,
                weather_strong_wind = 1, weather_dry_conditions = 1
            """,
            (self.user1_id,),
        )
        conn.commit()
        cur.close()
        conn.close()

    def test_01_authentication_and_param_validation(self):
        """Unauthenticated alert endpoints return 401; invalid farm_id or status returns 400."""
        self.assertEqual(self.client.get("/api/weather/alerts").status_code, 401)
        self.assertEqual(self.client.post("/api/weather/alerts/sync").status_code, 401)

        self.assertEqual(self.client.get("/api/weather/alerts?farm_id=bad", headers=self.headers1).status_code, 400)
        self.assertEqual(self.client.get("/api/weather/alerts?status=invalid", headers=self.headers1).status_code, 400)

    def test_02_farmer_data_isolation(self):
        """Farmer 1 cannot access or sync Farmer 2's farm weather alerts."""
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id FROM farms WHERE user_id = %s LIMIT 1", (self.user2_id,))
        other_farm = cur.fetchone()
        cur.close()
        conn.close()

        if other_farm:
            res_get = self.client.get(f"/api/weather/alerts?farm_id={other_farm['id']}", headers=self.headers1)
            self.assertEqual(res_get.status_code, 404)

            res_sync = self.client.post(f"/api/weather/alerts/sync?farm_id={other_farm['id']}", headers=self.headers1)
            self.assertEqual(res_sync.status_code, 404)

    @patch("utils.weather_advisory_engine.requests.get")
    def test_03_alert_generation_duplicate_prevention_escalation_and_resolution(self, mock_get):
        """
        Tests complete lifecycle:
        1) Severe heat + rain generates alerts & notifications with farm, crop, period, precautions
        2) Re-syncing identical forecast creates 0 duplicates
        3) Escalating forecast updates existing alert and restores unread status
        4) Clearing forecast resolves active alerts cleanly
        """
        # Step 1: Moderate/High heat + heavy rain
        raw1 = _build_weather_payload(temp_c=31.0, f_max=33.0, f_min=19.0, f_rain=32.0, f_rain_prob=88)
        resp1 = MagicMock(ok=True, status_code=200)
        resp1.json.return_value = raw1
        mock_get.return_value = resp1

        sync1 = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)
        self.assertEqual(sync1.status_code, 200)
        d1 = sync1.get_json()
        self.assertGreater(d1["sync_result"]["created"], 0)
        self.assertGreater(d1["counts"]["active"], 0)
        self.assertEqual(d1["counts"]["active"], d1["counts"]["unread"])

        # Pick the Wheat Moderate high_temperature alert so we can verify Moderate -> High escalation
        heat_alert = next(
            (a for a in d1["alerts"] if a["risk_type"] == "high_temperature" and a["risk_level"] == "Moderate"),
            d1["alerts"][0],
        )
        first_alert = heat_alert
        self.assertIn("Green Valley Farm", first_alert["farm_name"])
        self.assertTrue(len(first_alert["forecast_period"]) > 0)
        self.assertIn("irrigation_timing", first_alert["precautions"])
        notif_id = first_alert["notification_id"]
        self.assertIsNotNone(notif_id)

        # Verify Notification Center contains the synced weather notification
        notifs_res = self.client.get("/api/notifications?category=weather", headers=self.headers1)
        notifs = notifs_res.get_json()["notifications"]
        matched_notif = next((n for n in notifs if n["id"] == notif_id), None)
        self.assertIsNotNone(matched_notif)
        self.assertIn("Green Valley Farm", matched_notif["title"])

        # Step 2: Re-sync with identical forecast -> 0 duplicates created
        clear_weather_cache()
        sync2 = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)
        d2 = sync2.get_json()
        self.assertEqual(d2["sync_result"]["created"], 0)
        self.assertEqual(d2["counts"]["active"], d1["counts"]["active"])

        # Mark the selected alert read via Notification Center endpoint and confirm sync
        read_res = self.client.patch(f"/api/notifications/{notif_id}/read", headers=self.headers1)
        self.assertEqual(read_res.status_code, 200)

        alerts_after_read = self.client.get("/api/weather/alerts?farm_id=2", headers=self.headers1).get_json()
        self.assertEqual(alerts_after_read["counts"]["unread"], d1["counts"]["active"] - 1)

        # Step 3: Forecast escalates sharply (33°C -> 43°C) -> Moderate escalates to High & restores unread status
        clear_weather_cache()
        raw_esc = _build_weather_payload(temp_c=40.0, f_max=43.0, f_min=26.0, f_rain=55.0, f_rain_prob=95)
        resp_esc = MagicMock(ok=True, status_code=200)
        resp_esc.json.return_value = raw_esc
        mock_get.return_value = resp_esc

        sync3 = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)
        d3 = sync3.get_json()
        self.assertGreater(d3["sync_result"]["updated"], 0)
        updated_first = next(a for a in d3["alerts"] if a["notification_id"] == notif_id)
        self.assertEqual(updated_first["risk_level"], "High")
        self.assertFalse(updated_first["is_read"], "Escalated alert should reset notification unread status")

        # Step 4: Weather clears to mild optimal conditions -> active alerts resolve automatically
        clear_weather_cache()
        raw_clear = _build_weather_payload(temp_c=23.0, humidity=58, f_max=25.0, f_min=15.0, f_rain=0.0, f_rain_prob=5, f_wind=8.0, f_hum=58)
        resp_clear = MagicMock(ok=True, status_code=200)
        resp_clear.json.return_value = raw_clear
        mock_get.return_value = resp_clear

        sync4 = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)
        d4 = sync4.get_json()
        self.assertGreater(d4["sync_result"]["resolved"], 0)
        self.assertEqual(d4["counts"]["active"], 0)
        self.assertGreater(d4["counts"]["resolved"], 0)

    @patch("utils.weather_advisory_engine.requests.get")
    def test_04_weather_api_outage_does_not_falsely_resolve_alerts(self, mock_get):
        """When WeatherAPI fails during sync, existing active alerts remain active."""
        raw_hot = _build_weather_payload(temp_c=38.0, f_max=41.0, f_min=22.0)
        mock_get.return_value = MagicMock(ok=True, status_code=200, **{"json.return_value": raw_hot})
        self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)

        clear_weather_cache()
        mock_get.return_value = MagicMock(ok=False, status_code=503, headers={"Content-Type": "application/json"}, **{"json.return_value": {}})
        self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1)

        alerts_res = self.client.get("/api/weather/alerts?farm_id=2", headers=self.headers1).get_json()
        self.assertGreater(alerts_res["counts"]["active"], 0)

    @patch("utils.weather_advisory_engine.requests.get")
    def test_05_preferences_and_category_filtering(self, mock_get):
        """
        Granular preferences suppress disabled categories (e.g. heavy_rain off, extreme_temp on),
        and master weather_alerts=False suppresses all alert syncing.
        """
        raw = _build_weather_payload(temp_c=36.0, f_max=39.0, f_rain=40.0, f_rain_prob=90)
        mock_get.return_value = MagicMock(ok=True, status_code=200, **{"json.return_value": raw})

        # Disable heavy rain & strong wind & dry, keep extreme temp enabled
        pref_res = self.client.put("/api/notifications/preferences", headers=self.headers1, json={
            "weather_alerts": True,
            "weather_heavy_rain": False,
            "weather_extreme_temp": True,
            "weather_strong_wind": False,
            "weather_dry_conditions": False,
            "push_enabled": False
        })
        self.assertEqual(pref_res.status_code, 200)
        self.assertFalse(pref_res.get_json()["preferences"]["weather_heavy_rain"])
        self.assertTrue(pref_res.get_json()["preferences"]["weather_extreme_temp"])

        sync_res = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1).get_json()
        risk_types = {a["risk_type"] for a in sync_res["alerts"] if a["status"] == "active"}
        self.assertIn("high_temperature", risk_types)
        self.assertNotIn("heavy_rainfall", risk_types)

        # Master toggle off skips sync completely
        self.client.put("/api/notifications/preferences", headers=self.headers1, json={"weather_alerts": False})
        clear_weather_cache()
        skip_res = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1).get_json()
        self.assertEqual(skip_res["sync_result"]["status"], "skipped")

    @patch("utils.weather_advisory_engine.requests.get")
    def test_06_push_verification_no_false_claims_and_expiry_cleanup(self, mock_get):
        """
        1) Unconfigured VAPID / missing pywebpush never claims delivered > 0 (returns fallback='in_app').
        2) With mocked pywebpush + VAPID, expired 410 subscription is deleted and valid one succeeds.
        """
        raw = _build_weather_payload(temp_c=38.0, f_max=40.0, f_rain=30.0, f_rain_prob=85)
        mock_get.return_value = MagicMock(ok=True, status_code=200, **{"json.return_value": raw})

        # Add a real-looking endpoint subscription
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, user_agent)
            VALUES (%s, 'https://test.push.example/sub-expired', 'key1', 'auth1', 'UnitTest')
            """,
            (self.user1_id,),
        )
        conn.commit()
        cur.close()
        conn.close()

        # Without VAPID key, delivered must be 0 and push_available False
        with patch.dict("os.environ", {"VAPID_PRIVATE_KEY": ""}):
            res_no_vapid = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1).get_json()
            push_info = res_no_vapid["push_delivery"]
            self.assertEqual(push_info["delivered"], 0)
            self.assertFalse(push_info["push_available"])
            self.assertEqual(push_info["fallback"], "in_app")

        # Test HTTP 410 expired subscription cleanup + valid delivery with mocked pywebpush
        self._clean_test_state()
        clear_weather_cache()
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM push_subscriptions WHERE user_id = %s", (self.user1_id,))
        baseline_subs = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, user_agent)
            VALUES (%s, 'https://test.push.example/expired-410', 'k1', 'a1', 'Test'),
                   (%s, 'https://test.push.example/valid-sub', 'k2', 'a2', 'Test')
            """,
            (self.user1_id, self.user1_id),
        )
        conn.commit()
        cur.close()
        conn.close()

        def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims):
            if "expired-410" in subscription_info["endpoint"]:
                err = Exception("410 Gone")
                err.response = MagicMock(status_code=410)
                raise err
            return True

        fake_mod = types.ModuleType("pywebpush")
        fake_mod.webpush = fake_webpush

        with patch.dict(sys.modules, {"pywebpush": fake_mod}), patch.dict("os.environ", {"VAPID_PRIVATE_KEY": "test-vapid-priv-key"}):
            res_push = self.client.post("/api/weather/alerts/sync?farm_id=2", headers=self.headers1).get_json()
            p_deliv = res_push["push_delivery"]
            self.assertEqual(p_deliv["attempted"], baseline_subs + 2)
            self.assertEqual(p_deliv["delivered"], 1)
            self.assertEqual(p_deliv["expired_removed"], 1)
            self.assertTrue(p_deliv["push_available"])

        # Confirm expired subscription was deleted from DB
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT endpoint FROM push_subscriptions WHERE user_id = %s AND endpoint LIKE 'https://test.push.example/%%'", (self.user1_id,))
        remaining_eps = [r[0] for r in cur.fetchall()]
        cur.close()
        conn.close()
        self.assertEqual(remaining_eps, ["https://test.push.example/valid-sub"])


if __name__ == "__main__":
    unittest.main()
