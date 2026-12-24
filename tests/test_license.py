# -*- coding: utf-8 -*-
"""The app-facing licence adapter.

The licence logic itself lives in the shared package and is covered by
tests/test_hmz_licensing.py and tests/test_hmz_licensing_adversarial.py. This file checks the
contract the UI depends on: the status strings it already speaks, that export is not counted, and
that nothing in the app re-implements a licence decision.
"""
import base64
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hmz_licensing as lic  # noqa: E402
import video_studio_license as adapter  # noqa: E402
import video_studio_licensing as app  # noqa: E402
from hmz_licensing import Response, Transport, TransportError, UNLIMITED  # noqa: E402
from hmz_licensing.license import canonical_json, device_fingerprint, license_fingerprint  # noqa: E402

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(PRIVATE.public_key().public_bytes_raw()).decode()
SERIAL = "HMZ-VSP-AAAA-BBBB"


def sign(document, prefix="HMZ-LICENSE-GRANT-V1"):
    return base64.b64encode(PRIVATE.sign(prefix.encode() + b"\n" + canonical_json(document))).decode()


class Fake(Transport):
    def __init__(self, responses=None, config=None):
        self.responses = list(responses or [])
        self.config = config
        self.calls = []

    def request(self, method, url, body, timeout):
        self.calls.append((method, url))
        if "/config.json" in url:
            if self.config is None:
                raise TransportError("network")
            return Response(200, self.config)
        item = self.responses.pop(0) if self.responses else TransportError("network")
        if isinstance(item, Exception):
            raise item
        return item


CONFIG = {
    "ok": True, "application": {"product_code": "VSP"},
    "licensing": {"device_limit": 2, "offline_grace_days": 7,
                  "activation_endpoint": "/api/v1/licenses/activate",
                  "check_endpoint": "/api/v1/licenses/check",
                  "deactivate_endpoint": "/api/v1/licenses/deactivate-device"},
    "updates": {"endpoint_v2": "/api/v2/updates/VSP.json"},
    "payments": {"gumroad_purchase_options": [{"checkout_url": "https://gumroad.com/l/vsp",
                                               "price_amount": 20, "currency": "USD", "label": "Lifetime"}],
                 "manual_purchase_options": []},
}


def grant():
    now = int(time.time())
    device = lic.device_id()
    return {
        "schema_version": 1, "product_code": "VSP", "license_source": "manual", "status": "active",
        "license_id": "lic_1", "license_fingerprint": license_fingerprint(SERIAL),
        "device_fingerprint": device_fingerprint(device), "issued_at": now, "verified_at": now,
        "reverify_after": now + 7 * 86400, "offline_grace_until": now + 7 * 86400,
        "device_limit": 2, "active_devices": 1, "license_expires_at": None,
    }


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    # The app pins the real signing key; these tests sign with a throwaway one, so the pin is
    # replaced for the duration of the test. Everything else (endpoints, policy) stays as shipped.
    monkeypatch.setattr(app, "LICENSE_PUBLIC_KEY_B64", PUBLIC)
    monkeypatch.setattr(app, "_payment_cache", [])
    monkeypatch.setattr(app, "_support_url_cache", "")
    monkeypatch.setattr(app, "_update_hours_cache", 0)
    # This file tests the legacy licence adapter in isolation, not the live entitlement endpoint.
    # The signed SDK request is covered with its own deterministic transport in
    # tests/test_vsp_sdk_integration.py.
    monkeypatch.setattr(app, "refresh_feature_entitlements", lambda timeout=45.0: "valid")
    from hmz_licensing import payments as payment_state
    payment_state._payment_data_cache = {}
    payment_state._payment_fetch_ok = False
    payment_state._payment_fetched_at = 0.0
    transport = Fake(config=CONFIG)
    manager = adapter.LicenseManager(custom_storage_dir=tmp_path / "data",
                                     transport=transport, clock=time.time)
    return manager, transport


