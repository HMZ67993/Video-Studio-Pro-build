# -*- coding: utf-8 -*-
"""Tests for the shared hmz_licensing package (no network: a fake transport stands in)."""
import base64
import json
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hmz_licensing import (  # noqa: E402
    AppProfile, Entitlement, LicenseState, Transport, TransportError, UpdateState,
    activate, check_updates, configure, consume_feature, feature_access, pro_entitlement,
    reverify, status, deactivate_this_device,
)
from hmz_licensing import license as lic  # noqa: E402
from hmz_licensing.distribution import Distribution  # noqa: E402
from hmz_licensing.http import Response  # noqa: E402

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC_B64 = base64.b64encode(PRIVATE.public_key().public_bytes_raw()).decode()


def sign(document, prefix="HMZ-LICENSE-GRANT-V1"):
    message = prefix.encode() + b"\n" + lic.canonical_json(document)
    return base64.b64encode(PRIVATE.sign(message)).decode()


class FakeTransport(Transport):
    def __init__(self, responses=None, config=None):
        self.responses = list(responses or [])
        self.config = config
        self.calls = []

    def request(self, method, url, body, timeout):
        self.calls.append((method, url, dict(body or {})))
        if "/config.json" in url:
            if self.config is None:
                raise TransportError("network")
            return Response(200, self.config)
        if not self.responses:
            raise TransportError("network")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def grant_for(serial="HMZ-VSP-AAAA-BBBB", device=None, product="VSP", now=None,
              grace_days=7, expires=None, limit=2, reverify_in=7 * 86400):
    now = int(now if now is not None else time.time())
    return {
        "schema_version": 1, "product_code": product, "license_source": "manual",
        "status": "active", "license_id": "lic_1",
        "license_fingerprint": lic.license_fingerprint(serial),
        "device_fingerprint": lic.device_fingerprint(device or "1A2B-3C4D-5E6F-7A8B"),
        "issued_at": now, "verified_at": now, "reverify_after": now + reverify_in,
        "offline_grace_until": now + grace_days * 86400, "device_limit": limit, "active_devices": 1,
        "license_expires_at": expires,
    }


def grant_response(grant, signature=None):
    return Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                          "grant": grant, "signature": signature if signature is not None else sign(grant)})


CONFIG = {
    "ok": True,
    "application": {"product_code": "VSP", "name": "Video Studio Pro"},
    "licensing": {"device_limit": 2, "offline_grace_days": 7,
                  "activation_endpoint": "/api/v1/licenses/activate",
                  "check_endpoint": "/api/v1/licenses/check",
                  "deactivate_endpoint": "/api/v1/licenses/deactivate-device"},
    "updates": {"channel": "stable", "endpoint_v2": "/api/v2/updates/VSP.json", "manifest_schema_version": 2},
    "client": {"check_interval_hours": 24},
    "payments": {"payment_info_endpoint": "/api/v1/payment-info/VSP.json",
                 "catalog_endpoint": "/api/v1/purchase-catalog/VSP.json",
                 "gumroad_purchase_options": [{"checkout_url": "https://gumroad.com/x", "price_amount": 20, "currency": "USD", "label": "Lifetime"}],
                 "manual_purchase_options": [{"display_name": "InstaPay", "price_amount": 500, "currency": "EGP",
                                              "payment_methods": [{"display_name": "InstaPay", "account_identifier": "hmz@instapay"}]}]},
}


@pytest.fixture
def env(tmp_path):
    def make(version="1.0", clock=None, entitlements=None, legacy=None, counter_map=None):
        transport = FakeTransport(config=CONFIG)
        profile = AppProfile(
            product_code="VSP", app_name="Video Studio Pro", app_version=version,
            data_dir=str(tmp_path / "app"), license_public_key_b64=PUBLIC_B64,
            update_public_key_b64=PUBLIC_B64, device_id="1A2B-3C4D-5E6F-7A8B",
            entitlements=entitlements or {"export": Entitlement("capped", 5), "preview": Entitlement("unlimited")},
        )
        configure(profile, transport=transport, clock=clock)
        return transport
    return make


