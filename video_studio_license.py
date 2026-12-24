# -*- coding: utf-8 -*-
"""Video Studio Pro's licence adapter.

Everything here delegates to the shared `hmz_licensing` package. This file holds no licence
logic of its own: no endpoint strings, no signature checks, no state format, no serial rules. It
exists so the UI has one stable object to talk to, and so the app can keep its own wording for
each state.

What was removed in this rewrite, deliberately: the local serial verifier and its embedded key,
the Update.json-era revocation/payment/release verifiers and their keys, the hand-rolled HMAC
state file and its mirror, and every hard-coded endpoint. A serial is now only ever validated by
the server, and a licence only ever comes from a signed grant.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import hmz_licensing as _lic
from hmz_licensing import LicenseSnapshot, LicenseState

import video_studio_licensing as app

# Displayed numbers, taken from the policy rather than repeated: the cap is the entitlement's cap.
# Kept for the About text only. The reverify schedule itself is the grant's `reverify_after`, which
# the server owns; a local constant must never decide when to call the server.
REVERIFY_DAYS = 7

# The VSP registry has 78 entries; its signed snapshot is built by multiple D1 reads.
# Keep this network call off the UI thread and never inherit the short store-metadata timeout.
FEATURE_ENTITLEMENT_MIN_TIMEOUT = 45.0

# Status strings the UI already speaks (lic_msg_* keys in the i18n table).
_STATE_STATUS = {
    LicenseState.LICENSED: "ok",
    LicenseState.OFFLINE_VALID: "ok",
    LicenseState.UNLICENSED: "invalid",
    LicenseState.LAPSED: "invalid",
    LicenseState.INVALID: "invalid",
    LicenseState.WRONG_PRODUCT: "product",
    LicenseState.DEVICE_LIMIT: "device",
    LicenseState.DEVICE_NOT_REGISTERED: "device",
    LicenseState.REVOKED: "disabled",
    LicenseState.REFUNDED: "disabled",
    LicenseState.DISPUTED: "disabled",
    LicenseState.SUBSCRIPTION_ENDED: "expired",
    LicenseState.EXPIRED: "expired",
    LicenseState.RATE_LIMITED: "rate_limited",
    LicenseState.NETWORK_ERROR: "network_error",
    LicenseState.SERVER_ERROR: "network_error",
    LicenseState.MAINTENANCE: "maintenance",
}


def status_for(snapshot: LicenseSnapshot) -> str:
    return _STATE_STATUS.get(snapshot.state, "invalid")


def _payment_display_payload() -> Dict[str, Any]:
    """Adapt the server payment document to the structure consumed by the Qt dialog.

    The Store edition hides direct/manual payment information. Other editions show it only when
    the server actually published a manual purchase option for this build.
    """
    raw = _lic.payment_data()
    manual_visible = any(
        getattr(option, "kind", "") == "manual"
        for option in app.cached_payment_options()
    )
    if not manual_visible or not isinstance(raw, dict):
        return {"payment_info": {}, "payment_methods": [], "manual_purchase_options": []}

    legacy = raw.get("legacy")
    methods = raw.get("methods")
    plans = raw.get("manual_purchase_options")
    return {
        "payment_info": legacy if isinstance(legacy, dict) else {},
        "payment_methods": methods if isinstance(methods, list) else [],
        "manual_purchase_options": plans if isinstance(plans, list) else [],
    }


class LicenseManager:
    """The object the UI holds. Same method names the app already calls, new implementation."""

    def __init__(self, custom_storage_dir: Optional[Path] = None, app_data_dir: Optional[Path] = None,
                 log_exception=None, transport=None, clock=None):
        self.custom_storage_dir = custom_storage_dir
        base = Path(app_data_dir) if app_data_dir else (
            Path(custom_storage_dir) if custom_storage_dir else Path.home() / ".hmz_video_studio")
        app.configure(base, log_exception=log_exception, transport=transport, clock=clock)

    # ---- identity ---------------------------------------------------------
    @property
    def dev_id(self) -> str:
        return _lic.device_id()

    @property
    def state(self) -> Dict[str, Any]:
        """Compatibility view for the few places that read the old dict. Read-only by intent."""
        snap = _lic.status()
        return {"license_key": app.masked_stored_serial(), "activated": snap.is_pro,
                "license_type": snap.source or "trial"}

    # ---- queries ----------------------------------------------------------
    def is_activated(self) -> bool:
        return _lic.pro_entitlement()

    def license_summary(self) -> Dict[str, Any]:
        return app.summary()

    # ---- network ----------------------------------------------------------
    def activate_key(self, raw_key: str) -> str:
        result = status_for(app.activate(raw_key))
        if result == "ok":
            app.refresh_feature_entitlements(timeout=45.0)
        return result

    def reverify_current_license(self) -> str:
        result = status_for(app.reverify())
        app.refresh_feature_entitlements(timeout=45.0)
        return result

    def deactivate_current_device(self) -> str:
        result = status_for(app.deactivate_device())
        app.refresh_feature_entitlements(timeout=45.0)
        return result

    def refresh_feature_entitlements(self, timeout: float = 45.0) -> str:
        """Refresh the signed Free/Pro feature document independently of store metadata."""
        return app.refresh_feature_entitlements(timeout=timeout)

    def feature_entitlement_diagnostics(self) -> Dict[str, Any]:
        """Safe diagnostics; never includes a serial, device ID or licence UUID."""
        return app.feature_entitlement_diagnostics()

    # ---- server-owned data ------------------------------------------------
    def fetch_server_metadata(self, timeout: float = 45.0) -> Dict[str, Any]:
        """Payment options, the support link and the update check, for a worker thread.

        One request per thing, and each failure is reported rather than raised: the dialog has a
        loading state and must be able to leave it with a reason.
        """
        try:
            requested_timeout = float(timeout)
        except (TypeError, ValueError):
            requested_timeout = FEATURE_ENTITLEMENT_MIN_TIMEOUT
        entitlement_timeout = max(FEATURE_ENTITLEMENT_MIN_TIMEOUT, min(60.0, requested_timeout))
        feature_entitlements_state = app.refresh_feature_entitlements(timeout=entitlement_timeout)
        options = app.payment_options()
        payment_fetch = _lic.payment_fetch_status()
        payment_payload = _payment_display_payload()
        app.refresh_support_url()
        app.refresh_update_interval()
        check = app.check_updates()
        return {
            "purchase_catalog": {"ok": True, "options": app.cached_payment_options()},
            **payment_payload,
            "support_url": app.support_url(),
            "payment_ok": bool(options),
            "payment_fetch_ok": bool(payment_fetch.get("ok")),
            "payment_fetched_at": float(payment_fetch.get("updated_at") or 0.0),
            "update_checked": True,
            "update_manifest": check.manifest,
            "update_state": check.state.value,
            "update_version": check.version,
            "update_error": check.error_code,
            "feature_entitlements_state": feature_entitlements_state,
        }

    def apply_server_metadata(self, data: Any) -> None:
        """Nothing is cached any more: the server is read when a dialog opens."""
        return None

    def get_cached_payment_info(self) -> Optional[Dict[str, Any]]:
        """The last server answer in the Qt dialog's expected shape; never makes a request."""
        payload = _payment_display_payload()
        # Only a successful request in this process is a fresh server answer. Persistent
        # offline fallback is handled by ManualPaymentDialog, which can label it as cached.
        # An intentionally empty server answer is still meaningful and replaces old details.
        fetch_status = _lic.payment_fetch_status()
        if not fetch_status.get("ok"):
            return None
        return {
            "ok": True,
            "server_fetched_at": float(fetch_status.get("updated_at") or 0.0),
            **payload,
        }

    def get_gumroad_checkout_url(self) -> str:
        """From the last server answer, so a button's enabled state never blocks the UI thread."""
        for option in app.cached_payment_options(include_manual=False):
            if option.kind == "gumroad" and option.checkout_url:
                return option.checkout_url
        return ""

    def update_check_hours(self, default: int = 6) -> int:
        """The interval the server publishes, so no app hardcodes its own."""
        return app.update_check_hours(default)

    def get_support_url(self) -> str:
        """The server's support link, or the buy page until the worker has read it."""
        return app.support_url()
