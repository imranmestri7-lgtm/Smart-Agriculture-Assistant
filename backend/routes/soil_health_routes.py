"""
AgriSmart - Smart Soil Health & Nutrient Management System (Feature Upgrade 11 - Phase 1)
Soil Health Foundation Routes:
- Secure CRUD for laboratory soil test records (`soil_test_records`)
- Farmer-scoped summary statistics of recorded soil parameters
- Strict JWT authentication, farmer-level data isolation, and numeric/date validation
"""

from datetime import date, datetime, timedelta
import json
import math
from flask import Blueprint, jsonify, request

from config import get_db_connection
from utils.auth_tokens import get_user_id_from_token
from utils.seasonal_crop_advisor import normalize_soil_type, SOIL_DISPLAY_INFO
from utils.soil_analysis_engine import (
    CROP_NUTRIENT_PROFILES,
    SCIENTIFIC_REFERENCES,
    analyze_soil_record,
    generate_crop_nutrient_recommendations,
)
from utils.soil_alert_engine import (
    get_soil_alerts_summary,
    get_soil_notification_preferences,
    sync_soil_health_alerts_for_user,
)
from routes.notification_routes import _dispatch_push_to_user

soil_health_bp = Blueprint("soil_health", __name__, url_prefix="/api/soil-health")

NUMERIC_BOUNDS = {
    "soil_ph": (0.0, 14.0, "Soil pH", ""),
    "nitrogen_level": (0.0, 2000.0, "Nitrogen (N)", "kg/ha"),
    "phosphorus_level": (0.0, 1000.0, "Phosphorus (P)", "kg/ha"),
    "potassium_level": (0.0, 3000.0, "Potassium (K)", "kg/ha"),
    "organic_carbon": (0.0, 20.0, "Organic Carbon", "%"),
}
EC_BOUNDS = (0.0, 30.0)


def _authenticate():
    """Extract and validate the authenticated farmer user ID from Bearer JWT token."""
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
            "message": "Invalid or expired session. Please log in again."
        }), 401)

    return user_id, None


def _parse_optional_positive_int(raw_val, field_name="farm_id"):
    """Parse an optional positive integer ID, returning (int_or_None, error_message_or_None)."""
    if raw_val is None or raw_val == "":
        return None, None
    if isinstance(raw_val, bool):
        return None, f"{field_name} must be a valid positive integer."
    try:
        parsed = int(str(raw_val).strip())
        if parsed <= 0:
            raise ValueError()
        return parsed, None
    except (ValueError, TypeError):
        return None, f"{field_name} must be a valid positive integer."


def _parse_number(raw_val, label, min_v, max_v, unit="", required=True):
    """Validate and round a finite float within [min_v, max_v]."""
    if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
        if required:
            return None, f"{label} is required."
        return None, None

    if isinstance(raw_val, bool):
        return None, f"{label} must be a valid number."

    try:
        val = float(raw_val)
    except (ValueError, TypeError):
        return None, f"{label} must be a valid number."

    if math.isnan(val) or math.isinf(val):
        return None, f"{label} must be a finite number."

    if val < min_v or val > max_v:
        unit_suffix = f" {unit}" if unit else ""
        return None, f"{label} must be between {min_v} and {max_v}{unit_suffix}."

    return round(val, 2), None


def _parse_testing_date(raw_date):
    """Parse and validate testing_date as YYYY-MM-DD, disallowing future dates."""
    if raw_date is None or str(raw_date).strip() == "":
        return None, "Testing date is required."

    text = str(raw_date).strip()[:10]
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None, "Testing date must use YYYY-MM-DD format."

    if parsed > date.today():
        return None, "Testing date cannot be in the future."

    return parsed.strftime("%Y-%m-%d"), None


def _validate_soil_payload(data):
    """Validate create/update soil test payload cleanly without fabricating values."""
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."

    soil_type_raw = data.get("soil_type")
    if soil_type_raw is None or str(soil_type_raw).strip() == "":
        return None, "Soil type is required."

    canonical_soil = normalize_soil_type(soil_type_raw)
    if not canonical_soil:
        supported = ", ".join(sorted(SOIL_DISPLAY_INFO.keys()))
        return None, f"Invalid soil type. Supported soil types: {supported}."

    validated = {"soil_type": canonical_soil}

    for field, (min_v, max_v, label, unit) in NUMERIC_BOUNDS.items():
        val, err = _parse_number(data.get(field), label, min_v, max_v, unit=unit, required=True)
        if err:
            return None, err
        validated[field] = val

    ec_val, ec_err = _parse_number(
        data.get("electrical_conductivity"),
        "Electrical Conductivity (EC)",
        EC_BOUNDS[0],
        EC_BOUNDS[1],
        unit="dS/m",
        required=False,
    )
    if ec_err:
        return None, ec_err
    validated["electrical_conductivity"] = ec_val

    t_date, date_err = _parse_testing_date(data.get("testing_date"))
    if date_err:
        return None, date_err
    validated["testing_date"] = t_date

    farm_id, farm_err = _parse_optional_positive_int(data.get("farm_id"), "farm_id")
    if farm_err:
        return None, farm_err
    validated["farm_id"] = farm_id

    lab_raw = data.get("laboratory_name")
    if lab_raw is not None and str(lab_raw).strip() != "":
        lab_str = str(lab_raw).strip()
        if len(lab_str) > 150:
            return None, "Laboratory name must be 150 characters or fewer."
        validated["laboratory_name"] = lab_str
    else:
        validated["laboratory_name"] = None

    notes_raw = data.get("notes")
    if notes_raw is not None and str(notes_raw).strip() != "":
        notes_str = str(notes_raw).strip()
        if len(notes_str) > 1000:
            return None, "Notes must be 1000 characters or fewer."
        validated["notes"] = notes_str
    else:
        validated["notes"] = None

    return validated, None


