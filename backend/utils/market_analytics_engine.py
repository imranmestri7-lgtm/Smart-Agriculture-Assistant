"""
AgriSmart - Feature Upgrade 12, Phase 2: Market Comparison & Historical Price Analytics Engine
Computes factual, strictly compatible market comparisons, time-series price trends,
and descriptive historical analytics from recorded `market_price_records`.

Core Guardrails:
- Uses ONLY real recorded rows in `market_price_records` — never fabricates or interpolates missing dates.
- Never compares incompatible price units (e.g. INR/Quintal vs INR/Kg) or incompatible commodity varieties.
- Clearly surfaces differing arrival dates when compared records come from different days.
- Never labels historical price changes as predictive/guaranteed future trends.
- Never recommends choosing a market solely because its nominal price is higher.
"""

from datetime import date, datetime, timedelta
from utils.market_price_provider import parse_arrival_date

VALID_PERIOD_PRESETS = ("7d", "30d", "90d", "3m", "all", "custom")

COMPARISON_DISCLAIMER = (
    "Price differences reflect recorded mandi entries only and are not a recommendation "
    "to choose a market solely on higher nominal price (transport cost, grading, spoilage, and timing apply)."
)

HISTORY_TREND_DISCLAIMER = (
    "Historical analytics summarize past recorded rates only and do not predict or guarantee future market prices."
)


