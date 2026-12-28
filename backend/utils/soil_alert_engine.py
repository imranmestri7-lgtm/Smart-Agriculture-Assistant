"""
AgriSmart - Feature Upgrade 11, Phase 3: Smart Soil Health Alerts & Retesting Engine
Generates non-duplicate, evidence-backed soil alerts and configurable retesting reminders
from recorded `soil_test_records`, reusing `soil_analysis_engine` and existing Notification Center.

Rules & Guardrails:
- Alerts are created ONLY from actual recorded soil test records (never fabricated data).
- Untested/missing parameters (e.g. null Electrical Conductivity) NEVER generate alerts.
- Duplicate alerts for the same unresolved condition are prevented via unique alert_key & unique_key.
- Active alerts are NEVER auto-resolved without valid updated/newer normal soil data or explicit user action.
- Retesting interval defaults to 180 days (6 months) and is configurable per farmer (30–730 days),
  without claiming one interval fits every soil or crop universally.
"""

from datetime import date, datetime, timedelta
from utils.soil_analysis_engine import analyze_soil_record


DEFAULT_RETEST_INTERVAL_DAYS = 180
MIN_RETEST_INTERVAL_DAYS = 30
MAX_RETEST_INTERVAL_DAYS = 730
UPCOMING_RETEST_WINDOW_DAYS = 14


def get_soil_notification_preferences(cursor, user_id):
    """
    Safely read soil_alerts toggle and soil_retest_interval_days from notification_preferences.
    Gracefully defaults when running against legacy or mocked schemas.
    """
    defaults = {
        "soil_alerts": True,
        "soil_retest_interval_days": DEFAULT_RETEST_INTERVAL_DAYS,
    }
    try:
        cursor.execute(
            """
            SELECT soil_alerts, soil_retest_interval_days
            FROM notification_preferences
            WHERE user_id = %s
            """,
            (user_id,),
        )
        row = cursor.fetchone()
        if not row:
            return defaults
        interval_raw = row.get("soil_retest_interval_days")
        try:
            interval_days = int(interval_raw) if interval_raw is not None else DEFAULT_RETEST_INTERVAL_DAYS
        except (TypeError, ValueError):
            interval_days = DEFAULT_RETEST_INTERVAL_DAYS
        interval_days = max(MIN_RETEST_INTERVAL_DAYS, min(MAX_RETEST_INTERVAL_DAYS, interval_days))
        return {
            "soil_alerts": bool(row["soil_alerts"]) if row.get("soil_alerts") is not None else True,
            "soil_retest_interval_days": interval_days,
        }
    except Exception:
        return defaults


def _map_severity_to_notif(severity):
    """Map Low/Medium/High soil severity to Notification Center severity classes."""
    if severity == "High":
        return "urgent"
    if severity == "Medium":
        return "warning"
    return "info"


def _upsert_soil_notification(
    connection, cursor, user_id, existing_notif_id, unique_key,
    title, message, notif_severity, record_id, reset_unread=False
):
    """Create or update linked Notification Center row with unique_key deduplication."""
    notif_id = existing_notif_id

    if notif_id:
        cursor.execute(
            "SELECT id, is_read FROM notifications WHERE id = %s AND user_id = %s",
            (notif_id, user_id),
        )
        row = cursor.fetchone()
        if row:
            new_read = 0 if reset_unread else row["is_read"]
            cursor.execute(
                """
                UPDATE notifications
                SET title = %s, message = %s, severity = %s, link = %s, related_id = %s, is_read = %s
                WHERE id = %s AND user_id = %s
                """,
                (title[:200], message, notif_severity, "#soilHealthSection", record_id, new_read, notif_id, user_id),
            )
            return notif_id, False

    cursor.execute(
        "SELECT id, is_read FROM notifications WHERE user_id = %s AND unique_key = %s",
        (user_id, unique_key),
    )
    by_key = cursor.fetchone()
    if by_key:
        notif_id = by_key["id"]
        new_read = 0 if reset_unread else by_key["is_read"]
        cursor.execute(
            """
            UPDATE notifications
            SET title = %s, message = %s, severity = %s, link = %s, related_id = %s, is_read = %s
            WHERE id = %s AND user_id = %s
            """,
            (title[:200], message, notif_severity, "#soilHealthSection", record_id, new_read, notif_id, user_id),
        )
        return notif_id, False

    cursor.execute(
        """
        INSERT INTO notifications (
            user_id, category, title, message, severity, link, unique_key, related_id, is_read, created_at
        ) VALUES (%s, 'soil', %s, %s, %s, %s, %s, %s, 0, CURRENT_TIMESTAMP)
        """,
        (user_id, title[:200], message, notif_severity, "#soilHealthSection", unique_key, record_id),
    )
    return cursor.lastrowid, True