def _serialize_record(row):
    """Format a database soil_test_records row into consistent JSON."""
    if not row:
        return None
    soil_key = row.get("soil_type") or ""
    soil_meta = SOIL_DISPLAY_INFO.get(soil_key, {})

    def _f(val):
        return round(float(val), 2) if val is not None else None

    t_date = row.get("testing_date")
    if isinstance(t_date, (datetime, date)):
        t_date_str = t_date.strftime("%Y-%m-%d")
    else:
        t_date_str = str(t_date)[:10] if t_date else None

    return {
        "id": row["id"],
        "farmer_id": row["farmer_id"],
        "farm_id": row.get("farm_id"),
        "farm_name": row.get("farm_name") or None,
        "farm_location": row.get("farm_location") or None,
        "soil_type": soil_key,
        "soil_display_name": soil_meta.get("display_name", soil_key),
        "soil_ph": _f(row.get("soil_ph")),
        "nitrogen_level": _f(row.get("nitrogen_level")),
        "phosphorus_level": _f(row.get("phosphorus_level")),
        "potassium_level": _f(row.get("potassium_level")),
        "organic_carbon": _f(row.get("organic_carbon")),
        "electrical_conductivity": _f(row.get("electrical_conductivity")),
        "testing_date": t_date_str,
        "laboratory_name": row.get("laboratory_name"),
        "notes": row.get("notes"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def _verify_farm_ownership(cursor, farmer_id, farm_id):
    """Verify farm_id exists and belongs to the authenticated farmer."""
    if farm_id is None:
        return True
    cursor.execute(
        "SELECT id FROM farms WHERE id = %s AND user_id = %s",
        (farm_id, farmer_id),
    )
    return cursor.fetchone() is not None


# =============================================================================
# ROUTES
# =============================================================================

@soil_health_bp.route("/records", methods=["POST"])
def create_soil_test_record():
    """Add a new soil test record for the authenticated farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True)
    validated, val_err = _validate_soil_payload(data)
    if val_err:
        return jsonify({"status": "error", "message": val_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if validated["farm_id"] is not None and not _verify_farm_ownership(cursor, farmer_id, validated["farm_id"]):
            return jsonify({
                "status": "error",
                "message": "Selected farm was not found or does not belong to your account."
            }), 404

        cursor.execute(
            """
            INSERT INTO soil_test_records (
                farmer_id, farm_id, soil_type, soil_ph,
                nitrogen_level, phosphorus_level, potassium_level,
                organic_carbon, electrical_conductivity,
                testing_date, laboratory_name, notes
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                farmer_id,
                validated["farm_id"],
                validated["soil_type"],
                validated["soil_ph"],
                validated["nitrogen_level"],
                validated["phosphorus_level"],
                validated["potassium_level"],
                validated["organic_carbon"],
                validated["electrical_conductivity"],
                validated["testing_date"],
                validated["laboratory_name"],
                validated["notes"],
            ),
        )
        new_id = cursor.lastrowid
        connection.commit()

        # Sync Phase 3 soil alerts & retest reminders from new record
        try:
            sync_soil_health_alerts_for_user(
                connection, cursor, farmer_id, dispatch_push_fn=_dispatch_push_to_user
            )
        except Exception as sync_err:
            print(f"Non-fatal soil alert sync error on create: {sync_err}")

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.id = %s AND r.farmer_id = %s
            """,
            (new_id, farmer_id),
        )
        created = _serialize_record(cursor.fetchone())

        return jsonify({
            "status": "success",
            "message": "Soil test record saved successfully.",
            "record": created
        }), 201
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error creating soil test record: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to save soil test record right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/records", methods=["GET"])
def list_soil_test_records():
    """List soil test records strictly scoped to the authenticated farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_farm_id = request.args.get("farm_id", "").strip()
    farm_id, farm_err = _parse_optional_positive_int(raw_farm_id if raw_farm_id and raw_farm_id != "all" else None, "farm_id")
    if farm_err:
        return jsonify({"status": "error", "message": farm_err}), 400

    raw_soil_type = request.args.get("soil_type", "").strip()
    soil_filter = None
    if raw_soil_type and raw_soil_type.lower() != "all":
        soil_filter = normalize_soil_type(raw_soil_type)
        if not soil_filter:
            return jsonify({"status": "error", "message": "Invalid soil_type filter value."}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if farm_id is not None and not _verify_farm_ownership(cursor, farmer_id, farm_id):
            return jsonify({
                "status": "error",
                "message": "Selected farm was not found or does not belong to your account."
            }), 404

        where_clauses = ["r.farmer_id = %s"]
        params = [farmer_id]

        if farm_id is not None:
            where_clauses.append("r.farm_id = %s")
            params.append(farm_id)

        if soil_filter is not None:
            where_clauses.append("r.soil_type = %s")
            params.append(soil_filter)

        where_sql = " AND ".join(where_clauses)
        cursor.execute(
            f"""
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE {where_sql}
            ORDER BY r.testing_date DESC, r.id DESC
            """,
            tuple(params),
        )
        rows = cursor.fetchall() or []
        records = [_serialize_record(row) for row in rows]

        return jsonify({
            "status": "success",
            "count": len(records),
            "records": records
        }), 200
    except Exception as e:
        print(f"Error listing soil test records: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not retrieve soil test records."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/records/<int:record_id>", methods=["GET"])
def get_soil_test_record(record_id):
    """Retrieve a single soil test record owned by the authenticated farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.id = %s AND r.farmer_id = %s
            """,
            (record_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil test record not found."}), 404

        return jsonify({
            "status": "success",
            "record": _serialize_record(row)
        }), 200
    except Exception as e:
        print(f"Error fetching soil test record {record_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not retrieve soil test record."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/records/<int:record_id>", methods=["PUT"])
def update_soil_test_record(record_id):
    """Update an existing soil test record owned by the authenticated farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True)
    validated, val_err = _validate_soil_payload(data)
    if val_err:
        return jsonify({"status": "error", "message": val_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT id FROM soil_test_records WHERE id = %s AND farmer_id = %s",
            (record_id, farmer_id),
        )
        if not cursor.fetchone():
            return jsonify({"status": "error", "message": "Soil test record not found."}), 404

        if validated["farm_id"] is not None and not _verify_farm_ownership(cursor, farmer_id, validated["farm_id"]):
            return jsonify({
                "status": "error",
                "message": "Selected farm was not found or does not belong to your account."
            }), 404

        cursor.execute(
            """
            UPDATE soil_test_records
            SET farm_id = %s,
                soil_type = %s,
                soil_ph = %s,
                nitrogen_level = %s,
                phosphorus_level = %s,
                potassium_level = %s,
                organic_carbon = %s,
                electrical_conductivity = %s,
                testing_date = %s,
                laboratory_name = %s,
                notes = %s
            WHERE id = %s AND farmer_id = %s
            """,
            (
                validated["farm_id"],
                validated["soil_type"],
                validated["soil_ph"],
                validated["nitrogen_level"],
                validated["phosphorus_level"],
                validated["potassium_level"],
                validated["organic_carbon"],
                validated["electrical_conductivity"],
                validated["testing_date"],
                validated["laboratory_name"],
                validated["notes"],
                record_id,
                farmer_id,
            ),
        )
        connection.commit()

        # Re-evaluate active alerts against updated soil parameters (auto-resolving only when Normal)
        try:
            sync_soil_health_alerts_for_user(
                connection, cursor, farmer_id, dispatch_push_fn=_dispatch_push_to_user
            )
        except Exception as sync_err:
            print(f"Non-fatal soil alert sync error on update: {sync_err}")

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.id = %s AND r.farmer_id = %s
            """,
            (record_id, farmer_id),
        )
        updated = _serialize_record(cursor.fetchone())

        return jsonify({
            "status": "success",
            "message": "Soil test record updated successfully.",
            "record": updated
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error updating soil test record {record_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to update soil test record right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/records/<int:record_id>", methods=["DELETE"])
def delete_soil_test_record(record_id):
    """Delete an existing soil test record owned by the authenticated farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "DELETE FROM soil_test_records WHERE id = %s AND farmer_id = %s",
            (record_id, farmer_id),
        )
        if cursor.rowcount == 0:
            return jsonify({"status": "error", "message": "Soil test record not found."}), 404

        connection.commit()
        return jsonify({
            "status": "success",
            "message": "Soil test record deleted successfully.",
            "deleted_id": record_id
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error deleting soil test record {record_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to delete soil test record right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/summary", methods=["GET"])
def get_soil_health_summary():
    """Return factual summary metrics of recorded soil tests without fabricating missing data."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_farm_id = request.args.get("farm_id", "").strip()
    farm_id, farm_err = _parse_optional_positive_int(raw_farm_id if raw_farm_id and raw_farm_id != "all" else None, "farm_id")
    if farm_err:
        return jsonify({"status": "error", "message": farm_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if farm_id is not None and not _verify_farm_ownership(cursor, farmer_id, farm_id):
            return jsonify({
                "status": "error",
                "message": "Selected farm was not found or does not belong to your account."
            }), 404

        where_sql = "farmer_id = %s"
        params = [farmer_id]
        if farm_id is not None:
            where_sql += " AND farm_id = %s"
            params.append(farm_id)

        cursor.execute(
            f"""
            SELECT
                COUNT(*) AS total_records,
                COUNT(DISTINCT farm_id) AS farms_tested,
                MAX(testing_date) AS latest_testing_date,
                AVG(soil_ph) AS avg_soil_ph,
                AVG(nitrogen_level) AS avg_nitrogen_level,
                AVG(phosphorus_level) AS avg_phosphorus_level,
                AVG(potassium_level) AS avg_potassium_level,
                AVG(organic_carbon) AS avg_organic_carbon,
                AVG(electrical_conductivity) AS avg_electrical_conductivity
            FROM soil_test_records
            WHERE {where_sql}
            """,
            tuple(params),
        )
        agg = cursor.fetchone() or {}
        total_records = int(agg.get("total_records") or 0)

        def _round_opt(val):
            return round(float(val), 2) if val is not None else None

        latest_record = None
        soil_types_recorded = []
        if total_records > 0:
            cursor.execute(
                f"""
                SELECT r.*, f.farm_name, f.location AS farm_location
                FROM soil_test_records r
                LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
                WHERE {'r.' + where_sql}
                ORDER BY r.testing_date DESC, r.id DESC
                LIMIT 1
                """,
                tuple(params),
            )
            latest_record = _serialize_record(cursor.fetchone())

            cursor.execute(
                f"""
                SELECT DISTINCT soil_type
                FROM soil_test_records
                WHERE {where_sql}
                ORDER BY soil_type ASC
                """,
                tuple(params),
            )
            soil_types_recorded = [r["soil_type"] for r in (cursor.fetchall() or []) if r.get("soil_type")]

        latest_dt = agg.get("latest_testing_date")
        if isinstance(latest_dt, (datetime, date)):
            latest_dt_str = latest_dt.strftime("%Y-%m-%d")
        else:
            latest_dt_str = str(latest_dt)[:10] if latest_dt else None

        return jsonify({
            "status": "success",
            "has_records": total_records > 0,
            "summary": {
                "total_records": total_records,
                "farms_tested": int(agg.get("farms_tested") or 0),
                "latest_testing_date": latest_dt_str,
                "soil_types_recorded": soil_types_recorded,
                "averages": {
                    "soil_ph": _round_opt(agg.get("avg_soil_ph")),
                    "nitrogen_level": _round_opt(agg.get("avg_nitrogen_level")),
                    "phosphorus_level": _round_opt(agg.get("avg_phosphorus_level")),
                    "potassium_level": _round_opt(agg.get("avg_potassium_level")),
                    "organic_carbon": _round_opt(agg.get("avg_organic_carbon")),
                    "electrical_conductivity": _round_opt(agg.get("avg_electrical_conductivity")),
                } if total_records > 0 else None,
                "latest_record": latest_record,
            },
            "supported_soil_types": [
                {
                    "key": k,
                    "display_name": v["display_name"],
                    "name_mr": v["name_mr"],
                    "name_hi": v["name_hi"],
                }
                for k, v in SOIL_DISPLAY_INFO.items()
            ],
        }), 200
    except Exception as e:
        print(f"Error computing soil health summary: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not compute soil health summary."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _resolve_crop_and_plan_context(cursor, farmer_id, farm_id, crop_name, explicit_stage=None, explicit_plan_id=None):
    """
    Look up registered active crops and crop_plans strictly owned by farmer_id to enrich
    growth stage and seasonal plan context without fabricating missing fields.
    """
    crop_plan_info = None
    resolved_stage = (explicit_stage or "").strip() or None
    stage_source = "selected" if resolved_stage else "not_specified"

    if explicit_plan_id is not None:
        cursor.execute(
            """
            SELECT id, farm_id, crop_name, season, planning_year,
                   planned_sowing_date, expected_harvest_date, status
            FROM crop_plans
            WHERE id = %s AND user_id = %s
            """,
            (explicit_plan_id, farmer_id),
        )
        p = cursor.fetchone()
        if not p:
            return None, None, None, "Selected crop plan was not found or does not belong to your account."
        crop_plan_info = {
            "id": p["id"],
            "farm_id": p.get("farm_id"),
            "crop_name": p.get("crop_name"),
            "season": p.get("season"),
            "planning_year": p.get("planning_year"),
            "planned_sowing_date": p["planned_sowing_date"].strftime("%Y-%m-%d") if isinstance(p.get("planned_sowing_date"), (datetime, date)) else str(p.get("planned_sowing_date") or "")[:10],
            "expected_harvest_date": p["expected_harvest_date"].strftime("%Y-%m-%d") if isinstance(p.get("expected_harvest_date"), (datetime, date)) else str(p.get("expected_harvest_date") or "")[:10],
            "status": p.get("status"),
        }
    else:
        # Match most relevant active crop_plan for the same crop (preferring matching farm)
        params = [farmer_id, f"%{crop_name.strip().lower()}%"]
        farm_clause = "AND (farm_id = %s OR farm_id IS NULL)" if farm_id else ""
        if farm_id:
            params.append(farm_id)
        cursor.execute(
            f"""
            SELECT id, farm_id, crop_name, season, planning_year,
                   planned_sowing_date, expected_harvest_date, status
            FROM crop_plans
            WHERE user_id = %s AND LOWER(crop_name) LIKE %s AND status IN ('Planned', 'In Progress')
            {farm_clause}
            ORDER BY CASE WHEN farm_id = %s THEN 0 ELSE 1 END, planned_sowing_date ASC
            LIMIT 1
            """,
            tuple(params + ([farm_id] if farm_id else [])) if farm_id else tuple(params),
        )
        p = cursor.fetchone()
        if p:
            crop_plan_info = {
                "id": p["id"],
                "farm_id": p.get("farm_id"),
                "crop_name": p.get("crop_name"),
                "season": p.get("season"),
                "planning_year": p.get("planning_year"),
                "planned_sowing_date": p["planned_sowing_date"].strftime("%Y-%m-%d") if isinstance(p.get("planned_sowing_date"), (datetime, date)) else str(p.get("planned_sowing_date") or "")[:10],
                "expected_harvest_date": p["expected_harvest_date"].strftime("%Y-%m-%d") if isinstance(p.get("expected_harvest_date"), (datetime, date)) else str(p.get("expected_harvest_date") or "")[:10],
                "status": p.get("status"),
            }

    if not resolved_stage:
        c_params = [farmer_id, f"%{crop_name.strip().lower()}%"]
        c_farm_clause = "AND farm_id = %s" if farm_id else ""
        if farm_id:
            c_params.append(farm_id)
        cursor.execute(
            f"""
            SELECT growth_status
            FROM crops
            WHERE user_id = %s AND LOWER(crop_name) LIKE %s AND COALESCE(growth_status, '') != 'Harvested'
            {c_farm_clause}
            ORDER BY planting_date DESC, id DESC
            LIMIT 1
            """,
            tuple(c_params),
        )
        crow = cursor.fetchone()
        if crow and crow.get("growth_status"):
            resolved_stage = crow["growth_status"]
            stage_source = "registered_crop"
        elif crop_plan_info and crop_plan_info.get("status"):
            resolved_stage = "Seedling" if crop_plan_info["status"] == "Planned" else "Growing"
            stage_source = "crop_plan"

    return resolved_stage, stage_source, crop_plan_info, None


@soil_health_bp.route("/records/<int:record_id>/analysis", methods=["GET"])
def analyze_single_soil_record(record_id):
    """Analyze a single recorded soil test using scientific fertility ranges."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    crop_name = (request.args.get("crop_name") or "").strip() or None

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.id = %s AND r.farmer_id = %s
            """,
            (record_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil test record not found."}), 404

        rec = _serialize_record(row)
        analysis = analyze_soil_record(rec, crop_name=crop_name)
        return jsonify({
            "status": "success",
            "record": rec,
            "analysis": analysis,
        }), 200
    except Exception as e:
        print(f"Error analyzing soil record {record_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to analyze soil test record right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/recommendations", methods=["POST"])
def create_crop_soil_recommendations():
    """Generate crop-specific nutrient & soil improvement guidance from a recorded soil test."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "Request body must be a JSON object."}), 400

    record_id, rec_err = _parse_optional_positive_int(data.get("record_id"), "record_id")
    if rec_err or record_id is None:
        return jsonify({"status": "error", "message": rec_err or "record_id is required."}), 400

    crop_name = str(data.get("crop_name") or "").strip()
    if not crop_name or len(crop_name) > 100:
        return jsonify({"status": "error", "message": "A valid crop_name is required."}), 400

    explicit_stage = str(data.get("growth_stage") or "").strip() or None
    if explicit_stage and len(explicit_stage) > 50:
        return jsonify({"status": "error", "message": "growth_stage must be 50 characters or fewer."}), 400

    plan_id, plan_err = _parse_optional_positive_int(data.get("plan_id"), "plan_id")
    if plan_err:
        return jsonify({"status": "error", "message": plan_err}), 400

    save_history = bool(data.get("save_history", True))

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.id = %s AND r.farmer_id = %s
            """,
            (record_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil test record not found."}), 404

        rec = _serialize_record(row)

        resolved_stage, stage_source, crop_plan_info, ctx_err = _resolve_crop_and_plan_context(
            cursor, farmer_id, rec.get("farm_id"), crop_name,
            explicit_stage=explicit_stage, explicit_plan_id=plan_id
        )
        if ctx_err:
            return jsonify({"status": "error", "message": ctx_err}), 404

        recommendation = generate_crop_nutrient_recommendations(
            rec,
            crop_name=crop_name,
            growth_stage=resolved_stage,
            crop_plan=crop_plan_info,
        )
        recommendation["stage_source"] = stage_source

        history_id = None
        if save_history:
            summary_txt = f"{recommendation['crop_name']}: {recommendation['analysis']['overall_status']} ({recommendation['attention_count']} attention item(s))"
            cursor.execute(
                """
                INSERT INTO soil_recommendation_history (
                    farmer_id, record_id, farm_id, crop_name, growth_stage,
                    crop_plan_id, overall_status, attention_count,
                    summary_text, recommendations_json, retest_guidance
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    farmer_id,
                    record_id,
                    rec.get("farm_id"),
                    recommendation["crop_name"][:100],
                    (resolved_stage or "")[:50] or None,
                    crop_plan_info["id"] if crop_plan_info else None,
                    recommendation["analysis"]["overall_status"][:40],
                    int(recommendation["attention_count"]),
                    summary_txt,
                    json.dumps(recommendation["recommendations"]),
                    (recommendation["retest_guidance"] or "")[:255],
                ),
            )
            history_id = cursor.lastrowid
            connection.commit()

        return jsonify({
            "status": "success",
            "record": rec,
            "recommendation": recommendation,
            "history_id": history_id,
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error generating soil nutrient recommendations: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to generate soil nutrient recommendations right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/recommendations/history", methods=["GET"])
def list_soil_recommendation_history():
    """List past crop-specific soil recommendation runs strictly owned by the farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_rec_id = request.args.get("record_id", "").strip()
    rec_id, rec_err = _parse_optional_positive_int(raw_rec_id if raw_rec_id else None, "record_id")
    if rec_err:
        return jsonify({"status": "error", "message": rec_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        where_clauses = ["h.farmer_id = %s"]
        params = [farmer_id]
        if rec_id is not None:
            where_clauses.append("h.record_id = %s")
            params.append(rec_id)

        cursor.execute(
            f"""
            SELECT h.id, h.record_id, h.farm_id, f.farm_name, h.crop_name, h.growth_stage,
                   h.crop_plan_id, h.overall_status, h.attention_count, h.summary_text,
                   h.recommendations_json, h.retest_guidance, h.created_at,
                   r.testing_date, r.soil_type
            FROM soil_recommendation_history h
            LEFT JOIN farms f ON f.id = h.farm_id AND f.user_id = h.farmer_id
            LEFT JOIN soil_test_records r ON r.id = h.record_id AND r.farmer_id = h.farmer_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY h.created_at DESC, h.id DESC
            LIMIT 25
            """,
            tuple(params),
        )
        rows = cursor.fetchall() or []
        history = []
        for r in rows:
            try:
                recs = json.loads(r.get("recommendations_json") or "[]")
            except Exception:
                recs = []
            history.append({
                "id": r["id"],
                "record_id": r["record_id"],
                "farm_id": r.get("farm_id"),
                "farm_name": r.get("farm_name"),
                "testing_date": r["testing_date"].strftime("%Y-%m-%d") if isinstance(r.get("testing_date"), (datetime, date)) else (str(r.get("testing_date"))[:10] if r.get("testing_date") else None),
                "soil_type": r.get("soil_type"),
                "crop_name": r.get("crop_name"),
                "growth_stage": r.get("growth_stage"),
                "crop_plan_id": r.get("crop_plan_id"),
                "overall_status": r.get("overall_status"),
                "attention_count": int(r.get("attention_count") or 0),
                "summary_text": r.get("summary_text"),
                "recommendations": recs,
                "retest_guidance": r.get("retest_guidance"),
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
            })

        return jsonify({
            "status": "success",
            "count": len(history),
            "history": history,
        }), 200
    except Exception as e:
        print(f"Error listing soil recommendation history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not load soil recommendation history."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/status", methods=["GET"])
def get_soil_health_status():
    """Return latest soil analysis status and farmer's active crops/plans context for recommendations."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    raw_farm_id = request.args.get("farm_id", "").strip()
    farm_id, farm_err = _parse_optional_positive_int(raw_farm_id if raw_farm_id and raw_farm_id != "all" else None, "farm_id")
    if farm_err:
        return jsonify({"status": "error", "message": farm_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if farm_id is not None and not _verify_farm_ownership(cursor, farmer_id, farm_id):
            return jsonify({"status": "error", "message": "Selected farm was not found or does not belong to your account."}), 404

        where_sql = "r.farmer_id = %s"
        params = [farmer_id]
        if farm_id is not None:
            where_sql += " AND r.farm_id = %s"
            params.append(farm_id)

        cursor.execute(
            f"""
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE {where_sql}
            ORDER BY r.testing_date DESC, r.id DESC
            LIMIT 1
            """,
            tuple(params),
        )
        latest_row = cursor.fetchone()
        latest_record = _serialize_record(latest_row) if latest_row else None
        latest_analysis = analyze_soil_record(latest_record) if latest_record else None

        # Fetch farmer's active crops & active crop plans for smart crop context dropdown
        cursor.execute(
            """
            SELECT c.id, c.crop_name, c.farm_id, f.farm_name, c.growth_status
            FROM crops c
            LEFT JOIN farms f ON f.id = c.farm_id AND f.user_id = c.user_id
            WHERE c.user_id = %s AND COALESCE(c.growth_status, '') != 'Harvested'
            ORDER BY c.planting_date DESC, c.id DESC
            """,
            (farmer_id,),
        )
        active_crops = [
            {
                "id": r["id"],
                "crop_name": r["crop_name"],
                "farm_id": r.get("farm_id"),
                "farm_name": r.get("farm_name"),
                "growth_status": r.get("growth_status"),
            }
            for r in (cursor.fetchall() or [])
        ]

        cursor.execute(
            """
            SELECT p.id, p.crop_name, p.farm_id, f.farm_name, p.season, p.planning_year,
                   p.planned_sowing_date, p.status
            FROM crop_plans p
            LEFT JOIN farms f ON f.id = p.farm_id AND f.user_id = p.user_id
            WHERE p.user_id = %s AND p.status IN ('Planned', 'In Progress')
            ORDER BY p.planned_sowing_date ASC, p.id DESC
            """,
            (farmer_id,),
        )
        active_plans = [
            {
                "id": p["id"],
                "crop_name": p["crop_name"],
                "farm_id": p.get("farm_id"),
                "farm_name": p.get("farm_name"),
                "season": p.get("season"),
                "planning_year": p.get("planning_year"),
                "planned_sowing_date": p["planned_sowing_date"].strftime("%Y-%m-%d") if isinstance(p.get("planned_sowing_date"), (datetime, date)) else str(p.get("planned_sowing_date") or "")[:10],
                "status": p.get("status"),
            }
            for p in (cursor.fetchall() or [])
        ]

        return jsonify({
            "status": "success",
            "has_records": latest_record is not None,
            "latest_record": latest_record,
            "latest_analysis": latest_analysis,
            "farmer_crops": active_crops,
            "farmer_crop_plans": active_plans,
            "supported_crops": sorted([prof["display_name"] for prof in CROP_NUTRIENT_PROFILES.values()]),
            "references": SCIENTIFIC_REFERENCES,
        }), 200
    except Exception as e:
        print(f"Error computing soil health status: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not load soil health status."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 3: SMART SOIL HEALTH ALERTS, RETEST REMINDERS & DASHBOARD SUMMARY
# =============================================================================

@soil_health_bp.route("/alerts", methods=["GET"])
def list_soil_health_alerts():
    """List soil health alerts and retesting reminders strictly scoped to farmer."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    status_filter = request.args.get("status", "all").strip().lower()
    if status_filter not in ("all", "active", "resolved", "postponed"):
        return jsonify({"status": "error", "message": "Invalid status filter. Use all, active, resolved, or postponed."}), 400

    kind_filter = request.args.get("kind", "all").strip().lower()
    if kind_filter not in ("all", "alert", "retest_reminder"):
        return jsonify({"status": "error", "message": "Invalid kind filter. Use all, alert, or retest_reminder."}), 400

    raw_farm_id = request.args.get("farm_id", "").strip()
    farm_id, farm_err = _parse_optional_positive_int(raw_farm_id if raw_farm_id and raw_farm_id != "all" else None, "farm_id")
    if farm_err:
        return jsonify({"status": "error", "message": farm_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if farm_id is not None and not _verify_farm_ownership(cursor, farmer_id, farm_id):
            return jsonify({"status": "error", "message": "Selected farm was not found or does not belong to your account."}), 404

        summary = get_soil_alerts_summary(
            cursor, farmer_id, farm_id=farm_id, status_filter=status_filter, kind_filter=kind_filter
        )
        soil_prefs = get_soil_notification_preferences(cursor, farmer_id)

        return jsonify({
            "status": "success",
            "counts": summary["counts"],
            "alerts": summary["alerts"],
            "reminders": summary["reminders"],
            "items": summary["items"],
            "preferences": soil_prefs,
        }), 200
    except Exception as e:
        print(f"Error listing soil health alerts: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not load soil health alerts."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/alerts/sync", methods=["POST"])
def sync_soil_health_alerts_endpoint():
    """Evaluate recorded soil data to synchronize alerts, retesting reminders, Notification Center & push."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        sync_res = sync_soil_health_alerts_for_user(
            connection, cursor, farmer_id, dispatch_push_fn=_dispatch_push_to_user
        )
        summary = get_soil_alerts_summary(cursor, farmer_id, status_filter="all", kind_filter="all")
        soil_prefs = get_soil_notification_preferences(cursor, farmer_id)

        return jsonify({
            "status": "success",
            "sync_result": sync_res,
            "counts": summary["counts"],
            "alerts": summary["alerts"],
            "reminders": summary["reminders"],
            "preferences": soil_prefs,
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error syncing soil alerts: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to sync soil health alerts right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/alerts/<int:alert_id>/resolve", methods=["PATCH"])
def resolve_soil_alert(alert_id):
    """Explicitly mark a soil alert or retest reminder as resolved and mark linked notification read."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT id, notification_id, alert_kind FROM smart_soil_alerts WHERE id = %s AND farmer_id = %s",
            (alert_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil alert not found."}), 404

        new_status = "completed" if row.get("alert_kind") == "retest_reminder" else "resolved"
        cursor.execute(
            """
            UPDATE smart_soil_alerts
            SET status = %s, resolved_at = CURRENT_TIMESTAMP
            WHERE id = %s AND farmer_id = %s
            """,
            (new_status, alert_id, farmer_id),
        )
        if row.get("notification_id"):
            cursor.execute(
                "UPDATE notifications SET is_read = 1 WHERE id = %s AND user_id = %s",
                (row["notification_id"], farmer_id),
            )
        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Soil alert marked as resolved.",
            "alert_id": alert_id,
            "new_status": new_status,
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error resolving soil alert {alert_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to resolve soil alert right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/alerts/<int:alert_id>/read", methods=["PATCH"])
def toggle_soil_alert_read(alert_id):
    """Synchronize read/unread status of a soil alert with the Notification Center."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True) or {}
    mark_read = 1 if data.get("is_read", True) else 0

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT id, notification_id FROM smart_soil_alerts WHERE id = %s AND farmer_id = %s",
            (alert_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil alert not found."}), 404

        if row.get("notification_id"):
            cursor.execute(
                "UPDATE notifications SET is_read = %s WHERE id = %s AND user_id = %s",
                (mark_read, row["notification_id"], farmer_id),
            )
            connection.commit()

        return jsonify({
            "status": "success",
            "alert_id": alert_id,
            "is_read": bool(mark_read),
            "notification_id": row.get("notification_id"),
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error toggling soil alert read {alert_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to update alert read status."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/reminders/<int:reminder_id>/complete", methods=["PATCH"])
def complete_soil_retest_reminder(reminder_id):
    """Mark a soil retesting reminder as completed."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT id, notification_id
            FROM smart_soil_alerts
            WHERE id = %s AND farmer_id = %s AND alert_kind = 'retest_reminder'
            """,
            (reminder_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil retesting reminder not found."}), 404

        cursor.execute(
            """
            UPDATE smart_soil_alerts
            SET status = 'completed', resolved_at = CURRENT_TIMESTAMP
            WHERE id = %s AND farmer_id = %s
            """,
            (reminder_id, farmer_id),
        )
        if row.get("notification_id"):
            cursor.execute(
                "UPDATE notifications SET is_read = 1 WHERE id = %s AND user_id = %s",
                (row["notification_id"], farmer_id),
            )
        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Soil retesting reminder marked as completed.",
            "reminder_id": reminder_id,
            "new_status": "completed",
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error completing soil reminder {reminder_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to complete reminder right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/reminders/<int:reminder_id>/postpone", methods=["PATCH"])
def postpone_soil_retest_reminder(reminder_id):
    """Postpone a soil retesting reminder by 1 to 90 days."""
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True) or {}
    raw_days = data.get("days", 14)
    if isinstance(raw_days, bool):
        return jsonify({"status": "error", "message": "days must be an integer between 1 and 90."}), 400
    try:
        days = int(raw_days)
        if days < 1 or days > 90:
            raise ValueError()
    except (ValueError, TypeError):
        return jsonify({"status": "error", "message": "days must be an integer between 1 and 90."}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT id, notification_id
            FROM smart_soil_alerts
            WHERE id = %s AND farmer_id = %s AND alert_kind = 'retest_reminder'
            """,
            (reminder_id, farmer_id),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Soil retesting reminder not found."}), 404

        postponed_date = (date.today() + timedelta(days=days)).strftime("%Y-%m-%d")
        cursor.execute(
            """
            UPDATE smart_soil_alerts
            SET status = 'postponed', postponed_until = %s, due_date = %s
            WHERE id = %s AND farmer_id = %s
            """,
            (postponed_date, postponed_date, reminder_id, farmer_id),
        )
        if row.get("notification_id"):
            cursor.execute(
                "UPDATE notifications SET is_read = 1 WHERE id = %s AND user_id = %s",
                (row["notification_id"], farmer_id),
            )
        connection.commit()

        return jsonify({
            "status": "success",
            "message": f"Soil retesting reminder postponed until {postponed_date}.",
            "reminder_id": reminder_id,
            "new_status": "postponed",
            "postponed_until": postponed_date,
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error postponing soil reminder {reminder_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to postpone reminder right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@soil_health_bp.route("/dashboard-summary", methods=["GET"])
def get_soil_dashboard_summary():
    """
    Provide factual Soil Health summary for the Farmer Dashboard summary card:
    - Latest testing date
    - Overall soil health status (when records exist)
    - Nutrient issues requiring attention
    - Active soil alerts and upcoming retesting reminders
    """
    farmer_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        soil_prefs = get_soil_notification_preferences(cursor, farmer_id)

        # Ensure alerts & retesting reminders are evaluated cleanly if records exist
        try:
            sync_soil_health_alerts_for_user(connection, cursor, farmer_id)
        except Exception:
            pass

        cursor.execute(
            """
            SELECT r.*, f.farm_name, f.location AS farm_location
            FROM soil_test_records r
            LEFT JOIN farms f ON f.id = r.farm_id AND f.user_id = r.farmer_id
            WHERE r.farmer_id = %s
            ORDER BY r.testing_date DESC, r.id DESC
            LIMIT 1
            """,
            (farmer_id,),
        )
        latest_row = cursor.fetchone()
        latest_record = _serialize_record(latest_row) if latest_row else None

        overall_status = None
        attention_nutrients = []
        if latest_record:
            latest_analysis = analyze_soil_record(latest_record)
            overall_status = latest_analysis["overall_status"]
            attention_nutrients = [
                {
                    "key": p["key"],
                    "label": p["label"],
                    "value": p["value"],
                    "unit": p["unit"],
                    "status": p["status"],
                }
                for p in latest_analysis["parameters"]
                if p.get("value") is not None and p.get("status") in ("Low", "High")
            ]

        alerts_summary = get_soil_alerts_summary(cursor, farmer_id, status_filter="active", kind_filter="all")

        return jsonify({
            "status": "success",
            "has_records": latest_record is not None,
            "latest_testing_date": latest_record["testing_date"] if latest_record else None,
            "latest_farm_name": latest_record.get("farm_name") if latest_record else None,
            "overall_soil_status": overall_status,
            "attention_nutrients": attention_nutrients,
            "active_alerts_count": alerts_summary["counts"]["active_alerts"],
            "unread_alerts_count": alerts_summary["counts"]["unread_alerts"],
            "upcoming_retest_reminders_count": alerts_summary["counts"]["active_reminders"],
            "active_alerts": alerts_summary["alerts"][:5],
            "retest_reminders": alerts_summary["reminders"][:5],
            "retest_interval_days": soil_prefs["soil_retest_interval_days"],
            "soil_alerts_enabled": soil_prefs["soil_alerts"],
        }), 200
    except Exception as e:
        print(f"Error building soil dashboard summary: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not load soil health dashboard summary."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