def test_unlicensed_with_no_state(env):
    env()
    snap = status()
    assert snap.state is LicenseState.UNLICENSED and not snap.is_pro


def test_activate_valid_grant(env):
    transport = env()
    transport.responses = [grant_response(grant_for())]
    snap = activate("HMZ-VSP-AAAA-BBBB")
    assert snap.state is LicenseState.LICENSED and snap.is_pro
    assert snap.source == "manual" and snap.device_limit == 2
    assert transport.calls[-1][1].endswith("/api/v1/licenses/activate")
    assert transport.calls[-1][2]["license_type"] == "manual"


def test_tampered_grant_is_rejected(env):
    transport = env()
    grant = grant_for()
    transport.responses = [grant_response(grant, signature=sign({**grant, "device_limit": 99}))]
    snap = activate("HMZ-VSP-AAAA-BBBB")
    assert snap.state is LicenseState.INVALID and not snap.is_pro


def test_other_product_grant_is_rejected(env):
    transport = env()
    transport.responses = [grant_response(grant_for(product="OMNI"))]
    assert not activate("HMZ-VSP-AAAA-BBBB").is_pro


def test_other_device_grant_is_rejected(env):
    transport = env()
    transport.responses = [grant_response(grant_for(device="9999-9999-9999-9999"))]
    assert not activate("HMZ-VSP-AAAA-BBBB").is_pro


def test_network_failure_keeps_the_grant(env):
    transport = env()
    transport.responses = [grant_response(grant_for(reverify_in=-60))]   # a check is already due
    assert activate("HMZ-VSP-AAAA-BBBB").is_pro
    transport.responses = [TransportError("network")]
    snap = reverify()
    assert snap.state is LicenseState.OFFLINE_VALID and snap.is_pro


def test_revocation_clears_the_grant(env):
    transport = env()
    transport.responses = [grant_response(grant_for(reverify_in=-60))]
    activate("HMZ-VSP-AAAA-BBBB")
    transport.responses = [Response(403, {"ok": False, "code": "LICENSE_REVOKED"})]
    snap = reverify()
    assert snap.state is LicenseState.REVOKED and not snap.is_pro
    assert status().state is LicenseState.REVOKED


def test_rate_limit_keeps_the_grant_and_silences_the_client(env):
    transport = env()
    transport.responses = [grant_response(grant_for(reverify_in=-60))]
    activate("HMZ-VSP-AAAA-BBBB")
    transport.responses = [Response(429, {"ok": False, "code": "RATE_LIMITED"})]
    assert reverify().is_pro
    calls_before = len(transport.calls)
    reverify()                                  # inside the six-hour backoff: no request
    assert len(transport.calls) == calls_before


def test_reverify_respects_the_seven_day_policy(env):
    transport = env()
    transport.responses = [grant_response(grant_for())]
    activate("HMZ-VSP-AAAA-BBBB")
    calls_before = len(transport.calls)
    assert not reverify().needs_server
    assert len(transport.calls) == calls_before, "no request while the policy says nothing is due"


def test_grace_expiry_turns_lapsed(env):
    now = int(time.time())
    transport = env(clock=lambda: now)
    transport.responses = [grant_response(grant_for(now=now - 10 * 86400, grace_days=7))]
    activate("HMZ-VSP-AAAA-BBBB")
    assert status().state is LicenseState.LAPSED


def test_clock_rollback_does_not_refill_grace(env):
    now = [int(time.time())]
    transport = env(clock=lambda: now[0])
    transport.responses = [grant_response(grant_for(now=now[0], grace_days=7))]
    activate("HMZ-VSP-AAAA-BBBB")
    assert status().is_pro
    now[0] += 8 * 86400                       # past the grace window: state written with last_seen
    assert status().state is LicenseState.LAPSED
    now[0] -= 8 * 86400                       # clock wound back
    assert status().state is LicenseState.LAPSED, "a backwards clock must not revive the licence"


