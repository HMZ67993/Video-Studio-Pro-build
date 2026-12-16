# -*- coding: utf-8 -*-
"""HMZ universal licensing — the one file each app writes.

Everything that describes policy (endpoints, device limit, offline grace, prices, payment
details, checkout URLs) is read from the server's per-product config document. The only
constants an app carries are its own identity, its origin, and two public verification keys.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

DEFAULT_API_BASE = "https://hmz-license-server.hmz-bytes.workers.dev"

UNLIMITED = "unlimited"
CAPPED = "capped"
LOCKED = "locked"


@dataclass(frozen=True)
class Entitlement:
    """One feature's policy for one app.

    kind: UNLIMITED (free, always), CAPPED (free up to `cap` uses, then Pro), LOCKED (Pro only).
    The module never decides what a feature *is*; it only answers whether this app's policy
    allows it right now, and keeps the counter for capped ones.
    """

    kind: str
    cap: int = 0

    def __post_init__(self) -> None:
        if self.kind not in (UNLIMITED, CAPPED, LOCKED):
            raise ValueError(f"unknown entitlement kind {self.kind!r}")
        if self.kind == CAPPED and self.cap <= 0:
            raise ValueError("a capped entitlement needs a positive cap")


def _null_logger(exc: BaseException, note: str = "") -> None:  # pragma: no cover - default only
    logging.getLogger("hmz_licensing").debug("%s: %s", note, exc)


@dataclass(frozen=True)
class AppProfile:
    """The single per-app configuration object.

    product_code          the server's code for this product, e.g. "VSP"
    app_name              human name, used in user agent and messages
    app_version           semver string sent as `app_version`
    data_dir              where this app keeps its licence state
    api_base              the HMZ origin; every request is pinned to it
    license_public_key_b64  Ed25519 public key that signs licence grants
    update_public_key_b64   Ed25519 public key that signs update manifests
    buy_url_fallback      used only when the config document cannot be read
    log_exception         the app's crash logger: (exc, note) -> None
    user_agent            optional; derived from app_name/app_version when empty
    device_id             optional override for tests; leave empty in the app
    """

    product_code: str
    app_name: str
    app_version: str
    data_dir: str
    api_base: str = DEFAULT_API_BASE
    license_public_key_b64: str = ""
    update_public_key_b64: str = ""
    buy_url_fallback: str = ""
    log_exception: Callable[[BaseException, str], Any] = field(default=_null_logger)
    user_agent: str = ""
    device_id: str = ""
    # Feature name -> Entitlement. Data, not code: changing a cap is one edit per app.
    entitlements: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.product_code or not self.product_code.isalnum():
            raise ValueError("AppProfile.product_code must be a non-empty alphanumeric code")
        if not self.app_name or not self.app_version or not self.data_dir:
            raise ValueError("AppProfile needs app_name, app_version and data_dir")
        if not self.api_base.lower().startswith("https://"):
            raise ValueError("AppProfile.api_base must be https")
        if not self.user_agent:
            slug = "".join(ch for ch in self.app_name if ch.isalnum() or ch in "-_")
            object.__setattr__(self, "user_agent", f"HMZ-{slug}/{self.app_version}")

    @property
    def origin(self) -> str:
        """Scheme + host, used to refuse any response or redirect that leaves the origin."""
        from urllib.parse import urlsplit

        parts = urlsplit(self.api_base)
        return f"{parts.scheme}://{parts.netloc}"
