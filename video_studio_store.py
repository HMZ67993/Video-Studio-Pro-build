# -*- coding: utf-8 -*-
"""HMZ Video Studio Pro — HMZ License Server application catalog.

The server is the sole source of application metadata, purchase URLs and prices.
A locally cached catalog is used only when the server cannot be reached; there is
no GitHub JSON or Gumroad storefront scraping fallback.
"""

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from hmz_licensing.http import HttpsTransport, TransportError
from video_studio_licensing import PREVIEW_API_BASE, server_api_base

PRODUCT_CODE = "VSP"
NetworkError = TransportError
ServerResponseError = TransportError


def _server_json_request(path: str, timeout: float = 8.0) -> dict:
    """GET a public server document through the package's pinned-origin client.

    The app catalog is display data; it still goes through the one client that owns the origin,
    the deadline and the response size cap, so no module grows its own HTTP code.
    """
    if not isinstance(path, str) or not path.startswith("/"):
        raise TransportError("off_path")
    server_base = server_api_base()
    transport = HttpsTransport(server_base, "HMZVideoStudioPro/store")
    response = transport.request("GET", server_base + path, None, timeout)
    if response.status >= 400:
        raise TransportError(str(response.body.get("code") or f"HTTP_{response.status}"))
    return response.body

# The deployed server currently exposes per-product public configuration. These
# product codes are discovery seeds; names, descriptions, prices and URLs are
# always read from each returned server configuration.
SUPPORTED_PRODUCT_CODES = ("VSP", "ITP", "OMNI", "PTP", "SCP", "SFH")
DEFAULT_PRODUCTS_JSON_URL = ""  # Legacy argument is ignored; origin is selected by the build channel.
DEFAULT_GUMROAD_PROFILE_URL = ""
CACHE_TTL_SECONDS = 3600
MAX_CATALOG_BYTES = 5 * 1024 * 1024
FALLBACK_PRODUCTS: List[Dict[str, str]] = []  # No client-authored product fallback.

# Last outcome for the UI: a real server response is distinct from a disk-cache fallback.
_LAST_CATALOG_STATUS: Dict[str, Any] = {"source": "unknown", "updated_at": 0.0, "error": ""}


def get_catalog_status() -> Dict[str, Any]:
    """Describe the most recent catalog load without exposing or changing catalog data."""
    return dict(_LAST_CATALOG_STATUS)


def _get_cache_path(custom_dir: Optional[Path] = None) -> Path:
    if custom_dir is not None:
        base = Path(custom_dir)
    else:
        appdata = os.environ.get("APPDATA") or str(Path.home() / ".config")
        base = Path(appdata) / "HMZVideoStudioPro"
    # The Preview catalog must not reuse a Production cache from the shared app-data root.
    if server_api_base() == PREVIEW_API_BASE and base.name.casefold() != "preview":
        base = base / "preview"
    base.mkdir(parents=True, exist_ok=True)
    return base / "products_cache.json"


def _clean_text(value: Any, limit: int = 1000) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\r", "\n").split())[:limit]


def _split_bilingual_description(value: Any) -> Tuple[str, str]:
    raw = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    parts = [part.strip() for part in raw.split("\n\n") if part.strip()]
    if len(parts) >= 2:
        return _clean_text(parts[0]), _clean_text(" ".join(parts[1:]))
    text = _clean_text(raw)
    return text, text


def _format_price(options: Any) -> str:
    if not isinstance(options, list):
        return ""
    values: List[str] = []
    for item in options:
        if not isinstance(item, dict):
            continue
        amount = item.get("price_amount")
        currency = item.get("currency")
        if amount not in (None, ""):
            value = f"{amount} {currency}".strip() if currency else str(amount)
            if value not in values:
                values.append(value)
    return " / ".join(values[:3])


def _product_from_config(config: Dict[str, Any]) -> Optional[Dict[str, str]]:
    if config.get("ok") is not True:
        return None
    app = config.get("application")
    if not isinstance(app, dict) or app.get("enabled") is False:
        return None
    code = str(app.get("product_code") or "").strip().upper()
    name = _clean_text(app.get("name"), 120)
    if not code or not name:
        return None
    desc_ar, desc_en = _split_bilingual_description(app.get("description"))
    payments = config.get("payments") if isinstance(config.get("payments"), dict) else {}
    gumroad = payments.get("gumroad_purchase_options") if isinstance(payments.get("gumroad_purchase_options"), list) else []
    manual = payments.get("manual_purchase_options") if isinstance(payments.get("manual_purchase_options"), list) else []
    price = _format_price(gumroad) or _format_price(manual)
    checkout_url = ""
    for option in gumroad:
        if isinstance(option, dict) and isinstance(option.get("checkout_url"), str) and option["checkout_url"].startswith("https://"):
            checkout_url = option["checkout_url"]
            break
    homepage = app.get("homepage_url") if isinstance(app.get("homepage_url"), str) else ""
    url = checkout_url or (homepage if homepage.startswith("https://") else "")
    return {
        "id": code.lower(),
        "product_code": code,
        "name_ar": name,
        "name_en": name,
        "desc_ar": desc_ar,
        "desc_en": desc_en,
        "price": price,
        "url": url,
    }


