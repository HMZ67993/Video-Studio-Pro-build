# -*- coding: utf-8 -*-
"""Feature entitlement: what this app's policy allows right now, and the counters behind a cap.

The module enforces nothing. It answers a question ("may this feature be used, and how many
uses are left?") and, for capped features, it owns the counter so the number survives a
restart and cannot be advanced by winding the clock forward or back: the counter only ever
increases, it lives in the same protected state file as the licence, and it is mirrored.

A packaged (Microsoft Store) copy is Pro with no key, so every feature is available there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from . import license as _license
from .distribution import Distribution, detect
from .profile import CAPPED, LOCKED, UNLIMITED, Entitlement


@dataclass(frozen=True)
class FeatureAccess:
    feature: str
    allowed: bool
    remaining: Optional[int]     # None means unlimited
    used: int
    cap: Optional[int]
    reason: str                  # "pro" | "free" | "cap_reached" | "locked" | "undeclared" | "store"


def _policy(feature: str) -> Optional[Entitlement]:
    profile = _license._p()
    value = profile.entitlements.get(feature)
    return value if isinstance(value, Entitlement) else None


def _counters() -> Dict[str, int]:
    state = _license._read_state()
    raw = state.get("counters")
    if not isinstance(raw, dict):
        return {}
    return {str(k): int(v) for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def _save_counters(counters: Dict[str, int]) -> None:
    with _license._lock:
        state = _license._read_state()
        state["counters"] = dict(counters)
        _license._write_state(state)


def access(feature: str, snapshot: Optional[_license.LicenseSnapshot] = None,
           distribution=None) -> FeatureAccess:
    """Whether `feature` may be used now, and how many uses are left."""
    dist = distribution if distribution is not None else detect()
    is_store = dist is Distribution.STORE or dist == "store"
    snap = snapshot if snapshot is not None else _license.status()
    policy = _policy(feature)
    used = _counters().get(feature, 0)
    if policy is None:
        # Undeclared features fail closed and are reported, not silently allowed.
        return FeatureAccess(feature, False, 0, used, None, "undeclared")
    if is_store or snap.is_pro:
        return FeatureAccess(feature, True, None, used,
                             policy.cap if policy.kind == CAPPED else None,
                             "store" if is_store else "pro")
    if policy.kind == UNLIMITED:
        return FeatureAccess(feature, True, None, used, None, "free")
    if policy.kind == CAPPED:
        remaining = max(0, policy.cap - used)
        return FeatureAccess(feature, remaining > 0, remaining, used, policy.cap,
                             "free" if remaining > 0 else "cap_reached")
    return FeatureAccess(feature, False, 0, used, None, "locked")


def consume(feature: str, snapshot: Optional[_license.LicenseSnapshot] = None,
            distribution=None) -> FeatureAccess:
    """Record one use of `feature` if the policy allows it, and return the resulting access.

    Call this *after* the action succeeded, so a failed or cancelled attempt is not counted.
    The returned access describes the use that was just granted (so `allowed` is True and
    `remaining` is what is left afterwards). A capped counter is only advanced for capped
    features in the free state; Pro and Store use do not burn the free allowance.
    """
    current = access(feature, snapshot, distribution)
    if not current.allowed or current.reason != "free" or current.cap is None:
        # Locked, cap reached, unlimited, Pro or Store: nothing to count.
        return current
    counters = _counters()
    counters[feature] = counters.get(feature, 0) + 1
    _save_counters(counters)
    after = access(feature, snapshot, distribution)
    return FeatureAccess(after.feature, True, after.remaining, after.used, after.cap,
                         after.reason if after.reason != "cap_reached" else "free")


def reset_counters() -> None:
    """Test/support helper. Never called by an app in normal use."""
    _save_counters({})
