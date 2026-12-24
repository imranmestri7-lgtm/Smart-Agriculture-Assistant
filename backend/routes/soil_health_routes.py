"""
AgriSmart - Smart Soil Health & Nutrient Management System (Feature Upgrade 11 - Phase 1)
Soil Health Foundation Routes:
- Secure CRUD for laboratory soil test records (`soil_test_records`)
- Farmer-scoped summary statistics of recorded soil parameters
- Strict JWT authentication, farmer-level data isolation, and numeric/date validation
"""

from datetime import date, datetime
import math
from flask import Blueprint, jsonify, request

from config import get_db_connection
from utils.auth_tokens import get_user_id_from_token
from utils.seasonal_crop_advisor import normalize_soil_type, SOIL_DISPLAY_INFO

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
