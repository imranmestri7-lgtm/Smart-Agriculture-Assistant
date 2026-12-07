import os
import requests
from dotenv import load_dotenv
from flask import Blueprint, jsonify, request
from config import get_db_connection
from utils.auth_tokens import get_user_id_from_token
from utils.weather_advisory_engine import (
    WEATHER_API_BASE_URL,
    get_weather_api_key,
    get_weather_thresholds,
    fetch_weather_for_location,
    format_weather_snapshot,
    assess_weather_risks,
)

weather_bp = Blueprint("weather", __name__, url_prefix="/api/weather")

# Ensure backend/.env is loaded
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _authenticate():
    """Extract and validate authenticated farmer user_id from Bearer JWT token."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None, (jsonify({
            "status": "error",
            "message": "Authentication required. Please log in."
        }), 401)

    token = auth_header[len("Bearer "):].strip()
    user_id = get_user_id_from_token(token)
    if user_id is None:
        return None, (jsonify({
            "status": "error",
            "message": "Invalid or expired login token. Please log in again."
        }), 401)

    return user_id, None


@weather_bp.route("/search", methods=["GET"])
def search_locations():
    """
    Search location autocomplete suggestions via server-side WeatherAPI proxy.
    Endpoint: GET /api/weather/search?q=<query>
    """
    api_key = get_weather_api_key()
    if not api_key:
        return jsonify({
            "status": "error",
            "message": "Weather service is not configured on the server."
        }), 503

    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify([]), 200

    try:
        url = f"{WEATHER_API_BASE_URL}/search.json"
        params = {
            "key": api_key,
            "q": query
        }
        response = requests.get(url, params=params, timeout=5)

        if response.status_code == 429:
            return jsonify({
                "status": "error",
                "message": "Weather provider rate limit reached. Please try again shortly."
            }), 429

        if not response.ok:
            return jsonify([]), response.status_code

        locations = response.json()

        # Preserve the existing client behavior: filter for India locations
        india_locations = [
            loc for loc in locations
            if loc.get("country") == "India"
        ]

        # Return up to 5 suggestions
        return jsonify(india_locations[:5]), 200

    except requests.exceptions.RequestException as error:
        # Avoid logging the full URL/query parameters to protect API key
        print(f"Weather search request failed: {type(error).__name__}")
        return jsonify({
            "status": "error",
            "message": "Unable to connect to weather provider."
        }), 502


@weather_bp.route("/forecast", methods=["GET"])
def get_forecast():
    """
    Retrieve current weather and 5-day forecast via server-side WeatherAPI proxy.
    Endpoint: GET /api/weather/forecast?q=<location>&days=5
    """
    api_key = get_weather_api_key()
    if not api_key:
        return jsonify({
            "status": "error",
            "message": "Weather service is not configured on the server."
        }), 503

    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({
            "status": "error",
            "message": "Location query parameter 'q' is required."
        }), 400

    days = request.args.get("days", 5)

    try:
        url = f"{WEATHER_API_BASE_URL}/forecast.json"
        params = {
            "key": api_key,
            "q": query,
            "days": days,
            "aqi": "no",
            "alerts": "no"
        }
        response = requests.get(url, params=params, timeout=8)

        if response.status_code == 429:
            return jsonify({
                "status": "error",
                "message": "Weather provider rate limit reached. Please try again shortly."
            }), 429

        # If first attempt fails (e.g. "Pune, India"), try fallback by stripping trailing country/state
        if not response.ok and "," in query:
            base_query = query.split(",")[0].strip()
            fallback_params = {
                "key": api_key,
                "q": base_query,
                "days": days,
                "aqi": "no",
                "alerts": "no"
            }
            fallback_response = requests.get(url, params=fallback_params, timeout=8)
            if fallback_response.ok:
                return jsonify(fallback_response.json()), 200

        if not response.ok:
            error_data = response.json() if response.headers.get("Content-Type", "").startswith("application/json") else {}
            return jsonify({
                "status": "error",
                "message": error_data.get("error", {}).get("message", "Weather data is not available for this location.")
            }), response.status_code

        return jsonify(response.json()), 200

    except requests.exceptions.RequestException as error:
        # Avoid logging the full URL/query parameters to protect API key
        print(f"Weather forecast request failed: {type(error).__name__}")
        return jsonify({
            "status": "error",
            "message": "Unable to connect to weather provider."
        }), 502


@weather_bp.route("/thresholds", methods=["GET"])
def get_advisory_thresholds():
    """Return active agricultural weather risk thresholds and guidance references."""
    thresholds = get_weather_thresholds()
    return jsonify({
        "status": "success",
        "thresholds": thresholds,
        "references": [
            "India Meteorological Department (IMD) Agromet Rainfall & Heat Wave Thresholds",
            "ICAR / FAO Spray Drift Wind & Crop Water Stress Guidelines"
        ]
    }), 200


@weather_bp.route("/farm-advisory", methods=["GET"])
def get_farm_weather_advisory():
    """
    Authenticated endpoint returning real-time weather, forecast, and basic agricultural
    weather risk advisory for a farmer's registered farm location.
    Enforces strict JWT authentication and farmer-level farm ownership isolation.
    Endpoint: GET /api/weather/farm-advisory?farm_id=<optional_id>&days=5
    """
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    # Parse and validate optional farm_id parameter
    raw_farm_id = request.args.get("farm_id", "").strip()
    requested_farm_id = None
    if raw_farm_id:
        try:
            requested_farm_id = int(raw_farm_id)
            if requested_farm_id <= 0:
                raise ValueError("must be positive")
        except ValueError:
            return jsonify({
                "status": "error",
                "weather_available": False,
                "message": "Invalid farm_id parameter."
            }), 400

    # Parse and validate days parameter
    raw_days = request.args.get("days", "5").strip()
    try:
        days_int = max(1, min(5, int(raw_days)))
    except ValueError:
        days_int = 5

    # Parse optional configurable threshold overrides from query args
    threshold_override_keys = (
        "rain_moderate_mm",
        "rain_high_mm",
        "rain_chance_pct",
        "temp_moderate_c",
        "temp_high_c",
        "wind_moderate_kph",
        "wind_high_kph",
        "dry_humidity_max_pct",
        "dry_temp_min_c",
        "dry_consecutive_days",
    )
    overrides = {}
    for tk in threshold_override_keys:
        val = request.args.get(tk)
        if val is not None and val.strip() != "":
            overrides[tk] = val.strip()

    try:
        active_thresholds = get_weather_thresholds(overrides if overrides else None)
    except ValueError as val_err:
        return jsonify({
            "status": "error",
            "weather_available": False,
            "message": str(val_err)
        }), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        # Fetch all farms strictly owned by the authenticated farmer
        cursor.execute("""
            SELECT id, farm_name, location, CAST(total_area AS CHAR) AS total_area, area_unit
            FROM farms
            WHERE user_id = %s
            ORDER BY created_at DESC, id DESC
        """, (user_id,))
        farm_rows = cursor.fetchall() or []

        farms = []
        for f in farm_rows:
            farms.append({
                "id": f["id"],
                "farm_name": f.get("farm_name") or "",
                "location": f.get("location") or "",
                "total_area": float(f["total_area"]) if f.get("total_area") else 0.0,
                "area_unit": f.get("area_unit") or "acre",
            })

        if not farms:
            return jsonify({
                "status": "success",
                "weather_available": False,
                "error_code": "NO_FARMS",
                "message": "No registered farms found. Register a farm with a location to view weather advisories.",
                "farms": [],
                "selected_farm": None,
                "thresholds": active_thresholds,
            }), 200

        # Validate selected farm belongs strictly to this farmer
        selected_farm = None
        if requested_farm_id is not None:
            selected_farm = next((f for f in farms if f["id"] == requested_farm_id), None)
            if not selected_farm:
                return jsonify({
                    "status": "error",
                    "weather_available": False,
                    "error_code": "FARM_NOT_FOUND",
                    "message": "Selected farm was not found or access is denied."
                }), 404
        else:
            # Default to the first farm that has a location, or first farm overall
            selected_farm = next((f for f in farms if f["location"].strip()), farms[0])

        farm_location = (selected_farm.get("location") or "").strip()
        if not farm_location:
            return jsonify({
                "status": "success",
                "weather_available": False,
                "error_code": "NO_FARM_LOCATION",
                "message": f"Farm '{selected_farm['farm_name']}' does not have a location set yet.",
                "farms": farms,
                "selected_farm": selected_farm,
                "thresholds": active_thresholds,
            }), 200

        # Fetch live weather via WeatherAPI engine
        fetch_result = fetch_weather_for_location(farm_location, days=days_int)
        if not fetch_result["ok"]:
            return jsonify({
                "status": "error",
                "weather_available": False,
                "error_code": fetch_result["error_code"],
                "message": fetch_result["message"],
                "farms": farms,
                "selected_farm": selected_farm,
                "fetched_at": fetch_result["fetched_at"],
                "thresholds": active_thresholds,
            }), fetch_result["status_code"]

        snapshot = format_weather_snapshot(fetch_result["raw_data"])
        if not snapshot:
            return jsonify({
                "status": "error",
                "weather_available": False,
                "error_code": "INVALID_WEATHER_DATA",
                "message": "Weather data could not be parsed for this farm location.",
                "farms": farms,
                "selected_farm": selected_farm,
                "fetched_at": fetch_result["fetched_at"],
                "thresholds": active_thresholds,
            }), 502

        risk_assessment = assess_weather_risks(snapshot, thresholds=active_thresholds)

        return jsonify({
            "status": "success",
            "weather_available": True,
            "farms": farms,
            "selected_farm": selected_farm,
            "location_resolved": snapshot["location_resolved"],
            "last_updated": snapshot["current"]["last_updated"],
            "fetched_at": fetch_result["fetched_at"],
            "current": snapshot["current"],
            "forecast": snapshot["forecast"],
            "forecast_available": snapshot["forecast_available"],
            "risk_assessment": risk_assessment,
        }), 200

    except Exception as e:
        print(f"Error in farm_weather_advisory: {type(e).__name__}: {e}")
        return jsonify({
            "status": "error",
            "weather_available": False,
            "error_code": "INTERNAL_ERROR",
            "message": "Unable to retrieve farm weather advisory right now."
        }), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
