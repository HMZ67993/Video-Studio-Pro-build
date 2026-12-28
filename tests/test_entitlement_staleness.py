# -*- coding: utf-8 -*-
"""An expired snapshot is stale, not untrusted.

The owner's rule of 28 December 2026: once a signed snapshot has been received it stays the
authority until a refresh succeeds, expiry included. The signature is what makes it valid; the
seven-day verification is a refresh cadence the customer is told about, not a deadline after which
the app locks itself. A machine that has never held a snapshot behaves as Free.
"""
from __future__ import annotations

import base64
import hashlib
import os
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_entitlements as gates  # noqa: E402
import video_studio_licensing as licensing  # noqa: E402
from hmz_entitlements import (  # noqa: E402
    EntitlementSnapshot, HMZEntitlementsClient, JsonFileSnapshotStore, _canonical,
)

KEY = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
DEVICE = "A1B2-C3D4-E5F6-7890"
SERIAL = "VSP-AAAA-BBBB-1234"
LICENSE_ID = "5f0c4b8e-2a17-4c3f-9c2e-3f1a6d7b8e90"


def payload(features, *, expires_in=3600, plan="pro", sequence=1):
    return {
        "schema_version": 1, "product_code": "VSP", "plan_code": plan,
        "license_id": LICENSE_ID if plan == "pro" else None,
        "license_fingerprint": hashlib.sha256(SERIAL.upper().encode()).hexdigest() if plan == "pro" else None,
        "device_fingerprint": hashlib.sha256(DEVICE.encode()).hexdigest(),
        "policy_version": 1, "registry_version": 1, "sequence": sequence,
        "issued_at": (int(time.time()) - 60) if expires_in > 0 else (int(time.time()) + expires_in - 3600),
        "expires_at": int(time.time()) + expires_in,
        "features": features,
    }


def item(feature_id, enabled=True, offline_allowed=True):
    return {"feature_id": feature_id, "feature_kind": "commercial", "enabled": enabled,
            "limit_count": None, "period": "none", "scope": "device",
            "offline_allowed": offline_allowed, "source": "policy"}


def sign(body):
    message = b"HMZ-FEATURE-ENTITLEMENTS-V1\n" + _canonical(dict(body)).encode("utf-8")
    return base64.b64encode(KEY.sign(message)).decode()


def snapshot(features, **over):
    cached = over.pop("cached", False)
    body = payload(features, **over)
    return EntitlementSnapshot(body, sign(body), cached)


def client_with(store, status=500, body=b""):
    def transport(url, data, headers, timeout, limit):
        return status, body

    return HMZEntitlementsClient(
        base_url="https://example.invalid", product_code="VSP", device_id=DEVICE,
        app_version="1.1.1", public_key_b64=PUBLIC, license_key=SERIAL,
        license_type="gumroad", expected_license_id=LICENSE_ID,
        cache_store=store, transport=transport,
    )


def test_an_expired_signed_snapshot_still_grants_what_it_granted():
    snap = snapshot({"templates_library": item("templates_library", True)}, expires_in=-86400)
    assert snap.is_expired is True
    assert snap.allows("templates_library") is True, "expiry alone must not withdraw a grant"


def test_an_expired_signed_snapshot_still_denies_what_it_denied():
    snap = snapshot({"templates_library": item("templates_library", False)}, expires_in=-86400)
    assert snap.allows("templates_library") is False, "the server's word holds in both directions"


def test_a_feature_the_snapshot_does_not_name_is_not_silently_allowed():
    snap = snapshot({"export_4k": item("export_4k", True)}, expires_in=-86400)
    assert snap.allows("templates_library") is False


def test_an_expired_cache_loads_and_keeps_working(tmp_path):
    body = payload({"templates_library": item("templates_library", True)}, expires_in=-86400)
    store = JsonFileSnapshotStore(tmp_path / "snap.json")
    store.save({"entitlements": body, "signature": sign(body)})

    client = client_with(store)
    loaded = client.load_cached()
    assert loaded is not None, "an expired snapshot is still a signed one: it must load"
    assert client.allows("templates_library") is True


def test_a_refresh_failure_keeps_the_expired_cache_in_force(tmp_path):
    body = payload({"templates_library": item("templates_library", True)}, expires_in=-86400)
    store = JsonFileSnapshotStore(tmp_path / "snap.json")
    store.save({"entitlements": body, "signature": sign(body)})

    client = client_with(store, status=503, body=b"")
    snap = client.refresh()
    assert snap.is_cached is True
    assert client.allows("templates_library") is True, "a dead network must not lock a payer"


def test_a_tampered_cache_is_not_a_snapshot(tmp_path):
    body = payload({"templates_library": item("templates_library", True)}, expires_in=-86400)
    store = JsonFileSnapshotStore(tmp_path / "snap.json")
    store.save({"entitlements": dict(body, features={}), "signature": sign(body)})

    client = client_with(store)
    assert client.load_cached() is None, "an edited cache grants nothing"
    assert client.allows("templates_library") is False


def test_no_snapshot_at_all_means_free_not_a_local_licence(monkeypatch):
    """The settled rule: nothing signed has ever arrived, so every Pro gate is off."""
    monkeypatch.setattr(gates, "_sdk_feature_decision", lambda feature_id: None)
    monkeypatch.setattr(gates, "_app_dir", lambda: None)
    monkeypatch.setattr(gates, "is_pro", lambda: True)  # even a Pro local licence does not help
    for key in ("templates", "export_4k", "subtitles", "ai_tools"):
        assert gates.allowed(key) is False, key
    assert gates.feature_decision("templates") == (False, "no_snapshot")
    # a feature that is not a Pro gate stays on
    assert gates.feature_decision("export_video")[0] is True


def test_a_snapshot_decides_through_the_real_decision_path(monkeypatch, tmp_path):
    body = payload({"templates_library": item("templates_library", True),
                    "export_4k": item("export_4k", False)}, expires_in=-86400)
    store = JsonFileSnapshotStore(tmp_path / "snap.json")
    store.save({"entitlements": body, "signature": sign(body)})
    client = client_with(store)
    client.load_cached()

    # The real path: feature_decision -> _sdk_feature_decision -> the licence layer -> the client.
    monkeypatch.setattr(licensing, "feature_entitlement_allows", lambda name: client.allows(name))
    monkeypatch.setattr(gates, "_app_dir", lambda: None)
    assert gates.allowed("templates") is True, "expired, signed, and still the authority"
    assert gates.allowed("export_4k") is False, "the server closed it and it stays closed"


def test_a_snapshot_cannot_gate_a_free_feature(monkeypatch):
    """Free is decided locally, always: a snapshot that disagrees must not touch it."""
    monkeypatch.setattr(gates, "_sdk_feature_decision", lambda feature_id: (False, "sdk"))
    monkeypatch.setattr(gates, "_app_dir", lambda: None)
    assert gates.feature_decision("export_video") == (True, "free")
    assert gates.feature_decision("export_4k") == (False, "sdk")
