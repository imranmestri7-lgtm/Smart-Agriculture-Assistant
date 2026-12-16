"""
AgriSmart - Feature Upgrade 10, Part 1: Smart Weather Advisory Engine
Provides:
- Configurable meteorological risk thresholds grounded in IMD / ICAR / FAO guidance
- Safe WeatherAPI location resolution (including common Indian city name aliases)
- Current + multi-day forecast retrieval with graceful handling of errors, timeouts, missing data, and rate limits
- Basic weather risk detection (Heavy Rainfall, High Temperature, Strong Wind, Dry Conditions)
- Explicit distinction between potential forecast-based weather risks and confirmed field crop damage
"""

import os
import threading
import time
from datetime import datetime, timezone, timedelta
import requests
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

WEATHER_API_BASE_URL = "https://api.weatherapi.com/v1"

# Thread-safe in-memory WeatherAPI cache to avoid duplicate upstream API calls
_WEATHER_CACHE_LOCK = threading.Lock()
_WEATHER_CACHE = {}  # (location_key, days_int) -> {"expires_at": float, "raw_data": dict, "fetched_at": str}


def _get_cache_ttl_seconds():
    try:
        return max(0, int(os.getenv("WEATHER_CACHE_TTL_SECONDS", "600")))
    except ValueError:
        return 600


def clear_weather_cache():
    """Clear cached weather responses (used for manual refresh or isolated tests)."""
    with _WEATHER_CACHE_LOCK:
        _WEATHER_CACHE.clear()

# Common Indian agricultural location aliases where WeatherAPI's search index uses legacy spellings
INDIA_LOCATION_ALIASES = {
    "nashik": "Nasik",
    "chhatrapati sambhajinagar": "Aurangabad",
    "sambhajinagar": "Aurangabad",
    "dharashiv": "Osmanabad",
    "ahilyanagar": "Ahmednagar",
    "bengaluru": "Bangalore",
    "belagavi": "Belgaum",
    "kalaburagi": "Gulbarga",
    "mysuru": "Mysore",
    "mangaluru": "Mangalore",
    "shivamogga": "Shimoga",
    "vijayapura": "Bijapur",
    "gurugram": "Gurgaon",
    "prayagraj": "Allahabad",
    "kozhikode": "Calicut",
    "thiruvananthapuram": "Trivandrum",
    "pondicherry": "Puducherry",
}

# Reliable agricultural risk thresholds grounded in IMD Agromet Advisories & ICAR / FAO crop guidance:
# - Heavy Rainfall: >=15 mm/day moderate field saturation risk; >=35 mm/day (or >=85% prob) heavy rain/waterlogging risk (IMD Agromet)
# - High Temperature: >=35 C thermal stress onset; >=40 C severe heat wave/thermal stress threshold (IMD Plains Heat Threshold)
# - Strong Wind: >=25 km/h pesticide/spray drift limit (FAO/ICAR); >=40 km/h mechanical crop lodging risk
# - Dry Conditions: <=35% humidity with <2 mm rain & >=30 C temperature (high evaporative demand / dry spell onset)
DEFAULT_THRESHOLDS = {
    "rain_moderate_mm": 15.0,
    "rain_high_mm": 35.0,
    "rain_chance_pct": 75.0,
    "temp_moderate_c": 35.0,
    "temp_high_c": 40.0,
    "wind_moderate_kph": 25.0,
    "wind_high_kph": 40.0,
    "dry_humidity_max_pct": 35.0,
    "dry_temp_min_c": 30.0,
    "dry_consecutive_days": 3,
}

THRESHOLD_BOUNDS = {
    "rain_moderate_mm": (1.0, 200.0),
    "rain_high_mm": (5.0, 300.0),
    "rain_chance_pct": (10.0, 100.0),
    "temp_moderate_c": (20.0, 55.0),
    "temp_high_c": (25.0, 60.0),
    "wind_moderate_kph": (5.0, 150.0),
    "wind_high_kph": (10.0, 200.0),
    "dry_humidity_max_pct": (5.0, 70.0),
    "dry_temp_min_c": (15.0, 50.0),
    "dry_consecutive_days": (1, 10),
}