def test_grant_survives_an_app_update(env):
    """The failure that would hurt most: a new build asking a paying customer to activate again."""
    transport = env(version="1.0")
    transport.responses = [grant_response(grant_for())]
    assert activate("HMZ-VSP-AAAA-BBBB").is_pro
    transport = env(version="2.3.1")          # same data dir, new app version
    snap = status()
    assert snap.is_pro and snap.state is LicenseState.LICENSED
    assert not transport.calls, "an updated build must not need to call the server to stay licensed"


def test_cap_counts_and_survives_restart_and_clock_change(env):
    env()
    for _ in range(5):
        assert consume_feature("export").allowed
    assert not feature_access("export").allowed
    env(clock=lambda: time.time() - 30 * 86400)   # clock wound back
    assert not feature_access("export").allowed, "a backwards clock must not refill a cap"
    env()                                          # new process, same data dir
    assert feature_access("export").remaining == 0


def test_unlimited_and_undeclared_features(env):
    env()
    assert feature_access("preview").allowed and feature_access("preview").remaining is None
    assert not feature_access("not_declared").allowed


def test_store_distribution_is_the_free_edition(env):
    """The Store edition is the free edition.

    This test used to assert the opposite - that a packaged copy was Pro with no key. That is only
    right if the app is sold outright on the Store; it is not, so a Store copy has to behave exactly
    like a portable copy: the free allowance, and Pro only through a key bought outside the Store.
    """
    env()
    assert pro_entitlement(distribution=Distribution.STORE) is False
    assert pro_entitlement(distribution=Distribution.PORTABLE) is False
    assert pro_entitlement(distribution=Distribution.STORE) == pro_entitlement(distribution=Distribution.PORTABLE)
    # Same allowance as the portable copy, and it runs out the same way.
    store = feature_access("export", distribution=Distribution.STORE)
    portable = feature_access("export", distribution=Distribution.PORTABLE)
    assert store.allowed and portable.allowed
    assert store.remaining == portable.remaining and store.cap == portable.cap
    assert store.reason == "free"
    for _ in range(store.cap or 0):
        assert consume_feature("export", distribution=Distribution.STORE).allowed
    assert not feature_access("export", distribution=Distribution.STORE).allowed, "a Store copy must not outlast the free allowance"
    assert feature_access("export", distribution=Distribution.STORE).reason == "cap_reached"


def test_store_copy_makes_no_update_request(env):
    transport = env()
    result = check_updates(distribution=Distribution.STORE)
    assert result.state is UpdateState.STORE_MANAGED
    assert not transport.calls


def test_update_feed_errors_are_surfaced(env):
    transport = env()
    transport.responses = [Response(400, {"ok": False, "code": "INVALID_REQUEST"})]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.ERROR and result.error_code == "INVALID_REQUEST"


def test_update_manifest_signature_is_verified(env):
    transport = env()
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.invalid/a.zip", "sha256": "a" * 64,
                "notes": {"ar": "ن", "en": "n"}}
    body = dict(manifest, update_available=True)      # update_available is inside the signed document
    transport.responses = [Response(200, dict(body, signature="AAAA", signature_algorithm="Ed25519"))]
    assert check_updates(distribution=Distribution.PORTABLE).state is UpdateState.ERROR
    transport.responses = [Response(200, dict(body, signature=sign(body, "HMZ-UPDATE-MANIFEST-V2"),
                                             signature_algorithm="Ed25519"))]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.AVAILABLE and result.version == "9.9.9"


