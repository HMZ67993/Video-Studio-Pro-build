# -*- coding: utf-8 -*-
"""Video Studio Pro's use of the shared hmz_licensing package.

This module is the only place in the app that knows the licence server exists. It builds the
`AppProfile`, declares the feature policy, and exposes the small surface the UI calls. Nothing
here re-implements licence logic: every decision comes from `hmz_licensing`.

Policy declared for this app (data, not code - change it here and nowhere else):
  * everything        free and unlimited. There is no export counter any more: 1080p export is
                      free and unlimited, and what Pro adds is decided by video_studio_entitlements.
The Microsoft Store edition is the free edition: a packaged copy is the same free edition as a
portable one, and Pro unlocks with a key bought outside the Store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import hmz_licensing as lic
from hmz_licensing import UNLIMITED, AppProfile, Entitlement

from video_studio_i18n import APP_VERSION

PRODUCT_CODE = "VSP"
APP_NAME = "HMZ Video Studio Pro"
API_BASE = "https://hmz-license-server.hmz-bytes.workers.dev"

# One key for the whole suite: /api/v1/public-key carries no product in the path and returns the
# same value for every app. Pinned here so a compromised DNS or proxy cannot swap the trust root.
LICENSE_PUBLIC_KEY_B64 = "JUd8DgJ3XYMIaOn+cZbGv8RbP7l6uff2v8guyrjEJ48="
ENTITLEMENT_PUBLIC_KEY_B64 = ""  # build-stamped trust root; empty means refuse signed documents
UPDATE_PUBLIC_KEY_B64 = "JUd8DgJ3XYMIaOn+cZbGv8RbP7l6uff2v8guyrjEJ48="
PREVIEW_API_BASE = "https://hmz-license-server-preview.hmz-bytes.workers.dev"
PRODUCTION_API_BASE = API_BASE
BUY_URL_FALLBACK = "https://hmzbytes.gumroad.com"

FEATURES = {
    # Export is not capped any more. The five-export trial was replaced on 19 December 2026 by a
    # real free/Pro split: export at 1080p is free and unlimited, and 4K, NVENC and the rest are
    # Pro gates that live in video_studio_entitlements, not counters in the licence state.
    "export": Entitlement(UNLIMITED),
    "edit": Entitlement(UNLIMITED),
    "preview": Entitlement(UNLIMITED),
}

_configured = False
_data_dir: Optional[Path] = None


def _build_info():
    try:
        import video_studio_build_info as info
        return info
    except Exception:
        return None


def _key_problem(value: str) -> bool:
    import base64
    import binascii
    try:
        return len(base64.b64decode(value, validate=True)) != 32
    except (binascii.Error, ValueError, TypeError):
        return True


def _runtime_settings() -> Dict[str, str]:
    info = _build_info()
    if info is None:
        # Never infer Production when build-time trust metadata is absent. Running source from
        # a Preview checkout must not silently contact the live licensing service. Generate this
        # file with tools/stamp_release.py for the intended channel before starting the app.
        raise RuntimeError(
            "Build channel metadata is missing; stamp video_studio_build_info.py before startup"
        )
    channel = str(getattr(info, "RELEASE_CHANNEL", "") or "")
    entitlement_channel = str(getattr(info, "ENTITLEMENT_KEY_CHANNEL", "") or "")
    license_channel = str(getattr(info, "LICENSE_KEY_CHANNEL", "") or entitlement_channel)
    api_base = str(getattr(info, "API_BASE", "") or "").rstrip("/")
    license_key = str(getattr(info, "LICENSE_PUBLIC_KEY_B64", "") or "")
    entitlement_key = str(getattr(info, "ENTITLEMENT_PUBLIC_KEY_B64", "") or "")
    update_key = str(getattr(info, "UPDATE_PUBLIC_KEY_B64", "") or "")
    if channel == "preview":
        if (api_base != PREVIEW_API_BASE or entitlement_channel != "preview"
                or license_channel != "preview" or _key_problem(license_key)
                or _key_problem(entitlement_key) or license_key != entitlement_key):
            raise RuntimeError("Preview build configuration is incomplete or mixes trust channels")
        return {"channel": channel, "api_base": api_base, "license_key": license_key,
                "entitlement_key": entitlement_key, "update_key": update_key}
    if channel == "production":
        if api_base and api_base != PRODUCTION_API_BASE:
            raise RuntimeError("Production build cannot use a non-production API origin")
        if entitlement_channel and entitlement_channel != "production":
            raise RuntimeError("Production build cannot trust a Preview entitlement key")
        if license_channel and license_channel != "production":
            raise RuntimeError("Production build cannot trust a Preview license key")
        if license_key and license_key != LICENSE_PUBLIC_KEY_B64:
            raise RuntimeError("Production license key differs from its pinned trust root")
        if entitlement_key and entitlement_key != LICENSE_PUBLIC_KEY_B64:
            raise RuntimeError("Production entitlement key differs from its pinned trust root")
        return {"channel": channel, "api_base": PRODUCTION_API_BASE,
                "license_key": LICENSE_PUBLIC_KEY_B64,
                "entitlement_key": entitlement_key if not _key_problem(entitlement_key) else "",
                "update_key": update_key if not _key_problem(update_key) else UPDATE_PUBLIC_KEY_B64}
    raise RuntimeError("Build channel is missing or unknown; refusing to choose a license server")


def server_api_base() -> str:
    """Return the API origin selected by this build's pinned trust channel."""
    return _runtime_settings()["api_base"]