DISCLAIMER_TEXT = (
    "Potential weather risk advisory generated from live forecast thresholds only — "
    "not a confirmed report of field crop damage or pest/disease loss."
)


def _safe_float(val, default=None):
    """Safely convert a value to float without raising TypeError/ValueError."""
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=None):
    """Safely convert a value to int without raising TypeError/ValueError."""
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def get_weather_api_key():
    """Retrieve WeatherAPI key exclusively from server environment variables."""
    return os.getenv("WEATHER_API_KEY", "").strip()


def get_weather_thresholds(overrides=None):
    """
    Build active weather risk thresholds from defaults, environment variables,
    and optional validated per-request overrides.
    """
    thresholds = dict(DEFAULT_THRESHOLDS)

    env_map = {
        "rain_moderate_mm": "WEATHER_RISK_RAIN_MODERATE_MM",
        "rain_high_mm": "WEATHER_RISK_RAIN_HIGH_MM",
        "rain_chance_pct": "WEATHER_RISK_RAIN_CHANCE_PCT",
        "temp_moderate_c": "WEATHER_RISK_TEMP_MODERATE_C",
        "temp_high_c": "WEATHER_RISK_TEMP_HIGH_C",
        "wind_moderate_kph": "WEATHER_RISK_WIND_MODERATE_KPH",
        "wind_high_kph": "WEATHER_RISK_WIND_HIGH_KPH",
        "dry_humidity_max_pct": "WEATHER_RISK_DRY_HUMIDITY_PCT",
        "dry_temp_min_c": "WEATHER_RISK_DRY_TEMP_MIN_C",
        "dry_consecutive_days": "WEATHER_RISK_DRY_DAYS",
    }

    for key, env_var in env_map.items():
        raw = os.getenv(env_var, "").strip()
        if raw:
            parsed = _safe_int(raw) if key == "dry_consecutive_days" else _safe_float(raw)
            if parsed is not None:
                low, high = THRESHOLD_BOUNDS[key]
                thresholds[key] = max(low, min(high, parsed))

    if overrides and isinstance(overrides, dict):
        for key, raw in overrides.items():
            if key not in THRESHOLD_BOUNDS or raw is None or raw == "":
                continue
            parsed = _safe_int(raw) if key == "dry_consecutive_days" else _safe_float(raw)
            if parsed is None:
                raise ValueError(f"Invalid threshold value for '{key}': must be a number.")
            low, high = THRESHOLD_BOUNDS[key]
            if parsed < low or parsed > high:
                raise ValueError(f"Threshold '{key}' must be between {low} and {high}.")
            thresholds[key] = parsed

    # Ensure logical ordering where moderate <= high
    if thresholds["rain_high_mm"] < thresholds["rain_moderate_mm"]:
        thresholds["rain_high_mm"] = thresholds["rain_moderate_mm"]
    if thresholds["temp_high_c"] < thresholds["temp_moderate_c"]:
        thresholds["temp_high_c"] = thresholds["temp_moderate_c"]
    if thresholds["wind_high_kph"] < thresholds["wind_moderate_kph"]:
        thresholds["wind_high_kph"] = thresholds["wind_moderate_kph"]

    return thresholds


def normalize_location_query(raw_location):
    """
    Build prioritized location query candidates for WeatherAPI, handling Indian city aliases
    such as 'Nashik, Maharashtra' -> 'Nasik, Maharashtra'.
    """
    if not raw_location:
        return []

    cleaned = " ".join(str(raw_location).strip().split())
    if not cleaned:
        return []

    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    city = parts[0] if parts else cleaned
    city_lower = city.lower()
    alias_city = INDIA_LOCATION_ALIASES.get(city_lower)

    candidates = []
    if alias_city:
        if len(parts) > 1:
            candidates.append(f"{alias_city}, {', '.join(parts[1:])}")
        candidates.append(alias_city)

    candidates.append(cleaned)
    if len(parts) > 1 and city != cleaned:
        candidates.append(city)

    # Preserve order while deduplicating case-insensitively
    seen = set()
    unique = []
    for c in candidates:
        k = c.lower()
        if k not in seen:
            seen.add(k)
            unique.append(c)
    return unique


