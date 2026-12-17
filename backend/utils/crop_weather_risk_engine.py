"""
AgriSmart - Feature Upgrade 10, Phase 2: Crop-Specific Weather Risk & Recommendations Engine
Analyzes live & forecast WeatherAPI data against farmers' registered crops and crop plans.

References & Design Principles:
- Grounded in ICAR, MPKV Rahuri, IMD Agromet Advisories, and FAO crop climate tolerances.
- Reuses existing AgriSmart irrigation agronomic profiles (CROP_PROFILES, GROWTH_STAGES)
  for irrigation timing & rainfall deferral rules without modifying irrigation schedules or crop plans.
- Evaluates 5 meteorological hazards: heavy_rainfall, high_temperature, low_temperature,
  strong_wind, and dry_conditions.
- Assigns calibrated severity levels: Low, Moderate, High, Critical.
- Explicitly distinguishes potential forecast-based weather risks from confirmed field crop damage.
"""

from datetime import date, datetime
from routes.irrigation_routes import (
    CROP_PROFILES as IRRIG_CROP_PROFILES,
    GROWTH_STAGES as IRRIG_GROWTH_STAGES,
    _get_crop_profile as _get_irrig_crop_profile,
    _get_stage_profile as _get_irrig_stage_profile,
)
from utils.weather_advisory_engine import DISCLAIMER_TEXT, _safe_float, _safe_int


RISK_SEVERITY_ORDER = {
    "Safe": 0,
    "Low": 1,
    "Moderate": 2,
    "High": 3,
    "Critical": 4,
}