def configure(data_dir: Path, log_exception=None, transport=None, clock=None) -> None:
    """Bind the selected trust channel before any licence call; Preview storage is isolated."""
    global _configured, _data_dir
    settings = _runtime_settings()
    storage_root = Path(data_dir)
    if settings["channel"] == "preview":
        storage_root = storage_root / "preview"
    storage_root.mkdir(parents=True, exist_ok=True)
    _data_dir = storage_root
    lic.configure(AppProfile(
        product_code=PRODUCT_CODE, app_name=APP_NAME, app_version=APP_VERSION,
        data_dir=str(storage_root / "licence"), api_base=settings["api_base"],
        license_public_key_b64=settings["license_key"],
        update_public_key_b64=settings["update_key"], buy_url_fallback=BUY_URL_FALLBACK,
        entitlements=dict(FEATURES), log_exception=log_exception or _log,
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


def data_dir() -> Optional[Path]:
    return _data_dir


def license_id() -> str:
    try:
        snapshot = lic.status()
        return str(snapshot.license_id or "") if snapshot.is_pro else ""
    except Exception:
        return ""


def device_id() -> str:
    try:
        return str(lic.device_id() or "")
    except Exception:
        return ""


def entitlement_public_key() -> str:
    try:
        return _runtime_settings()["entitlement_key"]
    except Exception:
        return ""


def refresh_feature_entitlements(timeout: float = 45.0) -> str:
    """Fetch and verify the signed per-device feature map from the selected channel."""
    import time
    from hmz_licensing import license as license_core
    from hmz_licensing.http import TransportError
    from video_studio_entitlements import accept_document
    try:
        profile = license_core._p()
        body = license_core.feature_entitlement_request_body()
        response = license_core._t().request(
            "POST", profile.origin + "/api/v1/features/entitlements", body, timeout)
        if response.status >= 400 or not isinstance(response.body, dict) or response.body.get("ok") is not True:
            return str((response.body or {}).get("code") or f"http_{response.status}")
        evaluation = accept_document(response.body, public_key_b64=entitlement_public_key(),
                                     now=int(time.time()))
        return evaluation.state.value
    except TransportError as exc:
        return exc.code
    except Exception as exc:
        _log(exc, "feature entitlement refresh")
        return "refresh_error"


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
    # Replace the previous list only after a successful config read. An empty list can be a
    # deliberate server decision (all purchase options unpublished), not a reason to keep stale ones.
    if lic.payment_fetch_status().get("ok"):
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