def _location_matches_city_hint(returned_loc, raw_location):
    """
    Verify WeatherAPI didn't fuzzy-match a state name to an unrelated village
    (e.g. 'Nashik, Maharashtra' resolving to 'Agva, Maharashtra').
    """
    if not returned_loc or not raw_location:
        return True
    parts = [p.strip().lower() for p in str(raw_location).split(",") if p.strip()]
    if not parts:
        return True

    target_city = parts[0]
    alias_city = INDIA_LOCATION_ALIASES.get(target_city, target_city).lower()
    returned_name = str(returned_loc.get("name", "")).strip().lower()

    if not returned_name:
        return False

    # Accept if either original city or known alias shares prefix/substring with returned name
    if target_city in returned_name or returned_name in target_city:
        return True
    if alias_city in returned_name or returned_name in alias_city:
        return True
    # Accept coordinate queries (e.g. "19.98,73.8")
    if "," in raw_location and all(
        _safe_float(p) is not None for p in raw_location.split(",")[:2]
    ):
        return True
    return False


def fetch_weather_for_location(location_query, days=5, use_cache=True):
    """
    Fetch real-time weather and multi-day forecast from WeatherAPI (reusing short-lived cache
    to prevent duplicate upstream calls when fresh data is already available).
    Returns a structured dict:
      {
        "ok": bool,
        "status_code": int,
        "error_code": str | None,
        "message": str | None,
        "raw_data": dict | None,
        "fetched_at": str (ISO-8601),
        "cache_hit": bool
      }
    """
    api_key = get_weather_api_key()
    now_ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec="seconds")

    if not api_key:
        return {
            "ok": False,
            "status_code": 503,
            "error_code": "SERVICE_NOT_CONFIGURED",
            "message": "Weather service is not configured on the server.",
            "raw_data": None,
            "fetched_at": now_ist,
            "cache_hit": False,
        }

    candidates = normalize_location_query(location_query)
    if not candidates:
        return {
            "ok": False,
            "status_code": 400,
            "error_code": "MISSING_LOCATION",
            "message": "Location query is required to fetch weather data.",
            "raw_data": None,
            "fetched_at": now_ist,
            "cache_hit": False,
        }

    try:
        days_int = max(1, min(5, int(days)))
    except (TypeError, ValueError):
        days_int = 5

    cache_ttl = _get_cache_ttl_seconds()
    cache_key = (" ".join(str(location_query).strip().lower().split()), days_int)

    if use_cache and cache_ttl > 0:
        with _WEATHER_CACHE_LOCK:
            cached = _WEATHER_CACHE.get(cache_key)
            if cached and cached["expires_at"] > time.monotonic():
                return {
                    "ok": True,
                    "status_code": 200,
                    "error_code": None,
                    "message": None,
                    "raw_data": cached["raw_data"],
                    "fetched_at": cached["fetched_at"],
                    "cache_hit": True,
                }

    url = f"{WEATHER_API_BASE_URL}/forecast.json"
    last_error_status = 502
    last_error_code = "PROVIDER_UNAVAILABLE"
    last_error_msg = "Weather data is currently unavailable for this location."
    fallback_mismatched_data = None

    for candidate in candidates:
        try:
            params = {
                "key": api_key,
                "q": candidate,
                "days": days_int,
                "aqi": "no",
                "alerts": "no",
            }
            resp = requests.get(url, params=params, timeout=8)

            if resp.status_code == 429:
                return {
                    "ok": False,
                    "status_code": 429,
                    "error_code": "RATE_LIMIT_EXCEEDED",
                    "message": "Weather provider rate limit reached. Please wait a moment and try again.",
                    "raw_data": None,
                    "fetched_at": now_ist,
                }

            if resp.ok:
                data = resp.json() if resp.content else {}
                if not isinstance(data, dict) or "current" not in data:
                    last_error_status = 502
                    last_error_code = "INCOMPLETE_RESPONSE"
                    last_error_msg = "Weather provider returned incomplete data."
                    continue

                if _location_matches_city_hint(data.get("location"), location_query):
                    if cache_ttl > 0:
                        with _WEATHER_CACHE_LOCK:
                            _WEATHER_CACHE[cache_key] = {
                                "expires_at": time.monotonic() + cache_ttl,
                                "raw_data": data,
                                "fetched_at": now_ist,
                            }
                    return {
                        "ok": True,
                        "status_code": 200,
                        "error_code": None,
                        "message": None,
                        "raw_data": data,
                        "fetched_at": now_ist,
                        "cache_hit": False,
                    }
                # Keep as fallback only if no closer candidate succeeds
                if fallback_mismatched_data is None:
                    fallback_mismatched_data = data
                continue

            # Inspect WeatherAPI error payload safely
            err_body = {}
            try:
                if resp.headers.get("Content-Type", "").startswith("application/json"):
                    err_body = resp.json() or {}
            except Exception:
                err_body = {}

            err_obj = err_body.get("error", {}) if isinstance(err_body, dict) else {}
            err_code_num = err_obj.get("code")
            err_msg = err_obj.get("message")

            if err_code_num in (2007, 2008):
                return {
                    "ok": False,
                    "status_code": 429,
                    "error_code": "RATE_LIMIT_EXCEEDED",
                    "message": "Weather API quota or rate limit exceeded. Please try again later.",
                    "raw_data": None,
                    "fetched_at": now_ist,
                }
            if err_code_num in (1006, 1003, 1005):
                last_error_status = 404
                last_error_code = "LOCATION_NOT_FOUND"
                last_error_msg = err_msg or "Weather data is not available for this location."
            elif resp.status_code in (401, 403):
                last_error_status = 502
                last_error_code = "PROVIDER_AUTH_ERROR"
                last_error_msg = "Weather provider authentication failed on server."
            else:
                last_error_status = resp.status_code if 400 <= resp.status_code < 600 else 502
                last_error_code = "PROVIDER_ERROR"
                last_error_msg = err_msg or "Weather provider returned an error."

        except requests.exceptions.Timeout:
            print("Weather advisory fetch timed out")
            last_error_status = 504
            last_error_code = "PROVIDER_TIMEOUT"
            last_error_msg = "Weather service timed out. Please try again shortly."
        except requests.exceptions.RequestException as err:
            print(f"Weather advisory request failed: {type(err).__name__}")
            last_error_status = 502
            last_error_code = "PROVIDER_UNAVAILABLE"
            last_error_msg = "Unable to connect to weather provider."
        except ValueError:
            last_error_status = 502
            last_error_code = "INVALID_PROVIDER_RESPONSE"
            last_error_msg = "Received invalid response from weather provider."

    if fallback_mismatched_data is not None:
        if cache_ttl > 0:
            with _WEATHER_CACHE_LOCK:
                _WEATHER_CACHE[cache_key] = {
                    "expires_at": time.monotonic() + cache_ttl,
                    "raw_data": fallback_mismatched_data,
                    "fetched_at": now_ist,
                }
        return {
            "ok": True,
            "status_code": 200,
            "error_code": None,
            "message": None,
            "raw_data": fallback_mismatched_data,
            "fetched_at": now_ist,
            "cache_hit": False,
        }

    return {
        "ok": False,
        "status_code": last_error_status,
        "error_code": last_error_code,
        "message": last_error_msg,
        "raw_data": None,
        "fetched_at": now_ist,
        "cache_hit": False,
    }