def test_maintenance_object_shape_does_not_block_a_healthy_server(env):
    """The live server sends maintenance as an object, not a bool.

    {"enabled": false, ...} is a truthy dict, so bool(document["maintenance"]) reported MAINTENANCE
    and activate() returned before making any request. A customer would see "paused" on a healthy
    server. Both shapes must be understood, and a missing field means no maintenance.
    """
    from hmz_licensing import appconfig

    off = {"ok": True, "maintenance": {"enabled": False, "message": {"ar": "", "en": ""}}}
    on = {"ok": True, "maintenance": {"enabled": True, "message": {"ar": "صيانة", "en": "Maintenance"}}}
    parsed_off = appconfig.parse(off, expected_product="VSP", origin="https://example.test")
    parsed_on = appconfig.parse(on, expected_product="VSP", origin="https://example.test")
    assert parsed_off.maintenance is False
    assert parsed_on.maintenance is True
    assert parsed_on.maintenance_message == {"ar": "صيانة", "en": "Maintenance"}
    # The older bool shape, and a missing field, keep working.
    assert appconfig.parse({"ok": True, "maintenance": True}, "VSP", "https://example.test").maintenance is True
    assert appconfig.parse({"ok": True, "maintenance": False}, "VSP", "https://example.test").maintenance is False
    assert appconfig.parse({"ok": True}, "VSP", "https://example.test").maintenance is False
    # Nothing but a literal boolean true means maintenance. A value nobody would send must not
    # declare an outage: that is the same class of bug as the truthy dict, one level down.
    for odd in ("yes please", "true", "false", 1, 0, [], ["maintenance"], None, {}, 3.5):
        assert appconfig.parse({"ok": True, "maintenance": odd}, "VSP", "https://example.test").maintenance is False, odd
    assert appconfig.parse({"ok": True, "maintenance": {}}, "VSP", "https://example.test").maintenance is False
    assert appconfig.parse({"ok": True, "maintenance": {"enabled": "true"}}, "VSP", "https://example.test").maintenance is False
    assert appconfig.parse({"ok": True, "maintenance": {"enabled": 1}}, "VSP", "https://example.test").maintenance is False

    # End to end: with the live object shape and enabled false, activation reaches the server.
    transport = env()
    transport.config = dict(CONFIG, maintenance={"enabled": False, "message": {"ar": "", "en": ""}})
    transport.responses = [Response(400, {"ok": False, "error_code": "INVALID_LICENSE"})]
    result = activate("HMZ-VSP-AAAA-BBBB")
    assert result.state is not LicenseState.MAINTENANCE, "a healthy server must never report maintenance"
    # It got as far as the server: a request was actually made and answered.
    assert any("/api/v1/licenses/activate" in call[1] for call in transport.calls)
    # And when the server really is in maintenance, the answer is still MAINTENANCE.
    transport.config = dict(CONFIG, maintenance={"enabled": True, "message": {"en": "Maintenance"}})
    assert activate("HMZ-VSP-AAAA-BBBB").state is LicenseState.MAINTENANCE


def test_manifest_prefix_comes_from_schema_version_not_a_constant(env):
    """A document labelled schema_version 2 but signed with the V1 prefix must be refused.

    The prefix is derived from the document's own schema_version. If a future schema reuses the
    newest constant, a valid v3 manifest fails as "bad signature" - a silent, misleading failure.
    """
    transport = env()
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.invalid/a.zip", "sha256": "a" * 64}
    transport.responses = [Response(200, dict(manifest, signature=sign(manifest, "HMZ-UPDATE-MANIFEST-V1"),
                                             signature_algorithm="Ed25519"))]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.ERROR
    assert result.error_code in ("bad_signature", "manifest_schema", "signature_invalid")

    # An unknown schema version is refused before any crypto runs.
    from hmz_licensing import updates as _updates
    from hmz_licensing.update_fetch import ManifestError
    for bad in (3, 1, 0, None, "2", True):
        with pytest.raises(ManifestError):
            _updates.prefix_for(bad)
    assert _updates.prefix_for(2) == b"HMZ-UPDATE-MANIFEST-V2\n"