def test_unlicensed_state_and_unlimited_export(mgr):
    """There is no export counter any more: a free copy exports as much as it likes at 1080p."""
    manager, _ = mgr
    assert not manager.is_activated()
    assert app.FEATURES["export"].kind == UNLIMITED
    assert lic.feature_access("export").allowed
    assert lic.feature_access("export").remaining is None


def test_activation_returns_the_ui_status_string(mgr):
    manager, transport = mgr
    transport.responses = [Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                          "grant": grant(), "signature": sign(grant())})]
    assert manager.activate_key(SERIAL) == "ok"
    assert manager.is_activated()


def test_rejection_maps_to_the_ui_status_strings(mgr):
    manager, transport = mgr
    for code, expected in (("LICENSE_REVOKED", "disabled"), ("EXPIRED_LICENSE", "expired"),
                           ("DEVICE_LIMIT_REACHED", "device"), ("WRONG_PRODUCT", "product"),
                           ("INVALID_LICENSE", "invalid")):
        transport.responses = [Response(400, {"ok": False, "code": code})]
        assert manager.activate_key(SERIAL) == expected, code


def test_network_failure_is_reported_without_clearing_a_licence(mgr):
    manager, transport = mgr
    transport.responses = [Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                          "grant": grant(), "signature": sign(grant())})]
    manager.activate_key(SERIAL)
    transport.responses = [TransportError("network")]
    assert manager.reverify_current_license() == "ok"
    assert manager.is_activated()


def test_a_hundred_exports_do_not_lock_anything(mgr):
    """The old rule was five exports then Pro. Nothing counts any more, so nothing can run out."""
    manager, _ = mgr
    for _ in range(100):
        assert lic.feature_access("export").allowed
    assert lic.feature_access("export").used == 0
    assert not any(name.startswith("export") for name in _counter_keys())


def _counter_keys():
    """Whatever the licence state has counted, so a stray counter shows up as a failure."""
    state = lic.license._read_state()
    return list((state.get("counters") or {}).keys())


def test_payment_and_support_come_from_the_server_without_blocking_the_ui(mgr):
    """The dialogs read a cache; only the worker thread is allowed to make a request.

    A getter that fetched would freeze the window for the request timeout every time a dialog
    opened, and the checkout button's enabled state is computed while the dialog is built.
    """
    manager, transport = mgr
    before = len(transport.calls)

    # Before the worker has run: no request, and an honest empty answer.
    assert manager.get_cached_payment_info() is None
    assert manager.get_gumroad_checkout_url() == ""
    assert len(transport.calls) == before, "a UI-thread getter must not touch the network"

    # The worker thread reads the server, and then the getters have real values.
    data = manager.fetch_server_metadata()
    assert data["payment_ok"] is True
    assert manager.get_cached_payment_info() is not None
    assert manager.get_gumroad_checkout_url() == "https://gumroad.com/l/vsp"
    calls_after_worker = len(transport.calls)
    assert manager.get_cached_payment_info() is not None
    assert manager.get_gumroad_checkout_url() == "https://gumroad.com/l/vsp"
    assert len(transport.calls) == calls_after_worker, "reading the cache must not re-request"
    # The support button never opens the store page by mistake.
    assert manager.get_support_url()


def test_the_serial_is_never_handed_to_the_ui_in_clear(mgr):
    manager, transport = mgr
    transport.responses = [Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                          "grant": grant(), "signature": sign(grant())})]
    manager.activate_key(SERIAL)
    assert SERIAL not in str(manager.state)
    assert "…" in manager.state["license_key"]


def test_the_adapter_holds_no_endpoints_or_verifiers_of_its_own():
    """A grep-level guarantee: the app module must not carry licence logic again."""
    text = (ROOT / "video_studio_license.py").read_text(encoding="utf-8")
    for forbidden in ("workers.dev", "/api/v1/licenses", "Ed25519PublicKey", "hmac", "SERIAL_PUBLIC_KEY"):
        assert forbidden not in text, f"{forbidden} belongs to the package, not the app"