def _build_alerts_from_analysis(record, analysis):
    """
    Derive factual alert candidates strictly from recorded non-null parameters.
    Missing/untested parameters never trigger alerts.
    """
    farm_label = record.get("farm_name") or "General Farm Plot"
    t_date = record.get("testing_date") or ""
    param_map = {p["key"]: p for p in analysis.get("parameters", [])}
    candidates = []

    # 1. Low Nitrogen
    n_p = param_map.get("nitrogen_level")
    if n_p and n_p["value"] is not None and n_p["status"] == "Low":
        sev = "High" if float(n_p["value"]) < 180.0 else "Medium"
        candidates.append({
            "parameter": "nitrogen_level",
            "severity": sev,
            "title": f"Low Soil Nitrogen ({n_p['value']} kg/ha) — {farm_label}",
            "description": f"Lab test on {t_date} recorded Nitrogen at {n_p['value']} kg/ha, below ICAR adequate band (280–560 kg/ha).",
            "recommended_action": "Incorporate decomposed FYM/compost, plan a legume crop or Rhizobium inoculation, and follow KVK split nitrogen guidance.",
            "status_key": "Low",
        })

    # 2. Low Phosphorus
    p_p = param_map.get("phosphorus_level")
    if p_p and p_p["value"] is not None and p_p["status"] == "Low":
        sev = "High" if float(p_p["value"]) < 5.0 else "Medium"
        candidates.append({
            "parameter": "phosphorus_level",
            "severity": sev,
            "title": f"Low Soil Phosphorus ({p_p['value']} kg/ha) — {farm_label}",
            "description": f"Lab test on {t_date} recorded Olsen Phosphorus at {p_p['value']} kg/ha, below the 10 kg/ha threshold.",
            "recommended_action": "Use Phosphorus-solubilizing biofertilizers (PSB) with organic manure and maintain soil pH near 6.0–7.5 for better P uptake.",
            "status_key": "Low",
        })

    # 3. Low Potassium
    k_p = param_map.get("potassium_level")
    if k_p and k_p["value"] is not None and k_p["status"] == "Low":
        sev = "High" if float(k_p["value"]) < 70.0 else "Medium"
        candidates.append({
            "parameter": "potassium_level",
            "severity": sev,
            "title": f"Low Soil Potassium ({k_p['value']} kg/ha) — {farm_label}",
            "description": f"Lab test on {t_date} recorded Potassium at {k_p['value']} kg/ha, below the 110 kg/ha adequacy limit.",
            "recommended_action": "Incorporate non-diseased crop residues, composted biomass, or Potassium Mobilizing Biofertilizer (KMB) with basal K guidance.",
            "status_key": "Low",
        })

    # 4. Abnormal Soil pH
    ph_p = param_map.get("soil_ph")
    if ph_p and ph_p["value"] is not None and ph_p["status"] in ("Low", "High"):
        ph_val = float(ph_p["value"])
        sev = "High" if (ph_val < 5.5 or ph_val > 8.5) else "Medium"
        issue_word = "Acidic" if ph_p["status"] == "Low" else "Alkaline"
        action_tip = (
            "Apply well-rotted FYM/compost and consult your local KVK for lime requirement testing before sowing."
            if ph_p["status"] == "Low"
            else "Incorporate green manure or FYM, ensure good drainage, and consult local KVK before gypsum soil conditioning."
        )
        candidates.append({
            "parameter": "soil_ph",
            "severity": sev,
            "title": f"Abnormal {issue_word} Soil pH ({ph_val:.2f}) — {farm_label}",
            "description": f"Lab test on {t_date} recorded pH {ph_val:.2f} ({ph_p['sub_status']}), outside optimal 6.0–7.5 availability window.",
            "recommended_action": action_tip,
            "status_key": ph_p["status"],
        })

    # 5. Low or High Organic Carbon (where tested)
    oc_p = param_map.get("organic_carbon")
    if oc_p and oc_p["value"] is not None and oc_p["status"] in ("Low", "High"):
        oc_val = float(oc_p["value"])
        if oc_p["status"] == "Low":
            sev = "High" if oc_val < 0.30 else "Medium"
            candidates.append({
                "parameter": "organic_carbon",
                "severity": sev,
                "title": f"Low Organic Carbon ({oc_val:.2f}%) — {farm_label}",
                "description": f"Lab test on {t_date} recorded Organic Carbon at {oc_val:.2f}% (below ICAR target 0.50–0.75%).",
                "recommended_action": "Add Farmyard Manure (FYM), vermicompost, crop-residue mulch, or green manure crops to rebuild soil organic matter.",
                "status_key": "Low",
            })
        else:
            candidates.append({
                "parameter": "organic_carbon",
                "severity": "Low",
                "title": f"High Organic Carbon ({oc_val:.2f}%) — {farm_label}",
                "description": f"Lab test on {t_date} recorded rich Organic Carbon at {oc_val:.2f}% (> 0.75%).",
                "recommended_action": "Maintain balanced residue aeration and avoid excessive supplemental Nitrogen where organic mineralization is already strong.",
                "status_key": "High",
            })

    # 6. Overall Soil Nutrient Imbalance (>= 2 abnormal recorded parameters)
    abnormal = [
        p for p in analysis.get("parameters", [])
        if p.get("value") is not None and p.get("status") in ("Low", "High")
    ]
    if len(abnormal) >= 2:
        abnormal_labels = ", ".join(f"{p['label']} ({p['status']})" for p in abnormal)
        sev = "High" if (len(abnormal) >= 3 or any(p["key"] == "soil_ph" for p in abnormal)) else "Medium"
        candidates.append({
            "parameter": "nutrient_imbalance",
            "severity": sev,
            "title": f"Multi-Parameter Soil Nutrient Imbalance — {farm_label}",
            "description": f"Test record ({t_date}) indicates {len(abnormal)} out-of-range parameters: {abnormal_labels}.",
            "recommended_action": "Review Soil Analysis guidance, prioritize soil pH/organic matter conditioning first, and pair crops carefully with seasonal plans.",
            "status_key": f"Imbalanced:{len(abnormal)}",
        })

    return candidates