# =============================================================================
# CROP-SPECIFIC WEATHER TOLERANCE & SENSITIVITY PROFILES (ICAR / IMD / FAO)
# =============================================================================
# Units: temperature (°C), rainfall (mm/day), wind (km/h), humidity (%)
CROP_WEATHER_PROFILES = {
    "wheat": {
        "display_name": "Wheat",
        "opt_temp_min": 12.0,
        "opt_temp_max": 25.0,
        "heat_moderate_c": 30.0,
        "heat_high_c": 34.0,
        "cold_moderate_c": 6.0,
        "cold_high_c": 3.0,
        "rain_moderate_mm": 15.0,
        "rain_high_mm": 30.0,
        "wind_moderate_kph": 25.0,
        "wind_high_kph": 35.0,
        "tall_lodging_prone": True,
        "cold_hardy": True,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "ICAR / IMD Rabi Agromet: terminal heat >30-34°C during grain filling reduces kernel weight; late rain/wind causes lodging.",
    },
    "rice": {
        "display_name": "Rice (Paddy)",
        "opt_temp_min": 20.0,
        "opt_temp_max": 35.0,
        "heat_moderate_c": 36.0,
        "heat_high_c": 40.0,
        "cold_moderate_c": 16.0,
        "cold_high_c": 12.0,
        "rain_moderate_mm": 35.0,
        "rain_high_mm": 65.0,
        "wind_moderate_kph": 25.0,
        "wind_high_kph": 38.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "ICAR Rice Agromet: cool nights <15°C or heat >38°C at booting/flowering cause spikelet sterility; rain at maturity spoils grain.",
    },
    "tomato": {
        "display_name": "Tomato",
        "opt_temp_min": 18.0,
        "opt_temp_max": 29.0,
        "heat_moderate_c": 33.0,
        "heat_high_c": 37.0,
        "cold_moderate_c": 12.0,
        "cold_high_c": 8.0,
        "rain_moderate_mm": 15.0,
        "rain_high_mm": 30.0,
        "wind_moderate_kph": 22.0,
        "wind_high_kph": 35.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "ICAR Horticultural Guidance: >33°C causes blossom drop & poor pollen viability; <12°C stalls fruit set; heavy rain promotes cracking.",
    },
    "potato": {
        "display_name": "Potato",
        "opt_temp_min": 15.0,
        "opt_temp_max": 25.0,
        "heat_moderate_c": 30.0,
        "heat_high_c": 34.0,
        "cold_moderate_c": 7.0,
        "cold_high_c": 4.0,
        "rain_moderate_mm": 18.0,
        "rain_high_mm": 35.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 42.0,
        "tall_lodging_prone": False,
        "cold_hardy": True,
        "rain_harvest_critical": True,
        "heat_flowering_critical": False,
        "reference_note": "CPRI / ICAR: >30°C inhibits tuber bulking; frost <4°C damages haulms; waterlogging triggers tuber rot.",
    },
    "sugarcane": {
        "display_name": "Sugarcane",
        "opt_temp_min": 20.0,
        "opt_temp_max": 36.0,
        "heat_moderate_c": 39.0,
        "heat_high_c": 43.0,
        "cold_moderate_c": 10.0,
        "cold_high_c": 5.0,
        "rain_moderate_mm": 30.0,
        "rain_high_mm": 60.0,
        "wind_moderate_kph": 25.0,
        "wind_high_kph": 35.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": False,
        "heat_flowering_critical": False,
        "reference_note": "VSI / MPKV Sugarcane Guidance: heavy canopy height makes standing cane highly prone to wind lodging >25-35 km/h; cold <10°C slows juice accumulation.",
    },
    "cotton": {
        "display_name": "Cotton",
        "opt_temp_min": 21.0,
        "opt_temp_max": 35.0,
        "heat_moderate_c": 39.0,
        "heat_high_c": 42.0,
        "cold_moderate_c": 14.0,
        "cold_high_c": 10.0,
        "rain_moderate_mm": 18.0,
        "rain_high_mm": 35.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 42.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "CICR Nagpur: rain during boll opening/harvest degrades lint quality and increases boll rot; cold <14°C arrests boll maturation.",
    },
    "soybean": {
        "display_name": "Soybean",
        "opt_temp_min": 20.0,
        "opt_temp_max": 32.0,
        "heat_moderate_c": 35.0,
        "heat_high_c": 39.0,
        "cold_moderate_c": 13.0,
        "cold_high_c": 9.0,
        "rain_moderate_mm": 20.0,
        "rain_high_mm": 40.0,
        "wind_moderate_kph": 26.0,
        "wind_high_kph": 40.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "MPKV / IISR Soybean: dry/hot stress at flowering & pod-fill causes flower/pod drop; rain at maturity causes pod shattering.",
    },
    "maize": {
        "display_name": "Maize (Corn)",
        "opt_temp_min": 18.0,
        "opt_temp_max": 32.0,
        "heat_moderate_c": 35.0,
        "heat_high_c": 38.0,
        "cold_moderate_c": 11.0,
        "cold_high_c": 7.0,
        "rain_moderate_mm": 20.0,
        "rain_high_mm": 40.0,
        "wind_moderate_kph": 24.0,
        "wind_high_kph": 35.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "ICAR Maize: >35°C with dry air during tasseling/silking desiccates pollen/silks; shallow brace roots lodge in strong wind.",
    },
    "chickpea": {
        "display_name": "Chickpea / Gram",
        "opt_temp_min": 15.0,
        "opt_temp_max": 28.0,
        "heat_moderate_c": 32.0,
        "heat_high_c": 36.0,
        "cold_moderate_c": 7.0,
        "cold_high_c": 4.0,
        "rain_moderate_mm": 12.0,
        "rain_high_mm": 25.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 42.0,
        "tall_lodging_prone": False,
        "cold_hardy": True,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "MPKV / PDKV Rabi Pulse: winter rain >=12-25 mm at flowering/podding triggers flower drop and wilt; frost <=4°C burns flowers.",
    },
    "onion": {
        "display_name": "Onion",
        "opt_temp_min": 13.0,
        "opt_temp_max": 28.0,
        "heat_moderate_c": 34.0,
        "heat_high_c": 38.0,
        "cold_moderate_c": 8.0,
        "cold_high_c": 4.0,
        "rain_moderate_mm": 12.0,
        "rain_high_mm": 25.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 40.0,
        "tall_lodging_prone": False,
        "cold_hardy": True,
        "rain_harvest_critical": True,
        "heat_flowering_critical": False,
        "reference_note": "DOGR Pune / Nashik Agromet: unseasonal rain during bulb development/harvest spoils curing and fosters storage rot.",
    },
    "groundnut": {
        "display_name": "Groundnut / Peanut",
        "opt_temp_min": 22.0,
        "opt_temp_max": 33.0,
        "heat_moderate_c": 36.0,
        "heat_high_c": 40.0,
        "cold_moderate_c": 14.0,
        "cold_high_c": 10.0,
        "rain_moderate_mm": 20.0,
        "rain_high_mm": 40.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 42.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "DGR / MPKV: dry topsoil blocks peg penetration; rain near maturity triggers in-pod sprouting (especially Spanish bunch types).",
    },
    "chili": {
        "display_name": "Chili / Pepper",
        "opt_temp_min": 20.0,
        "opt_temp_max": 32.0,
        "heat_moderate_c": 35.0,
        "heat_high_c": 38.0,
        "cold_moderate_c": 13.0,
        "cold_high_c": 9.0,
        "rain_moderate_mm": 15.0,
        "rain_high_mm": 30.0,
        "wind_moderate_kph": 24.0,
        "wind_high_kph": 36.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "ICAR Vegetable Crops: >35°C or <13°C causes blossom drop; standing water rapidly causes Phytophthora root wilt.",
    },
    "banana": {
        "display_name": "Banana",
        "opt_temp_min": 20.0,
        "opt_temp_max": 34.0,
        "heat_moderate_c": 38.0,
        "heat_high_c": 42.0,
        "cold_moderate_c": 14.0,
        "cold_high_c": 10.0,
        "rain_moderate_mm": 25.0,
        "rain_high_mm": 50.0,
        "wind_moderate_kph": 22.0,
        "wind_high_kph": 32.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": False,
        "heat_flowering_critical": False,
        "reference_note": "NRC Banana / Jalgaon Agromet: highly vulnerable to cold <14°C (chilling injury/choke throat) and wind >22-32 km/h (pseudostem breakage).",
    },
    "mustard": {
        "display_name": "Mustard",
        "opt_temp_min": 10.0,
        "opt_temp_max": 25.0,
        "heat_moderate_c": 30.0,
        "heat_high_c": 34.0,
        "cold_moderate_c": 5.0,
        "cold_high_c": 2.0,
        "rain_moderate_mm": 15.0,
        "rain_high_mm": 30.0,
        "wind_moderate_kph": 25.0,
        "wind_high_kph": 38.0,
        "tall_lodging_prone": True,
        "cold_hardy": True,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "DRMR / IMD Rabi: frost <=2-5°C damages pods; heat >30°C at siliqua fill reduces seed oil percentage.",
    },
    "sorghum": {
        "display_name": "Sorghum (Jowar)",
        "opt_temp_min": 20.0,
        "opt_temp_max": 34.0,
        "heat_moderate_c": 38.0,
        "heat_high_c": 41.0,
        "cold_moderate_c": 10.0,
        "cold_high_c": 6.0,
        "rain_moderate_mm": 20.0,
        "rain_high_mm": 40.0,
        "wind_moderate_kph": 26.0,
        "wind_high_kph": 38.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "IIMR / MPKV Jowar: relatively drought hardy, but rain during grain maturity causes grain mold and tall stalks lodge in gusts.",
    },
    "pearl millet": {
        "display_name": "Pearl Millet (Bajra)",
        "opt_temp_min": 22.0,
        "opt_temp_max": 36.0,
        "heat_moderate_c": 40.0,
        "heat_high_c": 43.0,
        "cold_moderate_c": 12.0,
        "cold_high_c": 8.0,
        "rain_moderate_mm": 20.0,
        "rain_high_mm": 40.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 40.0,
        "tall_lodging_prone": True,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": False,
        "reference_note": "AICRP Bajra: high heat/drought tolerance; heavy rain during flowering washes pollen and spoils ripening earheads.",
    },
    "pigeon pea": {
        "display_name": "Pigeon Pea (Tur / Arhar)",
        "opt_temp_min": 20.0,
        "opt_temp_max": 35.0,
        "heat_moderate_c": 38.0,
        "heat_high_c": 41.0,
        "cold_moderate_c": 10.0,
        "cold_high_c": 6.0,
        "rain_moderate_mm": 18.0,
        "rain_high_mm": 35.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 42.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "PDKV / IIPR: waterlogging at any stage damages deep roots rapidly; cold snaps <=10°C during winter podding drop flowers.",
    },
    "green gram": {
        "display_name": "Green Gram (Moong)",
        "opt_temp_min": 22.0,
        "opt_temp_max": 34.0,
        "heat_moderate_c": 38.0,
        "heat_high_c": 41.0,
        "cold_moderate_c": 14.0,
        "cold_high_c": 10.0,
        "rain_moderate_mm": 15.0,
        "rain_high_mm": 30.0,
        "wind_moderate_kph": 28.0,
        "wind_high_kph": 40.0,
        "tall_lodging_prone": False,
        "cold_hardy": False,
        "rain_harvest_critical": True,
        "heat_flowering_critical": True,
        "reference_note": "IIPR Pulses: short-duration pods shatter or sprout rapidly if wet weather occurs near harvest.",
    },
}

