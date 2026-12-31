"""
AgriSmart - Feature Upgrade 12, Phase 1: Smart Mandi Market Price Routes
Provides reliable, authenticated, parameterized endpoints for querying, filtering,
paginating, and synchronizing Indian agricultural mandi commodity prices.

Core Guarantees:
- Never fabricates or substitutes fake market prices.
- Enforces JWT authentication across endpoints per AgriSmart security conventions.
- Uses composite DB uniqueness (`market_name`, `commodity_name`, `variety`, `arrival_date`)
  to prevent duplicate mandi price rows.
- Explicitly surfaces data source, fetched_at timestamp, arrival_date, stale-data status,
  and upstream API availability/limitations.
"""

from datetime import datetime, timedelta
from flask import Blueprint, jsonify, request

from config import get_db_connection
from utils.auth_tokens import get_user_id_from_token
from utils.market_price_provider import (
    get_market_price_provider,
    get_market_stale_after_hours,
    parse_arrival_date,
    upsert_market_records,
)
from utils.market_analytics_engine import (
    compare_commodity_markets,
    compute_history_trends_and_analytics,
    resolve_history_date_range,
)
from utils.seasonal_crop_advisor import MAHARASHTRA_CROP_CATALOG

market_bp = Blueprint("market", __name__, url_prefix="/api/market")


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
            "message": "Invalid or expired session. Please log in again."
        }), 401)

    return user_id, None


def _parse_int_param(raw_val, name, default_val, min_val, max_val):
    if raw_val is None or str(raw_val).strip() == "":
        return default_val, None
    try:
        val = int(str(raw_val).strip())
        if val < min_val or val > max_val:
            return None, f"{name} must be between {min_val} and {max_val}."
        return val, None
    except (ValueError, TypeError):
        return None, f"{name} must be a valid integer."


