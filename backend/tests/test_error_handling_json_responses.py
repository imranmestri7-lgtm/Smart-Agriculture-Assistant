"""
Tests for consistent JSON HTTP error responses (400, 401, 403, 404, 405, 500)
and upstream 403 proxy handling in AgriSmart Flask backend.
"""

import unittest
from unittest.mock import patch, MagicMock

from backend.app import app as flask_app


class TestConsistentJsonErrorResponses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = flask_app.test_client()

    def test_01_method_not_allowed_405_returns_json(self):
        """Wrong HTTP method on API endpoint must return JSON 405, not Werkzeug HTML."""
        res = self.client.delete("/api/auth/login")
        self.assertEqual(res.status_code, 405)
        self.assertIn("application/json", res.content_type)
        data = res.get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("method", data["message"].lower())

    def test_02_forbidden_403_static_guards_return_json(self):
        """Static guard 403 blocks must return JSON with status='error', never plain text."""
        for path in ["/.env", "/backend/app.py", "/.git/config"]:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 403)
            self.assertIn("application/json", res.content_type)
            data = res.get_json()
            self.assertEqual(data["status"], "error")
            self.assertEqual(data["message"], "Access denied.")

    def test_03_unmatched_api_404_returns_json(self):
        """Unknown /api/* paths return JSON 404."""
        res = self.client.get("/api/does-not-exist")
        self.assertEqual(res.status_code, 404)
        self.assertIn("application/json", res.content_type)
        data = res.get_json()
        self.assertEqual(data["status"], "error")

    @patch("routes.weather_routes.get_weather_api_key", return_value="dummy-key")
    @patch("routes.weather_routes.requests.get")
    def test_04_weather_search_upstream_403_returns_json_error(self, mock_get, _mock_key):
        """When upstream WeatherAPI returns plain-text 403 Forbidden., /api/weather/search returns JSON."""
        resp = MagicMock(ok=False, status_code=403, text="Forbidden.")
        mock_get.return_value = resp

        res = self.client.get("/api/weather/search?q=Nashik")
        self.assertEqual(res.status_code, 403)
        self.assertIn("application/json", res.content_type)
        data = res.get_json()
        self.assertEqual(data["status"], "error")

    @patch("routes.weather_routes.get_weather_api_key", return_value="dummy-key")
    @patch("routes.weather_routes.requests.get")
    def test_05_weather_forecast_upstream_403_plaintext_returns_json_error(self, mock_get, _mock_key):
        """When upstream WeatherAPI returns plain-text 403 Forbidden., /api/weather/forecast returns JSON."""
        resp = MagicMock(ok=False, status_code=403, headers={"Content-Type": "text/plain"}, text="Forbidden.")
        mock_get.return_value = resp

        res = self.client.get("/api/weather/forecast?q=Nashik&days=5")
        self.assertEqual(res.status_code, 403)
        self.assertIn("application/json", res.content_type)
        data = res.get_json()
        self.assertEqual(data["status"], "error")


if __name__ == "__main__":
    unittest.main()
