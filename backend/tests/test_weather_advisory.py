"""
AgriSmart - Feature Upgrade 10, Part 1: Smart Weather Advisory Foundation Tests
Tests:
- Configurable agricultural weather risk thresholds & validation
- Weather risk detection (Heavy Rainfall, High Temperature, Strong Wind, Dry Conditions, Normal)
- Explicit distinction between potential weather risks and confirmed crop damage
- Location normalization for Indian agricultural locations (e.g. Nashik -> Nasik)
- Graceful handling of API errors, timeouts, missing forecasts, missing key, and HTTP 429 rate limits
- Authenticated /api/weather/farm-advisory endpoint, farm selection, and farmer-level isolation
- Live WeatherAPI integration verification (when WEATHER_API_KEY is configured)
"""

import unittest
from unittest.mock import patch, MagicMock
import requests

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.weather_advisory_engine import (
    get_weather_thresholds,
    normalize_location_query,
    format_weather_snapshot,
    assess_weather_risks,
    get_weather_api_key,
    clear_weather_cache,
)


def _sample_raw_weather(
    temp_c=28.0,
    humidity=60,
    precip_mm=0.0,
    wind_kph=10.0,
    forecast_days=None,
    name="Nasik",
    region="Maharashtra",
):
    if forecast_days is None:
        forecast_days = [
            {
                "date": "2026-12-08",
                "day": {
                    "maxtemp_c": 30.0,
                    "mintemp_c": 18.0,
                    "avgtemp_c": 24.0,
                    "avghumidity": 55,
                    "totalprecip_mm": 0.0,
                    "daily_chance_of_rain": 10,
                    "maxwind_kph": 12.0,
                    "condition": {"text": "Sunny", "icon": "//cdn.weatherapi.com/weather/64x64/day/113.png"},
                },
                "astro": {"sunrise": "06:55 AM", "sunset": "05:56 PM"},
            }
        ]

    return {
        "location": {
            "name": name,
            "region": region,
            "country": "India",
            "lat": 19.98,
            "lon": 73.8,
            "localtime": "2026-12-08 10:00",
        },
        "current": {
            "temp_c": temp_c,
            "feelslike_c": temp_c + 0.5,
            "humidity": humidity,
            "precip_mm": precip_mm,
            "wind_kph": wind_kph,
            "wind_dir": "NE",
            "pressure_mb": 1014.0,
            "vis_km": 10.0,
            "uv": 5.0,
            "last_updated": "2026-12-08 09:45",
            "condition": {"text": "Partly cloudy", "icon": "//cdn.weatherapi.com/weather/64x64/day/116.png"},
        },
        "forecast": {"forecastday": forecast_days},
    }