def format_weather_snapshot(raw_data):
    """
    Normalize raw WeatherAPI response into structured current, forecast, and location dicts.
    Handles missing/partial forecast entries safely without raising KeyError/TypeError.
    """
    if not isinstance(raw_data, dict):
        return None

    loc = raw_data.get("location") or {}
    curr = raw_data.get("current") or {}
    curr_cond = curr.get("condition") or {}
    forecast_root = raw_data.get("forecast") or {}
    forecast_days_raw = forecast_root.get("forecastday") or []

    icon_url = curr_cond.get("icon") or ""
    if icon_url.startswith("//"):
        icon_url = "https:" + icon_url

    current_info = {
        "temp_c": _safe_float(curr.get("temp_c")),
        "feelslike_c": _safe_float(curr.get("feelslike_c")),
        "humidity": _safe_int(curr.get("humidity")),
        "precip_mm": _safe_float(curr.get("precip_mm"), 0.0),
        "wind_kph": _safe_float(curr.get("wind_kph")),
        "wind_dir": curr.get("wind_dir") or "",
        "pressure_mb": _safe_float(curr.get("pressure_mb")),
        "vis_km": _safe_float(curr.get("vis_km")),
        "uv": _safe_float(curr.get("uv")),
        "condition_text": curr_cond.get("text") or "Unavailable",
        "condition_icon": icon_url,
        "last_updated": curr.get("last_updated") or loc.get("localtime") or None,
    }

    forecast_list = []
    if isinstance(forecast_days_raw, list):
        for fday in forecast_days_raw:
            if not isinstance(fday, dict):
                continue
            day_obj = fday.get("day") or {}
            day_cond = day_obj.get("condition") or {}
            astro_obj = fday.get("astro") or {}
            f_icon = day_cond.get("icon") or ""
            if f_icon.startswith("//"):
                f_icon = "https:" + f_icon

            forecast_list.append({
                "date": fday.get("date"),
                "maxtemp_c": _safe_float(day_obj.get("maxtemp_c")),
                "mintemp_c": _safe_float(day_obj.get("mintemp_c")),
                "avgtemp_c": _safe_float(day_obj.get("avgtemp_c")),
                "avghumidity": _safe_int(day_obj.get("avghumidity")),
                "totalprecip_mm": _safe_float(day_obj.get("totalprecip_mm"), 0.0),
                "daily_chance_of_rain": _safe_int(day_obj.get("daily_chance_of_rain"), 0),
                "maxwind_kph": _safe_float(day_obj.get("maxwind_kph")),
                "condition_text": day_cond.get("text") or "Unavailable",
                "condition_icon": f_icon,
                "sunrise": astro_obj.get("sunrise"),
                "sunset": astro_obj.get("sunset"),
            })

    location_resolved = {
        "name": loc.get("name") or "",
        "region": loc.get("region") or "",
        "country": loc.get("country") or "",
        "lat": _safe_float(loc.get("lat")),
        "lon": _safe_float(loc.get("lon")),
        "localtime": loc.get("localtime") or "",
    }

    return {
        "location_resolved": location_resolved,
        "current": current_info,
        "forecast": forecast_list,
        "forecast_available": len(forecast_list) > 0,
    }


