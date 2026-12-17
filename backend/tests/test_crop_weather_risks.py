"""
AgriSmart - Feature Upgrade 10, Phase 2: Crop-Specific Weather Risk & Recommendations Tests
Verifies:
- Crop-specific weather analysis across crop types & tolerances (Wheat, Tomato, Banana, Sugarcane, Chickpea, General crop)
- Growth-stage sensitivity & date-based stage inference when growth_status is missing
- All 5 hazard types (heavy rainfall, high temperature, low temperature, strong wind, dry conditions)
- Calibrated 4 severity levels (Low, Moderate, High, Critical) + Safe state
- Reuse of Smart Irrigation timing & rainfall deferral rules without mutating schedules or crop plans
- WeatherAPI TTL caching (zero duplicate upstream requests) and ?refresh=true bypass
- Empty states (no crops on farm, unavailable weather forecast)
- Strict JWT authentication & farmer-level data isolation across farms & crops
"""

from datetime import date, timedelta
import unittest
from unittest.mock import patch, MagicMock

from backend.app import app as flask_app
from config import get_db_connection
from utils.auth_tokens import create_access_token
from utils.weather_advisory_engine import clear_weather_cache, format_weather_snapshot
from utils.crop_weather_risk_engine import (
    resolve_crop_growth_stage,
    evaluate_crop_weather_risks,
    analyze_farm_crops_weather,
)


def _make_snapshot(
    temp_c=24.0,
    humidity=60,
    precip_mm=0.0,
    wind_kph=10.0,
    f_max=28.0,
    f_min=16.0,
    f_rain=0.0,
    f_rain_prob=5,
    f_wind=12.0,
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

    raw = {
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
            "condition": {"text": "Partly cloudy", "icon": "//cdn.weatherapi.com/weather/64x64/day/116.png"},
        },
        "forecast": {"forecastday": forecast_days},
    }
    return raw, format_weather_snapshot(raw)


