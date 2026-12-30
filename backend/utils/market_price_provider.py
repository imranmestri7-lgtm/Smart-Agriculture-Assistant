"""
AgriSmart - Feature Upgrade 12, Phase 1: Mandi Market Price Provider Interface
Official Data Source Architecture:
- Primary Official Provider: Open Government Data (data.gov.in) Agmarknet Dataset
  ("Current Daily Price of Various Commodities from Various Markets (Mandi)",
  Resource ID: 9ef84268-d588-465a-a308-a864a43d0070).
- Authentication: Requires DATA_GOV_IN_API_KEY configured in backend/.env.
  Never hardcodes API keys and never fabricates fallback prices.
- Handles timeouts, HTTP 401/403/429/5xx upstream failures, malformed rows,
  duplicate arrival records, and stale cache state transparently.
"""

from abc import ABC, abstractmethod
from datetime import date, datetime, timezone
import math
import os
import threading
import time
import requests
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

DEFAULT_DATA_GOV_BASE_URL = "https://api.data.gov.in/resource"
DEFAULT_AGMARKNET_RESOURCE_ID = "9ef84268-d588-465a-a308-a864a43d0070"
SOURCE_DISPLAY_NAME = "Agmarknet (data.gov.in)"

_MARKET_CACHE_LOCK = threading.Lock()
_MARKET_CACHE = {}  # cache_key -> {"expires_at": float, "payload": dict, "fetched_at": str}

COMMODITY_CATEGORY_MAP = {
    "wheat": "Cereals & Grains",
    "rice": "Cereals & Grains",
    "paddy": "Cereals & Grains",
    "paddy(dhan)(common)": "Cereals & Grains",
    "maize": "Cereals & Grains",
    "jowar": "Cereals & Grains",
    "jowar(sorghum)": "Cereals & Grains",
    "bajra": "Cereals & Grains",
    "bajra(pearl millet/cumbu)": "Cereals & Grains",
    "ragi": "Cereals & Grains",
    "soyabean": "Oilseeds",
    "soybean": "Oilseeds",
    "groundnut": "Oilseeds",
    "mustard": "Oilseeds",
    "sesamum": "Oilseeds",
    "sunflower": "Oilseeds",
    "cotton": "Cash & Fibre Crops",
    "sugarcane": "Cash & Fibre Crops",
    "bengal gram": "Pulses",
    "bengal gram(gram)(whole)": "Pulses",
    "chickpea": "Pulses",
    "arhar": "Pulses",
    "arhar (tur/red gram)(whole)": "Pulses",
    "pigeon pea": "Pulses",
    "green gram": "Pulses",
    "green gram (moong)(whole)": "Pulses",
    "black gram": "Pulses",
    "black gram (urd beans)(whole)": "Pulses",
    "lentil": "Pulses",
    "onion": "Vegetables",
    "tomato": "Vegetables",
    "potato": "Vegetables",
    "brinjal": "Vegetables",
    "cabbage": "Vegetables",
    "cauliflower": "Vegetables",
    "bhindi": "Vegetables",
    "lady finger": "Vegetables",
    "capsicum": "Vegetables",
    "green chilli": "Spices",
    "turmeric": "Spices",
    "ginger": "Spices",
    "garlic": "Spices",
    "coriander": "Spices",
    "cumin": "Spices",
    "banana": "Fruits",
    "mango": "Fruits",
    "grapes": "Fruits",
    "pomegranate": "Fruits",
    "orange": "Fruits",
    "apple": "Fruits",
    "papaya": "Fruits",
    "watermelon": "Fruits",
}


def get_market_cache_ttl_seconds():
    try:
        return max(0, int(os.getenv("MARKET_CACHE_TTL_SECONDS", "1800")))
    except ValueError:
        return 1800


def get_market_stale_after_hours():
    try:
        return max(1, int(os.getenv("MARKET_STALE_AFTER_HOURS", "24")))
    except ValueError:
        return 24


def clear_market_cache():
    """Clear in-memory provider cache (useful for manual refresh and unit tests)."""
    with _MARKET_CACHE_LOCK:
        _MARKET_CACHE.clear()