def assess_weather_risks(snapshot, thresholds=None):
    """
    Evaluate real current + forecast weather data against configurable agricultural thresholds
    to identify potential weather risks:
      1. heavy_rainfall
      2. high_temperature
      3. strong_wind
      4. dry_conditions

    Returns structured assessment distinguishing potential weather risks from confirmed crop damage.
    """
    cfg = get_weather_thresholds(thresholds)
    risks = []

    if not snapshot or not isinstance(snapshot, dict):
        return {
            "overall_level": "Unknown",
            "is_advisory_only": True,
            "disclaimer": DISCLAIMER_TEXT,
            "thresholds": cfg,
            "risks": [],
            "data_source": "WeatherAPI.com",
        }

    current = snapshot.get("current") or {}
    forecast = snapshot.get("forecast") or []

    # ------------------------------------------------------------------
    # 1. HEAVY RAINFALL RISK DETECTION
    # ------------------------------------------------------------------
    curr_precip = _safe_float(current.get("precip_mm"), 0.0)
    rain_dates = []
    max_rain_mm = curr_precip
    max_rain_chance = 0

    if curr_precip >= cfg["rain_moderate_mm"]:
        rain_dates.append("Current")

    for fday in forecast:
        f_date = fday.get("date")
        precip = _safe_float(fday.get("totalprecip_mm"), 0.0)
        chance = _safe_int(fday.get("daily_chance_of_rain"), 0)
        if precip >= cfg["rain_moderate_mm"] or chance >= cfg["rain_chance_pct"]:
            if f_date:
                rain_dates.append(f_date)
        if precip > max_rain_mm:
            max_rain_mm = precip
        if chance > max_rain_chance:
            max_rain_chance = chance

    if rain_dates:
        is_high = max_rain_mm >= cfg["rain_high_mm"] or max_rain_chance >= max(85.0, cfg["rain_chance_pct"])
        risk_level = "High" if is_high else "Moderate"
        triggered_thresh = cfg["rain_high_mm"] if max_rain_mm >= cfg["rain_high_mm"] else cfg["rain_moderate_mm"]
        risks.append({
            "risk_type": "heavy_rainfall",
            "title_key": "risk_heavy_rainfall_title",
            "title": "Heavy Rainfall Risk",
            "risk_level": risk_level,
            "affected_dates": rain_dates,
            "observed_value": f"{round(max_rain_mm, 1)} mm ({max_rain_chance}% chance)",
            "threshold_value": f"≥ {triggered_thresh} mm or ≥ {int(cfg['rain_chance_pct'])}% probability",
            "reason": (
                f"Observed/forecast precipitation up to {round(max_rain_mm, 1)} mm "
                f"(rain chance {max_rain_chance}%) on {', '.join(rain_dates[:3])}."
            ),
            "precautionary_advice": (
                "Clear field drainage channels to avoid waterlogging, postpone fertilizer top-dressing "
                "or chemical spraying, and protect harvested produce under waterproof cover."
            ),
            "advice_key": "risk_heavy_rainfall_advice",
        })

    # ------------------------------------------------------------------
    # 2. HIGH TEMPERATURE RISK DETECTION
    # ------------------------------------------------------------------
    curr_temp = _safe_float(current.get("temp_c"))
    heat_dates = []
    peak_temp = curr_temp if curr_temp is not None else -999.0

    if curr_temp is not None and curr_temp >= cfg["temp_moderate_c"]:
        heat_dates.append("Current")

    for fday in forecast:
        f_date = fday.get("date")
        max_t = _safe_float(fday.get("maxtemp_c"))
        if max_t is not None:
            if max_t >= cfg["temp_moderate_c"] and f_date:
                heat_dates.append(f_date)
            if max_t > peak_temp:
                peak_temp = max_t

    if heat_dates and peak_temp > -900.0:
        is_high = peak_temp >= cfg["temp_high_c"]
        risk_level = "High" if is_high else "Moderate"
        triggered_thresh = cfg["temp_high_c"] if is_high else cfg["temp_moderate_c"]
        risks.append({
            "risk_type": "high_temperature",
            "title_key": "risk_high_temp_title",
            "title": "High Temperature Stress Risk",
            "risk_level": risk_level,
            "affected_dates": heat_dates,
            "observed_value": f"{round(peak_temp, 1)}°C",
            "threshold_value": f"≥ {triggered_thresh}°C",
            "reason": (
                f"Peak temperature reaches {round(peak_temp, 1)}°C "
                f"(exceeding ≥ {triggered_thresh}°C advisory threshold) on {', '.join(heat_dates[:3])}."
            ),
            "precautionary_advice": (
                "Schedule irrigation only during early morning or late evening to reduce evaporation, "
                "apply organic mulch to conserve topsoil moisture, and shield young seedlings/nurseries."
            ),
            "advice_key": "risk_high_temp_advice",
        })

    # ------------------------------------------------------------------
    # 3. STRONG WIND RISK DETECTION
    # ------------------------------------------------------------------
    curr_wind = _safe_float(current.get("wind_kph"))
    wind_dates = []
    peak_wind = curr_wind if curr_wind is not None else -1.0

    if curr_wind is not None and curr_wind >= cfg["wind_moderate_kph"]:
        wind_dates.append("Current")

    for fday in forecast:
        f_date = fday.get("date")
        max_w = _safe_float(fday.get("maxwind_kph"))
        if max_w is not None:
            if max_w >= cfg["wind_moderate_kph"] and f_date:
                wind_dates.append(f_date)
            if max_w > peak_wind:
                peak_wind = max_w

    if wind_dates and peak_wind >= 0:
        is_high = peak_wind >= cfg["wind_high_kph"]
        risk_level = "High" if is_high else "Moderate"
        triggered_thresh = cfg["wind_high_kph"] if is_high else cfg["wind_moderate_kph"]
        risks.append({
            "risk_type": "strong_wind",
            "title_key": "risk_strong_wind_title",
            "title": "Strong Wind Advisory",
            "risk_level": risk_level,
            "affected_dates": wind_dates,
            "observed_value": f"{round(peak_wind, 1)} km/h",
            "threshold_value": f"≥ {triggered_thresh} km/h",
            "reason": (
                f"Wind speeds reach up to {round(peak_wind, 1)} km/h "
                f"(above ≥ {triggered_thresh} km/h limit) on {', '.join(wind_dates[:3])}."
            ),
            "precautionary_advice": (
                "Avoid foliar pesticide or fertilizer spraying to prevent chemical drift, "
                "inspect stakes/trellises for tall or climbing crops, and secure shade nets."
            ),
            "advice_key": "risk_strong_wind_advice",
        })

    # ------------------------------------------------------------------
    # 4. DRY CONDITIONS RISK DETECTION
    # ------------------------------------------------------------------
    dry_dates = []
    min_humidity = _safe_int(current.get("humidity"))
    curr_hum = min_humidity

    # Immediate dry heat trigger (current low humidity + zero/negligible rain + warm weather)
    if (
        curr_hum is not None
        and curr_hum <= cfg["dry_humidity_max_pct"]
        and curr_precip < 1.0
        and (curr_temp is None or curr_temp >= cfg["dry_temp_min_c"])
    ):
        dry_dates.append("Current")

    # Consecutive dry forecast days (minimal rain + low/moderate humidity)
    consecutive_dry_days = []
    for fday in forecast:
        f_date = fday.get("date")
        precip = _safe_float(fday.get("totalprecip_mm"), 0.0)
        hum = _safe_int(fday.get("avghumidity"))
        max_t = _safe_float(fday.get("maxtemp_c"))

        if hum is not None and (min_humidity is None or hum < min_humidity):
            min_humidity = hum

        is_day_dry_hot = (
            precip < 1.0
            and hum is not None
            and hum <= cfg["dry_humidity_max_pct"]
            and (max_t is None or max_t >= cfg["dry_temp_min_c"])
        )
        if is_day_dry_hot and f_date:
            dry_dates.append(f_date)

        if precip < 1.0 and (hum is None or hum <= (cfg["dry_humidity_max_pct"] + 10.0)):
            if f_date:
                consecutive_dry_days.append(f_date)

    required_dry_days = int(cfg["dry_consecutive_days"])
    has_dry_spell = len(consecutive_dry_days) >= required_dry_days
    has_acute_dry = len(dry_dates) > 0

    if has_acute_dry or has_dry_spell:
        affected = dry_dates if dry_dates else consecutive_dry_days
        # High risk if both very low humidity <=25% & dry spell >= required days
        is_high = (min_humidity is not None and min_humidity <= 25) and has_dry_spell
        risk_level = "High" if is_high else "Moderate"

        if has_acute_dry:
            reason_str = (
                f"Low humidity ({min_humidity}% min) combined with negligible rainfall (<1 mm) "
                f"on {', '.join(affected[:3])} increases crop moisture loss."
            )
        else:
            reason_str = (
                f"{len(consecutive_dry_days)} consecutive forecast days with minimal rainfall (<1 mm) "
                f"and low humidity (min {min_humidity}%) indicate dry field conditions."
            )

        risks.append({
            "risk_type": "dry_conditions",
            "title_key": "risk_dry_conditions_title",
            "title": "Dry Conditions Advisory",
            "risk_level": risk_level,
            "affected_dates": affected,
            "observed_value": f"{min_humidity}% min humidity" if min_humidity is not None else f"{len(consecutive_dry_days)} dry days",
            "threshold_value": f"≤ {int(cfg['dry_humidity_max_pct'])}% humidity or ≥ {required_dry_days} dry days",
            "reason": reason_str,
            "precautionary_advice": (
                "Inspect root-zone soil moisture manually before deciding on irrigation, "
                "maintain surface mulch to minimize soil evaporation, and monitor young transplants."
            ),
            "advice_key": "risk_dry_conditions_advice",
        })

    # Determine overall severity level across detected risks
    if any(r["risk_level"] == "High" for r in risks):
        overall_level = "High"
    elif any(r["risk_level"] == "Moderate" for r in risks):
        overall_level = "Moderate"
    elif len(risks) > 0:
        overall_level = "Low"
    else:
        overall_level = "Normal"

    return {
        "overall_level": overall_level,
        "is_advisory_only": True,
        "disclaimer": DISCLAIMER_TEXT,
        "thresholds": cfg,
        "risks": risks,
        "data_source": "WeatherAPI.com",
    }
