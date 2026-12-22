"""
AgriSmart - Feature Upgrade 10, Phase 3: Smart Weather Alerts Engine
Synchronizes crop-specific weather risks with the AgriSmart notification center and PWA push infrastructure.

Capabilities:
- Integrates active registered crops and active crop plans with WeatherAPI forecasts (reusing Phase 1 & 2 engines + TTL cache)
- Generates structured notifications for Heavy Rainfall, Extreme Temperature (High/Low), Strong Wind, and Dry Conditions
- Enforces strict duplicate prevention per (user_id, farm, crop, risk_type) via alert_key & unique_key
- Updates existing alerts when forecast conditions change (escalating/updating unread status cleanly)
- Automatically resolves active alerts when hazards subside in verified forecasts (never auto-resolving during API downtime)
- Respects master weather_alerts and per-category preferences
- Coordinates verified-only Web Push delivery without mutating crop plans or irrigation schedules
"""

import json
from datetime import datetime
from utils.weather_advisory_engine import fetch_weather_for_location, format_weather_snapshot
from utils.crop_weather_risk_engine import (
    RISK_SEVERITY_ORDER,
    analyze_farm_crops_weather,
)


ALERTABLE_LEVELS = {"Moderate", "High", "Critical"}

RISK_LABELS = {
    "heavy_rainfall": "Heavy Rainfall Alert",
    "high_temperature": "High Temperature Alert",
    "low_temperature": "Low Temperature / Cold Alert",
    "strong_wind": "Strong Wind Advisory",
    "dry_conditions": "Dry Conditions Advisory",
}


def get_weather_category_preferences(cursor, user_id):
    """
    Safely read granular weather risk category preferences alongside master weather_alerts & push_enabled.
    Falls back to True safely if running against legacy/mocked schemas.
    """
    defaults = {
        "weather_alerts": True,
        "weather_heavy_rain": True,
        "weather_extreme_temp": True,
        "weather_strong_wind": True,
        "weather_dry_conditions": True,
        "push_enabled": True,
    }
    try:
        cursor.execute(
            """
            SELECT weather_alerts, push_enabled,
                   weather_heavy_rain, weather_extreme_temp,
                   weather_strong_wind, weather_dry_conditions
            FROM notification_preferences
            WHERE user_id = %s
            """,
            (user_id,),
        )
        row = cursor.fetchone()
        if not row:
            return defaults
        return {
            "weather_alerts": bool(row.get("weather_alerts", 1)),
            "weather_heavy_rain": bool(row.get("weather_heavy_rain", 1)) if "weather_heavy_rain" in row else True,
            "weather_extreme_temp": bool(row.get("weather_extreme_temp", 1)) if "weather_extreme_temp" in row else True,
            "weather_strong_wind": bool(row.get("weather_strong_wind", 1)) if "weather_strong_wind" in row else True,
            "weather_dry_conditions": bool(row.get("weather_dry_conditions", 1)) if "weather_dry_conditions" in row else True,
            "push_enabled": bool(row["push_enabled"]) if row.get("push_enabled") is not None else True,
        }
    except Exception:
        # Mock cursors in older tests might only support the base column SELECT
        try:
            cursor.execute(
                """
                SELECT crop_reminders, irrigation_alerts, weather_alerts, disease_reminders,
                       push_enabled, activity_reminders, inventory_alerts
                FROM notification_preferences
                WHERE user_id = %s
                """,
                (user_id,),
            )
            row = cursor.fetchone()
            if row:
                defaults["weather_alerts"] = bool(row.get("weather_alerts", 1))
                defaults["push_enabled"] = bool(row["push_enabled"]) if row.get("push_enabled") is not None else True
        except Exception:
            pass
        return defaults


def is_risk_category_enabled(prefs, risk_type):
    """Return True if master weather_alerts and the specific weather risk category are enabled."""
    if not prefs.get("weather_alerts", True):
        return False
    if risk_type == "heavy_rainfall":
        return bool(prefs.get("weather_heavy_rain", True))
    if risk_type in ("high_temperature", "low_temperature"):
        return bool(prefs.get("weather_extreme_temp", True))
    if risk_type == "strong_wind":
        return bool(prefs.get("weather_strong_wind", True))
    if risk_type == "dry_conditions":
        return bool(prefs.get("weather_dry_conditions", True))
    return True