def _compute_is_stale(fetched_at_dt):
    """Determine if cached fetched_at timestamp exceeds configured freshness window."""
    if not fetched_at_dt:
        return True
    if isinstance(fetched_at_dt, str):
        try:
            fetched_at_dt = datetime.strptime(fetched_at_dt[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return True
    threshold = datetime.now() - timedelta(hours=get_market_stale_after_hours())
    return fetched_at_dt < threshold


def _fmt_dt(val, full=False):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S") if full else val.strftime("%Y-%m-%d")
    if hasattr(val, "strftime"):
        return val.strftime("%Y-%m-%d")
    return str(val)[:19 if full else 10]


def _serialize_market_row(row):
    fetched_raw = row.get("fetched_at")
    return {
        "id": row["id"],
        "commodity_name": row["commodity_name"],
        "commodity_category": row["commodity_category"],
        "market_name": row["market_name"],
        "district": row["district"],
        "state": row["state"],
        "variety": row["variety"],
        "grade": row.get("grade"),
        "minimum_price": float(row["minimum_price"]) if row.get("minimum_price") is not None else None,
        "maximum_price": float(row["maximum_price"]) if row.get("maximum_price") is not None else None,
        "modal_price": float(row["modal_price"]) if row.get("modal_price") is not None else None,
        "price_unit": row.get("price_unit") or "INR/Quintal",
        "arrival_date": _fmt_dt(row.get("arrival_date")),
        "source": row.get("source"),
        "fetched_at": _fmt_dt(fetched_raw, full=True),
        "is_stale": _compute_is_stale(fetched_raw),
        "created_at": _fmt_dt(row.get("created_at"), full=True),
        "updated_at": _fmt_dt(row.get("updated_at"), full=True),
    }


@market_bp.route("/prices", methods=["GET"])
def search_market_prices():
    """
    Search & paginate cached/live market price records.
    Filters: q, commodity, category, state, district, market, date, page, per_page, refresh.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    q = request.args.get("q", "").strip()[:120]
    commodity = request.args.get("commodity", "").strip()[:120]
    category = request.args.get("category", "").strip()[:80]
    state = request.args.get("state", "").strip()[:100]
    district = request.args.get("district", "").strip()[:120]
    market = request.args.get("market", "").strip()[:150]
    raw_date = request.args.get("date", "").strip()
    refresh_raw = request.args.get("refresh", "false").strip().lower()

    if refresh_raw not in ("true", "false", "1", "0", ""):
        return jsonify({"status": "error", "message": "refresh must be true or false."}), 400
    want_refresh = refresh_raw in ("true", "1")

    filter_date = None
    if raw_date:
        parsed_dt = parse_arrival_date(raw_date)
        if not parsed_dt:
            return jsonify({
                "status": "error",
                "message": "Invalid date format. Expected YYYY-MM-DD or DD/MM/YYYY."
            }), 400
        filter_date = parsed_dt.strftime("%Y-%m-%d")

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    provider = get_market_price_provider()
    provider_status = provider.get_status_info()
    sync_feedback = None

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if want_refresh:
            fetch_res = provider.fetch_prices(
                commodity=commodity or None,
                state=state or None,
                district=district or None,
                market=market or None,
                limit=max(per_page, 50),
                offset=0,
                force_refresh=True,
            )
            if fetch_res["ok"] and fetch_res["records"]:
                upsert_res = upsert_market_records(connection, cursor, fetch_res["records"])
                sync_feedback = {
                    "synced": True,
                    "from_cache": fetch_res["from_cache"],
                    "fetched_at": fetch_res["fetched_at"],
                    "upsert": upsert_res,
                }
            else:
                sync_feedback = {
                    "synced": False,
                    "reason": fetch_res.get("reason"),
                    "message": fetch_res.get("message"),
                }

        where_clauses = []
        params = []

        if q:
            like_q = f"%{q}%"
            where_clauses.append(
                "(commodity_name LIKE %s OR market_name LIKE %s OR district LIKE %s OR state LIKE %s OR variety LIKE %s)"
            )
            params.extend([like_q, like_q, like_q, like_q, like_q])

        if commodity and commodity.lower() != "all":
            where_clauses.append("commodity_name LIKE %s")
            params.append(f"%{commodity}%")

        if category and category.lower() != "all":
            where_clauses.append("commodity_category = %s")
            params.append(category)

        if state and state.lower() != "all":
            where_clauses.append("state = %s")
            params.append(state)

        if district and district.lower() != "all":
            where_clauses.append("district = %s")
            params.append(district)

        if market and market.lower() != "all":
            where_clauses.append("market_name = %s")
            params.append(market)

        if filter_date:
            where_clauses.append("arrival_date = %s")
            params.append(filter_date)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        cursor.execute(f"SELECT COUNT(*) AS total FROM market_price_records {where_sql}", tuple(params))
        total_items = int((cursor.fetchone() or {}).get("total") or 0)

        offset = (page - 1) * per_page
        cursor.execute(
            f"""
            SELECT *
            FROM market_price_records
            {where_sql}
            ORDER BY arrival_date DESC, commodity_name ASC, market_name ASC, id DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [per_page, offset]),
        )
        rows = cursor.fetchall() or []
        prices = [_serialize_market_row(r) for r in rows]

        cursor.execute(
            f"""
            SELECT MAX(fetched_at) AS last_fetched_at,
                   MAX(arrival_date) AS latest_arrival_date
            FROM market_price_records
            {where_sql}
            """,
            tuple(params),
        )
        meta_row = cursor.fetchone() or {}
        last_fetched = meta_row.get("last_fetched_at")
        latest_arrival = meta_row.get("latest_arrival_date")

        is_stale = _compute_is_stale(last_fetched) if total_items > 0 else True
        if total_items == 0:
            data_status = "unavailable"
        elif sync_feedback and sync_feedback.get("synced"):
            data_status = "live_synced"
            is_stale = False
        elif not is_stale:
            data_status = "cached_fresh"
        else:
            data_status = "stale_cached"

        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0

        return jsonify({
            "status": "success",
            "prices": prices,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "metadata": {
                "data_status": data_status,
                "is_stale": is_stale,
                "last_updated_at": _fmt_dt(last_fetched, full=True),
                "latest_arrival_date": _fmt_dt(latest_arrival),
                "source_name": sorted({p["source"] for p in prices if p.get("source")}) or [provider_status["source_name"]],
                "provider_status": provider_status,
                "sync_feedback": sync_feedback,
            },
        }), 200
    except Exception as e:
        print(f"Error querying market prices: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market prices right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/prices/<int:price_id>", methods=["GET"])