def sync_soil_health_alerts_for_user(
    connection, cursor, farmer_id, dispatch_push_fn=None
):
    """
    Evaluate latest recorded soil tests per farm/scope for farmer_id:
    - Creates/updates active soil alerts without duplicates
    - Creates/updates retesting reminders based on actual testing_date & configurable interval
    - Resolves older conditions ONLY when a valid recorded soil test confirms Normal status
    - Dispatches verified Web Push notifications only for newly created alerts when enabled
    """
    soil_prefs = get_soil_notification_preferences(cursor, farmer_id)
    if not soil_prefs["soil_alerts"]:
        return {
            "status": "skipped",
            "reason": "soil_alerts_disabled",
            "created": 0,
            "updated": 0,
            "resolved": 0,
            "reminders_created": 0,
        }

    interval_days = soil_prefs["soil_retest_interval_days"]

    # Fetch farmer's recorded soil tests ordered newest first
    cursor.execute(
        """
        SELECT r.*, f.farm_name, f.location AS farm_location
        FROM soil_test_records r
        LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
        WHERE r.farmer_id = %s
        ORDER BY r.testing_date DESC, r.id DESC
        """,
        (farmer_id,),
    )
    all_rows = cursor.fetchall() or []
    if not all_rows:
        return {
            "status": "no_records",
            "created": 0,
            "updated": 0,
            "resolved": 0,
            "reminders_created": 0,
        }

    # Latest record per farm scope (farm_id or None for general)
    latest_by_scope = {}
    for row in all_rows:
        scope_key = row.get("farm_id")  # int or None
        if scope_key not in latest_by_scope:
            latest_by_scope[scope_key] = row

    created = 0
    updated = 0
    resolved = 0
    reminders_created = 0
    push_candidates = []
    today = date.today()

    for scope_farm_id, row in latest_by_scope.items():
        record_id = row["id"]
        scope_tag = f"farm{scope_farm_id}" if scope_farm_id else "general"
        t_date = row.get("testing_date")
        if isinstance(t_date, datetime):
            t_date_obj = t_date.date()
        elif isinstance(t_date, date):
            t_date_obj = t_date
        else:
            t_date_obj = datetime.strptime(str(t_date)[:10], "%Y-%m-%d").date()

        serialized = {
            "id": record_id,
            "farm_id": scope_farm_id,
            "farm_name": row.get("farm_name"),
            "soil_type": row.get("soil_type"),
            "soil_ph": float(row["soil_ph"]) if row.get("soil_ph") is not None else None,
            "nitrogen_level": float(row["nitrogen_level"]) if row.get("nitrogen_level") is not None else None,
            "phosphorus_level": float(row["phosphorus_level"]) if row.get("phosphorus_level") is not None else None,
            "potassium_level": float(row["potassium_level"]) if row.get("potassium_level") is not None else None,
            "organic_carbon": float(row["organic_carbon"]) if row.get("organic_carbon") is not None else None,
            "electrical_conductivity": float(row["electrical_conductivity"]) if row.get("electrical_conductivity") is not None else None,
            "testing_date": t_date_obj.strftime("%Y-%m-%d"),
        }

        analysis = analyze_soil_record(serialized)
        candidates = _build_alerts_from_analysis(serialized, analysis)
        active_params_in_latest = {c["parameter"] for c in candidates}

        for cand in candidates:
            param = cand["parameter"]
            alert_key = f"soil_{scope_tag}_{param}"
            unique_key = f"soilalert_{farmer_id}_{alert_key}"[:148]
            notif_sev = _map_severity_to_notif(cand["severity"])

            cursor.execute(
                """
                SELECT id, record_id, severity, status, notification_id, description
                FROM smart_soil_alerts
                WHERE farmer_id = %s AND alert_key = %s
                """,
                (farmer_id, alert_key),
            )
            existing = cursor.fetchone()

            if not existing:
                nid, _ = _upsert_soil_notification(
                    connection, cursor, farmer_id, None, unique_key,
                    cand["title"], f"{cand['description']} Action: {cand['recommended_action']}",
                    notif_sev, record_id, reset_unread=True
                )
                cursor.execute(
                    """
                    INSERT INTO smart_soil_alerts (
                        farmer_id, record_id, farm_id, alert_kind, parameter, severity,
                        title, description, recommended_action, alert_key, status, notification_id
                    ) VALUES (%s, %s, %s, 'alert', %s, %s, %s, %s, %s, %s, 'active', %s)
                    """,
                    (
                        farmer_id, record_id, scope_farm_id, param, cand["severity"],
                        cand["title"][:200], cand["description"], cand["recommended_action"],
                        alert_key, nid,
                    ),
                )
                created += 1
                push_candidates.append({
                    "title": cand["title"],
                    "body": cand["description"],
                })
            else:
                # Never overwrite explicit user resolution for the exact same unchanged soil test record!
                same_record = int(existing["record_id"]) == int(record_id)
                if existing["status"] == "resolved" and same_record and existing["description"] == cand["description"]:
                    continue

                # Update if a newer/edited soil test record still shows the condition or changed values
                changed = (
                    not same_record
                    or existing["severity"] != cand["severity"]
                    or existing["description"] != cand["description"]
                )
                if changed:
                    should_reopen = (not same_record) or existing["status"] == "active"
                    if not should_reopen:
                        continue
                    nid, _ = _upsert_soil_notification(
                        connection, cursor, farmer_id, existing.get("notification_id"), unique_key,
                        cand["title"], f"{cand['description']} Action: {cand['recommended_action']}",
                        notif_sev, record_id, reset_unread=(not same_record)
                    )
                    cursor.execute(
                        """
                        UPDATE smart_soil_alerts
                        SET record_id = %s, farm_id = %s, severity = %s,
                            title = %s, description = %s, recommended_action = %s,
                            status = 'active', resolved_at = NULL, notification_id = %s
                        WHERE id = %s AND farmer_id = %s
                        """,
                        (
                            record_id, scope_farm_id, cand["severity"],
                            cand["title"][:200], cand["description"], cand["recommended_action"],
                            nid, existing["id"], farmer_id,
                        ),
                    )
                    updated += 1

        # Resolve active alerts ONLY when the latest valid recorded test shows that parameter is now Normal
        cursor.execute(
            """
            SELECT id, record_id, parameter, notification_id
            FROM smart_soil_alerts
            WHERE farmer_id = %s
              AND COALESCE(farm_id, 0) = %s
              AND alert_kind = 'alert'
              AND status = 'active'
            """,
            (farmer_id, scope_farm_id or 0),
        )
        for active_row in (cursor.fetchall() or []):
            p_name = active_row["parameter"]
            if p_name not in active_params_in_latest:
                # Confirm the parameter was actually tested (not null) in the latest record before resolving
                param_obj = next((x for x in analysis["parameters"] if x["key"] == p_name), None)
                is_verified_normal = (
                    p_name == "nutrient_imbalance" and len([
                        x for x in analysis["parameters"]
                        if x.get("value") is not None and x.get("status") in ("Low", "High")
                    ]) < 2
                ) or (param_obj is not None and param_obj.get("value") is not None and param_obj.get("status") == "Normal")

                if is_verified_normal:
                    cursor.execute(
                        """
                        UPDATE smart_soil_alerts
                        SET status = 'resolved', resolved_at = CURRENT_TIMESTAMP
                        WHERE id = %s AND farmer_id = %s
                        """,
                        (active_row["id"], farmer_id),
                    )
                    if active_row.get("notification_id"):
                        cursor.execute(
                            "UPDATE notifications SET is_read = 1, severity = 'info' WHERE id = %s AND user_id = %s",
                            (active_row["notification_id"], farmer_id),
                        )
                    resolved += 1

        # 7. Soil Retesting Reminder based on actual testing_date + configurable interval
        due_date_obj = t_date_obj + timedelta(days=interval_days)
        days_until_due = (due_date_obj - today).days
        days_since_test = (today - t_date_obj).days

        if days_until_due <= UPCOMING_RETEST_WINDOW_DAYS:
            rem_key = f"soil_{scope_tag}_retest_{record_id}"
            unique_rem_key = f"soilretest_{farmer_id}_{rem_key}"[:148]
            farm_label = serialized.get("farm_name") or "General Farm Plot"
            is_overdue = days_until_due < 0
            sev = "High" if days_until_due < -30 else ("Medium" if is_overdue else "Low")
            due_str = due_date_obj.strftime("%Y-%m-%d")

            rem_title = (
                f"Soil Retest Due ({farm_label})" if is_overdue
                else f"Upcoming Soil Retest ({due_str}) — {farm_label}"
            )
            rem_reason = (
                f"Last recorded soil test on {serialized['testing_date']} ({days_since_test} days ago) "
                f"reached your configured {interval_days}-day review cycle (default 180 days; adjust in Notification Preferences for intensive/horticultural crops)."
            )
            rem_action = "Collect representative topsoil samples across the plot before your next sowing window and log updated lab results."

            cursor.execute(
                """
                SELECT id, status, postponed_until, notification_id, due_date
                FROM smart_soil_alerts
                WHERE farmer_id = %s AND alert_key = %s
                """,
                (farmer_id, rem_key),
            )
            ex_rem = cursor.fetchone()

            if not ex_rem:
                nid, _ = _upsert_soil_notification(
                    connection, cursor, farmer_id, None, unique_rem_key,
                    rem_title, f"{rem_reason} Action: {rem_action}",
                    _map_severity_to_notif(sev), record_id, reset_unread=True
                )
                cursor.execute(
                    """
                    INSERT INTO smart_soil_alerts (
                        farmer_id, record_id, farm_id, alert_kind, parameter, severity,
                        title, description, recommended_action, alert_key, status,
                        due_date, retest_reason, notification_id
                    ) VALUES (%s, %s, %s, 'retest_reminder', 'retest_due', %s, %s, %s, %s, %s, 'active', %s, %s, %s)
                    """,
                    (
                        farmer_id, record_id, scope_farm_id, sev,
                        rem_title[:200], rem_reason, rem_action, rem_key,
                        due_str, rem_reason, nid,
                    ),
                )
                reminders_created += 1
                push_candidates.append({"title": rem_title, "body": rem_reason})
            else:
                # Respect completed / resolved reminders; reactivate postponed only once postponed_until has passed
                if ex_rem["status"] in ("completed", "resolved"):
                    continue
                if ex_rem["status"] == "postponed":
                    p_until = ex_rem.get("postponed_until")
                    if isinstance(p_until, datetime):
                        p_until = p_until.date()
                    if p_until and today < p_until:
                        continue
                    # Postpone window elapsed -> reopen active
                    cursor.execute(
                        """
                        UPDATE smart_soil_alerts
                        SET status = 'active', severity = %s, title = %s, description = %s,
                            retest_reason = %s, due_date = %s, postponed_until = NULL
                        WHERE id = %s AND farmer_id = %s
                        """,
                        (sev, rem_title[:200], rem_reason, rem_reason, due_str, ex_rem["id"], farmer_id),
                    )
                    updated += 1

        # Complete older active/postponed retest reminders from earlier record_ids on same farm once a newer test exists
        cursor.execute(
            """
            UPDATE smart_soil_alerts
            SET status = 'resolved', resolved_at = CURRENT_TIMESTAMP
            WHERE farmer_id = %s
              AND COALESCE(farm_id, 0) = %s
              AND alert_kind = 'retest_reminder'
              AND record_id != %s
              AND status IN ('active', 'postponed')
            """,
            (farmer_id, scope_farm_id or 0, record_id),
        )

    connection.commit()

    push_delivery = None
    if dispatch_push_fn and push_candidates:
        first = push_candidates[0]
        extra = f" (+{len(push_candidates) - 1} more)" if len(push_candidates) > 1 else ""
        try:
            push_delivery = dispatch_push_fn(
                connection,
                cursor,
                farmer_id,
                f"🧪 {first['title']}{extra}"[:120],
                first["body"][:220],
                url="/farmer.html#soilHealthSection",
                tag="agrismart-soil-alert",
            )
        except Exception:
            push_delivery = {"push_available": False, "fallback": "in_app"}

    return {
        "status": "success",
        "created": created,
        "updated": updated,
        "resolved": resolved,
        "reminders_created": reminders_created,
        "retest_interval_days": interval_days,
        "push_delivery": push_delivery,
    }