def test_download_url_resolver_chooses_the_url_and_verification_is_unchanged(env, tmp_path, monkeypatch):
    """The manifest's download_url may be a landing page; the server hands out a signed URL.

    The resolver only chooses where to stream from. Hash and size come from the manifest, so they
    must reach the downloader unchanged, and a resolver that fails must leave nothing on disk.
    """
    from hmz_licensing import updates as _updates
    from hmz_licensing.update_fetch import DownloadError

    env()
    calls = []

    def fake_download(url, sha256, size_bytes, dest_dir, **kw):
        calls.append({"url": url, "sha256": sha256, "size": size_bytes, "dir": str(dest_dir)})
        target = Path(dest_dir) / "a.zip"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"payload")
        return target

    monkeypatch.setattr(_updates.update_fetch, "download_verified", fake_download)
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://gumroad.com/l/vsp", "sha256": "a" * 64, "size_bytes": 7}

    # 1. No resolver: the manifest URL is used, as before.
    path = _updates.download(manifest, target_dir=str(tmp_path / "one"))
    assert calls[-1]["url"] == "https://gumroad.com/l/vsp"
    assert Path(path).read_bytes() == b"payload"

    # 2. A resolver's URL is used and the manifest's hash/size still travel with it.
    resolved = "https://s3.example.invalid/signed/artifact.zip?token=abc"
    _updates.download(manifest, target_dir=str(tmp_path / "two"),
                      download_url_resolver=lambda m: resolved)
    assert calls[-1]["url"] == resolved
    assert calls[-1]["sha256"] == "a" * 64 and calls[-1]["size"] == 7

    # 3. A resolver that raises: no download, nothing written.
    before = len(calls)

    def boom(_manifest):
        raise RuntimeError("release endpoint unavailable")

    with pytest.raises(RuntimeError):
        _updates.download(manifest, target_dir=str(tmp_path / "three"), download_url_resolver=boom)
    assert len(calls) == before
    assert not (tmp_path / "three").exists()

    # 4. A resolver that answers with nothing usable is refused, not streamed.
    for empty in ("", "   ", None, 0):
        with pytest.raises(DownloadError):
            _updates.download(manifest, target_dir=str(tmp_path / "four"),
                              download_url_resolver=lambda m, v=empty: v)
    assert len(calls) == before


def test_download_progress_reports_raw_counters_not_a_percentage(env, tmp_path, monkeypatch):
    """A caller can compute a percentage from bytes; it cannot compute bytes from a percentage."""
    from hmz_licensing import updates as _updates

    env()
    seen = []

    def fake_download(url, sha256, size_bytes, dest_dir, **kw):
        progress = kw.get("progress")
        if progress:
            progress(50, 200)
            progress(5, 0)          # no content length from the server
        target = Path(dest_dir) / "a.zip"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"payload")
        return target

    monkeypatch.setattr(_updates.update_fetch, "download_verified", fake_download)
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.invalid/a.zip", "sha256": "a" * 64}
    _updates.download(manifest, target_dir=str(tmp_path), on_progress=lambda done, total: seen.append((done, total)))

    assert seen[0] == (50, 200)
    assert seen[1] == (5, None), "an unknown total is None, never a fake 0 or 100"
    assert seen[-1] == (7, 7), "the final call reports the written size so a UI can reach 100%"
    assert _updates.percent(50, 200) == 25
    assert _updates.percent(5, None) is None


def test_download_refuses_a_page_instead_of_the_artefact(env, tmp_path, monkeypatch):
    """A published download_url has served a landing page in production.

    Without this guard the app streams HTML, then reports a checksum mismatch, which reads as a
    corrupt download rather than a broken link. The refusal must happen before a byte is written.
    """
    from hmz_licensing import updates as _updates
    from hmz_licensing.update_fetch import DownloadError

    env()

    class FakeResponse:
        def __init__(self, headers):
            self.headers = headers

    def run(headers, manifest_size=0):
        written = []

        def fake_download(url, sha256, size_bytes, dest_dir, **kw):
            kw["preflight"](FakeResponse(headers))     # raises before anything is opened
            written.append(True)
            raise AssertionError("preflight should have refused this response")

        monkeypatch.setattr(_updates.update_fetch, "download_verified", fake_download)
        manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                    "download_url": "https://example.invalid/a.zip", "sha256": "a" * 64}
        if manifest_size:
            manifest["size_bytes"] = manifest_size
        with pytest.raises(DownloadError) as caught:
            _updates.download(manifest, target_dir=str(tmp_path / "dl"))
        assert not written
        assert not (tmp_path / "dl").exists(), "nothing may be created for a refused response"
        return caught.value

    for headers in ({"Content-Type": "text/html; charset=utf-8"},
                    {"Content-Type": "application/json"},
                    {"Content-Type": "application/xhtml+xml"},
                    {"Content-Type": "application/xml"},
                    {"Content-Type": "text/plain"}):
        error = run(headers)
        assert error.reason == "not_a_file"
        assert "text" in error.detail or "json" in error.detail or "xml" in error.detail

    # A Content-Length the server itself contradicts against the signed size.
    error = run({"Content-Type": "application/octet-stream", "Content-Length": "999"}, manifest_size=7)
    assert error.reason == "not_a_file" and "999" in error.detail

    # A real artefact passes: octet-stream, or no content type at all, with a matching length.
    for headers in ({"Content-Type": "application/octet-stream", "Content-Length": "7"},
                    {"Content-Length": "7"}, {}):
        _updates._refuse_non_file(FakeResponse(headers), 7)     # must not raise


