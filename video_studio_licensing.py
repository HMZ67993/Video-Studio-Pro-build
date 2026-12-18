# -*- coding: utf-8 -*-
"""Video Studio Pro's use of the shared hmz_licensing package.

This module is the only place in the app that knows the licence server exists. It builds the
`AppProfile`, declares the feature policy, and exposes the small surface the UI calls. Nothing
here re-implements licence logic: every decision comes from `hmz_licensing`.

Policy declared for this app (data, not code - change it here and nowhere else):
  * export            free up to 5 uses, then Pro. The shipped 1.0 build already caps at five.
  * everything else   free and unlimited; editing must never depend on a licence.
The Microsoft Store edition is the free edition: a packaged copy has the same free allowance
as a portable one, and Pro unlocks with a key bought outside the Store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import hmz_licensing as lic
from hmz_licensing import CAPPED, UNLIMITED, AppProfile, Entitlement

from video_studio_i18n import APP_VERSION

PRODUCT_CODE = "VSP"
APP_NAME = "HMZ Video Studio Pro"
API_BASE = "https://hmz-license-server.hmz-bytes.workers.dev"

# One key for the whole suite: /api/v1/public-key carries no product in the path and returns the
# same value for every app. Pinned here so a compromised DNS or proxy cannot swap the trust root.
LICENSE_PUBLIC_KEY_B64 = "JUd8DgJ3XYMIaOn+cZbGv8RbP7l6uff2v8guyrjEJ48="
UPDATE_PUBLIC_KEY_B64 = "JUd8DgJ3XYMIaOn+cZbGv8RbP7l6uff2v8guyrjEJ48="
BUY_URL_FALLBACK = "https://hmzbytes.gumroad.com"

FEATURES = {
    "export": Entitlement(CAPPED, 5),
    "edit": Entitlement(UNLIMITED),
    "preview": Entitlement(UNLIMITED),
}

_configured = False


def configure(data_dir: Path, log_exception=None, transport=None, clock=None) -> None:
    """Bind the package once, at startup, before any licence call.

    `transport` and `clock` exist so tests (and the suite's other apps) can supply a fake network
    and a fixed clock. Production passes neither and the package builds its own pinned transport.
    """
    global _configured
    lic.configure(AppProfile(
        product_code=PRODUCT_CODE,
        app_name=APP_NAME,
        app_version=APP_VERSION,
        data_dir=str(Path(data_dir) / "licence"),
        api_base=API_BASE,
        license_public_key_b64=LICENSE_PUBLIC_KEY_B64,
        update_public_key_b64=UPDATE_PUBLIC_KEY_B64,
        buy_url_fallback=BUY_URL_FALLBACK,
        entitlements=dict(FEATURES),
        log_exception=log_exception or _log,
    ), transport=transport, clock=clock)
    _configured = True


def _log(exc: BaseException, note: str = "") -> None:  # pragma: no cover - replaced at startup
    try:
        import logging

        logging.getLogger("hmz.vsp.licence").warning("%s: %s", note, type(exc).__name__)
    except Exception:
        pass


def is_configured() -> bool:
    return _configured


# ------------------------------------------------------------------ licence
def snapshot():
    return lic.status()


def activate(serial: str):
    return lic.activate(serial)


def reverify():
    return lic.reverify()


def deactivate_device():
    return lic.deactivate_this_device()


def refresh_in_background():
    return lic.start_background_refresh()


def is_pro() -> bool:
    return lic.pro_entitlement()


def summary() -> Dict[str, Any]:
    """What the licence badge and dialog need, in the app's own vocabulary."""
    snap = lic.status()
    return {
        "activated": snap.is_pro,
        "state": snap.state.value,
        "type": snap.source,
        "expires": _iso(snap.expires_at),
        "verified": _iso(snap.verified_at),
        "offline_until": _iso(snap.offline_grace_until),
        "grace_days_left": snap.grace_days_left,
        "device_limit": snap.device_limit,
        "active_devices": snap.active_devices,
        "reverify_due": snap.reverify_due,
        "error_code": snap.last_error_code,
    }


def _iso(stamp: Optional[int]) -> str:
    if not stamp:
        return ""
    import datetime

    return datetime.datetime.fromtimestamp(int(stamp), datetime.timezone.utc).date().isoformat()


def masked_stored_serial() -> str:
    """The stored serial, masked for display. The full serial is never returned to the UI."""
    return lic.stored_serial_masked()


# ------------------------------------------------------------------ entitlements
def export_access():
    return lic.feature_access("export")


def can_export() -> bool:
    return lic.feature_access("export").allowed


def remaining_exports() -> Optional[int]:
    return lic.feature_access("export").remaining


def consume_export() -> bool:
    """Call after a successful export only."""
    return lic.consume_feature("export").allowed


# ------------------------------------------------------------------ payments, catalog, updates
# Server-owned data, read on a worker thread and kept in memory for the dialogs. Nothing is written
# to disk: a stale price or support link on screen is worse than an empty one. Every UI-thread
# getter below reads this cache and never makes a request, because a dialog that opens with an 8 s
# network wait looks broken and the whole point of the worker is that the window stays alive.
_payment_cache: List[Any] = []
_support_url_cache: str = ""
_update_hours_cache: int = 0


def payment_options(include_manual: Optional[bool] = None) -> List[Any]:
    """Refresh from the server (blocking: worker thread only) and update the in-memory cache."""
    global _payment_cache
    options = list(lic.purchase_options(include_manual=include_manual))   # one request
    if options:
        _payment_cache = options
    return options


def cached_payment_options(include_manual: Optional[bool] = None) -> List[Any]:
    """The last server answer, without a request. Safe on the UI thread."""
    if include_manual is None:
        return list(_payment_cache)
    if include_manual:
        return [o for o in _payment_cache if getattr(o, "kind", "") == "manual"]
    return [o for o in _payment_cache if getattr(o, "kind", "") != "manual"]


def refresh_support_url() -> str:
    """Read the support URL from the server (worker thread only) and remember it."""
    global _support_url_cache
    url = lic.support_url()
    if url:
        _support_url_cache = url
    return url


def support_url() -> str:
    """The support URL for a button, without a request. Falls back to the buy page."""
    return _support_url_cache or BUY_URL_FALLBACK


def refresh_update_interval(default: int = 6) -> int:
    """Read the update check interval from the server (worker thread only) and remember it."""
    global _update_hours_cache
    hours = lic.check_interval_hours(default)
    if hours:
        _update_hours_cache = int(hours)
    return _update_hours_cache or int(default)


def update_check_hours(default: int = 6) -> int:
    """The server's interval, or the given default until the worker has read it."""
    return _update_hours_cache or int(default)


def check_updates(channel: str = "stable"):
    return lic.check_updates(channel)


def update_message_key(state: str) -> str:
    return {
        "store_managed": "update_store_managed",
        "up_to_date": "update_none",
        "available": "update_available_title",
        "error": "update_check_failed",
    }.get(state, "update_check_failed")