def get_market_price_detail(price_id):
    """Retrieve a single mandi price record by ID."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    if price_id <= 0:
        return jsonify({"status": "error", "message": "Invalid price record ID."}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("SELECT * FROM market_price_records WHERE id = %s", (price_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Market price record not found."}), 404

        record = _serialize_market_row(row)
        return jsonify({
            "status": "success",
            "price": record,
        }), 200
    except Exception as e:
        print(f"Error retrieving market price record {price_id}: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Could not load market price record."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/commodities", methods=["GET"])
def list_market_commodities():
    """
    List commodities present in market_price_records plus farmer-scoped crops & catalog hints
    (strictly distinguishing recorded market commodities from crop reference hints).
    """
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    state = request.args.get("state", "").strip()[:100]
    district = request.args.get("district", "").strip()[:120]

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        where_clauses = []
        params = []
        if state and state.lower() != "all":
            where_clauses.append("state = %s")
            params.append(state)
        if district and district.lower() != "all":
            where_clauses.append("district = %s")
            params.append(district)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        cursor.execute(
            f"""
            SELECT commodity_name,
                   commodity_category,
                   COUNT(*) AS record_count,
                   MAX(arrival_date) AS latest_arrival_date
            FROM market_price_records
            {where_sql}
            GROUP BY commodity_name, commodity_category
            ORDER BY commodity_name ASC
            """,
            tuple(params),
        )
        recorded_rows = cursor.fetchall() or []
        commodities = [
            {
                "commodity_name": r["commodity_name"],
                "commodity_category": r["commodity_category"],
                "record_count": int(r["record_count"]),
                "latest_arrival_date": _fmt_dt(r.get("latest_arrival_date")),
            }
            for r in recorded_rows
        ]
        available_names = {c["commodity_name"].lower() for c in commodities}

        # Authenticated farmer's own registered crops (isolated to user_id)
        cursor.execute(
            """
            SELECT DISTINCT c.crop_name
            FROM crops c
            INNER JOIN farms f ON f.id = c.farm_id
            WHERE f.user_id = %s
            ORDER BY c.crop_name ASC
            """,
            (user_id,),
        )
        farmer_crops = [
            {
                "crop_name": r["crop_name"],
                "has_market_data": r["crop_name"].strip().lower() in available_names,
            }
            for r in (cursor.fetchall() or [])
            if r.get("crop_name")
        ]

        catalog_crops = sorted({c["crop_name"] for c in MAHARASHTRA_CROP_CATALOG})

        return jsonify({
            "status": "success",
            "commodities": commodities,
            "categories": sorted({c["commodity_category"] for c in commodities}),
            "farmer_crops": farmer_crops,
            "catalog_crop_names": catalog_crops,
        }), 200
    except Exception as e:
        print(f"Error listing market commodities: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market commodities."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/locations", methods=["GET"])
def list_market_locations():
    """List distinct states, districts, and markets with recorded mandi data."""
    user_id, err_resp = _authenticate()
    if err_resp:
        return err_resp

    state = request.args.get("state", "").strip()[:100]
    district = request.args.get("district", "").strip()[:120]

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("SELECT DISTINCT state FROM market_price_records ORDER BY state ASC")
        states = [r["state"] for r in (cursor.fetchall() or []) if r.get("state")]

        dist_where = []
        dist_params = []
        if state and state.lower() != "all":
            dist_where.append("state = %s")
            dist_params.append(state)
        dist_sql = f"WHERE {' AND '.join(dist_where)}" if dist_where else ""
        cursor.execute(
            f"SELECT DISTINCT district FROM market_price_records {dist_sql} ORDER BY district ASC",
            tuple(dist_params),
        )
        districts = [r["district"] for r in (cursor.fetchall() or []) if r.get("district")]

        mkt_where = list(dist_where)
        mkt_params = list(dist_params)
        if district and district.lower() != "all":
            mkt_where.append("district = %s")
            mkt_params.append(district)
        mkt_sql = f"WHERE {' AND '.join(mkt_where)}" if mkt_where else ""
        cursor.execute(
            f"SELECT DISTINCT market_name, district, state FROM market_price_records {mkt_sql} ORDER BY market_name ASC",
            tuple(mkt_params),
        )
        markets = [
            {
                "market_name": r["market_name"],
                "district": r["district"],
                "state": r["state"],
            }
            for r in (cursor.fetchall() or [])
        ]

        # Authenticated farmer's registered farm locations for context only
        cursor.execute(
            "SELECT id, farm_name, location FROM farms WHERE user_id = %s ORDER BY farm_name ASC",
            (user_id,),
        )
        farmer_locations = cursor.fetchall() or []

        return jsonify({
            "status": "success",
            "states": states,
            "districts": districts,
            "markets": markets,
            "farmer_locations": farmer_locations,
        }), 200
    except Exception as e:
        print(f"Error listing market locations: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market locations."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/summary", methods=["GET"])
def get_market_summary():
    """Return summary metrics strictly computed from recorded market_price_records."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    provider = get_market_price_provider()
    provider_status = provider.get_status_info()

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT COUNT(*) AS total_records,
                   COUNT(DISTINCT commodity_name) AS commodities_count,
                   COUNT(DISTINCT market_name) AS markets_count,
                   COUNT(DISTINCT state) AS states_count,
                   COUNT(DISTINCT district) AS districts_count,
                   MAX(arrival_date) AS latest_arrival_date,
                   MAX(fetched_at) AS last_fetched_at
            FROM market_price_records
            """
        )
        stats = cursor.fetchone() or {}
        total_records = int(stats.get("total_records") or 0)
        last_fetched = stats.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if total_records > 0 else True

        cursor.execute("SELECT DISTINCT source FROM market_price_records ORDER BY source ASC")
        sources = [r["source"] for r in (cursor.fetchall() or []) if r.get("source")]

        cursor.execute(
            """
            SELECT commodity_name,
                   commodity_category,
                   COUNT(*) AS market_entries,
                   MIN(minimum_price) AS lowest_price,
                   MAX(maximum_price) AS highest_price,
                   ROUND(AVG(modal_price), 2) AS avg_modal_price,
                   MAX(arrival_date) AS latest_arrival_date
            FROM market_price_records
            GROUP BY commodity_name, commodity_category
            ORDER BY market_entries DESC, commodity_name ASC
            LIMIT 8
            """
        )
        top_commodities = []
        for r in (cursor.fetchall() or []):
            top_commodities.append({
                "commodity_name": r["commodity_name"],
                "commodity_category": r["commodity_category"],
                "market_entries": int(r["market_entries"]),
                "lowest_price": float(r["lowest_price"]) if r.get("lowest_price") is not None else None,
                "highest_price": float(r["highest_price"]) if r.get("highest_price") is not None else None,
                "avg_modal_price": float(r["avg_modal_price"]) if r.get("avg_modal_price") is not None else None,
                "latest_arrival_date": _fmt_dt(r.get("latest_arrival_date")),
            })

        return jsonify({
            "status": "success",
            "has_records": total_records > 0,
            "total_records": total_records,
            "commodities_count": int(stats.get("commodities_count") or 0),
            "markets_count": int(stats.get("markets_count") or 0),
            "states_count": int(stats.get("states_count") or 0),
            "districts_count": int(stats.get("districts_count") or 0),
            "latest_arrival_date": _fmt_dt(stats.get("latest_arrival_date")),
            "last_fetched_at": _fmt_dt(last_fetched, full=True),
            "is_stale": is_stale,
            "data_status": (
                "unavailable" if total_records == 0
                else ("cached_fresh" if not is_stale else "stale_cached")
            ),
            "sources": sources,
            "provider_status": provider_status,
            "top_commodities": top_commodities,
        }), 200
    except Exception as e:
        print(f"Error loading market summary: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market summary."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/sync", methods=["POST"])
def sync_live_market_prices():
    """
    Explicitly trigger a live fetch from the configured official mandi provider
    and persist valid normalized rows into market_price_records.
    Never fabricates data when upstream is unconfigured or unavailable.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    data = request.get_json(silent=True) or {}
    commodity = str(data.get("commodity") or "").strip()[:120] or None
    state = str(data.get("state") or "").strip()[:100] or None
    district = str(data.get("district") or "").strip()[:120] or None
    market = str(data.get("market") or "").strip()[:150] or None
    limit, limit_err = _parse_int_param(data.get("limit"), "limit", 50, 1, 100)
    if limit_err:
        return jsonify({"status": "error", "message": limit_err}), 400

    provider = get_market_price_provider()
    fetch_res = provider.fetch_prices(
        commodity=commodity,
        state=state,
        district=district,
        market=market,
        limit=limit,
        offset=0,
        force_refresh=True,
    )

    if not fetch_res["ok"]:
        return jsonify({
            "status": "error",
            "reason": fetch_res["reason"],
            "message": fetch_res["message"],
            "source": fetch_res["source"],
            "provider_status": provider.get_status_info(),
        }), fetch_res.get("http_status", 502)

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        upsert_res = upsert_market_records(connection, cursor, fetch_res["records"])
        return jsonify({
            "status": "success",
            "message": fetch_res["message"],
            "source": fetch_res["source"],
            "fetched_at": fetch_res["fetched_at"],
            "fetched_count": len(fetch_res["records"]),
            "skipped_incomplete": fetch_res.get("skipped_incomplete", 0),
            "upsert_result": upsert_res,
        }), 200
    except Exception as e:
        if connection:
            connection.rollback()
        print(f"Error syncing market prices: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to persist synced market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


# =============================================================================
# PHASE 2: MANDI COMPARISON, HISTORICAL TRACKING, TRENDS & ANALYTICS
# =============================================================================

@market_bp.route("/compare", methods=["GET"])
def compare_markets_endpoint():
    """
    Compare latest recorded mandi prices for a selected commodity across markets.
    Enforces compatible price units and varieties and highlights arrival-date differences.
    """
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    commodity = request.args.get("commodity", "").strip()[:120]
    if not commodity or commodity.lower() == "all":
        return jsonify({
            "status": "error",
            "message": "commodity parameter is required to compare markets."
        }), 400

    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    raw_markets = request.args.get("markets", "").strip()
    market_names = [m.strip()[:150] for m in raw_markets.split(",") if m.strip()] if raw_markets else None

    raw_date = request.args.get("date", "").strip()
    exact_date = None
    if raw_date:
        dt = parse_arrival_date(raw_date)
        if not dt:
            return jsonify({"status": "error", "message": "Invalid date format. Use YYYY-MM-DD or DD/MM/YYYY."}), 400
        exact_date = dt.strftime("%Y-%m-%d")

    period = request.args.get("period", "all").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if exact_date:
        start_date, end_date, norm_period, period_label, range_err = None, None, "exact_date", exact_date, None
    else:
        start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
            period=period, raw_start=raw_start, raw_end=raw_end
        )
        if range_err:
            return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        result = compare_commodity_markets(
            cursor=cursor,
            commodity=commodity,
            variety=variety,
            unit=unit,
            state=state,
            district=district,
            market_names=market_names,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        last_fetched = result.get("last_fetched_at")
        is_stale = _compute_is_stale(last_fetched) if result.get("has_data") else True

        return jsonify({
            "status": "success",
            "period": norm_period,
            "period_label": period_label,
            "is_stale": is_stale,
            **result,
        }), 200
    except Exception as e:
        print(f"Error comparing markets: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to compare mandi markets right now."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def _extract_history_filters():
    commodity = request.args.get("commodity", "").strip()[:120] or None
    market = request.args.get("market", "").strip()[:150] or None
    state = request.args.get("state", "").strip()[:100] or None
    district = request.args.get("district", "").strip()[:120] or None
    variety = request.args.get("variety", "").strip()[:120] or None
    unit = request.args.get("unit", "").strip()[:40] or None
    period = request.args.get("period", "30d").strip()
    raw_start = request.args.get("start_date", "").strip() or None
    raw_end = request.args.get("end_date", "").strip() or None

    start_date, end_date, norm_period, period_label, range_err = resolve_history_date_range(
        period=period, raw_start=raw_start, raw_end=raw_end
    )
    return {
        "commodity": commodity,
        "market": market,
        "state": state,
        "district": district,
        "variety": variety,
        "unit": unit,
        "start_date": start_date,
        "end_date": end_date,
        "period": norm_period,
        "period_label": period_label,
    }, range_err


@market_bp.route("/history", methods=["GET"])
def get_market_price_history():
    """Retrieve paginated historical mandi price records without fabricating missing entries."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    page, page_err = _parse_int_param(request.args.get("page"), "page", 1, 1, 10000)
    if page_err:
        return jsonify({"status": "error", "message": page_err}), 400

    per_page, per_err = _parse_int_param(request.args.get("per_page"), "per_page", 20, 1, 100)
    if per_err:
        return jsonify({"status": "error", "message": per_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )

        # History table displays newest records first with clean pagination
        all_desc = list(reversed(bundle["records_asc"]))
        total_items = len(all_desc)
        total_pages = max(1, (total_items + per_page - 1) // per_page) if total_items > 0 else 0
        start_idx = (page - 1) * per_page
        page_rows = all_desc[start_idx:start_idx + per_page]

        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "history": page_rows,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1 and total_pages > 0,
            },
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if total_items > 0 else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market history: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load historical market prices."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/trends", methods=["GET"])
def get_market_price_trends():
    """Return chronological price trend points (min, modal, max) for chart rendering."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "trend_series": bundle["trend_series"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market trends: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load commodity price trends."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/analytics", methods=["GET"])
def get_market_analytics_endpoint():
    """Return factual historical price statistics (high, low, avg, latest, change vs previous)."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "start_date": flt["start_date"],
            "end_date": flt["end_date"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "analytics": bundle["analytics"],
            "trend_series": bundle["trend_series"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error calculating market analytics: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to calculate market price analytics."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@market_bp.route("/market-summaries", methods=["GET"])
def get_market_wise_summaries():
    """Return market-wise aggregated summary statistics for a commodity & time window."""
    _, err_resp = _authenticate()
    if err_resp:
        return err_resp

    flt, range_err = _extract_history_filters()
    if range_err:
        return jsonify({"status": "error", "message": range_err}), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        bundle = compute_history_trends_and_analytics(
            cursor=cursor,
            commodity=flt["commodity"],
            market=flt["market"],
            state=flt["state"],
            district=flt["district"],
            variety=flt["variety"],
            unit=flt["unit"],
            start_date=flt["start_date"],
            end_date=flt["end_date"],
        )
        last_fetched = bundle.get("last_fetched_at")
        return jsonify({
            "status": "success",
            "has_data": bundle["has_data"],
            "period": flt["period"],
            "period_label": flt["period_label"],
            "unit_compatible": bundle["unit_compatible"],
            "incompatibility_reason": bundle.get("incompatibility_reason"),
            "incompatibility_message": bundle.get("incompatibility_message"),
            "available_units": bundle["available_units"],
            "available_varieties": bundle["available_varieties"],
            "market_summaries": bundle["market_summaries"],
            "sources": bundle.get("sources", []),
            "last_fetched_at": last_fetched,
            "is_stale": _compute_is_stale(last_fetched) if bundle["has_data"] else True,
            "disclaimer": bundle["disclaimer"],
        }), 200
    except Exception as e:
        print(f"Error loading market-wise summaries: {type(e).__name__}: {e}")
        return jsonify({"status": "error", "message": "Unable to load market-wise summaries."}), 500
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