def _fmt_date(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    return str(val)[:10]


def _fmt_dt(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    return str(val)[:19]


def resolve_history_date_range(period="30d", raw_start=None, raw_end=None, reference_today=None):
    """
    Resolve period preset ('7d', '30d', '90d'/'3m', 'all', 'custom') into
    (start_date_str_or_None, end_date_str_or_None, normalized_period, period_label, error_msg).
    """
    today = reference_today or date.today()
    p = (period or "30d").strip().lower()
    if p not in VALID_PERIOD_PRESETS:
        return None, None, p, None, "Invalid period. Use 7d, 30d, 90d, 3m, all, or custom."

    if p == "custom":
        if not raw_start or not raw_end:
            return None, None, p, None, "Both start_date and end_date are required for custom date range."
        s_dt = parse_arrival_date(raw_start)
        e_dt = parse_arrival_date(raw_end)
        if not s_dt or not e_dt:
            return None, None, p, None, "Invalid custom date format. Use YYYY-MM-DD or DD/MM/YYYY."
        if s_dt > e_dt:
            return None, None, p, None, "start_date cannot be after end_date."
        return (
            s_dt.strftime("%Y-%m-%d"),
            e_dt.strftime("%Y-%m-%d"),
            "custom",
            f"{s_dt.strftime('%Y-%m-%d')} to {e_dt.strftime('%Y-%m-%d')}",
            None,
        )

    if p == "all":
        return None, None, "all", "All recorded dates", None

    days_map = {"7d": 7, "30d": 30, "90d": 90, "3m": 90}
    days = days_map[p]
    start_dt = today - timedelta(days=days - 1)
    norm_p = "90d" if p == "3m" else p
    return (
        start_dt.strftime("%Y-%m-%d"),
        today.strftime("%Y-%m-%d"),
        norm_p,
        f"Last {days} days ({start_dt.strftime('%Y-%m-%d')} to {today.strftime('%Y-%m-%d')})",
        None,
    )


def _build_filter_where(
    commodity=None,
    variety=None,
    unit=None,
    state=None,
    district=None,
    market=None,
    start_date=None,
    end_date=None,
    exact_date=None,
):
    clauses = []
    params = []

    if commodity and commodity.strip() and commodity.strip().lower() != "all":
        clauses.append("LOWER(commodity_name) = LOWER(%s)")
        params.append(commodity.strip())

    if variety and variety.strip() and variety.strip().lower() != "all":
        clauses.append("LOWER(variety) = LOWER(%s)")
        params.append(variety.strip())

    if unit and unit.strip() and unit.strip().lower() != "all":
        clauses.append("LOWER(price_unit) = LOWER(%s)")
        params.append(unit.strip())

    if state and state.strip() and state.strip().lower() != "all":
        clauses.append("state = %s")
        params.append(state.strip())

    if district and district.strip() and district.strip().lower() != "all":
        clauses.append("district = %s")
        params.append(district.strip())

    if market and market.strip() and market.strip().lower() != "all":
        clauses.append("market_name = %s")
        params.append(market.strip())

    if exact_date:
        clauses.append("arrival_date = %s")
        params.append(exact_date)
    else:
        if start_date:
            clauses.append("arrival_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("arrival_date <= %s")
            params.append(end_date)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def _serialize_row(r):
    return {
        "id": r["id"],
        "commodity_name": r["commodity_name"],
        "commodity_category": r["commodity_category"],
        "market_name": r["market_name"],
        "district": r["district"],
        "state": r["state"],
        "variety": r["variety"],
        "grade": r.get("grade"),
        "minimum_price": float(r["minimum_price"]) if r.get("minimum_price") is not None else None,
        "maximum_price": float(r["maximum_price"]) if r.get("maximum_price") is not None else None,
        "modal_price": float(r["modal_price"]) if r.get("modal_price") is not None else None,
        "price_unit": r.get("price_unit") or "INR/Quintal",
        "arrival_date": _fmt_date(r.get("arrival_date")),
        "source": r.get("source"),
        "fetched_at": _fmt_dt(r.get("fetched_at")),
    }


def compare_commodity_markets(
    cursor,
    commodity,
    variety=None,
    unit=None,
    state=None,
    district=None,
    market_names=None,
    exact_date=None,
    start_date=None,
    end_date=None,
):
    """
    Compare the latest recorded mandi rates across multiple markets for a commodity.
    Strictly enforces unit & variety compatibility before computing price differentials.
    """
    where_sql, params = _build_filter_where(
        commodity=commodity,
        variety=variety,
        unit=unit,
        state=state,
        district=district,
        start_date=start_date,
        end_date=end_date,
        exact_date=exact_date,
    )

    if market_names:
        clean_markets = [m.strip() for m in market_names if m and m.strip()]
        if clean_markets:
            placeholders = ", ".join(["%s"] * len(clean_markets))
            where_sql += (" AND " if where_sql else "WHERE ") + f"market_name IN ({placeholders})"
            params.extend(clean_markets)

    cursor.execute(
        f"""
        SELECT *
        FROM market_price_records
        {where_sql}
        ORDER BY arrival_date DESC, id DESC
        """,
        tuple(params),
    )
    all_rows = cursor.fetchall() or []

    # Distinct varieties & units across matched records (for UI selector discovery)
    available_varieties = sorted({(r.get("variety") or "Standard") for r in all_rows})
    available_units = sorted({(r.get("price_unit") or "INR/Quintal") for r in all_rows})

    if not all_rows:
        return {
            "has_data": False,
            "comparable": False,
            "incompatibility_reason": None,
            "commodity": commodity,
            "variety": variety,
            "unit": unit,
            "available_varieties": [],
            "available_units": [],
            "markets": [],
            "comparison_summary": None,
            "has_date_mismatch": False,
            "arrival_dates": [],
            "disclaimer": COMPARISON_DISCLAIMER,
        }

    # Keep the latest entry per unique (market_name, variety, price_unit)
    latest_per_slot = {}
    for row in all_rows:
        slot = (row["market_name"], row.get("variety") or "Standard", row.get("price_unit") or "INR/Quintal")
        if slot not in latest_per_slot:
            latest_per_slot[slot] = _serialize_row(row)

    market_entries = sorted(
        latest_per_slot.values(),
        key=lambda x: (-(x["modal_price"] if x["modal_price"] is not None else -1), x["market_name"]),
    )

    distinct_units = sorted({m["price_unit"] for m in market_entries})
    distinct_varieties = sorted({m["variety"] for m in market_entries})
    arrival_dates = sorted({m["arrival_date"] for m in market_entries if m.get("arrival_date")})
    has_date_mismatch = len(arrival_dates) > 1
    date_span_days = 0
    if has_date_mismatch:
        d_min = parse_arrival_date(arrival_dates[0])
        d_max = parse_arrival_date(arrival_dates[-1])
        if d_min and d_max:
            date_span_days = (d_max - d_min).days

    # Strict Compatibility Guardrails: NEVER compare across mixed units or varieties
    incompatibility_reason = None
    incompatibility_message = None
    if len(distinct_units) > 1:
        incompatibility_reason = "incompatible_units"
        incompatibility_message = (
            f"Matched records use multiple price units ({', '.join(distinct_units)}). "
            "Select a single price unit to compare market differentials safely."
        )
    elif len(distinct_varieties) > 1:
        incompatibility_reason = "incompatible_varieties"
        incompatibility_message = (
            f"Matched records span multiple commodity varieties ({', '.join(distinct_varieties)}). "
            "Select one specific variety to ensure an apples-to-apples comparison."
        )

    valid_modal_entries = [m for m in market_entries if m.get("modal_price") is not None]
    comparison_summary = None

    if incompatibility_reason is None and len(valid_modal_entries) >= 2:
        highest = max(valid_modal_entries, key=lambda x: x["modal_price"])
        lowest = min(valid_modal_entries, key=lambda x: x["modal_price"])
        diff = round(highest["modal_price"] - lowest["modal_price"], 2)
        pct_diff = round((diff / lowest["modal_price"]) * 100.0, 2) if lowest["modal_price"] > 0 else None

        comparison_summary = {
            "compared_markets_count": len(valid_modal_entries),
            "price_unit": distinct_units[0],
            "variety": distinct_varieties[0],
            "highest_market": {
                "market_name": highest["market_name"],
                "district": highest["district"],
                "state": highest["state"],
                "modal_price": highest["modal_price"],
                "arrival_date": highest["arrival_date"],
            },
            "lowest_market": {
                "market_name": lowest["market_name"],
                "district": lowest["district"],
                "state": lowest["state"],
                "modal_price": lowest["modal_price"],
                "arrival_date": lowest["arrival_date"],
            },
            "price_difference": diff,
            "percentage_difference": pct_diff,
            "has_date_mismatch": has_date_mismatch,
            "date_span_days": date_span_days,
        }
    elif incompatibility_reason is None and len(valid_modal_entries) == 1:
        incompatibility_reason = "single_market_only"
        incompatibility_message = (
            "Only one compatible mandi record exists for the selected filters. "
            "At least two mandis are required to compute a price spread."
        )

    return {
        "has_data": True,
        "comparable": comparison_summary is not None,
        "incompatibility_reason": incompatibility_reason,
        "incompatibility_message": incompatibility_message,
        "commodity": all_rows[0]["commodity_name"],
        "variety": variety,
        "unit": unit,
        "available_varieties": available_varieties,
        "available_units": available_units,
        "markets": market_entries,
        "comparison_summary": comparison_summary,
        "has_date_mismatch": has_date_mismatch,
        "date_span_days": date_span_days,
        "arrival_dates": arrival_dates,
        "sources": sorted({m["source"] for m in market_entries if m.get("source")}),
        "last_fetched_at": max((m["fetched_at"] for m in market_entries if m.get("fetched_at")), default=None),
        "disclaimer": COMPARISON_DISCLAIMER,
    }


def compute_history_trends_and_analytics(
    cursor,
    commodity=None,
    market=None,
    state=None,
    district=None,
    variety=None,
    unit=None,
    start_date=None,
    end_date=None,
):
    """
    Retrieve chronological historical rows and compute descriptive trends & analytics.
    - Never interpolates missing dates.
    - Never aggregates incompatible units into averages/deltas.
    """
    where_sql, params = _build_filter_where(
        commodity=commodity,
        variety=variety,
        unit=unit,
        state=state,
        district=district,
        market=market,
        start_date=start_date,
        end_date=end_date,
    )

    cursor.execute(
        f"""
        SELECT *
        FROM market_price_records
        {where_sql}
        ORDER BY arrival_date ASC, id ASC
        """,
        tuple(params),
    )
    rows = cursor.fetchall() or []
    records_asc = [_serialize_row(r) for r in rows]

    available_units = sorted({r["price_unit"] for r in records_asc})
    available_varieties = sorted({r["variety"] for r in records_asc})

    if not records_asc:
        return {
            "has_data": False,
            "unit_compatible": True,
            "available_units": [],
            "available_varieties": [],
            "records_asc": [],
            "trend_series": [],
            "analytics": None,
            "market_summaries": [],
            "disclaimer": HISTORY_TREND_DISCLAIMER,
        }

    unit_compatible = len(available_units) == 1
    active_unit = available_units[0] if unit_compatible else None

    if not unit_compatible:
        # Incompatible price units cannot be statistically averaged or plotted on one Y scale
        return {
            "has_data": True,
            "unit_compatible": False,
            "incompatibility_reason": "incompatible_units",
            "incompatibility_message": (
                f"Historical records contain multiple price units ({', '.join(available_units)}). "
                "Filter to a single price unit for trend charts and average calculations."
            ),
            "available_units": available_units,
            "available_varieties": available_varieties,
            "records_asc": records_asc,
            "trend_series": [],
            "analytics": None,
            "market_summaries": [],
            "disclaimer": HISTORY_TREND_DISCLAIMER,
        }

    # Build chronological trend points grouped by recorded arrival_date (no synthetic missing-date rows)
    by_date = {}
    for rec in records_asc:
        d = rec["arrival_date"]
        if d not in by_date:
            by_date[d] = []
        by_date[d].append(rec)

    trend_series = []
    for d in sorted(by_date.keys()):
        day_rows = by_date[d]
        modals = [x["modal_price"] for x in day_rows if x.get("modal_price") is not None]
        mins = [x["minimum_price"] for x in day_rows if x.get("minimum_price") is not None]
        maxs = [x["maximum_price"] for x in day_rows if x.get("maximum_price") is not None]
        avg_modal = round(sum(modals) / len(modals), 2) if modals else None
        min_val = min(mins) if mins else (min(modals) if modals else None)
        max_val = max(maxs) if maxs else (max(modals) if modals else None)

        trend_series.append({
            "date": d,
            "avg_modal_price": avg_modal,
            "min_price": min_val,
            "max_price": max_val,
            "records_count": len(day_rows),
            "markets_count": len({x["market_name"] for x in day_rows}),
            "markets": sorted({x["market_name"] for x in day_rows}),
            "price_unit": active_unit,
        })

    # Compute Analytics over valid modal records
    valid_modal_records = [r for r in records_asc if r.get("modal_price") is not None]
    analytics = None
    if valid_modal_records:
        highest_rec = max(valid_modal_records, key=lambda x: x["modal_price"])
        lowest_rec = min(valid_modal_records, key=lambda x: x["modal_price"])
        avg_modal = round(sum(r["modal_price"] for r in valid_modal_records) / len(valid_modal_records), 2)

        # Latest vs previous available point (use exact records if 1 market filtered, or daily aggregated series across markets)
        distinct_markets_in_slice = {r["market_name"] for r in valid_modal_records}
        latest_rec = valid_modal_records[-1]

        prev_modal = None
        prev_date = None
        latest_val = latest_rec["modal_price"]
        latest_dt_str = latest_rec["arrival_date"]
        comparison_basis = "record_to_record"

        if len(distinct_markets_in_slice) == 1 and len(valid_modal_records) >= 2:
            prev_rec = valid_modal_records[-2]
            prev_modal = prev_rec["modal_price"]
            prev_date = prev_rec["arrival_date"]
        elif len(trend_series) >= 2:
            valid_days = [pt for pt in trend_series if pt.get("avg_modal_price") is not None]
            if len(valid_days) >= 2:
                latest_pt = valid_days[-1]
                prev_pt = valid_days[-2]
                latest_val = latest_pt["avg_modal_price"]
                latest_dt_str = latest_pt["date"]
                prev_modal = prev_pt["avg_modal_price"]
                prev_date = prev_pt["date"]
                comparison_basis = "daily_series_average"

        price_diff = round(latest_val - prev_modal, 2) if prev_modal is not None else None
        pct_change = (
            round((price_diff / prev_modal) * 100.0, 2)
            if (price_diff is not None and prev_modal and prev_modal > 0)
            else None
        )

        analytics = {
            "records_analyzed": len(valid_modal_records),
            "distinct_dates_count": len(trend_series),
            "distinct_markets_count": len(distinct_markets_in_slice),
            "price_unit": active_unit,
            "period_start_recorded": valid_modal_records[0]["arrival_date"],
            "period_end_recorded": valid_modal_records[-1]["arrival_date"],
            "highest_modal_price": highest_rec["modal_price"],
            "highest_modal_date": highest_rec["arrival_date"],
            "highest_modal_market": highest_rec["market_name"],
            "lowest_modal_price": lowest_rec["modal_price"],
            "lowest_modal_date": lowest_rec["arrival_date"],
            "lowest_modal_market": lowest_rec["market_name"],
            "average_modal_price": avg_modal,
            "latest_modal_price": latest_val,
            "latest_modal_date": latest_dt_str,
            "latest_recorded_row_price": latest_rec["modal_price"],
            "latest_recorded_row_market": latest_rec["market_name"],
            "previous_modal_price": prev_modal,
            "previous_modal_date": prev_date,
            "price_change": price_diff,
            "percentage_change": pct_change,
            "comparison_basis": comparison_basis,
            "comparison_period_note": (
                f"{prev_date} vs {latest_dt_str}" if prev_date else f"Single date recorded ({latest_dt_str})"
            ),
        }

    # Market-wise Price Summaries grouped by mandi
    by_market = {}
    for rec in records_asc:
        m_key = (rec["market_name"], rec["district"], rec["state"], rec["price_unit"])
        by_market.setdefault(m_key, []).append(rec)

    market_summaries = []
    for (mkt_name, dist, st_name, u_name), m_rows in by_market.items():
        modals = [x["modal_price"] for x in m_rows if x.get("modal_price") is not None]
        mins = [x["minimum_price"] for x in m_rows if x.get("minimum_price") is not None]
        maxs = [x["maximum_price"] for x in m_rows if x.get("maximum_price") is not None]
        latest_m = m_rows[-1]
        market_summaries.append({
            "market_name": mkt_name,
            "district": dist,
            "state": st_name,
            "price_unit": u_name,
            "entries_count": len(m_rows),
            "avg_modal_price": round(sum(modals) / len(modals), 2) if modals else None,
            "min_recorded_price": min(mins) if mins else None,
            "max_recorded_price": max(maxs) if maxs else None,
            "latest_modal_price": latest_m["modal_price"],
            "latest_arrival_date": latest_m["arrival_date"],
        })

    market_summaries.sort(key=lambda x: (-(x["latest_modal_price"] or -1), x["market_name"]))

    return {
        "has_data": True,
        "unit_compatible": True,
        "incompatibility_reason": None,
        "incompatibility_message": None,
        "available_units": available_units,
        "available_varieties": available_varieties,
        "records_asc": records_asc,
        "trend_series": trend_series,
        "analytics": analytics,
        "market_summaries": market_summaries,
        "sources": sorted({r["source"] for r in records_asc if r.get("source")}),
        "last_fetched_at": max((r["fetched_at"] for r in records_asc if r.get("fetched_at")), default=None),
        "disclaimer": HISTORY_TREND_DISCLAIMER,
    }
