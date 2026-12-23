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
    """GET a public server document through the package's pinned-origin client."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise TransportError("off_path")
    server_base = server_api_base()
    transport = HttpsTransport(server_base, "HMZVideoStudioPro/store")
    response = transport.request("GET", server_base + path, None, timeout)
    if response.status >= 400:
        raise TransportError(str(response.body.get("code") or f"HTTP_{response.status}"))
    return response.body


# Product discovery is intentionally server-owned: one request, no local allowlist.
CATALOG_ENDPOINT = "/api/v1/catalog"
DEFAULT_PRODUCTS_JSON_URL = ""  # Legacy argument is ignored.
DEFAULT_GUMROAD_PROFILE_URL = ""
CACHE_TTL_SECONDS = 3600
FALLBACK_PRODUCTS: List[Dict[str, str]] = []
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
    if server_api_base() == PREVIEW_API_BASE and base.name.casefold() != "preview":
        base = base / "preview"
    base.mkdir(parents=True, exist_ok=True)
    return base / "products_cache.json"


def _clean_text(value: Any, limit: int = 1000) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace(chr(13), chr(10)).split())[:limit]


def _split_bilingual_description(value: Any) -> Tuple[str, str]:
    raw = str(value or "").replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10)).strip()
    parts = [part.strip() for part in raw.split(chr(10) + chr(10)) if part.strip()]
    if len(parts) >= 2:
        return _clean_text(parts[0]), _clean_text(" ".join(parts[1:]))
    text = _clean_text(raw)
    return text, text


def _product_from_catalog_item(item: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """Normalize the current server catalog schema (and its documented wrapper)."""
    if not isinstance(item, dict) or item.get("enabled", True) is False:
        return None
    code = str(item.get("product_code") or "").strip().upper()
    name = _clean_text(item.get("name") or item.get("product_name"), 120)
    if not code or not name:
        return None
    desc_ar, desc_en = _split_bilingual_description(item.get("description"))
    amount = item.get("price_amount")
    currency = _clean_text(item.get("currency"), 12)
    price = _clean_text(item.get("display_price") or item.get("price"), 120)
    if not price and amount not in (None, ""):
        price = _clean_text(f"{amount} {currency}" if currency else amount, 120)
    url = item.get("purchase_url") or item.get("homepage_url") or ""
    if not isinstance(url, str) or not url.startswith("https://"):
        url = ""
    return {
        "id": str(item.get("id") or code.lower()),
        "product_code": code,
        "name_ar": _clean_text(item.get("name_ar") or name, 120),
        "name_en": _clean_text(item.get("name_en") or name, 120),
        "desc_ar": _clean_text(item.get("description_ar") or desc_ar),
        "desc_en": _clean_text(item.get("description_en") or desc_en),
        "price": price,
        "url": url,
    }


def load_cached_products_catalog(custom_cache_dir: Optional[Path] = None) -> Tuple[List[Dict[str, str]], bool]:
    """Return the last complete server snapshot; an empty list can be a valid answer."""
    try:
        cached = json.loads(_get_cache_path(custom_cache_dir).read_text(encoding="utf-8"))
        items = cached.get("products", [])
        if cached.get("source") == "hmz-license-server" and isinstance(items, list) and all(isinstance(x, dict) for x in items):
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
    """Fetch the complete server-owned catalog; legacy URL arguments are ignored."""
    global _LAST_CATALOG_STATUS
    cache_file = _get_cache_path(custom_cache_dir)
    cached, _ = load_cached_products_catalog(custom_cache_dir)
    saved: Dict[str, Any] = {}
    cache_exists = False
    try:
        value = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(value, dict) and value.get("source") == "hmz-license-server" and isinstance(value.get("products"), list) and all(isinstance(x, dict) for x in value.get("products", [])):
            saved, cache_exists = value, True
    except Exception:
        pass
    cached_at = float(saved.get("timestamp", 0) or 0) if cache_exists else 0.0
    if not force_refresh and cache_exists and (time.time() - cached_at) < CACHE_TTL_SECONDS:
        _LAST_CATALOG_STATUS = {"source": "cache", "updated_at": cached_at, "error": ""}
        return cached, False

    try:
        payload = _server_json_request(CATALOG_ENDPOINT, timeout=timeout)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise TransportError("invalid_catalog_response")
        # Server implementation currently returns top-level products. Also accept
        # the documented {catalog:{products:[...]}} envelope for forward compatibility.
        catalog = payload.get("catalog")
        rows = catalog.get("products") if isinstance(catalog, dict) else payload.get("products")
        if not isinstance(rows, list):
            raise TransportError("invalid_catalog_response")
        normalized = [_product_from_catalog_item(row) for row in rows]
        if any(row is None for row in normalized):
            raise TransportError("invalid_catalog_item")
        products = [row for row in normalized if row is not None]
    except TransportError:
        if cache_exists:
            _LAST_CATALOG_STATUS = {"source": "cache", "updated_at": cached_at, "error": "server_incomplete"}
            return cached, False
        _LAST_CATALOG_STATUS = {"source": "unavailable", "updated_at": 0.0, "error": "server_unavailable"}
        return [], False

    _write_cache(cache_file, products)
    _LAST_CATALOG_STATUS = {"source": "server", "updated_at": time.time(), "error": ""}
    return products, True