class TestCropWeatherRiskEngine(unittest.TestCase):
    """Unit tests for crop-specific weather risk rules and stage sensitivity."""

    def test_01_cold_chilling_distinguishes_banana_vs_wheat(self):
        """11°C minimum triggers chilling risk on Banana/Tomato, while cold-hardy Wheat stays safe."""
        _, snap = _make_snapshot(temp_c=19.0, f_max=24.0, f_min=11.0, f_hum=60)

        banana_row = {"id": 1, "crop_name": "Banana", "growth_status": "Flowering", "farm_id": 2}
        wheat_row = {"id": 2, "crop_name": "Wheat", "growth_status": "Growing", "farm_id": 2}

        banana_sum, banana_risks = evaluate_crop_weather_risks(banana_row, snap)
        wheat_sum, wheat_risks = evaluate_crop_weather_risks(wheat_row, snap)

        banana_cold = [r for r in banana_risks if r["risk_type"] == "low_temperature"]
        wheat_cold = [r for r in wheat_risks if r["risk_type"] == "low_temperature"]

        self.assertEqual(len(banana_cold), 1)
        self.assertIn(banana_cold[0]["risk_level"], ("Moderate", "High"))
        self.assertEqual(len(wheat_cold), 0)
        self.assertEqual(wheat_sum["highest_risk_level"], "Safe")

    def test_02_frost_during_flowering_triggers_critical(self):
        """Near-frost (3°C) during flowering escalates risk to Critical."""
        _, snap = _make_snapshot(temp_c=10.0, f_max=17.0, f_min=3.0)
        tomato_row = {"id": 3, "crop_name": "Tomato", "growth_status": "Flowering", "farm_id": 2}
        crop_sum, risks = evaluate_crop_weather_risks(tomato_row, snap)

        self.assertEqual(crop_sum["highest_risk_level"], "Critical")
        cold = next(r for r in risks if r["risk_type"] == "low_temperature")
        self.assertEqual(cold["risk_level"], "Critical")
        self.assertIn("Mid-Morning", cold["recommendations"]["irrigation_timing"])

    def test_03_near_harvest_rain_escalates_wheat_and_chickpea(self):
        """Heavy rain at Ready for Harvest escalates Wheat/Chickpea risk above vegetative stage."""
        _, snap = _make_snapshot(f_rain=26.0, f_rain_prob=85, f_max=25.0, f_min=18.0)

        veg_wheat = {"id": 4, "crop_name": "Wheat", "growth_status": "Growing"}
        har_wheat = {"id": 5, "crop_name": "Wheat", "growth_status": "Ready for Harvest"}

        veg_sum, _ = evaluate_crop_weather_risks(veg_wheat, snap)
        har_sum, har_risks = evaluate_crop_weather_risks(har_wheat, snap)

        self.assertEqual(veg_sum["highest_risk_level"], "Moderate")
        self.assertEqual(har_sum["highest_risk_level"], "High")
        rain_rec = next(r for r in har_risks if r["risk_type"] == "heavy_rainfall")
        self.assertIn("Defer scheduled irrigation", rain_rec["recommendations"]["irrigation_timing"])

    def test_04_strong_wind_lodging_for_tall_crops_at_fruiting(self):
        """Strong winds (38 km/h) escalate Sugarcane/Banana lodging risk to Critical during Fruiting/Harvest."""
        _, snap = _make_snapshot(wind_kph=30.0, f_wind=38.0)
        cane_row = {"id": 6, "crop_name": "Sugarcane", "growth_status": "Fruiting"}
        _, risks = evaluate_crop_weather_risks(cane_row, snap)

        wind_r = next(r for r in risks if r["risk_type"] == "strong_wind")
        self.assertEqual(wind_r["risk_level"], "Critical")
        self.assertIn("lodging", wind_r["why_affected"].lower())

    def test_05_high_temp_flowering_heat_and_irrigation_cooling_rule(self):
        """36°C heat during Tomato flowering elevates risk to High and applies heat irrigation rule."""
        _, snap = _make_snapshot(temp_c=34.0, f_max=36.0, f_min=22.0, humidity=45, f_hum=45)
        tomato = {"id": 7, "crop_name": "Tomato", "growth_status": "Flowering"}
        crop_sum, risks = evaluate_crop_weather_risks(tomato, snap)

        self.assertEqual(crop_sum["highest_risk_level"], "High")
        heat = next(r for r in risks if r["risk_type"] == "high_temperature")
        self.assertIn("Early Morning", heat["recommendations"]["irrigation_timing"])

    def test_06_dry_conditions_critical_at_flowering_and_skipped_near_harvest(self):
        """Low humidity + zero rain stresses Flowering Rice (Critical) but skips Ready for Harvest Wheat."""
        _, snap = _make_snapshot(temp_c=35.0, humidity=20, precip_mm=0.0, f_max=35.0, f_hum=22, f_rain=0.0, days=4)

        rice_flower = {"id": 8, "crop_name": "Rice", "growth_status": "Flowering"}
        wheat_harvest = {"id": 9, "crop_name": "Wheat", "growth_status": "Ready for Harvest"}

        _, rice_risks = evaluate_crop_weather_risks(rice_flower, snap)
        _, wheat_risks = evaluate_crop_weather_risks(wheat_harvest, snap)

        rice_dry = [r for r in rice_risks if r["risk_type"] == "dry_conditions"]
        wheat_dry = [r for r in wheat_risks if r["risk_type"] == "dry_conditions"]

        self.assertEqual(len(rice_dry), 1)
        self.assertEqual(rice_dry[0]["risk_level"], "Critical")
        self.assertEqual(len(wheat_dry), 0)

    def test_07_date_based_stage_inference_when_status_missing(self):
        """Missing growth_status is inferred cleanly from planting_date & expected_harvest_date."""
        today = date.today()
        early_row = {
            "id": 10,
            "crop_name": "Soybean",
            "planting_date": today - timedelta(days=5),
            "expected_harvest_date": today + timedelta(days=95),
            "growth_status": "",
        }
        late_row = {
            "id": 11,
            "crop_name": "Soybean",
            "planting_date": today - timedelta(days=95),
            "expected_harvest_date": today + timedelta(days=5),
            "growth_status": "",
        }
        info_early = resolve_crop_growth_stage(early_row, ref_date=today)
        info_late = resolve_crop_growth_stage(late_row, ref_date=today)

        self.assertTrue(info_early["stage_inferred"])
        self.assertEqual(info_early["stage_key"], "seedling")
        self.assertTrue(info_late["stage_inferred"])
        self.assertEqual(info_late["stage_key"], "near_harvest")

    def test_08_unlisted_crop_uses_general_fallback_and_empty_states(self):
        """Unlisted crop marks profile_matched=False; missing crops and weather return safe empty states."""
        _, snap = _make_snapshot(f_max=37.0)
        exotic = {"id": 12, "crop_name": "Dragonfruit", "growth_status": "Growing"}
        sum_exotic, _ = evaluate_crop_weather_risks(exotic, snap)
        self.assertFalse(sum_exotic["profile_matched"])

        no_crops = analyze_farm_crops_weather([], snap)
        self.assertTrue(no_crops["analysis_available"])
        self.assertEqual(no_crops["reason_code"], "NO_CROPS_REGISTERED")
        self.assertEqual(no_crops["overall_level"], "No Crops")

        no_weather = analyze_farm_crops_weather([exotic], None)
        self.assertFalse(no_weather["analysis_available"])
        self.assertEqual(no_weather["reason_code"], "WEATHER_UNAVAILABLE")


