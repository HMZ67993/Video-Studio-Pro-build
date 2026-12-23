# -*- coding: utf-8 -*-
"""Purchase options and manual payment details, read from the server.

Nothing here is cached and nothing is hard-coded: prices, account numbers and checkout URLs
change on the server, and a stale copy in the app would show a customer the wrong account.

A packaged (Microsoft Store) copy hides manual payment (the Store owns the sale) but still
verifies manual serials that were issued before: hiding how to buy is not rejecting a serial.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Dict, List, Optional

from . import appconfig
from .distribution import Distribution, detect
from .http import TransportError
from .license import _p, _t


# Complete public payment section from the last successful app-config read.
_payment_data_cache: Dict[str, Any] = {}
_payment_fetch_ok = False
_payment_fetched_at = 0.0


def payment_data() -> Dict[str, Any]:
    """Return the last successful server payment section without a network request."""
    return dict(_payment_data_cache)


def payment_fetch_status() -> Dict[str, Any]:
    """Report whether the most recent payment-config request actually reached the server."""
    return {"ok": bool(_payment_fetch_ok), "updated_at": float(_payment_fetched_at)}


@dataclass(frozen=True)
class PaymentMethod:
    name: str
    recipient: str = ""
    account: str = ""
    currency: str = ""
    instructions: str = ""


@dataclass(frozen=True)
class PurchaseOption:
    kind: str                       # "gumroad" | "manual"
    label: str
    price: str = ""                 # as published, never recomputed
    currency: str = ""
    checkout_url: str = ""
    methods: List[PaymentMethod] = field(default_factory=list)
    proof_required: bool = False


def _method(raw) -> Optional[PaymentMethod]:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("display_name") or raw.get("provider_name") or raw.get("name") or "").strip()
    if not name:
        return None
    return PaymentMethod(
        name=name,
        recipient=str(raw.get("recipient_name") or "").strip(),
        account=str(raw.get("account_identifier") or "").strip(),
        currency=str(raw.get("currency") or "").strip(),
        instructions=str(raw.get("instructions") or "").strip(),
    )


def support_url(timeout: float = 8.0) -> str:
    """The support URL the server publishes, or "" when it cannot be read. Blocking."""
    try:
        config = appconfig.fetch(_t(), _p().origin, _p().product_code, timeout)
    except (appconfig.ConfigError, TransportError):
        return ""
    return config.support_url or ""


def purchase_options(include_manual: Optional[bool] = None, timeout: float = 8.0,
                     distribution=None) -> List[PurchaseOption]:
    """Read the current purchase options from the server. No cache, no fallback data."""
    dist = distribution if distribution is not None else detect()
    is_store = dist is Distribution.STORE or dist == "store"
    if include_manual is None:
        include_manual = not is_store
    global _payment_data_cache, _payment_fetch_ok, _payment_fetched_at
    try:
        config = appconfig.fetch(_t(), _p().origin, _p().product_code, timeout)
    except (appconfig.ConfigError, TransportError):
        _payment_fetch_ok = False
        return []
    _payment_fetch_ok = True
    _payment_fetched_at = time.time()
    payments = config.raw.get("payments") if isinstance(config.raw, dict) else {}
    _payment_data_cache = dict(payments) if isinstance(payments, dict) else {}

    options: List[PurchaseOption] = []
    for raw in config.gumroad_options:
        url = raw.get("checkout_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        options.append(PurchaseOption(
            kind="gumroad",
            label=str(raw.get("label") or raw.get("display_name") or "Gumroad"),
            price=str(raw.get("price_amount") or ""),
            currency=str(raw.get("currency") or ""),
            checkout_url=url,
        ))
    if include_manual:
        for raw in config.manual_options:
            methods = [m for m in (_method(x) for x in (raw.get("payment_methods") or [])) if m]
            options.append(PurchaseOption(
                kind="manual",
                label=str(raw.get("display_name") or raw.get("option_code") or "Manual"),
                price=str(raw.get("price_amount") or ""),
                currency=str(raw.get("currency") or ""),
                methods=methods,
                proof_required=bool(raw.get("proof_required", True)),
            ))
    return options