DEFAULT_CROP_WEATHER_PROFILE = {
    "display_name": "General Field Crop",
    "opt_temp_min": 15.0,
    "opt_temp_max": 32.0,
    "heat_moderate_c": 35.0,
    "heat_high_c": 40.0,
    "cold_moderate_c": 10.0,
    "cold_high_c": 5.0,
    "rain_moderate_mm": 15.0,
    "rain_high_mm": 35.0,
    "wind_moderate_kph": 25.0,
    "wind_high_kph": 40.0,
    "tall_lodging_prone": False,
    "cold_hardy": False,
    "rain_harvest_critical": True,
    "heat_flowering_critical": True,
    "reference_note": "General IMD / ICAR field crop climate tolerance guideline.",
}

CROP_ALIASES = {
    "gram": "chickpea",
    "bengal gram": "chickpea",
    "chana": "chickpea",
    "corn": "maize",
    "paddy": "rice",
    "jowar": "sorghum",
    "rabi sorghum": "sorghum",
    "bajra": "pearl millet",
    "tur": "pigeon pea",
    "arhar": "pigeon pea",
    "moong": "green gram",
    "summer green gram": "green gram",
    "summer groundnut": "groundnut",
    "peanut": "groundnut",
    "pepper": "chili",
    "bell pepper": "chili",
}


def resolve_crop_weather_profile(crop_name):
    """Resolve crop-specific weather tolerance profile plus reused irrigation profile."""
    cleaned = str(crop_name or "").strip().lower()
    is_specific = True

    matched_key = None
    for alias, target in CROP_ALIASES.items():
        if alias in cleaned:
            matched_key = target
            break

    if not matched_key:
        for k in CROP_WEATHER_PROFILES:
            if k in cleaned or cleaned in k:
                matched_key = k
                break

    if matched_key and matched_key in CROP_WEATHER_PROFILES:
        profile = dict(CROP_WEATHER_PROFILES[matched_key])
    else:
        profile = dict(DEFAULT_CROP_WEATHER_PROFILE)
        if crop_name:
            profile["display_name"] = str(crop_name).strip()
        is_specific = False

    irrig_profile = _get_irrig_crop_profile(crop_name)
    return profile, irrig_profile, is_specific


