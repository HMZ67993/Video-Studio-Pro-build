# -*- coding: utf-8 -*-
"""The server's per-product config document.

`GET /api/v1/apps/<CODE>/config.json` is the only place endpoints, device limits, offline
grace, prices and payment details come from. Nothing here is hard-coded, and a document that
does not match this product is refused rather than half-used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .http import Response, TransportError


# A week in hours is a sane upper bound for any published interval; a year is absurd.
_MAX_INTERVAL = 24 * 366


class ConfigError(Exception):
    """The config document is missing, malformed, or belongs to another product."""


@dataclass(frozen=True)
class AppConfig:
    raw: Dict[str, Any]
    product_code: str
    device_limit: Optional[int]
    offline_grace_days: Optional[int]
    activation_endpoint: str
    check_endpoint: str
    deactivate_endpoint: str
    update_endpoint_v2: str
    payment_info_endpoint: str
    catalog_endpoint: str
    support_url: str
    minimum_app_version: str
    check_interval_hours: Optional[int]
    maintenance: bool
    maintenance_message: Dict[str, str] = field(default_factory=dict)

    @property
    def gumroad_options(self) -> List[Dict[str, Any]]:
        payments = self.raw.get("payments") or {}
        options = payments.get("gumroad_purchase_options")
        return [o for o in options if isinstance(o, dict)] if isinstance(options, list) else []

    @property
    def manual_options(self) -> List[Dict[str, Any]]:
        payments = self.raw.get("payments") or {}
        options = payments.get("manual_purchase_options")
        return [o for o in options if isinstance(o, dict)] if isinstance(options, list) else []

    @property
    def gumroad_checkout_url(self) -> str:
        for option in self.gumroad_options:
            url = option.get("checkout_url")
            if isinstance(url, str) and url.startswith("https://"):
                return url
        return ""


def _int_or_none(value: Any) -> Optional[int]:
    """Read an integer the way a JSON round-trip delivers it: int, float or numeric string.

    A bool is not a number here. Anything unreadable, negative, or absurd is None, so the caller
    falls back to its default instead of obeying a value nobody meant.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        number = int(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "")
        try:
            number = int(float(text))
        except (TypeError, ValueError):
            return None
    else:
        return None
    return number if 0 < number <= _MAX_INTERVAL else None


def _str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) and value else default


def _maintenance(raw: Any) -> tuple:
    """(enabled, message) from either shape the server has used.

    Live server sends an object: {"enabled": false, "message": {"ar": "", "en": ""}}. A non-empty
    dict is truthy, so `bool(document.get("maintenance"))` reported MAINTENANCE on a healthy
    server and blocked activation in every app. A plain bool is still accepted.
    """
    if isinstance(raw, dict):
        message = raw.get("message")
        cleaned = ({str(k): str(v) for k, v in message.items() if isinstance(v, str)}
                   if isinstance(message, dict) else {})
        return raw.get("enabled") is True, cleaned
    # Only a literal boolean true means maintenance. Any other value - a string, a number, a list,
    # None - is not an outage: declaring one would block activation for every customer on a healthy
    # server, which is the failure this function exists to prevent.
    return raw is True, {}


def parse(document: Dict[str, Any], expected_product: str, origin: str) -> AppConfig:
    """Validate a config document. Raises ConfigError when it is not usable for this product."""
    if not isinstance(document, dict) or document.get("ok") is not True:
        raise ConfigError("config document is not ok")
    application = document.get("application")
    code = _str((application or {}).get("product_code")) if isinstance(application, dict) else ""
    if code and code != expected_product:
        raise ConfigError(f"config is for {code}, expected {expected_product}")
    licensing = document.get("licensing") if isinstance(document.get("licensing"), dict) else {}
    updates = document.get("updates") if isinstance(document.get("updates"), dict) else {}
    payments = document.get("payments") if isinstance(document.get("payments"), dict) else {}
    client = document.get("client") if isinstance(document.get("client"), dict) else {}

    def endpoint(value: Any, fallback: str) -> str:
        path = _str(value, fallback)
        if not path.startswith("/"):
            raise ConfigError(f"endpoint {path!r} is not an absolute path")
        return origin + path

    support = document.get("support") if isinstance(document.get("support"), dict) else {}
    return AppConfig(
        raw=document,
        product_code=code or expected_product,
        device_limit=_int_or_none(licensing.get("device_limit")),
        offline_grace_days=_int_or_none(licensing.get("offline_grace_days")),
        activation_endpoint=endpoint(licensing.get("activation_endpoint"), "/api/v1/licenses/activate"),
        check_endpoint=endpoint(licensing.get("check_endpoint"), "/api/v1/licenses/check"),
        deactivate_endpoint=endpoint(licensing.get("deactivate_endpoint"), "/api/v1/licenses/deactivate-device"),
        update_endpoint_v2=endpoint(updates.get("endpoint_v2"), f"/api/v2/updates/{expected_product}.json"),
        payment_info_endpoint=endpoint(payments.get("payment_info_endpoint"), f"/api/v1/payment-info/{expected_product}.json"),
        catalog_endpoint=endpoint(payments.get("catalog_endpoint"), f"/api/v1/purchase-catalog/{expected_product}.json"),
        support_url=_str(support.get("url")),
        minimum_app_version=_str(client.get("minimum_app_version")),
        check_interval_hours=_int_or_none(client.get("check_interval_hours")),
        maintenance=_maintenance(document.get("maintenance"))[0],
        maintenance_message=_maintenance(document.get("maintenance"))[1],
    )


def fetch(transport, origin: str, product_code: str, timeout: float = 8.0) -> AppConfig:
    """Fetch and validate the config document. Call from a worker thread."""
    url = f"{origin}/api/v1/apps/{product_code}/config.json"
    response: Response = transport.request("GET", url, None, timeout)
    if response.status >= 400:
        raise ConfigError(f"config request failed with HTTP {response.status}")
    return parse(response.body, product_code, origin)