def test_update_check_interval_comes_from_the_server(env):
    """One product checks daily, another hourly. The number is the server's, not the app's."""
    from hmz_licensing import appconfig, updates as _updates

    parsed = appconfig.parse({"ok": True, "client": {"check_interval_hours": 24}}, "VSP", "https://example.test")
    assert parsed.check_interval_hours == 24
    assert appconfig.parse({"ok": True}, "VSP", "https://example.test").check_interval_hours is None
    # A value that is not a number, or is absurd, is ignored rather than obeyed. A float or a
    # numeric string is still the same number and is read.
    assert appconfig.parse({"ok": True, "client": {"check_interval_hours": "24"}}, "VSP",
                           "https://example.test").check_interval_hours == 24
    assert appconfig.parse({"ok": True, "client": {"check_interval_hours": 2.5}}, "VSP",
                           "https://example.test").check_interval_hours == 2
    for bad in (0, -3, True, None, "daily", 10 ** 9):
        got = appconfig.parse({"ok": True, "client": {"check_interval_hours": bad}}, "VSP",
                              "https://example.test").check_interval_hours
        assert got is None, bad

    transport = env()
    assert _updates.check_interval_hours(6) == 24
    transport.config = {k: v for k, v in CONFIG.items() if k != "client"}   # no client section
    assert _updates.check_interval_hours(6) == 6
    transport.config = None              # server unreachable
    assert _updates.check_interval_hours(6) == 6


def test_a_float_or_string_timestamp_does_not_cost_a_paying_customer_pro(env):
    """The server is ours; the document is not always typed.

    A float, or a numeric string after a form round-trip, used to be refused outright, which drops
    a paying customer out of Pro until the next good check. Anything readable as a number is read;
    anything that is not, or is absurd, is still refused.
    """
    transport = env()

    def activate_with(**overrides):
        grant = dict(grant_for(), **overrides)
        transport.responses = [grant_response(grant, signature=sign(grant))]
        return activate("HMZ-VSP-AAAA-BBBB").state

    base = grant_for()
    # A float grace timestamp is the same instant.
    assert activate_with(offline_grace_until=float(base["offline_grace_until"])) is LicenseState.LICENSED
    # A numeric string is what a JSON round-trip through a form produces.
    assert activate_with(offline_grace_until=str(base["offline_grace_until"])) is LicenseState.LICENSED
    assert activate_with(verified_at=str(base["verified_at"]),
                         reverify_after=str(base["reverify_after"]),
                         offline_grace_until=str(base["offline_grace_until"])) is LicenseState.LICENSED
    # Counts too.
    assert activate_with(device_limit="2", active_devices=1.0) is LicenseState.LICENSED
    # A bool is never a number: True would otherwise read as 1.
    assert activate_with(verified_at=True) is not LicenseState.LICENSED
    assert activate_with(device_limit=True) is not LicenseState.LICENSED
    # Negative and absurd values are refused, not obeyed.
    assert activate_with(offline_grace_until=-5) is not LicenseState.LICENSED
    assert activate_with(offline_grace_until=10 ** 12) is not LicenseState.LICENSED
    assert activate_with(device_limit=-1) is not LicenseState.LICENSED
    # Unreadable text is refused.
    assert activate_with(offline_grace_until="soon") is not LicenseState.LICENSED
    assert activate_with(verified_at=None) is not LicenseState.LICENSED