class TestCropWeatherRisksAPI(unittest.TestCase):
    """Integration, security, and caching tests for /api/weather/crop-risks and enriched /farm-advisory."""

    @classmethod
    def setUpClass(cls):
        cls.client = flask_app.test_client()
        cls.user1_id = 1
        cls.user2_id = 11
        cls.token1 = create_access_token(cls.user1_id)
        cls.token2 = create_access_token(cls.user2_id)
        cls.headers1 = {"Authorization": f"Bearer {cls.token1}"}

    def setUp(self):
        clear_weather_cache()

    def tearDown(self):
        clear_weather_cache()

    def test_01_crop_risks_requires_auth_and_validates_params(self):
        """Unauthenticated calls return 401; invalid crop_id returns 400."""
        res_unauth = self.client.get("/api/weather/crop-risks")
        self.assertEqual(res_unauth.status_code, 401)

        res_bad = self.client.get("/api/weather/crop-risks?crop_id=invalid", headers=self.headers1)
        self.assertEqual(res_bad.status_code, 400)

    def test_02_tenant_isolation_blocks_other_users_farm_and_crop(self):
        """Farmer 1 cannot query Farmer 2's farm_id or crop_id."""
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id FROM farms WHERE user_id = %s LIMIT 1", (self.user2_id,))
        other_farm = cur.fetchone()
        cur.execute("SELECT id FROM crops WHERE user_id = %s LIMIT 1", (self.user2_id,))
        other_crop = cur.fetchone()
        cur.close()
        conn.close()

        if other_farm:
            res = self.client.get(f"/api/weather/crop-risks?farm_id={other_farm['id']}", headers=self.headers1)
            self.assertEqual(res.status_code, 404)
            self.assertEqual(res.get_json()["error_code"], "FARM_NOT_FOUND")

        if other_crop:
            res = self.client.get(f"/api/weather/crop-risks?crop_id={other_crop['id']}", headers=self.headers1)
            self.assertEqual(res.status_code, 404)
            self.assertEqual(res.get_json()["error_code"], "CROP_NOT_FOUND")

    @patch("utils.weather_advisory_engine.requests.get")
    def test_03_weather_cache_prevents_duplicate_api_calls_and_does_not_mutate_db(self, mock_get):
        """
        Calling /farm-advisory then /crop-risks reuses cached WeatherAPI data (1 HTTP call total),
        ?refresh=true bypasses cache, and irrigation_history/crop_plans row counts remain unchanged.
        """
        raw, _ = _make_snapshot(temp_c=31.5, f_max=34.0, f_min=19.0, f_rain=0.0, f_hum=45)
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw
        mock_get.return_value = mock_resp

        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT COUNT(*) AS cnt FROM irrigation_history WHERE user_id = %s", (self.user1_id,))
        irrig_before = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM crop_plans WHERE user_id = %s", (self.user1_id,))
        plans_before = cur.fetchone()["cnt"]
        cur.close()
        conn.close()

        # First call -> miss cache, hits upstream once
        res1 = self.client.get("/api/weather/farm-advisory?farm_id=2", headers=self.headers1)
        self.assertEqual(res1.status_code, 200)
        d1 = res1.get_json()
        self.assertFalse(d1["cache_hit"])
        self.assertIn("crop_risk_analysis", d1)
        self.assertEqual(mock_get.call_count, 1)

        # Second call to /crop-risks -> hits cache cleanly (0 extra upstream calls)
        res2 = self.client.get("/api/weather/crop-risks?farm_id=2", headers=self.headers1)
        self.assertEqual(res2.status_code, 200)
        d2 = res2.get_json()
        self.assertTrue(d2["cache_hit"])
        self.assertEqual(mock_get.call_count, 1)

        # Explicit refresh -> bypasses cache cleanly
        res3 = self.client.get("/api/weather/crop-risks?farm_id=2&refresh=true", headers=self.headers1)
        self.assertEqual(res3.status_code, 200)
        self.assertFalse(res3.get_json()["cache_hit"])
        self.assertEqual(mock_get.call_count, 2)

        # Confirm zero side-effect mutations to irrigation_history or crop_plans
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT COUNT(*) AS cnt FROM irrigation_history WHERE user_id = %s", (self.user1_id,))
        irrig_after = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM crop_plans WHERE user_id = %s", (self.user1_id,))
        plans_after = cur.fetchone()["cnt"]
        cur.close()
        conn.close()

        self.assertEqual(irrig_before, irrig_after)
        self.assertEqual(plans_before, plans_after)


if __name__ == "__main__":
    unittest.main()