def _map_risk_to_notif_severity(risk_level):
    if risk_level in ("Critical", "High"):
        return "urgent"
    if risk_level == "Moderate":
        return "warning"
    return "info"


def _build_notification_copy(risk, farm_name):
    risk_level = risk["risk_level"]
    risk_type = risk["risk_type"]
    crop_name = risk["crop_name"]
    stage_label = risk.get("growth_stage") or ""
    period = risk.get("forecast_period") or "Forecast window"
    recs = risk.get("recommendations") or {}

    hazard_label = RISK_LABELS.get(risk_type, "Weather Advisory")
    level_prefix = {
        "Critical": "🚨 CRITICAL",
        "High": "🔴 HIGH",
        "Moderate": "🟠 MODERATE",
        "Low": "🟡 WATCH",
    }.get(risk_level, "⚠️")

    title = f"{level_prefix} {hazard_label}: {crop_name} ({farm_name})"[:195]

    irrig_tip = recs.get("irrigation_timing", "")
    prot_tip = recs.get("field_protection", "")
    stage_txt = f" [{stage_label}]" if stage_label else ""
    msg_parts = [
        f"Farm: {farm_name} | Crop: {crop_name}{stage_txt} | Forecast: {period}.",
        risk.get("why_affected", ""),
    ]
    if irrig_tip:
        msg_parts.append(f"Irrigation: {irrig_tip}")
    if prot_tip:
        msg_parts.append(f"Precaution: {prot_tip}")
    msg_parts.append("Note: Forecast risk advisory (not confirmed crop damage).")

    return title, " ".join(p for p in msg_parts if p).strip()


def _upsert_linked_notification(connection, cursor, user_id, existing_notif_id, unique_key, title, message, severity, farm_id, reset_unread=False):
    """Create or update a notification center record for a crop weather alert without creating duplicates."""
    notif_id = existing_notif_id

    if notif_id:
        cursor.execute(
            "SELECT id, is_read FROM notifications WHERE id = %s AND user_id = %s",
            (notif_id, user_id),
        )
        row = cursor.fetchone()
        if row:
            new_is_read = 0 if reset_unread else row["is_read"]
            cursor.execute(
                """
                UPDATE notifications
                SET title = %s, message = %s, severity = %s, link = %s, related_id = %s, is_read = %s
                WHERE id = %s AND user_id = %s
                """,
                (title, message, severity, "#farmWeatherDashboardSection", farm_id, new_is_read, notif_id, user_id),
            )
            return notif_id

    # Check by unique_key in case notification row exists cleanly
    cursor.execute(
        "SELECT id, is_read FROM notifications WHERE user_id = %s AND unique_key = %s",
        (user_id, unique_key),
    )
    by_key = cursor.fetchone()
    if by_key:
        notif_id = by_key["id"]
        new_is_read = 0 if reset_unread else by_key["is_read"]
        cursor.execute(
            """
            UPDATE notifications
            SET title = %s, message = %s, severity = %s, link = %s, related_id = %s, is_read = %s
            WHERE id = %s AND user_id = %s
            """,
            (title, message, severity, "#farmWeatherDashboardSection", farm_id, new_is_read, notif_id, user_id),
        )
        return notif_id

    cursor.execute(
        """
        INSERT INTO notifications (user_id, category, title, message, severity, link, unique_key, related_id, is_read, created_at)
        VALUES (%s, 'weather', %s, %s, %s, %s, %s, %s, 0, CURRENT_TIMESTAMP)
        """,
        (user_id, title, message, severity, "#farmWeatherDashboardSection", unique_key, farm_id),
    )
    return cursor.lastrowid