def test_config_numbers_are_read_not_typed(env):
    """Same exposure in the config document: a float or string interval is still an interval."""
    from hmz_licensing import appconfig

    def parse(**client):
        return appconfig.parse({"ok": True, "client": client}, "VSP", "https://example.test")

    assert parse(check_interval_hours=24).check_interval_hours == 24
    assert parse(check_interval_hours=24.0).check_interval_hours == 24
    assert parse(check_interval_hours="24").check_interval_hours == 24
    assert parse(check_interval_hours=True).check_interval_hours is None
    assert parse(check_interval_hours=-1).check_interval_hours is None
    assert parse(check_interval_hours=10 ** 9).check_interval_hours is None
    assert parse(check_interval_hours="daily").check_interval_hours is None
    assert appconfig.parse({"ok": True, "licensing": {"device_limit": "2", "offline_grace_days": 7.0}},
                           "VSP", "https://example.test").device_limit == 2
    assert appconfig.parse({"ok": True, "licensing": {"device_limit": "2", "offline_grace_days": 7.0}},
                           "VSP", "https://example.test").offline_grace_days == 7


def test_a_rate_limited_activation_never_reads_as_an_expired_licence(env):
    """A 429 says "slow down", not "your licence ran out". The user-facing state must say so."""
    transport = env()
    transport.responses = [Response(429, {"ok": False, "code": "RATE_LIMITED"})]
    snapshot = activate("HMZ-VSP-AAAA-BBBB")
    assert snapshot.state is LicenseState.RATE_LIMITED
    assert snapshot.state is not LicenseState.LAPSED
    assert snapshot.is_pro is False

    # And with a working licence already stored, a later 429 must not downgrade it.
    transport.responses = [grant_response(grant_for(), signature=sign(grant_for()))]
    assert activate("HMZ-VSP-AAAA-BBBB").state is LicenseState.LICENSED
    transport.responses = [Response(429, {"ok": False, "code": "RATE_LIMITED"})]
    lic._write_state(dict(lic._read_state(), reverify_after=0))   # force a check
    after = reverify()
    assert after.state in (LicenseState.LICENSED, LicenseState.OFFLINE_VALID), after.state


def test_deactivating_reports_removal_not_an_expired_window(env):
    """Someone who removed their licence on purpose must not be told their grace period ended."""
    transport = env()
    transport.responses = [grant_response(grant_for(), signature=sign(grant_for()))]
    assert activate("HMZ-VSP-AAAA-BBBB").state is LicenseState.LICENSED
    transport.responses = [Response(200, {"ok": True, "deactivated": True})]
    snapshot = deactivate_this_device()
    assert snapshot.state is LicenseState.UNLICENSED
    assert snapshot.state is not LicenseState.LAPSED
    # The serial is gone, so nothing looks pending, and the device keeps its identity.
    state = lic._read_state()
    assert "serial" not in state
    assert state.get("device_id")


def test_device_id_is_random_and_stable(env):
    transport = env()
    transport.responses = [grant_response(grant_for())]
    first = lic.device_id()
    assert first.count("-") == 3 and len(first) == 19
    assert lic.device_id() == first, "the id must not change between calls"
    env()                                   # new process, same data dir
    assert lic.device_id() == first, "the id must survive a restart"
    other = lic.new_device_id()
    assert other != first, "a different installation must get a different id"


def test_serial_is_not_written_in_clear(env, tmp_path):
    transport = env()
    transport.responses = [grant_response(grant_for())]
    activate("HMZ-VSP-AAAA-BBBB")
    blobs = b"".join(p.read_bytes() for p in (tmp_path / "app").rglob("*") if p.is_file())
    assert b"HMZ-VSP-AAAA-BBBB" not in blobs, "the serial must never sit in clear text on disk"