def categorize_commodity(name):
    if not name:
        return "Other"
    low = str(name).strip().lower()
    if low in COMMODITY_CATEGORY_MAP:
        return COMMODITY_CATEGORY_MAP[low]
    for key, cat in COMMODITY_CATEGORY_MAP.items():
        if key in low or low in key:
            return cat
    return "Other"


def parse_price_value(raw_val):
    """Parse a finite non-negative float price without fabricating missing entries."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    s = str(raw_val).strip().replace(",", "")
    if not s or s.upper() in ("NA", "N/A", "NR", "NULL", "-", "--"):
        return None
    try:
        val = float(s)
    except (TypeError, ValueError):
        return None
    if math.isnan(val) or math.isinf(val) or val < 0:
        return None
    return round(val, 2)


def parse_arrival_date(raw_date):
    """Parse Agmarknet DD/MM/YYYY, DD-MM-YYYY, or YYYY-MM-DD into date object."""
    if isinstance(raw_date, datetime):
        return raw_date.date()
    if isinstance(raw_date, date):
        return raw_date
    if raw_date is None:
        return None
    s = str(raw_date).strip()[:20]
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mysql_now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class BaseMarketPriceProvider(ABC):
    """Abstract interface for Indian mandi market price data providers."""

    provider_name = "abstract"
    source_label = "Unknown"

    @abstractmethod
    def is_configured(self):
        """Return True if required provider credentials/configuration exist."""

    @abstractmethod
    def get_status_info(self):
        """Return sanitized provider status without exposing credentials."""

    @abstractmethod
    def fetch_prices(self, commodity=None, state=None, district=None, market=None, limit=50, offset=0, force_refresh=False):
        """Fetch normalized mandi records or structured unavailability/error result."""


class DataGovAgmarknetProvider(BaseMarketPriceProvider):
    """
    Official Agmarknet Daily Mandi Price Provider via data.gov.in Open Government Data API.
    Dataset: Current Daily Price of Various Commodities from Various Markets (Mandi).
    """

    provider_name = "data_gov_agmarknet"
    source_label = SOURCE_DISPLAY_NAME

    def get_api_key(self):
        return os.getenv("DATA_GOV_IN_API_KEY", "").strip()

    def get_base_url(self):
        return os.getenv("MARKET_API_BASE_URL", DEFAULT_DATA_GOV_BASE_URL).strip().rstrip("/")

    def get_resource_id(self):
        return os.getenv("MARKET_API_RESOURCE_ID", DEFAULT_AGMARKNET_RESOURCE_ID).strip()

    def is_configured(self):
        return bool(self.get_api_key())

    def get_status_info(self):
        configured = self.is_configured()
        return {
            "provider": self.provider_name,
            "source_name": self.source_label,
            "resource_id": self.get_resource_id(),
            "configured": configured,
            "env_var": "DATA_GOV_IN_API_KEY",
            "cache_ttl_seconds": get_market_cache_ttl_seconds(),
            "stale_after_hours": get_market_stale_after_hours(),
            "limitation": (
                None if configured
                else "Live upstream sync requires DATA_GOV_IN_API_KEY in backend/.env. Cached database records (if any) are shown honestly with last-updated timestamps; no prices are fabricated."
            ),
        }

    def normalize_raw_record(self, raw):
        """Normalize a raw Agmarknet/data.gov.in row; return None if incomplete/unusable."""
        if not isinstance(raw, dict):
            return None

        commodity = (raw.get("commodity") or raw.get("Commodity") or "").strip()
        market = (raw.get("market") or raw.get("Market") or "").strip()
        district = (raw.get("district") or raw.get("District") or "").strip()
        state = (raw.get("state") or raw.get("State") or "").strip()
        variety_raw = (raw.get("variety") or raw.get("Variety") or "").strip()
        grade_raw = (raw.get("grade") or raw.get("Grade") or "").strip()
        arrival_raw = raw.get("arrival_date") or raw.get("Arrival_Date")

        arrival_dt = parse_arrival_date(arrival_raw)
        if not commodity or not market or not state or not arrival_dt:
            return None

        min_p = parse_price_value(raw.get("min_price") if "min_price" in raw else raw.get("Min_Price"))
        max_p = parse_price_value(raw.get("max_price") if "max_price" in raw else raw.get("Max_Price"))
        modal_p = parse_price_value(raw.get("modal_price") if "modal_price" in raw else raw.get("Modal_Price"))

        # Must have at least one valid real price (never invent prices)
        if min_p is None and max_p is None and modal_p is None:
            return None

        # Ensure min <= max if both provided cleanly; swap if upstream inverted them
        if min_p is not None and max_p is not None and min_p > max_p:
            min_p, max_p = max_p, min_p

        return {
            "commodity_name": commodity[:120],
            "commodity_category": categorize_commodity(commodity)[:80],
            "market_name": market[:150],
            "district": (district or market)[:120],
            "state": state[:100],
            "variety": (variety_raw or "Standard")[:120],
            "grade": grade_raw[:60] if grade_raw else None,
            "minimum_price": min_p,
            "maximum_price": max_p,
            "modal_price": modal_p,
            "price_unit": "INR/Quintal",
            "arrival_date": arrival_dt.strftime("%Y-%m-%d"),
            "source": self.source_label,
        }

    def fetch_prices(self, commodity=None, state=None, district=None, market=None, limit=50, offset=0, force_refresh=False):
        """Query data.gov.in Agmarknet API with TTL cache & full upstream error handling."""
        api_key = self.get_api_key()
        if not api_key:
            return {
                "ok": False,
                "reason": "api_key_not_configured",
                "http_status": 503,
                "message": "Official market API key (DATA_GOV_IN_API_KEY) is not configured on the server.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        try:
            safe_limit = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            safe_limit = 50
        try:
            safe_offset = max(0, int(offset))
        except (TypeError, ValueError):
            safe_offset = 0

        cache_key = (
            (commodity or "").strip().lower(),
            (state or "").strip().lower(),
            (district or "").strip().lower(),
            (market or "").strip().lower(),
            safe_limit,
            safe_offset,
        )
        ttl = get_market_cache_ttl_seconds()
        now_ts = time.time()

        if not force_refresh and ttl > 0:
            with _MARKET_CACHE_LOCK:
                cached = _MARKET_CACHE.get(cache_key)
                if cached and cached["expires_at"] > now_ts:
                    res = dict(cached["payload"])
                    res["from_cache"] = True
                    return res

        url = f"{self.get_base_url()}/{self.get_resource_id()}"
        params = {
            "api-key": api_key,
            "format": "json",
            "limit": safe_limit,
            "offset": safe_offset,
        }
        if commodity and str(commodity).strip():
            params["filters[commodity]"] = str(commodity).strip()
        if state and str(state).strip():
            params["filters[state]"] = str(state).strip()
        if district and str(district).strip():
            params["filters[district]"] = str(district).strip()
        if market and str(market).strip():
            params["filters[market]"] = str(market).strip()

        try:
            resp = requests.get(url, params=params, timeout=8)
        except requests.Timeout:
            return {
                "ok": False,
                "reason": "timeout",
                "http_status": 504,
                "message": "Official market price service timed out. Please try again later.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }
        except requests.RequestException:
            return {
                "ok": False,
                "reason": "upstream_unreachable",
                "http_status": 502,
                "message": "Unable to reach official market price service right now.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "reason": "upstream_auth_failed",
                "http_status": 502,
                "message": "Market price provider rejected server API credentials.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        if resp.status_code == 429:
            return {
                "ok": False,
                "reason": "rate_limited",
                "http_status": 429,
                "message": "Official market price API rate limit reached. Please retry shortly.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        if not resp.ok:
            return {
                "ok": False,
                "reason": "upstream_error",
                "http_status": 502,
                "message": f"Official market price API returned HTTP {resp.status_code}.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        try:
            body = resp.json()
        except ValueError:
            return {
                "ok": False,
                "reason": "invalid_json",
                "http_status": 502,
                "message": "Official market price API returned malformed non-JSON data.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        raw_records = body.get("records")
        if not isinstance(raw_records, list):
            return {
                "ok": False,
                "reason": "unexpected_payload",
                "http_status": 502,
                "message": "Official market price response did not include a records list.",
                "source": self.source_label,
                "records": [],
                "skipped_incomplete": 0,
                "from_cache": False,
                "fetched_at": None,
            }

        normalized = []
        skipped = 0
        for row in raw_records:
            norm = self.normalize_raw_record(row)
            if norm:
                normalized.append(norm)
            else:
                skipped += 1

        fetched_at_iso = _utc_now_iso()
        payload = {
            "ok": True,
            "reason": None,
            "http_status": 200,
            "message": f"Fetched {len(normalized)} market records from {self.source_label}.",
            "source": self.source_label,
            "records": normalized,
            "skipped_incomplete": skipped,
            "upstream_total": body.get("total", len(raw_records)),
            "from_cache": False,
            "fetched_at": fetched_at_iso,
        }

        if ttl > 0:
            with _MARKET_CACHE_LOCK:
                _MARKET_CACHE[cache_key] = {
                    "expires_at": now_ts + ttl,
                    "payload": dict(payload),
                    "fetched_at": fetched_at_iso,
                }

        return payload


def get_market_price_provider():
    """Return active market price provider instance."""
    return DataGovAgmarknetProvider()


def upsert_market_records(connection, cursor, records):
    """
    Persist valid normalized mandi price records into `market_price_records`.
    Uses composite unique key (`market_name`, `commodity_name`, `variety`, `arrival_date`)
    to prevent duplicates and update latest prices cleanly.
    """
    if not records:
        return {"inserted": 0, "updated": 0, "skipped": 0}

    inserted = 0
    updated = 0
    skipped = 0
    now_str = _mysql_now_str()

    sql = """
        INSERT INTO market_price_records (
            commodity_name, commodity_category, market_name, district, state,
            variety, grade, minimum_price, maximum_price, modal_price,
            price_unit, arrival_date, source, fetched_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            commodity_category = VALUES(commodity_category),
            district = VALUES(district),
            state = VALUES(state),
            grade = VALUES(grade),
            minimum_price = VALUES(minimum_price),
            maximum_price = VALUES(maximum_price),
            modal_price = VALUES(modal_price),
            price_unit = VALUES(price_unit),
            source = VALUES(source),
            fetched_at = VALUES(fetched_at),
            updated_at = CURRENT_TIMESTAMP
    """

    for rec in records:
        commodity = str(rec.get("commodity_name") or "").strip()[:120]
        market = str(rec.get("market_name") or "").strip()[:150]
        state = str(rec.get("state") or "").strip()[:100]
        district = str(rec.get("district") or market).strip()[:120]
        variety = str(rec.get("variety") or "Standard").strip()[:120] or "Standard"
        arrival_dt = parse_arrival_date(rec.get("arrival_date"))
        if not commodity or not market or not state or not arrival_dt:
            skipped += 1
            continue

        min_p = parse_price_value(rec.get("minimum_price"))
        max_p = parse_price_value(rec.get("maximum_price"))
        modal_p = parse_price_value(rec.get("modal_price"))
        if min_p is None and max_p is None and modal_p is None:
            skipped += 1
            continue

        category = str(rec.get("commodity_category") or categorize_commodity(commodity)).strip()[:80]
        grade = str(rec.get("grade")).strip()[:60] if rec.get("grade") else None
        unit = str(rec.get("price_unit") or "INR/Quintal").strip()[:40]
        source = str(rec.get("source") or SOURCE_DISPLAY_NAME).strip()[:150]

        cursor.execute(
            sql,
            (
                commodity,
                category,
                market,
                district,
                state,
                variety,
                grade,
                min_p,
                max_p,
                modal_p,
                unit,
                arrival_dt.strftime("%Y-%m-%d"),
                source,
                now_str,
            ),
        )
        # MySQL rowcount: 1 = inserted new row, 2 = duplicate updated, 0 = identical existing values
        if cursor.rowcount == 1:
            inserted += 1
        else:
            updated += 1

    connection.commit()
    return {"inserted": inserted, "updated": updated, "skipped": skipped}