def _fetch_farm_crops_for_alerts(cursor, user_id, farm_id, farm_name):
    """Fetch active registered crops and active/planned crop plans strictly owned by (user_id, farm_id)."""
    items = []
    cursor.execute(
        """
        SELECT id, farm_id, crop_name, variety, planting_date, expected_harvest_date, growth_status
        FROM crops
        WHERE user_id = %s AND farm_id = %s AND COALESCE(growth_status, '') != 'Harvested'
        ORDER BY planting_date DESC, id DESC
        """,
        (user_id, farm_id),
    )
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

    cursor.execute(
        """
        SELECT id, farm_id, crop_name, variety, planned_sowing_date, expected_harvest_date, status
        FROM crop_plans
        WHERE user_id = %s AND farm_id = %s AND status IN ('Planned', 'In Progress')
        ORDER BY planned_sowing_date ASC, id DESC
        """,
        (user_id, farm_id),
    )
    for p in cursor.fetchall() or []:
        items.append({
            "id": p["id"],
            "source": "crop_plan",
            "farm_id": p.get("farm_id"),
            "farm_name": farm_name,
            "crop_name": p.get("crop_name") or "",
            "variety": p.get("variety") or "",
            "planting_date": p.get("planned_sowing_date"),
            "expected_harvest_date": p.get("expected_harvest_date"),
            "growth_status": "Newly Planted" if p.get("status") == "In Progress" else "",
        })
    return items