def load_cached_products_catalog(custom_cache_dir: Optional[Path] = None) -> Tuple[List[Dict[str, str]], bool]:
    """Return the last complete server snapshot; an empty list can be a valid server answer."""
    try:
        cached = json.loads(_get_cache_path(custom_cache_dir).read_text(encoding="utf-8"))
        items = cached.get("products", [])
        if (cached.get("source") == "hmz-license-server"
                and isinstance(items, list) and all(isinstance(x, dict) for x in items)):
            return items, False
    except Exception:
        pass
    return [], False


def _write_cache(cache_file: Path, products: List[Dict[str, str]]) -> None:
    payload = {"source": "hmz-license-server", "timestamp": time.time(), "products": products}
    temp_file = cache_file.with_suffix(cache_file.suffix + ".tmp")
    try:
        temp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp_file, cache_file)
    finally:
        try:
            temp_file.unlink(missing_ok=True)
        except OSError:
            pass


def load_products_catalog(
    products_url: str = DEFAULT_PRODUCTS_JSON_URL,
    gumroad_url: str = DEFAULT_GUMROAD_PROFILE_URL,
    force_refresh: bool = False,
    custom_cache_dir: Optional[Path] = None,
    timeout: float = 4.0,
) -> Tuple[List[Dict[str, str]], bool]:
    """Fetch product configurations from the HMZ License Server.

    `products_url` and `gumroad_url` remain accepted for compatibility with older
    callers, but are intentionally ignored: remote data may come only from the
    configured HMZ License Server.
    """
    global _LAST_CATALOG_STATUS
    cache_file = _get_cache_path(custom_cache_dir)
    cached, _ = load_cached_products_catalog(custom_cache_dir)
    saved: Dict[str, Any] = {}
    cache_exists = False
    try:
        value = json.loads(cache_file.read_text(encoding="utf-8"))
        if (isinstance(value, dict) and value.get("source") == "hmz-license-server"
                and isinstance(value.get("products"), list)
                and all(isinstance(x, dict) for x in value.get("products", []))):
            saved = value
            cache_exists = True
    except Exception:
        pass
    cached_at = float(saved.get("timestamp", 0) or 0) if cache_exists else 0.0
    if not force_refresh and cache_exists and (time.time() - cached_at) < CACHE_TTL_SECONDS:
        _LAST_CATALOG_STATUS = {"source": "cache", "updated_at": cached_at, "error": ""}
        return cached, False

    products: List[Dict[str, str]] = []
    had_transport_failure = False
    for code in SUPPORTED_PRODUCT_CODES:
        try:
            config = _server_json_request(f"/api/v1/apps/{code}/config.json", timeout=timeout)
            item = _product_from_config(config)
            if item:
                products.append(item)
        except TransportError as exc:
            # A product that is unknown/disabled on the server is intentionally omitted; any other
            # failure means the catalog is incomplete and must not overwrite the cache.
            code = str(getattr(exc, "code", "") or "")
            if code not in ("UNKNOWN_PRODUCT", "NOT_FOUND"):
                had_transport_failure = True

    if not had_transport_failure:
        _write_cache(cache_file, products)
        _LAST_CATALOG_STATUS = {"source": "server", "updated_at": time.time(), "error": ""}
        return products, True

    # Never replace a complete snapshot with a partial response. Tell the UI whether it
    # is showing the previous disk copy, a partial first response, or no data at all.
    if cache_exists:
        _LAST_CATALOG_STATUS = {
            "source": "cache", "updated_at": cached_at, "error": "server_incomplete",
        }
        return cached, False
    if products:
        _LAST_CATALOG_STATUS = {
            "source": "partial", "updated_at": 0.0, "error": "server_incomplete",
        }
        return products, False
    _LAST_CATALOG_STATUS = {
        "source": "unavailable", "updated_at": 0.0, "error": "server_unavailable",
    }
    return [], False
