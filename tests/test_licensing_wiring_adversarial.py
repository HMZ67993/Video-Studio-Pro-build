# -*- coding: utf-8 -*-
"""Pass two: try to break the licence wiring the way production would.

Each test names the failure it is looking for. The licence logic lives in hmz_licensing and is
covered by its own suite; this file is about the app's adapter, its caches and its failure paths.
"""
import base64
import json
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
from hmz_licensing import Response, Transport, TransportError  # noqa: E402
from hmz_licensing.distribution import Distribution  # noqa: E402

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(PRIVATE.public_key().public_bytes_raw()).decode()

CONFIG = {
    "ok": True,
    "application": {"product_code": "VSP"},
    "licensing": {"device_limit": 2, "offline_grace_days": 7},
    "updates": {"endpoint_v2": "/api/v2/updates/VSP.json"},
    "client": {"check_interval_hours": 24},
    "payments": {"gumroad_purchase_options": [{"checkout_url": "https://gumroad.com/l/vsp",
                                               "price_amount": 20, "currency": "USD"}],
                 "manual_purchase_options": []},
}


class Dead(Transport):
    """Every request fails the way a flaky connection fails."""

    def __init__(self, config=CONFIG):
        self.config = config
        self.calls = []

    def request(self, method, url, body, timeout):
        self.calls.append((method, url))
        if "/config.json" in url and self.config is not None:
            return Response(200, self.config)
        raise TransportError("network")


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "LICENSE_PUBLIC_KEY_B64", PUBLIC)
    # The adapter keeps the last server answer in module state; start each test from empty.
    monkeypatch.setattr(app, "_payment_cache", [])
    monkeypatch.setattr(app, "_support_url_cache", "")
    monkeypatch.setattr(app, "_update_hours_cache", 0)
    from hmz_licensing import payments as payment_state
    payment_state._payment_data_cache = {}
    payment_state._payment_fetch_ok = False
    payment_state._payment_fetched_at = 0.0
    transport = Dead()
    mgr = adapter.LicenseManager(custom_storage_dir=tmp_path / "data",
                                 transport=transport, clock=time.time)
    return mgr, transport


def test_a_corrupt_state_file_does_not_stop_the_app(manager, tmp_path):
    """A truncated or scrambled state file must read as unlicensed, not raise into the UI."""
    mgr, _ = manager
    state_file = Path(mgr.custom_storage_dir) / "licence" / "license_state.bin"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_bytes(b"HMZAESGCM1" + b"\x00" * 40)

    assert mgr.is_activated() is False
    # Export is unlimited in the free edition now, so a scrambled state file cannot cost a use.
    assert mgr.is_activated() is False
    assert mgr.license_summary()["state"] in ("unlicensed", "invalid", "server_error")
    assert mgr.state.get("activated") is False


def test_no_network_means_no_crash_and_no_invented_data(manager):
    mgr, transport = manager
    transport.config = None          # nothing is reachable at all, not even the config document
    assert mgr.get_cached_payment_info() is None
    assert mgr.get_gumroad_checkout_url() == ""
    data = mgr.fetch_server_metadata()
    assert data["payment_ok"] is False
    assert mgr.get_cached_payment_info() is None
    # The support button still has somewhere to go.
    assert mgr.get_support_url().startswith("https://")
    assert mgr.update_check_hours() >= 1


def test_a_store_build_never_contacts_the_licence_server(manager, monkeypatch):
    """The Store owns the updates only. Zero requests - and no free Pro either.

    The second assertion used to say a packaged copy was Pro without a key, which gave the paid
    edition away. The Store edition is the free edition; this test now pins both halves.
    """
    mgr, transport = manager
    monkeypatch.setattr("hmz_licensing.updates.detect", lambda *a, **k: Distribution.STORE)
    before = len(transport.calls)
    check = app.check_updates()
    assert check.state.value == "store_managed"
    assert len(transport.calls) == before, "a packaged copy must not reach the licence server"
    assert lic.pro_entitlement(distribution=Distribution.STORE) is False
    # A Store copy is the free edition, and only that: no key, no Pro.
    assert mgr.is_activated() is False


def test_export_is_never_counted_and_never_runs_out(manager):
    """The five-export trial is gone: nothing about an export is counted in the licence state."""
    mgr, _ = manager
    for _ in range(50):
        assert lic.feature_access("export").allowed
    assert lic.feature_access("export").remaining is None
    assert (lic.license._read_state().get("counters") or {}) == {}


def test_activation_junk_is_one_request_and_a_plain_answer(manager):
    mgr, transport = manager
    before = len(transport.calls)
    for junk in ("", "   ", "not-a-key", "HMZ-VSP-" + "x" * 400, "\x00\x01"):
        result = mgr.activate_key(junk)
        assert isinstance(result, str) and result in (
            "ok", "invalid", "product", "device", "expired", "disabled",
            "network_error", "maintenance", "not_yet_valid")
    attempts = 5
    assert len(transport.calls) - before <= attempts + 1, "no retry storm on a dead connection"


def test_the_full_serial_never_reaches_the_ui(manager, monkeypatch):
    mgr, transport = manager
    secret = "HMZ-VSP-9F2C-4A11-8E0D-77B3"
    state_file = Path(mgr.custom_storage_dir) / "licence" / "license_state.bin"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    # Write a state that holds a serial, through the package's own sealing path.
    lic.license._write_state({"serial": secret, "device_id": lic.device_id(), "product_code": "VSP"})
    summary_text = json.dumps(mgr.license_summary(), ensure_ascii=False, default=str)
    state_text = json.dumps(mgr.state, ensure_ascii=False, default=str)
    for blob in (summary_text, state_text):
        assert secret not in blob
        assert "…" in blob or blob.count("HMZ") == 0
    # The file on disk does not carry it in clear either.
    assert secret.encode() not in state_file.read_bytes()