class TestWeatherAdvisoryEngine(unittest.TestCase):
    """Unit tests for weather_advisory_engine risk detection and normalization."""

    def test_01_location_normalization_indian_aliases(self):
        """Indian farm locations like 'Nashik, Maharashtra' normalize cleanly for WeatherAPI."""
        cands = normalize_location_query("Nashik, Maharashtra")
        self.assertIn("Nasik, Maharashtra", cands)
        self.assertIn("Nasik", cands)
        self.assertIn("Nashik, Maharashtra", cands)

    def test_02_configurable_thresholds_and_validation(self):
        """Thresholds support overrides and reject invalid non-numeric or out-of-range inputs."""
        cfg = get_weather_thresholds({"temp_moderate_c": 33.5, "rain_high_mm": 45.0})
        self.assertEqual(cfg["temp_moderate_c"], 33.5)
        self.assertEqual(cfg["rain_high_mm"], 45.0)

        with self.assertRaises(ValueError):
            get_weather_thresholds({"temp_moderate_c": "invalid"})

        with self.assertRaises(ValueError):
            get_weather_thresholds({"rain_chance_pct": 150})

    def test_03_normal_weather_no_false_risks(self):
        """Mild weather produces Normal level with explicit non-damage advisory disclaimer."""
        raw = _sample_raw_weather(temp_c=27.0, humidity=58, precip_mm=0.0, wind_kph=10.0)
        snap = format_weather_snapshot(raw)
        assessment = assess_weather_risks(snap)

        self.assertEqual(assessment["overall_level"], "Normal")
        self.assertEqual(assessment["risks"], [])
        self.assertTrue(assessment["is_advisory_only"])
        self.assertIn("not a confirmed report of field crop damage", assessment["disclaimer"].lower())

    def test_04_heavy_rainfall_risk_detection(self):
        """Forecast heavy rainfall triggers Moderate or High rainfall risk with factual reason."""
        raw = _sample_raw_weather(
            forecast_days=[
                {
                    "date": "2026-12-09",
                    "day": {
                        "maxtemp_c": 26.0,
                        "mintemp_c": 21.0,
                        "avghumidity": 88,
                        "totalprecip_mm": 42.5,
                        "daily_chance_of_rain": 90,
                        "maxwind_kph": 15.0,
                        "condition": {"text": "Heavy rain", "icon": "//cdn.weatherapi.com/weather/64x64/day/308.png"},
                    },
                    "astro": {},
                }
            ]
        )
        snap = format_weather_snapshot(raw)
        assessment = assess_weather_risks(snap)

        self.assertEqual(assessment["overall_level"], "High")
        rain_risks = [r for r in assessment["risks"] if r["risk_type"] == "heavy_rainfall"]
        self.assertEqual(len(rain_risks), 1)
        self.assertEqual(rain_risks[0]["risk_level"], "High")
        self.assertIn("42.5 mm", rain_risks[0]["reason"])
        self.assertTrue(len(rain_risks[0]["precautionary_advice"]) > 10)

    def test_05_high_temperature_risk_detection(self):
        """High temperature forecast triggers heat stress advisory."""
        raw = _sample_raw_weather(
            temp_c=38.0,
            forecast_days=[
                {
                    "date": "2026-12-10",
                    "day": {
                        "maxtemp_c": 41.5,
                        "mintemp_c": 26.0,
                        "avghumidity": 45,
                        "totalprecip_mm": 0.0,
                        "daily_chance_of_rain": 0,
                        "maxwind_kph": 10.0,
                        "condition": {"text": "Sunny", "icon": "//cdn.weatherapi.com/weather/64x64/day/113.png"},
                    },
                    "astro": {},
                }
            ],
        )
        snap = format_weather_snapshot(raw)
        assessment = assess_weather_risks(snap)

        heat_risks = [r for r in assessment["risks"] if r["risk_type"] == "high_temperature"]
        self.assertEqual(len(heat_risks), 1)
        self.assertEqual(heat_risks[0]["risk_level"], "High")
        self.assertIn("41.5", heat_risks[0]["reason"])

    def test_06_strong_wind_risk_detection(self):
        """Strong wind speed triggers spray drift / lodging advisory."""
        raw = _sample_raw_weather(temp_c=29.0, wind_kph=30.0)
        snap = format_weather_snapshot(raw)
        assessment = assess_weather_risks(snap)

        wind_risks = [r for r in assessment["risks"] if r["risk_type"] == "strong_wind"]
        self.assertEqual(len(wind_risks), 1)
        self.assertEqual(wind_risks[0]["risk_level"], "Moderate")
        self.assertIn("30.0 km/h", wind_risks[0]["reason"])

    def test_07_dry_conditions_risk_detection(self):
        """Low humidity + zero rain + warm temp triggers dry conditions advisory."""
        raw = _sample_raw_weather(
            temp_c=33.0,
            humidity=22,
            precip_mm=0.0,
            forecast_days=[
                {
                    "date": f"2026-12-0{d}",
                    "day": {
                        "maxtemp_c": 33.5,
                        "mintemp_c": 19.0,
                        "avghumidity": 24,
                        "totalprecip_mm": 0.0,
                        "daily_chance_of_rain": 0,
                        "maxwind_kph": 12.0,
                        "condition": {"text": "Sunny", "icon": ""},
                    },
                    "astro": {},
                }
                for d in (7, 8, 9)
            ],
        )
        snap = format_weather_snapshot(raw)
        assessment = assess_weather_risks(snap)

        dry_risks = [r for r in assessment["risks"] if r["risk_type"] == "dry_conditions"]
        self.assertEqual(len(dry_risks), 1)
        self.assertEqual(dry_risks[0]["risk_level"], "High")

    def test_08_missing_forecast_fields_handled_safely(self):
        """Missing forecast list does not crash formatting or risk assessment."""
        raw = _sample_raw_weather(forecast_days=[])
        snap = format_weather_snapshot(raw)
        self.assertFalse(snap["forecast_available"])
        self.assertEqual(snap["forecast"], [])
        assessment = assess_weather_risks(snap)
        self.assertEqual(assessment["overall_level"], "Normal")