def _parse_date(val):
    if not val:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    try:
        return datetime.strptime(str(val)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def resolve_crop_growth_stage(crop_row, ref_date=None):
    """
    Determine canonical stage key ('seedling', 'vegetative', 'flowering', 'fruiting', 'near_harvest'),
    display label, and whether stage was explicitly recorded or inferred from planting/harvest dates.
    Reuses irrigation_routes._get_stage_profile for consistent AgriSmart stage taxonomy.
    """
    today = ref_date or date.today()
    raw_status = str(crop_row.get("growth_status") or "").strip()
    p_date = _parse_date(crop_row.get("planting_date") or crop_row.get("planned_sowing_date"))
    h_date = _parse_date(crop_row.get("expected_harvest_date"))

    stage_inferred = False

    if raw_status:
        # Handle 'Ready for Harvest' / 'Flowering' / 'Fruiting' / 'Growing' / 'Newly Planted'
        stage_prof = _get_irrig_stage_profile(raw_status)
        stage_key = stage_prof["key"]
    elif p_date and h_date and h_date > p_date:
        total_days = (h_date - p_date).days
        elapsed = (today - p_date).days
        progress = elapsed / total_days
        stage_inferred = True
        if progress <= 0.15:
            stage_key = "seedling"
        elif progress <= 0.50:
            stage_key = "vegetative"
        elif progress <= 0.70:
            stage_key = "flowering"
        elif progress <= 0.88:
            stage_key = "fruiting"
        else:
            stage_key = "near_harvest"
        stage_prof = IRRIG_GROWTH_STAGES[stage_key]
    elif h_date and 0 <= (h_date - today).days <= 14:
        stage_inferred = True
        stage_key = "near_harvest"
        stage_prof = IRRIG_GROWTH_STAGES["near_harvest"]
    elif p_date and 0 <= (today - p_date).days <= 20:
        stage_inferred = True
        stage_key = "seedling"
        stage_prof = IRRIG_GROWTH_STAGES["seedling"]
    else:
        stage_inferred = True
        stage_key = "vegetative"
        stage_prof = IRRIG_GROWTH_STAGES["vegetative"]

    return {
        "stage_key": stage_key,
        "stage_label": raw_status or stage_prof["display_name"],
        "stage_profile": stage_prof,
        "stage_inferred": stage_inferred,
        "planting_date": p_date.isoformat() if p_date else None,
        "expected_harvest_date": h_date.isoformat() if h_date else None,
        "days_to_harvest": (h_date - today).days if h_date else None,
    }


def _bump_severity(level, steps=1):
    levels = ["Low", "Moderate", "High", "Critical"]
    idx = levels.index(level) if level in levels else 0
    return levels[min(len(levels) - 1, max(0, idx + steps))]


def _build_irrigation_guidance(crop_name, irrig_profile, stage_info, max_temp, min_temp, forecast_rain_sum, has_dry_risk):
    """
    Reuse AgriSmart's irrigation_routes thresholds (>=5 mm rain deferral, >=33°C cooling schedule,
    <=18°C mid-morning timing, stage water sensitivity) to formulate practical advice without
    changing any database schedule.
    """
    stage_key = stage_info["stage_key"]
    sensitivity = irrig_profile.get("water_sensitivity", "Moderate")

    if forecast_rain_sum >= 5.0:
        return (
            f"Defer scheduled irrigation: {round(forecast_rain_sum, 1)} mm rainfall is expected in the forecast "
            f"(AgriSmart ≥5.0 mm deferral rule for {crop_name}). Check topsoil moisture after rain before resuming."
        )
    if stage_key == "near_harvest":
        return (
            f"Near harvest stage: follow AgriSmart tapering rule and withhold/minimize irrigation "
            f"unless plants show severe wilting, to preserve {crop_name} quality and field access."
        )
    if max_temp is not None and max_temp >= 33.0:
        return (
            f"During warm weather (up to {round(max_temp, 1)}°C), apply water only in Early Morning (5:30–8:00 AM) "
            f"or Late Evening (5:30–7:30 PM) to reduce 25–40% evaporation loss (Water sensitivity: {sensitivity})."
        )
    if min_temp is not None and min_temp <= 18.0 and (max_temp is None or max_temp < 28.0):
        return (
            f"Under cool conditions (down to {round(min_temp, 1)}°C), prefer Mid-Morning watering (9:00–11:30 AM) "
            f"so {crop_name} foliage dries before chilly nightfall, reducing fungal risk."
        )
    if max_temp is not None and max_temp >= 28.0:
        return (
            f"Prefer Early Morning (6:00–8:30 AM) or Late Evening watering to avoid daytime heat loss "
            f"(daytime peaks up to {round(max_temp, 1)}°C; optimal moisture {irrig_profile['min_optimal']}–{irrig_profile['max_optimal']}%)."
        )
    if has_dry_risk:
        crit = "CRITICAL flowering/pod demand — avoid root-zone stress. " if stage_key in ("flowering", "fruiting") else ""
        return (
            f"{crit}Verify soil moisture by hand at 10–15 cm root depth before irrigating "
            f"({crop_name} optimal moisture range: {irrig_profile['min_optimal']}–{irrig_profile['max_optimal']}%)."
        )
    return (
        f"Maintain normal irrigation checks tailored to {stage_info['stage_label']} stage "
        f"(optimal soil moisture ~{irrig_profile['min_optimal']}–{irrig_profile['max_optimal']}%)."
    )


def _format_forecast_period(dates):
    cleaned = [d for d in dates if d]
    if not cleaned:
        return "Forecast window"
    if cleaned == ["Current"]:
        return "Current conditions"
    real_dates = sorted(set(d for d in cleaned if d != "Current"))
    has_current = "Current" in cleaned
    if not real_dates:
        return "Current conditions"
    if len(real_dates) == 1:
        return f"Current & {real_dates[0]}" if has_current else real_dates[0]
    span = f"{real_dates[0]} to {real_dates[-1]}"
    return f"Current & {span}" if has_current else span


def evaluate_crop_weather_risks(crop_row, snapshot, ref_date=None):
    """
    Evaluate a single registered crop (or active crop plan) against real weather snapshot.
    Returns a tuple: (crop_summary_dict, list_of_risk_dicts)
    """
    crop_name = str(crop_row.get("crop_name") or "Crop").strip()
    profile, irrig_profile, is_specific_profile = resolve_crop_weather_profile(crop_name)
    stage_info = resolve_crop_growth_stage(crop_row, ref_date=ref_date)
    stage_key = stage_info["stage_key"]

    current = snapshot.get("current") or {}
    forecast = snapshot.get("forecast") or []

    curr_temp = _safe_float(current.get("temp_c"))
    curr_precip = _safe_float(current.get("precip_mm"), 0.0)
    curr_wind = _safe_float(current.get("wind_kph"))
    curr_hum = _safe_int(current.get("humidity"))

    # Aggregate forecast metrics cleanly
    max_temps = [curr_temp] if curr_temp is not None else []
    min_temps = [curr_temp] if curr_temp is not None else []
    total_forecast_rain = 0.0
    max_wind = curr_wind or 0.0

    for fday in forecast:
        hi = _safe_float(fday.get("maxtemp_c"))
        lo = _safe_float(fday.get("mintemp_c"))
        pr = _safe_float(fday.get("totalprecip_mm"), 0.0)
        wd = _safe_float(fday.get("maxwind_kph"))
        if hi is not None:
            max_temps.append(hi)
        if lo is not None:
            min_temps.append(lo)
        total_forecast_rain += pr
        if wd is not None and wd > max_wind:
            max_wind = wd

    peak_temp = max(max_temps) if max_temps else None
    lowest_temp = min(min_temps) if min_temps else None
    irrig_guidance_rain = max(total_forecast_rain, curr_precip)

    crop_risks = []

    base_meta = {
        "crop_id": crop_row.get("id"),
        "source": crop_row.get("source", "crop"),
        "crop_name": crop_name,
        "variety": crop_row.get("variety") or "",
        "farm_id": crop_row.get("farm_id"),
        "farm_name": crop_row.get("farm_name") or "",
        "growth_stage": stage_info["stage_label"],
        "stage_key": stage_key,
        "stage_inferred": stage_info["stage_inferred"],
        "planting_date": stage_info["planting_date"],
        "expected_harvest_date": stage_info["expected_harvest_date"],
        "days_to_harvest": stage_info["days_to_harvest"],
        "profile_matched": is_specific_profile,
        "reference_note": profile["reference_note"],
    }

    # -------------------------------------------------------------------------
    # 1. HEAVY RAINFALL RISK FOR THIS CROP
    # -------------------------------------------------------------------------
    rain_dates = []
    peak_rain_mm = curr_precip
    peak_rain_prob = 0
    if curr_precip >= profile["rain_moderate_mm"]:
        rain_dates.append("Current")

    for fday in forecast:
        f_date = fday.get("date")
        pr = _safe_float(fday.get("totalprecip_mm"), 0.0)
        prob = _safe_int(fday.get("daily_chance_of_rain"), 0)
        if pr > peak_rain_mm:
            peak_rain_mm = pr
        if prob > peak_rain_prob:
            peak_rain_prob = prob
        # Lower trigger slightly if near harvest on rain-sensitive crops
        eff_rain_mod = profile["rain_moderate_mm"] * (0.75 if (stage_key == "near_harvest" and profile["rain_harvest_critical"]) else 1.0)
        if pr >= eff_rain_mod or prob >= 75:
            if f_date:
                rain_dates.append(f_date)

    # Also watch milder rainfall >= 8 mm specifically at Near Harvest for shatter/rot prone crops
    if not rain_dates and stage_key == "near_harvest" and profile["rain_harvest_critical"]:
        for fday in forecast:
            pr = _safe_float(fday.get("totalprecip_mm"), 0.0)
            if pr >= 8.0 and fday.get("date"):
                rain_dates.append(fday.get("date"))

    if rain_dates:
        if peak_rain_mm >= profile["rain_high_mm"]:
            level = "High"
        elif peak_rain_mm >= profile["rain_moderate_mm"] or peak_rain_prob >= 80:
            level = "Moderate"
        else:
            level = "Low"

        stage_reason_suffix = ""
        if stage_key == "near_harvest" and profile["rain_harvest_critical"]:
            level = _bump_severity(level, 1)
            stage_reason_suffix = (
                f" Because {crop_name} is at '{stage_info['stage_label']}', excess moisture raises "
                "risk of grain/pod spoilage, sprouting, or fungal decay."
            )
        elif stage_key == "seedling":
            level = _bump_severity(level, 1 if peak_rain_mm >= profile["rain_moderate_mm"] else 0)
            stage_reason_suffix = (
                f" Newly planted/seedling {crop_name} has shallow roots vulnerable to seed washout, crusting, and damping-off."
            )
        elif stage_key == "flowering":
            stage_reason_suffix = (
                f" Heavy rain during {crop_name} flowering can wash away pollen and reduce fruit/pod set."
            )
        else:
            stage_reason_suffix = (
                f" Standing water above {profile['rain_moderate_mm']} mm/day limits root aeration for {crop_name}."
            )

        crop_risks.append({
            **base_meta,
            "risk_type": "heavy_rainfall",
            "risk_level": level,
            "forecast_period": _format_forecast_period(rain_dates),
            "observed_metric": f"{round(peak_rain_mm, 1)} mm ({peak_rain_prob}% rain probability)",
            "why_affected": (
                f"Forecast rainfall up to {round(peak_rain_mm, 1)} mm (chance {peak_rain_prob}%) affects "
                f"{crop_name} (daily excess moisture limit ~{profile['rain_moderate_mm']} mm).{stage_reason_suffix}"
            ),
            "recommendations": {
                "irrigation_timing": _build_irrigation_guidance(
                    crop_name, irrig_profile, stage_info, peak_temp, lowest_temp, irrig_guidance_rain, False
                ),
                "drainage": (
                    f"Clear surface drainage furrows and bund outlets around {crop_name} plots immediately "
                    "to prevent root-zone stagnation for >24 hours."
                ),
                "crop_monitoring": (
                    "Inspect low-lying pockets for waterlogging, yellowing leaves, or wet-foliage blight lesions after rain stops."
                ),
                "field_protection": (
                    "Delay fertilizer top-dressing and foliar sprays until foliage dries; cover any harvested/drying produce."
                ),
            },
            "is_advisory_only": True,
        })

    # -------------------------------------------------------------------------
    # 2. HIGH TEMPERATURE RISK FOR THIS CROP
    # -------------------------------------------------------------------------
    heat_dates = []
    watch_heat_c = profile["heat_moderate_c"] - 2.0  # Watch band -> Low risk
    if curr_temp is not None and curr_temp >= watch_heat_c:
        heat_dates.append("Current")

    for fday in forecast:
        max_t = _safe_float(fday.get("maxtemp_c"))
        if max_t is not None and max_t >= watch_heat_c and fday.get("date"):
            heat_dates.append(fday.get("date"))

    if heat_dates and peak_temp is not None:
        if peak_temp >= profile["heat_high_c"]:
            level = "High"
        elif peak_temp >= profile["heat_moderate_c"]:
            level = "Moderate"
        else:
            level = "Low"

        stage_heat_note = ""
        if stage_key == "flowering" and profile["heat_flowering_critical"] and peak_temp >= profile["heat_moderate_c"]:
            level = _bump_severity(level, 1)
            stage_heat_note = (
                f" {crop_name} is in Flowering (pollen & blossom viability is highly sensitive above "
                f"{profile['heat_moderate_c']}°C), elevating risk of flower drop and poor grain/fruit set."
            )
        elif stage_key == "fruiting" and peak_temp >= profile["heat_moderate_c"]:
            level = _bump_severity(level, 1 if peak_temp >= profile["heat_high_c"] else 0)
            stage_heat_note = (
                f" During Fruiting/Grain Fill, high heat causes forced early maturity, sunscald, or shriveled kernels."
            )
        else:
            stage_heat_note = (
                f" Sustained daytime heat above {profile['opt_temp_max']}°C increases transpiration and wilting pressure."
            )

        crop_risks.append({
            **base_meta,
            "risk_type": "high_temperature",
            "risk_level": level,
            "forecast_period": _format_forecast_period(heat_dates),
            "observed_metric": f"Up to {round(peak_temp, 1)}°C (Optimal ≤ {profile['opt_temp_max']}°C)",
            "why_affected": (
                f"Temperatures reaching {round(peak_temp, 1)}°C exceed {crop_name}'s preferred upper range "
                f"({profile['opt_temp_max']}°C; stress threshold {profile['heat_moderate_c']}°C).{stage_heat_note}"
            ),
            "recommendations": {
                "irrigation_timing": _build_irrigation_guidance(
                    crop_name, irrig_profile, stage_info, peak_temp, lowest_temp, irrig_guidance_rain, False
                ),
                "drainage": (
                    "Keep irrigation channels clear of weeds so water flows rapidly during cooler early-morning hours without midday ponding."
                ),
                "crop_monitoring": (
                    "Check leaves at noon for severe curling/wilting, flower shedding, or blossom-end stress signs."
                ),
                "field_protection": (
                    "Apply 3–5 cm organic straw mulch along plant rows to cool root soil temperature; use shade nets over nurseries if available."
                ),
            },
            "is_advisory_only": True,
        })

    # -------------------------------------------------------------------------
    # 3. LOW TEMPERATURE / CHILLING / FROST RISK FOR THIS CROP
    # -------------------------------------------------------------------------
    cold_dates = []
    watch_cold_c = profile["cold_moderate_c"] + 2.0  # Watch band -> Low risk
    if curr_temp is not None and curr_temp <= watch_cold_c:
        cold_dates.append("Current")

    for fday in forecast:
        min_t = _safe_float(fday.get("mintemp_c"))
        if min_t is not None and min_t <= watch_cold_c and fday.get("date"):
            cold_dates.append(fday.get("date"))

    if cold_dates and lowest_temp is not None:
        if lowest_temp <= profile["cold_high_c"]:
            level = "High"
        elif lowest_temp <= profile["cold_moderate_c"]:
            level = "Moderate"
        else:
            level = "Low"

        # Sensitive warm-season crops (Banana, Tomato, Chili, Cotton, Rice) suffer chilling injury even well above 0°C;
        # Frost <= 4°C on Flowering/Seedling crops escalates to Critical
        cold_note = ""
        if lowest_temp <= 4.0 and stage_key in ("flowering", "fruiting", "seedling"):
            level = "Critical"
            cold_note = (
                f" Near-frost conditions ({round(lowest_temp, 1)}°C) pose severe cellular freezing risk "
                f"for {crop_name} buds, flowers, and tender foliage."
            )
        elif not profile["cold_hardy"] and lowest_temp <= profile["cold_moderate_c"]:
            if stage_key in ("flowering", "seedling"):
                level = _bump_severity(level, 1)
            cold_note = (
                f" {crop_name} is cold-sensitive below {profile['cold_moderate_c']}°C, risking slowed photosynthesis, "
                "chilling injury, or reduced pollination."
            )
        else:
            cold_note = (
                f" Cool night temperatures down to {round(lowest_temp, 1)}°C slow early growth rate and lengthen leaf-wetness dew duration."
            )

        crop_risks.append({
            **base_meta,
            "risk_type": "low_temperature",
            "risk_level": level,
            "forecast_period": _format_forecast_period(cold_dates),
            "observed_metric": f"Down to {round(lowest_temp, 1)}°C (Min tolerance {profile['cold_moderate_c']}°C)",
            "why_affected": (
                f"Minimum temperature dipping to {round(lowest_temp, 1)}°C nears/falls below {crop_name}'s cool-stress limit "
                f"({profile['cold_moderate_c']}°C).{cold_note}"
            ),
            "recommendations": {
                "irrigation_timing": _build_irrigation_guidance(
                    crop_name, irrig_profile, stage_info, peak_temp, lowest_temp, irrig_guidance_rain, False
                ),
                "drainage": (
                    "Avoid over-wetting heavy cold soils, which prolongs chilled root zones and delays seedling recovery."
                ),
                "crop_monitoring": (
                    "Check early mornings for blackened leaf margins, chilly leaf curl, or powdery mildew favored by cool dew."
                ),
                "field_protection": (
                    "Cover tender seedlings/nursery beds overnight with biodegradable sheets or straw; maintain light light evening soil moisture if frost (<4°C) threatens."
                ),
            },
            "is_advisory_only": True,
        })

    # -------------------------------------------------------------------------
    # 4. STRONG WIND RISK FOR THIS CROP
    # -------------------------------------------------------------------------
    wind_dates = []
    watch_wind = profile["wind_moderate_kph"] - 4.0
    if curr_wind is not None and curr_wind >= watch_wind:
        wind_dates.append("Current")

    for fday in forecast:
        wd = _safe_float(fday.get("maxwind_kph"))
        if wd is not None and wd >= watch_wind and fday.get("date"):
            wind_dates.append(fday.get("date"))

    if wind_dates:
        if max_wind >= profile["wind_high_kph"]:
            level = "High"
        elif max_wind >= profile["wind_moderate_kph"]:
            level = "Moderate"
        else:
            level = "Low"

        if profile["tall_lodging_prone"] and stage_key in ("vegetative", "flowering", "fruiting", "near_harvest") and max_wind >= profile["wind_moderate_kph"]:
            if stage_key in ("fruiting", "near_harvest") and max_wind >= profile["wind_high_kph"]:
                level = "Critical"
            elif max_wind >= profile["wind_moderate_kph"]:
                level = _bump_severity(level, 1)
            wind_reason = (
                f" As a tall/heavy-canopy crop in '{stage_info['stage_label']}', {crop_name} faces elevated risk "
                "of stem lodging, root uprooting, or flower/fruit mechanical bruising."
            )
        else:
            wind_reason = (
                f" Gusts increase moisture evaporation and cause pesticide spray drift."
            )

        crop_risks.append({
            **base_meta,
            "risk_type": "strong_wind",
            "risk_level": level,
            "forecast_period": _format_forecast_period(wind_dates),
            "observed_metric": f"Up to {round(max_wind, 1)} km/h (Limit ≥ {profile['wind_moderate_kph']} km/h)",
            "why_affected": (
                f"Wind speeds up to {round(max_wind, 1)} km/h challenge {crop_name} stability and spraying conditions.{wind_reason}"
            ),
            "recommendations": {
                "irrigation_timing": (
                    "Avoid overhead sprinklers during windy hours to prevent uneven coverage; schedule drip or calm-hour irrigation when dry."
                ),
                "drainage": (
                    "Ensure irrigation ridges around tall stems are firm and slightly earthed up (avoid loose muddy ridges during wind)."
                ),
                "crop_monitoring": (
                    "Inspect bamboo stakes, trellises, propping wires, and fallen stems immediately after gusty spells."
                ),
                "field_protection": (
                    "Halt all chemical spraying (drift hazard above 20–25 km/h); reinforce propping/earthing-up around tall stalks."
                ),
            },
            "is_advisory_only": True,
        })

    # -------------------------------------------------------------------------
    # 5. DRY CONDITIONS / MOISTURE STRESS RISK FOR THIS CROP
    # -------------------------------------------------------------------------
    dry_dates = []
    min_hum = curr_hum
    if curr_hum is not None and curr_hum <= 35 and curr_precip < 1.0:
        dry_dates.append("Current")

    dry_days_count = 0
    for fday in forecast:
        f_date = fday.get("date")
        pr = _safe_float(fday.get("totalprecip_mm"), 0.0)
        hum = _safe_int(fday.get("avghumidity"))
        if hum is not None and (min_hum is None or hum < min_hum):
            min_hum = hum
        if pr < 1.0 and (hum is None or hum <= 42):
            dry_days_count += 1
            if f_date:
                dry_dates.append(f_date)

    has_dry_risk = (dry_days_count >= 3) or (min_hum is not None and min_hum <= 32 and total_forecast_rain < 2.0)

    # Near harvest crops actually PREFER dry weather unless soil cracks severely; don't cry wolf for dry maturation!
    if has_dry_risk and stage_key != "near_harvest":
        water_sens = irrig_profile.get("water_sensitivity", "Moderate")
        is_high_water_crop = "Very High" in water_sens or "High" in water_sens
        is_critical_stage = stage_key in ("flowering", "fruiting", "seedling")

        if min_hum is not None and min_hum <= 25 and is_critical_stage:
            level = "High"
        elif is_critical_stage or is_high_water_crop:
            level = "Moderate"
        else:
            level = "Low"

        if stage_key == "flowering" and is_high_water_crop and (min_hum is not None and min_hum <= 25) and (peak_temp is not None and peak_temp >= 34):
            level = "Critical"

        crop_risks.append({
            **base_meta,
            "risk_type": "dry_conditions",
            "risk_level": level,
            "forecast_period": _format_forecast_period(dry_dates),
            "observed_metric": (
                f"{min_hum}% min humidity, {round(total_forecast_rain, 1)} mm forecast rain"
                if min_hum is not None
                else f"{dry_days_count} dry forecast days"
            ),
            "why_affected": (
                f"Persistent dry air ({min_hum}% min RH, <2 mm rain across forecast) creates high moisture demand for "
                f"{crop_name} ({water_sens} water sensitivity) during '{stage_info['stage_label']}' stage."
            ),
            "recommendations": {
                "irrigation_timing": _build_irrigation_guidance(
                    crop_name, irrig_profile, stage_info, peak_temp, lowest_temp, irrig_guidance_rain, True
                ),
                "drainage": (
                    "Check irrigation distribution uniformity and eliminate leaks or clogged drip emitters along rows."
                ),
                "crop_monitoring": (
                    "Manually inspect soil moisture at active root depth (10–20 cm) before watering; watch for premature leaf rolling."
                ),
                "field_protection": (
                    "Maintain organic crop-residue mulch to retain root moisture and reduce soil cracking."
                ),
            },
            "is_advisory_only": True,
        })

    # Determine highest risk level for this crop
    highest_level = "Safe"
    for r in crop_risks:
        if RISK_SEVERITY_ORDER.get(r["risk_level"], 0) > RISK_SEVERITY_ORDER.get(highest_level, 0):
            highest_level = r["risk_level"]

    crop_summary = {
        **base_meta,
        "highest_risk_level": highest_level,
        "risk_count": len(crop_risks),
        "risks": crop_risks,
    }
    return crop_summary, crop_risks


def analyze_farm_crops_weather(crops_and_plans, snapshot, ref_date=None):
    """
    Evaluate all registered crops & active crop plans for the selected farm against weather snapshot.
    Returns structured analysis including per-crop summaries, flat sorted risks, overall severity,
    empty state handling, and explicit advisory-only disclaimer.
    """
    if not snapshot or not isinstance(snapshot, dict):
        return {
            "analysis_available": False,
            "reason_code": "WEATHER_UNAVAILABLE",
            "crops_count": len(crops_and_plans or []),
            "overall_level": "Unknown",
            "is_advisory_only": True,
            "disclaimer": DISCLAIMER_TEXT,
            "crops_analyzed": [],
            "risks": [],
            "summary_counts": {"Critical": 0, "High": 0, "Moderate": 0, "Low": 0, "Safe": 0},
        }

    items = crops_and_plans or []
    if not items:
        return {
            "analysis_available": True,
            "reason_code": "NO_CROPS_REGISTERED",
            "crops_count": 0,
            "overall_level": "No Crops",
            "is_advisory_only": True,
            "disclaimer": DISCLAIMER_TEXT,
            "crops_analyzed": [],
            "risks": [],
            "summary_counts": {"Critical": 0, "High": 0, "Moderate": 0, "Low": 0, "Safe": 0},
        }

    crops_analyzed = []
    all_risks = []
    summary_counts = {"Critical": 0, "High": 0, "Moderate": 0, "Low": 0, "Safe": 0}

    for row in items:
        crop_sum, crop_risks = evaluate_crop_weather_risks(row, snapshot, ref_date=ref_date)
        crops_analyzed.append(crop_sum)
        all_risks.extend(crop_risks)
        lvl = crop_sum["highest_risk_level"]
        summary_counts[lvl] = summary_counts.get(lvl, 0) + 1

    # Sort risks highest severity first
    all_risks.sort(key=lambda r: -RISK_SEVERITY_ORDER.get(r["risk_level"], 0))

    overall_level = "Safe"
    for lvl in ("Critical", "High", "Moderate", "Low"):
        if summary_counts.get(lvl, 0) > 0:
            overall_level = lvl
            break

    return {
        "analysis_available": True,
        "reason_code": None,
        "crops_count": len(crops_analyzed),
        "overall_level": overall_level,
        "is_advisory_only": True,
        "disclaimer": DISCLAIMER_TEXT,
        "crops_analyzed": crops_analyzed,
        "risks": all_risks,
        "summary_counts": summary_counts,
    }