def sync_weather_alerts_for_user(
    connection,
    cursor,
    user_id,
    farm_id=None,
    use_cache=True,
    dispatch_push_fn=None,
):
    """
    Evaluate all registered farms & active crops for `user_id` against live/cached WeatherAPI forecasts,
    and synchronize smart_weather_alerts + notification center rows.
    """
    prefs = get_weather_category_preferences(cursor, user_id)

    if not prefs.get("weather_alerts", True):
        return {
            "status": "skipped",
            "reason": "weather_alerts_disabled",
            "created": 0,
            "updated": 0,
            "resolved": 0,
            "unchanged": 0,
            "push_delivery": {"attempted": 0, "delivered": 0, "simulated": 0, "failed": 0, "expired_removed": 0, "push_available": False, "reason": "weather_alerts_disabled", "fallback": "in_app"},
        }

    # Fetch farmer's farms (optionally scoped to single farm_id)
    if farm_id is not None:
        cursor.execute(
            "SELECT id, farm_name, location FROM farms WHERE user_id = %s AND id = %s",
            (user_id, farm_id),
        )
    else:
        cursor.execute(
            "SELECT id, farm_name, location FROM farms WHERE user_id = %s ORDER BY created_at DESC, id DESC",
            (user_id,),
        )
    farms = cursor.fetchall() or []

    created_count = 0
    updated_count = 0
    resolved_count = 0
    unchanged_count = 0
    push_candidates = []

    for f in farms:
        fid = f["id"]
        fname = f.get("farm_name") or "Farm"
        floc = (f.get("location") or "").strip()
        if not floc:
            continue

        fetch_res = fetch_weather_for_location(floc, days=5, use_cache=use_cache)
        if not fetch_res.get("ok"):
            # Do not fabricate or resolve alerts while weather provider is unreachable
            continue

        snapshot = format_weather_snapshot(fetch_res.get("raw_data"))
        if not snapshot:
            continue

        crops_and_plans = _fetch_farm_crops_for_alerts(cursor, user_id, fid, fname)
        analysis = analyze_farm_crops_weather(crops_and_plans, snapshot)

        triggered_keys = set()

        for risk in analysis.get("risks", []):
            r_level = risk.get("risk_level", "Low")
            r_type = risk.get("risk_type", "")

            if r_level not in ALERTABLE_LEVELS:
                continue
            if not is_risk_category_enabled(prefs, r_type):
                continue

            crop_id = risk.get("crop_id")
            crop_source = risk.get("source") or "crop"
            alert_key = f"f{fid}_{crop_source}{crop_id}_{r_type}"
            triggered_keys.add(alert_key)

            unique_key = f"cwralert_{user_id}_{alert_key}"[:148]
            title, message = _build_notification_copy(risk, fname)
            notif_sev = _map_risk_to_notif_severity(r_level)
            prec_json = json.dumps(risk.get("recommendations") or {})
            why_txt = risk.get("why_affected") or ""
            period = risk.get("forecast_period") or ""
            metric = risk.get("observed_metric") or ""
            crop_name = risk.get("crop_name") or "Crop"

            cursor.execute(
                """
                SELECT id, risk_level, forecast_period, observed_metric, why_affected, status, notification_id
                FROM smart_weather_alerts
                WHERE user_id = %s AND alert_key = %s
                """,
                (user_id, alert_key),
            )
            existing = cursor.fetchone()

            if not existing:
                notif_id = _upsert_linked_notification(
                    connection, cursor, user_id, None, unique_key, title, message, notif_sev, fid, reset_unread=True
                )
                cursor.execute(
                    """
                    INSERT INTO smart_weather_alerts (
                        user_id, farm_id, crop_id, crop_source, crop_name, farm_name,
                        risk_type, risk_level, forecast_period, observed_metric, why_affected,
                        precautions_json, status, alert_key, notification_id, last_evaluated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, 'active', %s, %s, CURRENT_TIMESTAMP
                    )
                    """,
                    (
                        user_id, fid, crop_id, crop_source, crop_name, fname,
                        r_type, r_level, period, metric, why_txt,
                        prec_json, alert_key, notif_id,
                    ),
                )
                created_count += 1
                push_candidates.append({"title": title, "message": message, "risk_level": r_level, "crop_name": crop_name})
            else:
                was_resolved = existing["status"] != "active"
                cond_changed = (
                    was_resolved
                    or existing.get("risk_level") != r_level
                    or existing.get("forecast_period") != period
                    or existing.get("observed_metric") != metric
                )
                if cond_changed:
                    escalated = RISK_SEVERITY_ORDER.get(r_level, 0) > RISK_SEVERITY_ORDER.get(existing.get("risk_level"), 0)
                    should_unread = was_resolved or escalated

                    notif_id = _upsert_linked_notification(
                        connection, cursor, user_id, existing.get("notification_id"),
                        unique_key, title, message, notif_sev, fid, reset_unread=should_unread
                    )
                    cursor.execute(
                        """
                        UPDATE smart_weather_alerts
                        SET crop_name = %s, farm_name = %s, risk_level = %s,
                            forecast_period = %s, observed_metric = %s, why_affected = %s,
                            precautions_json = %s, status = 'active', resolved_at = NULL,
                            notification_id = %s, last_evaluated_at = CURRENT_TIMESTAMP
                        WHERE id = %s AND user_id = %s
                        """,
                        (crop_name, fname, r_level, period, metric, why_txt, prec_json, notif_id, existing["id"], user_id),
                    )
                    updated_count += 1
                    if should_unread:
                        push_candidates.append({"title": title, "message": message, "risk_level": r_level, "crop_name": crop_name})
                else:
                    cursor.execute(
                        "UPDATE smart_weather_alerts SET last_evaluated_at = CURRENT_TIMESTAMP WHERE id = %s",
                        (existing["id"],),
                    )
                    unchanged_count += 1

        # Resolve previously active alerts for this evaluated farm whose conditions are no longer triggered
        cursor.execute(
            """
            SELECT id, alert_key, crop_name, farm_name, risk_type, notification_id
            FROM smart_weather_alerts
            WHERE user_id = %s AND farm_id = %s AND status = 'active'
            """,
            (user_id, fid),
        )
        active_rows = cursor.fetchall() or []
        for arow in active_rows:
            if arow["alert_key"] not in triggered_keys:
                # Only mark resolved if category wasn't simply muted by preference? Wait: if category disabled, still keep clean or resolve if weather cleared
                if not is_risk_category_enabled(prefs, arow["risk_type"]):
                    continue
                cursor.execute(
                    """
                    UPDATE smart_weather_alerts
                    SET status = 'resolved', resolved_at = CURRENT_TIMESTAMP, last_evaluated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND user_id = %s
                    """,
                    (arow["id"], user_id),
                )
                nid = arow.get("notification_id")
                if nid:
                    hazard_lbl = RISK_LABELS.get(arow["risk_type"], "Weather Advisory")
                    res_title = f"✅ Resolved: {hazard_lbl} cleared for {arow['crop_name']} ({arow['farm_name']})"[:195]
                    res_msg = (
                        f"Updated weather forecast for {arow['farm_name']} indicates {hazard_lbl.lower()} "
                        f"for {arow['crop_name']} is no longer active."
                    )
                    cursor.execute(
                        """
                        UPDATE notifications
                        SET title = %s, message = %s, severity = 'info', is_read = 1
                        WHERE id = %s AND user_id = %s
                        """,
                        (res_title, res_msg, nid, user_id),
                    )
                resolved_count += 1

    connection.commit()

    push_status = {
        "attempted": 0,
        "delivered": 0,
        "simulated": 0,
        "failed": 0,
        "expired_removed": 0,
        "push_available": False,
        "reason": "no_new_or_escalated_alerts",
        "fallback": "in_app",
    }

    if push_candidates and dispatch_push_fn and prefs.get("push_enabled", True):
        top = push_candidates[0]
        if len(push_candidates) == 1:
            push_title = top["title"]
            push_body = top["message"][:220]
        else:
            push_title = f"🌦️ {len(push_candidates)} Smart Crop Weather Alerts"
            crops_list = ", ".join(dict.fromkeys(c["crop_name"] for c in push_candidates))
            push_body = f"Active weather risk alerts detected for: {crops_list}. Open AgriSmart to review precautions."

        push_status = dispatch_push_fn(
            connection,
            cursor,
            user_id,
            push_title,
            push_body,
            url="/farmer.html#farmWeatherDashboardSection",
            tag="crop-weather-alert",
        )

    return {
        "status": "success",
        "created": created_count,
        "updated": updated_count,
        "resolved": resolved_count,
        "unchanged": unchanged_count,
        "push_delivery": push_status,
    }