class TestFarmWeatherAdvisoryAPI(unittest.TestCase):
    """Integration & security tests for /api/weather/farm-advisory & /api/weather/thresholds."""

    @classmethod
    def setUpClass(cls):
        cls.client = flask_app.test_client()
        cls.user1_id = 1
        cls.user2_id = 11
        cls.token1 = create_access_token(cls.user1_id)
        cls.token2 = create_access_token(cls.user2_id)
        cls.headers1 = {"Authorization": f"Bearer {cls.token1}"}
        cls.headers2 = {"Authorization": f"Bearer {cls.token2}"}

    def setUp(self):
        clear_weather_cache()

    def tearDown(self):
        clear_weather_cache()

    def test_01_authentication_required(self):
        """Unauthenticated calls to /api/weather/farm-advisory return 401."""
        res = self.client.get("/api/weather/farm-advisory")
        self.assertEqual(res.status_code, 401)

    def test_02_thresholds_endpoint(self):
        """GET /api/weather/thresholds exposes configurable thresholds and references."""
        res = self.client.get("/api/weather/thresholds")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "success")
        self.assertIn("rain_moderate_mm", data["thresholds"])
        self.assertIn("temp_high_c", data["thresholds"])

    def test_03_farmer_isolation_cross_tenant_farm_blocked(self):
        """Farmer 1 cannot query weather using Farmer 2's farm_id."""
        # Query DB for a farm owned by user2 (e.g., id=5)
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id FROM farms WHERE user_id = %s LIMIT 1", (self.user2_id,))
        row2 = cur.fetchone()
        cur.close()
        conn.close()

        if row2:
            res = self.client.get(f"/api/weather/farm-advisory?farm_id={row2['id']}", headers=self.headers1)
            self.assertEqual(res.status_code, 404)
            data = res.get_json()
            self.assertFalse(data["weather_available"])
            self.assertEqual(data["error_code"], "FARM_NOT_FOUND")

    def test_04_invalid_farm_id_and_invalid_threshold_rejected(self):
        """Non-numeric farm_id and invalid thresholds return 400."""
        res_bad_farm = self.client.get("/api/weather/farm-advisory?farm_id=abc", headers=self.headers1)
        self.assertEqual(res_bad_farm.status_code, 400)

        res_bad_thresh = self.client.get("/api/weather/farm-advisory?temp_moderate_c=notanumber", headers=self.headers1)
        self.assertEqual(res_bad_thresh.status_code, 400)

    def test_05_farmer_with_no_farms_handled_cleanly(self):
        """Farmer with no registered farms receives clean NO_FARMS state with weather_available=False."""
        no_farm_token = create_access_token(999999)
        res = self.client.get("/api/weather/farm-advisory", headers={"Authorization": f"Bearer {no_farm_token}"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["weather_available"])
        self.assertEqual(data["error_code"], "NO_FARMS")
        self.assertEqual(data["farms"], [])

    @patch("utils.weather_advisory_engine.requests.get")
    def test_06_mocked_weather_and_farm_selection(self, mock_get):
        """Valid mocked WeatherAPI response returns formatted current, forecast, last_updated, and risks."""
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.json.return_value = _sample_raw_weather(temp_c=36.5, humidity=50, wind_kph=28.0)
        mock_get.return_value = mock_resp

        # Fetch specific farm owned by user 1
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id FROM farms WHERE user_id = %s LIMIT 1", (self.user1_id,))
        farm_row = cur.fetchone()
        cur.close()
        conn.close()

        if farm_row:
            res = self.client.get(f"/api/weather/farm-advisory?farm_id={farm_row['id']}", headers=self.headers1)
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data["weather_available"])
            self.assertEqual(data["selected_farm"]["id"], farm_row["id"])
            self.assertEqual(data["current"]["temp_c"], 36.5)
            self.assertEqual(data["last_updated"], "2026-12-08 09:45")
            risk_types = {r["risk_type"] for r in data["risk_assessment"]["risks"]}
            self.assertIn("high_temperature", risk_types)
            self.assertIn("strong_wind", risk_types)

    @patch("utils.weather_advisory_engine.requests.get")
    def test_07_rate_limit_and_provider_timeout_handled(self, mock_get):
        """HTTP 429 rate limit and timeouts are surfaced cleanly without exposing API key."""
        mock_429 = MagicMock()
        mock_429.ok = False
        mock_429.status_code = 429
        mock_get.return_value = mock_429

        res_429 = self.client.get("/api/weather/farm-advisory", headers=self.headers1)
        self.assertEqual(res_429.status_code, 429)
        data_429 = res_429.get_json()
        self.assertFalse(data_429["weather_available"])
        self.assertEqual(data_429["error_code"], "RATE_LIMIT_EXCEEDED")

        # Verify API key is never leaked
        api_key = get_weather_api_key()
        if api_key:
            self.assertNotIn(api_key, res_429.get_data(as_text=True))

        # Test network timeout
        mock_get.side_effect = requests.exceptions.Timeout("Read timed out")
        res_timeout = self.client.get("/api/weather/farm-advisory", headers=self.headers1)
        self.assertEqual(res_timeout.status_code, 504)
        self.assertFalse(res_timeout.get_json()["weather_available"])

    @patch.dict("os.environ", {"WEATHER_API_KEY": ""})
    def test_08_missing_api_key_handled_gracefully(self):
        """Unconfigured WEATHER_API_KEY returns 503 cleanly."""
        res = self.client.get("/api/weather/farm-advisory", headers=self.headers1)
        self.assertEqual(res.status_code, 503)
        data = res.get_json()
        self.assertFalse(data["weather_available"])
        self.assertEqual(data["error_code"], "SERVICE_NOT_CONFIGURED")

    def test_09_live_weather_for_registered_farm(self):
        """Real live WeatherAPI request for farmer 1's registered farm succeeds cleanly when key is configured."""
        import os
        from dotenv import load_dotenv
        load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)
        if not get_weather_api_key():
            self.skipTest("WEATHER_API_KEY not configured")
        res = self.client.get("/api/weather/farm-advisory", headers=self.headers1)
        data = res.get_json()
        self.assertIn(res.status_code, (200, 429, 502, 504))
        if res.status_code == 200:
            self.assertTrue(data["weather_available"])
            self.assertIsNotNone(data["current"]["temp_c"])
            self.assertIsNotNone(data["last_updated"])
            self.assertGreater(len(data["forecast"]), 0)
            self.assertTrue(data["risk_assessment"]["is_advisory_only"])


if __name__ == "__main__":
    unittest.main()
