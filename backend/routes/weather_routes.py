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
from utils.crop_weather_risk_engine import analyze_farm_crops_weather
from utils.weather_alert_engine import (
    sync_weather_alerts_for_user,
    get_weather_alerts_summary,
)
from routes.notification_routes import _dispatch_push_to_user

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

        if response.status_code in (401, 403):
            return jsonify({
                "status": "error",
                "message": "Weather provider rejected the request. Check server weather API credentials."
            }), response.status_code

        if not response.ok:
            return jsonify({
                "status": "error",
                "message": "Unable to fetch location suggestions right now."
            }), response.status_code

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


def _load_farm_crops_and_plans(cursor, user_id, farm_id, farm_name="", crop_id_filter=None):
    """Load farmer's active registered crops and active/planned crop plans for a specific farm."""
    items = []

    if crop_id_filter is not None:
        cursor.execute("""
            SELECT id, farm_id, crop_name, variety, planting_date, expected_harvest_date, growth_status
            FROM crops
            WHERE user_id = %s AND id = %s
        """, (user_id, crop_id_filter))
        row = cursor.fetchone()
        if not row:
            return None  # Indicates requested crop_id not found or unauthorized
        if farm_id is not None and row.get("farm_id") != farm_id:
            return []
        items.append({
            "id": row["id"],
            "source": "crop",
            "farm_id": row.get("farm_id"),
            "farm_name": farm_name,
            "crop_name": row.get("crop_name") or "",
            "variety": row.get("variety") or "",
            "planting_date": row.get("planting_date"),
            "expected_harvest_date": row.get("expected_harvest_date"),
            "growth_status": row.get("growth_status") or "",
        })
        return items

    # 1. Active registered crops on this farm (exclude already Harvested)
    cursor.execute("""
        SELECT id, farm_id, crop_name, variety, planting_date, expected_harvest_date, growth_status
        FROM crops
        WHERE user_id = %s AND farm_id = %s AND COALESCE(growth_status, '') != 'Harvested'
        ORDER BY planting_date DESC, id DESC
    """, (user_id, farm_id))
    for r in cursor.fetchall() or []:
        items.append({
            "id": r["id"],
            "source": "crop",
            "farm_id": r.get("farm_id"),
            "farm_name": farm_name,
            "crop_name": r.get("crop_name") or "",
            "variety": r.get("variety") or "",
            "planting_date": r.get("planting_date"),
            "expected_harvest_date": r.get("expected_harvest_date"),
            "growth_status": r.get("growth_status") or "",
        })

    # 2. Active / Planned crop plans on this farm
    cursor.execute("""
        SELECT id, farm_id, crop_name, variety, planned_sowing_date, expected_harvest_date, status
        FROM crop_plans
        WHERE user_id = %s AND farm_id = %s AND status IN ('Planned', 'In Progress')
        ORDER BY planned_sowing_date ASC, id DESC
    """, (user_id, farm_id))
    for p in cursor.fetchall() or []:
        plan_status = "Newly Planted" if p.get("status") == "In Progress" else ""
        items.append({
            "id": p["id"],
            "source": "crop_plan",
            "farm_id": p.get("farm_id"),
            "farm_name": farm_name,
            "crop_name": p.get("crop_name") or "",
            "variety": p.get("variety") or "",
            "planting_date": p.get("planned_sowing_date"),
            "expected_harvest_date": p.get("expected_harvest_date"),
            "growth_status": plan_status,
        })

    return items