def get_soil_alerts_summary(cursor, farmer_id, farm_id=None, status_filter="all", kind_filter="all"):
    """Query smart_soil_alerts joined with notification read state & farm/record metadata."""
    where_clauses = ["a.farmer_id = %s"]
    params = [farmer_id]

    if farm_id is not None:
        where_clauses.append("a.farm_id = %s")
        params.append(farm_id)

    cursor.execute(
        f"""
        SELECT a.id, a.record_id, a.farm_id, a.alert_kind, a.parameter, a.severity,
               a.title, a.description, a.recommended_action, a.status,
               a.due_date, a.postponed_until, a.retest_reason, a.notification_id,
               a.resolved_at, a.created_at, a.updated_at,
               COALESCE(n.is_read, 0) AS is_read,
               f.farm_name, r.testing_date, r.soil_type
        FROM smart_soil_alerts a
        LEFT JOIN notifications n ON n.id = a.notification_id AND n.user_id = a.farmer_id
        LEFT JOIN farms f ON f.id = a.farm_id AND f.user_id = a.farmer_id
        LEFT JOIN soil_test_records r ON r.id = a.record_id AND r.farmer_id = a.farmer_id
        WHERE {' AND '.join(where_clauses)}
        ORDER BY
            CASE WHEN a.status = 'active' THEN 0 WHEN a.status = 'postponed' THEN 1 ELSE 2 END,
            CASE a.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END,
            a.updated_at DESC, a.id DESC
        """,
        tuple(params),
    )
    rows = cursor.fetchall() or []

    counts = {
        "active_alerts": 0,
        "unread_alerts": 0,
        "resolved_alerts": 0,
        "active_reminders": 0,
        "completed_reminders": 0,
        "postponed_reminders": 0,
        "high_severity": 0,
        "medium_severity": 0,
        "low_severity": 0,
    }
    items = []

    for row in rows:
        kind = row.get("alert_kind") or "alert"
        st = row.get("status") or "active"
        sev = row.get("severity") or "Medium"
        is_read = bool(row.get("is_read"))

        if kind == "alert":
            if st == "active":
                counts["active_alerts"] += 1
                if not is_read:
                    counts["unread_alerts"] += 1
                if sev == "High":
                    counts["high_severity"] += 1
                elif sev == "Medium":
                    counts["medium_severity"] += 1
                else:
                    counts["low_severity"] += 1
            elif st in ("resolved", "completed"):
                counts["resolved_alerts"] += 1
        elif kind == "retest_reminder":
            if st == "active":
                counts["active_reminders"] += 1
            elif st == "postponed":
                counts["postponed_reminders"] += 1
            elif st in ("completed", "resolved"):
                counts["completed_reminders"] += 1

        if kind_filter in ("alert", "retest_reminder") and kind != kind_filter:
            continue
        if status_filter == "active" and st != "active":
            continue
        elif status_filter == "resolved" and st not in ("resolved", "completed"):
            continue
        elif status_filter == "postponed" and st != "postponed":
            continue

        def _fmt_dt(val, full=False):
            if val is None:
                return None
            if isinstance(val, datetime):
                return val.strftime("%Y-%m-%d %H:%M:%S") if full else val.strftime("%Y-%m-%d")
            if isinstance(val, date):
                return val.strftime("%Y-%m-%d")
            return str(val)[:19 if full else 10]

        items.append({
            "id": row["id"],
            "record_id": row["record_id"],
            "farm_id": row.get("farm_id"),
            "farm_name": row.get("farm_name"),
            "testing_date": _fmt_dt(row.get("testing_date")),
            "soil_type": row.get("soil_type"),
            "alert_kind": kind,
            "parameter": row.get("parameter"),
            "severity": sev,
            "title": row.get("title"),
            "description": row.get("description"),
            "recommended_action": row.get("recommended_action"),
            "status": st,
            "due_date": _fmt_dt(row.get("due_date")),
            "postponed_until": _fmt_dt(row.get("postponed_until")),
            "retest_reason": row.get("retest_reason"),
            "notification_id": row.get("notification_id"),
            "is_read": is_read,
            "resolved_at": _fmt_dt(row.get("resolved_at"), full=True),
            "created_at": _fmt_dt(row.get("created_at"), full=True),
        })

    return {
        "counts": counts,
        "items": items,
        "alerts": [x for x in items if x["alert_kind"] == "alert"],
        "reminders": [x for x in items if x["alert_kind"] == "retest_reminder"],
    }