def get_weather_alerts_summary(cursor, user_id, farm_id=None, status_filter="all"):
    """
    Query persisted smart_weather_alerts joined with notifications read state
    to deliver exact active, resolved, and unread counts alongside alert details.
    """
    base_where = ["a.user_id = %s"]
    params = [user_id]

    if farm_id is not None:
        base_where.append("a.farm_id = %s")
        params.append(farm_id)

    where_sql = " AND ".join(base_where)

    cursor.execute(
        f"""
        SELECT a.id, a.farm_id, a.crop_id, a.crop_source, a.crop_name, a.farm_name,
               a.risk_type, a.risk_level, a.forecast_period, a.observed_metric,
               a.why_affected, a.precautions_json, a.status, a.notification_id,
               a.last_evaluated_at, a.resolved_at, a.created_at, a.updated_at,
               COALESCE(n.is_read, 0) AS is_read
        FROM smart_weather_alerts a
        LEFT JOIN notifications n ON n.id = a.notification_id AND n.user_id = a.user_id
        WHERE {where_sql}
        ORDER BY
            CASE WHEN a.status = 'active' THEN 0 ELSE 1 END,
            CASE a.risk_level
                WHEN 'Critical' THEN 0
                WHEN 'High' THEN 1
                WHEN 'Moderate' THEN 2
                ELSE 3
            END,
            a.updated_at DESC, a.id DESC
        """,
        tuple(params),
    )
    rows = cursor.fetchall() or []

    active_cnt = 0
    resolved_cnt = 0
    unread_cnt = 0
    formatted = []

    for r in rows:
        st = r.get("status") or "active"
        is_read = bool(r.get("is_read"))
        if st == "active":
            active_cnt += 1
            if not is_read:
                unread_cnt += 1
        elif st == "resolved":
            resolved_cnt += 1

        if status_filter in ("active", "resolved") and st != status_filter:
            continue

        prec = {}
        try:
            if r.get("precautions_json"):
                prec = json.loads(r["precautions_json"])
        except Exception:
            prec = {}

        formatted.append({
            "id": r["id"],
            "farm_id": r["farm_id"],
            "farm_name": r.get("farm_name") or "",
            "crop_id": r.get("crop_id"),
            "crop_source": r.get("crop_source") or "crop",
            "crop_name": r.get("crop_name") or "",
            "risk_type": r.get("risk_type") or "",
            "risk_level": r.get("risk_level") or "Moderate",
            "forecast_period": r.get("forecast_period") or "",
            "observed_metric": r.get("observed_metric") or "",
            "why_affected": r.get("why_affected") or "",
            "precautions": prec,
            "status": st,
            "notification_id": r.get("notification_id"),
            "is_read": is_read,
            "resolved_at": r["resolved_at"].strftime("%Y-%m-%d %H:%M:%S") if isinstance(r.get("resolved_at"), datetime) else None,
            "updated_at": r["updated_at"].strftime("%Y-%m-%d %H:%M:%S") if isinstance(r.get("updated_at"), datetime) else None,
        })

    return {
        "counts": {
            "active": active_cnt,
            "resolved": resolved_cnt,
            "unread": unread_cnt,
            "total": active_cnt + resolved_cnt,
        },
        "alerts": formatted,
    }