@weather_bp.route("/farm-advisory", methods=["GET"])
def get_farm_weather_advisory():
    """
    Authenticated endpoint returning real-time weather, forecast, basic weather risk advisory,
    and crop-specific weather risk analysis & recommendations for a farmer's registered farm location.
    Enforces strict JWT authentication and farmer-level farm ownership isolation.
    Endpoint: GET /api/weather/farm-advisory?farm_id=<optional_id>&days=5&refresh=false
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

    bypass_cache = request.args.get("refresh", "").strip().lower() in ("1", "true", "yes")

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

        # Fetch farmer's registered crops/plans for this farm
        crops_and_plans = _load_farm_crops_and_plans(
            cursor, user_id, selected_farm["id"], selected_farm["farm_name"]
        )

        # Fetch live weather via WeatherAPI engine (reusing cache unless refresh=true)
        fetch_result = fetch_weather_for_location(farm_location, days=days_int, use_cache=not bypass_cache)
        if not fetch_result["ok"]:
            return jsonify({
                "status": "error",
                "weather_available": False,
                "error_code": fetch_result["error_code"],
                "message": fetch_result["message"],
                "farms": farms,
                "selected_farm": selected_farm,
                "fetched_at": fetch_result["fetched_at"],
                "cache_hit": False,
                "thresholds": active_thresholds,
                "crop_risk_analysis": analyze_farm_crops_weather(crops_and_plans, None),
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
                "cache_hit": fetch_result.get("cache_hit", False),
                "thresholds": active_thresholds,
                "crop_risk_analysis": analyze_farm_crops_weather(crops_and_plans, None),
            }), 502

        risk_assessment = assess_weather_risks(snapshot, thresholds=active_thresholds)
        crop_risk_analysis = analyze_farm_crops_weather(crops_and_plans, snapshot)

        # Synchronize smart weather alerts (uses cached forecast just fetched -> 0 duplicate API calls)
        weather_alerts_summary = {"counts": {"active": 0, "resolved": 0, "unread": 0, "total": 0}, "alerts": []}
        try:
            sync_weather_alerts_for_user(
                connection,
                cursor,
                user_id,
                farm_id=selected_farm["id"],
                use_cache=True,
                dispatch_push_fn=None,
            )
            weather_alerts_summary = get_weather_alerts_summary(cursor, user_id, farm_id=selected_farm["id"])
        except Exception as sync_err:
            print(f"Warning: weather alerts sync skipped: {sync_err}")

        return jsonify({
            "status": "success",
            "weather_available": True,
            "farms": farms,
            "selected_farm": selected_farm,
            "location_resolved": snapshot["location_resolved"],
            "last_updated": snapshot["current"]["last_updated"],
            "fetched_at": fetch_result["fetched_at"],
            "cache_hit": fetch_result.get("cache_hit", False),
            "current": snapshot["current"],
            "forecast": snapshot["forecast"],
            "forecast_available": snapshot["forecast_available"],
            "risk_assessment": risk_assessment,
            "crop_risk_analysis": crop_risk_analysis,
            "weather_alerts_summary": weather_alerts_summary,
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


@weather_bp.route("/crop-risks", methods=["GET"])
def get_crop_weather_risks():
    """
    Focused authenticated endpoint returning crop-specific weather risk analysis
    and practical recommendations using cached WeatherAPI forecast when available.
    Endpoint: GET /api/weather/crop-risks?farm_id=<optional_id>&crop_id=<optional_id>&days=5
    """
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_farm_id = request.args.get("farm_id", "").strip()
    requested_farm_id = None
    if raw_farm_id:
        try:
            requested_farm_id = int(raw_farm_id)
            if requested_farm_id <= 0:
                raise ValueError()
        except ValueError:
            return jsonify({"status": "error", "message": "Invalid farm_id parameter."}), 400

    raw_crop_id = request.args.get("crop_id", "").strip()
    requested_crop_id = None
    if raw_crop_id:
        try:
            requested_crop_id = int(raw_crop_id)
            if requested_crop_id <= 0:
                raise ValueError()
        except ValueError:
            return jsonify({"status": "error", "message": "Invalid crop_id parameter."}), 400

    raw_days = request.args.get("days", "5").strip()
    try:
        days_int = max(1, min(5, int(raw_days)))
    except ValueError:
        days_int = 5

    bypass_cache = request.args.get("refresh", "").strip().lower() in ("1", "true", "yes")

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("""
            SELECT id, farm_name, location
            FROM farms
            WHERE user_id = %s
            ORDER BY created_at DESC, id DESC
        """, (user_id,))
        farms = cursor.fetchall() or []

        if not farms:
            return jsonify({
                "status": "success",
                "weather_available": False,
                "error_code": "NO_FARMS",
                "crop_risk_analysis": analyze_farm_crops_weather([], None),
            }), 200

        if requested_farm_id is not None:
            selected_farm = next((f for f in farms if f["id"] == requested_farm_id), None)
            if not selected_farm:
                return jsonify({"status": "error", "error_code": "FARM_NOT_FOUND", "message": "Farm not found or access denied."}), 404
        else:
            selected_farm = next((f for f in farms if (f.get("location") or "").strip()), farms[0])

        crops_and_plans = _load_farm_crops_and_plans(
            cursor, user_id, selected_farm["id"], selected_farm.get("farm_name") or "", crop_id_filter=requested_crop_id
        )
        if crops_and_plans is None:
            return jsonify({"status": "error", "error_code": "CROP_NOT_FOUND", "message": "Crop not found or access denied."}), 404

        farm_location = (selected_farm.get("location") or "").strip()
        if not farm_location:
            return jsonify({
                "status": "success",
                "weather_available": False,
                "error_code": "NO_FARM_LOCATION",
                "selected_farm": selected_farm,
                "crop_risk_analysis": analyze_farm_crops_weather(crops_and_plans, None),
            }), 200

        fetch_result = fetch_weather_for_location(farm_location, days=days_int, use_cache=not bypass_cache)
        if not fetch_result["ok"]:
            return jsonify({
                "status": "error",
                "weather_available": False,
                "error_code": fetch_result["error_code"],
                "message": fetch_result["message"],
                "selected_farm": selected_farm,
                "crop_risk_analysis": analyze_farm_crops_weather(crops_and_plans, None),
            }), fetch_result["status_code"]

        snapshot = format_weather_snapshot(fetch_result["raw_data"])
        crop_risk_analysis = analyze_farm_crops_weather(crops_and_plans, snapshot)

        return jsonify({
            "status": "success",
            "weather_available": True,
            "selected_farm": selected_farm,
            "cache_hit": fetch_result.get("cache_hit", False),
            "last_updated": snapshot["current"]["last_updated"],
            "fetched_at": fetch_result["fetched_at"],
            "crop_risk_analysis": crop_risk_analysis,
        }), 200

    except Exception as e:
        print(f"Error in get_crop_weather_risks: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to analyze crop weather risks right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@weather_bp.route("/alerts", methods=["GET"])
def list_weather_alerts():
    """
    Return persisted smart weather alerts and active/resolved/unread counts
    for the authenticated farmer, optionally filtered by farm_id and status.
    Endpoint: GET /api/weather/alerts?farm_id=<optional_id>&status=all|active|resolved
    """
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_farm_id = request.args.get("farm_id", "").strip()
    requested_farm_id = None
    if raw_farm_id:
        try:
            requested_farm_id = int(raw_farm_id)
            if requested_farm_id <= 0:
                raise ValueError()
        except ValueError:
            return jsonify({"status": "error", "message": "Invalid farm_id parameter."}), 400

    status_filter = request.args.get("status", "all").strip().lower()
    if status_filter not in ("all", "active", "resolved"):
        return jsonify({"status": "error", "message": "Invalid status filter. Use all, active, or resolved."}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if requested_farm_id is not None:
            cursor.execute("SELECT id FROM farms WHERE id = %s AND user_id = %s", (requested_farm_id, user_id))
            if not cursor.fetchone():
                return jsonify({"status": "error", "error_code": "FARM_NOT_FOUND", "message": "Farm not found or access denied."}), 404

        summary = get_weather_alerts_summary(cursor, user_id, farm_id=requested_farm_id, status_filter=status_filter)

        cursor.execute("SELECT COUNT(*) AS cnt FROM push_subscriptions WHERE user_id = %s", (user_id,))
        sub_cnt = int(cursor.fetchone()["cnt"] or 0)

        return jsonify({
            "status": "success",
            "counts": summary["counts"],
            "alerts": summary["alerts"],
            "has_push_subscription": sub_cnt > 0,
        }), 200
    except Exception as e:
        print(f"Error listing weather alerts: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not retrieve weather alerts."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@weather_bp.route("/alerts/sync", methods=["POST"])
def sync_weather_alerts_endpoint():
    """
    Synchronize weather risk alerts from WeatherAPI forecasts across the farmer's registered
    farms and crops, updating Notification Center and dispatching Web Push when subscribed & permitted.
    Endpoint: POST /api/weather/alerts/sync?farm_id=<optional>&refresh=<optional_bool>
    """
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True) or {}
    raw_farm_id = request.args.get("farm_id", str(data.get("farm_id") or "")).strip()
    requested_farm_id = None
    if raw_farm_id:
        try:
            requested_farm_id = int(raw_farm_id)
            if requested_farm_id <= 0:
                raise ValueError()
        except ValueError:
            return jsonify({"status": "error", "message": "Invalid farm_id parameter."}), 400

    bypass_cache = (
        request.args.get("refresh", "").strip().lower() in ("1", "true", "yes")
        or bool(data.get("refresh", False))
    )

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if requested_farm_id is not None:
            cursor.execute("SELECT id FROM farms WHERE id = %s AND user_id = %s", (requested_farm_id, user_id))
            if not cursor.fetchone():
                return jsonify({"status": "error", "error_code": "FARM_NOT_FOUND", "message": "Farm not found or access denied."}), 404

        sync_res = sync_weather_alerts_for_user(
            connection,
            cursor,
            user_id,
            farm_id=requested_farm_id,
            use_cache=not bypass_cache,
            dispatch_push_fn=_dispatch_push_to_user,
        )
        summary = get_weather_alerts_summary(cursor, user_id, farm_id=requested_farm_id, status_filter="all")

        return jsonify({
            "status": "success",
            "sync_result": sync_res,
            "counts": summary["counts"],
            "alerts": summary["alerts"],
            "push_delivery": sync_res.get("push_delivery"),
        }), 200
    except Exception as e:
        print(f"Error syncing weather alerts: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to sync weather alerts right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
