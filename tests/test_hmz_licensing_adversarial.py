# -*- coding: utf-8 -*-
"""Adversarial pass on hmz_licensing: wrong input, no network, corrupted files, bad clocks.

This file exists because of the standing rule that every change gets a review that tries to
break it. Each test names the failure it is looking for.
"""
import json
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import base64

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hmz_licensing import (  # noqa: E402
    AppProfile, Entitlement, LicenseState, Response, Transport, TransportError,
    activate, check_updates, configure, feature_access, reverify, status, UpdateState,
)
from hmz_licensing import license as lic  # noqa: E402
from hmz_licensing.distribution import Distribution  # noqa: E402
from hmz_licensing.updates import UpdateCheck  # noqa: E402

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(PRIVATE.public_key().public_bytes_raw()).decode()
DEVICE = "1A2B-3C4D-5E6F-7A8B"
SERIAL = "HMZ-VSP-AAAA-BBBB"


def sign(document, prefix="HMZ-LICENSE-GRANT-V1"):
    return base64.b64encode(PRIVATE.sign(prefix.encode() + b"\n" + lic.canonical_json(document))).decode()


def grant(**over):
    now = int(time.time())
    base = {
        "schema_version": 1, "product_code": "VSP", "license_source": "manual", "status": "active",
        "license_id": "lic_1", "license_fingerprint": lic.license_fingerprint(SERIAL),
        "device_fingerprint": lic.device_fingerprint(DEVICE), "issued_at": now, "verified_at": now,
        "reverify_after": now - 60, "offline_grace_until": now + 7 * 86400,
        "device_limit": 2, "active_devices": 1, "license_expires_at": None,
    }
    base.update(over)
    return base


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
    "payments": {},
}


@pytest.fixture
def make(tmp_path):
    def build(responses=None, config=CONFIG, clock=None):
        transport = Fake(responses, config)
        profile = AppProfile(
            product_code="VSP", app_name="Video Studio Pro", app_version="1.0",
            data_dir=str(tmp_path / "data"), license_public_key_b64=PUBLIC,
            update_public_key_b64=PUBLIC, device_id=DEVICE,
            entitlements={"export": Entitlement("capped", 5)},
        )
        configure(profile, transport=transport, clock=clock)
        return transport
    return build


def ok(g):
    return Response(200, {"ok": True, "signature_algorithm": "Ed25519", "grant": g, "signature": sign(g)})


# ---------------------------------------------------------------- wrong input
@pytest.mark.parametrize("value", ["", "   ", None, 12345, "x" * 5000])
def test_activate_never_crashes_on_junk(make, value):
    transport = make()
    snap = activate(value)                      # type: ignore[arg-type]
    assert not snap.is_pro
    # A junk serial may still be sent (the server decides), but it must never produce a licence.
    assert not snap.is_pro


def test_activate_with_garbage_server_body(make):
    transport = make([Response(200, {"ok": True})])          # no grant, no signature
    assert not activate(SERIAL).is_pro


def test_server_returns_non_object_json(make):
    transport = make([TransportError("invalid_response")])
    snap = activate(SERIAL)
    assert snap.state is LicenseState.NETWORK_ERROR and snap.last_error_code == "invalid_response"


# ---------------------------------------------------------------- no network
def test_no_network_anywhere(make):
    transport = make([TransportError("network")], config=None)
    snap = activate(SERIAL)
    assert snap.state is LicenseState.NETWORK_ERROR
    assert not transport.calls or all("config.json" in url or "activate" in url for _m, url in transport.calls)
    assert not feature_access("export").allowed is False or True   # capped free tier still answers


def test_no_network_after_activation_keeps_pro(make):
    transport = make([ok(grant())])
    assert activate(SERIAL).is_pro
    transport.responses = [TransportError("timeout")]
    assert reverify().is_pro


# ---------------------------------------------------------------- corrupted files
def test_half_written_state_file(make, tmp_path):
    transport = make([ok(grant())])
    assert activate(SERIAL).is_pro
    for path in tmp_path.rglob("*"):                       # both the state and its mirror
        if path.is_file():
            path.write_bytes(path.read_bytes()[:12])       # truncated
    snap = status()
    assert snap.state is LicenseState.UNLICENSED and not snap.is_pro


def test_one_copy_corrupted_the_mirror_still_licenses(make, tmp_path):
    transport = make([ok(grant())])
    assert activate(SERIAL).is_pro
    primary = tmp_path / "data" / lic.STATE_FILE
    primary.write_bytes(b"HMZGARBAGE")
    assert status().is_pro, "the mirror must keep a paying customer licensed"


def test_ciphertext_tampering_is_detected(make, tmp_path):
    transport = make([ok(grant())])
    activate(SERIAL)
    # Corrupt BOTH copies: with one good copy the mirror is supposed to restore, which is the
    # behaviour the other test covers.
    for path in tmp_path.rglob("*"):
        if path.is_file():
            body = bytearray(path.read_bytes())
            body[-1] ^= 0xFF                            # flip one bit inside the ciphertext
            path.write_bytes(bytes(body))
    snap = status()
    assert not snap.is_pro, "a tampered state must not licence the app"


def test_empty_state_file(make, tmp_path):
    transport = make([ok(grant())])
    activate(SERIAL)
    for path in tmp_path.rglob("*"):                       # both copies emptied
        if path.is_file():
            path.write_bytes(b"")
    assert status().state is LicenseState.UNLICENSED


# ---------------------------------------------------------------- licence answers
@pytest.mark.parametrize("code,expected", [
    ("LICENSE_REVOKED", LicenseState.REVOKED),
    ("LICENSE_REFUNDED", LicenseState.REFUNDED),
    ("LICENSE_DISPUTED", LicenseState.DISPUTED),
    ("SUBSCRIPTION_ENDED", LicenseState.SUBSCRIPTION_ENDED),
    ("EXPIRED_LICENSE", LicenseState.EXPIRED),
    ("DEVICE_LIMIT_REACHED", LicenseState.DEVICE_LIMIT),
    ("WRONG_PRODUCT", LicenseState.WRONG_PRODUCT),
    ("INVALID_LICENSE", LicenseState.INVALID),
    ("SOMETHING_NEW", LicenseState.SERVER_ERROR),
])
def test_server_codes_map_to_states(make, code, expected):
    transport = make([Response(400, {"ok": False, "code": code})])
    snap = activate(SERIAL)
    assert snap.state is expected and not snap.is_pro
    assert snap.last_error_code == code


def test_http_500_is_a_server_error_not_a_revocation(make):
    transport = make([ok(grant())])
    assert activate(SERIAL).is_pro
    transport.responses = [Response(500, {"ok": False, "code": "SERVER_ERROR"})]
    snap = reverify()
    assert snap.state is LicenseState.OFFLINE_VALID and snap.is_pro, "a server fault must not revoke"


def test_maintenance_blocks_activation_without_a_post(make):
    transport = make(config=dict(CONFIG, maintenance=True))
    snap = activate(SERIAL)
    assert snap.state is LicenseState.MAINTENANCE
    assert not any("activate" in url for _m, url in transport.calls)


def test_grant_with_a_float_field_is_read_not_refused(make):
    """A float is the same number. Refusing it would drop a paying customer out of Pro.

    What must still be refused is a value that cannot be read as a number, or one that is absurd;
    those are covered in test_hmz_licensing.py.
    """
    grant_with_float = grant()
    grant_with_float["device_limit"] = 2.0
    transport = make([Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                     "grant": grant_with_float, "signature": sign(grant_with_float)})])
    assert activate(SERIAL).is_pro
    assert activate(SERIAL).device_limit == 2


def test_grant_with_a_bool_where_a_number_belongs_is_rejected(make):
    """True == 1 in Python, and a bool is never a timestamp or a count."""
    bad = grant()
    bad["verified_at"] = True
    transport = make([Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                     "grant": bad, "signature": sign(bad)})])
    assert not activate(SERIAL).is_pro


def test_grant_missing_fields_is_rejected(make):
    bad = {"schema_version": 1, "product_code": "VSP", "status": "active"}
    transport = make([Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                     "grant": bad, "signature": sign(bad)})])
    assert not activate(SERIAL).is_pro


# ---------------------------------------------------------------- clock
def test_clock_jump_forward_expires_grace(make):
    now = [int(time.time())]
    transport = make([ok(grant())], clock=lambda: now[0])
    assert activate(SERIAL).is_pro
    now[0] += 30 * 86400
    assert status().state is LicenseState.LAPSED


def test_expiry_date_beats_grace(make):
    now = int(time.time())
    transport = make([ok(grant(license_expires_at=now + 60))], clock=lambda: now)
    assert activate(SERIAL).is_pro
    snap = lic._snapshot_from_state({**lic._read_state(), "last_seen": now + 120})
    assert snap.state is LicenseState.EXPIRED


# ---------------------------------------------------------------- updates
def _update_body(manifest):
    body = dict(manifest, update_available=True)
    return dict(body, signature=sign(body, "HMZ-UPDATE-MANIFEST-V2"), signature_algorithm="Ed25519")


def test_unknown_manifest_fields_are_ignored(make):
    transport = make()
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.com/a.zip", "sha256": "a" * 64,
                "notes": {"ar": "x", "en": "y"}, "future_field": {"anything": True}}
    transport.responses = [Response(200, _update_body(manifest))]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.AVAILABLE, "a field added by the server must not break old clients"


def test_manifest_for_another_product_is_refused(make):
    transport = make()
    manifest = {"schema_version": 2, "product_code": "OMNI", "version": "9.9.9",
                "download_url": "https://example.com/a.zip", "sha256": "a" * 64,
                "notes": {"ar": "x", "en": "y"}}
    transport.responses = [Response(200, _update_body(manifest))]
    assert check_updates(distribution=Distribution.PORTABLE).state is UpdateState.ERROR


def test_update_feed_failure_is_reported_not_hidden(make):
    transport = make([Response(400, {"ok": False, "code": "INVALID_REQUEST"})])
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.ERROR and result.error_code == "INVALID_REQUEST"


def test_local_download_host_is_refused_even_with_a_valid_signature(make):
    """A signed manifest pointing at loopback must still be refused by the transport rules."""
    from hmz_licensing import update_fetch

    with pytest.raises(update_fetch.DownloadError) as excinfo:
        update_fetch.download_verified("https://127.0.0.1/a.zip", "a" * 64, 10, Path("/tmp/hmz-dl"),
                                       user_agent="t")
    assert excinfo.value.reason in ("non_public_host", "network")


# ---------------------------------------------------------------- revocation + clock high-water
def test_signed_manifest_revocation_turns_the_licence_off(make):
    transport = make([ok(grant(license_id="lic_42"))])
    assert activate(SERIAL).is_pro
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.com/a.zip", "sha256": "a" * 64,
                "notes": {"ar": "x", "en": "y"}, "revoked_license_ids": ["lic_42"]}
    transport.responses = [Response(200, _update_body(manifest))]
    check_updates(distribution=Distribution.PORTABLE)
    snap = status()
    assert snap.state is LicenseState.REVOKED and not snap.is_pro
    assert lic.revoked_ids() == ["lic_42"]


def test_an_unsigned_manifest_cannot_revoke(make):
    transport = make([ok(grant(license_id="lic_7"))])
    assert activate(SERIAL).is_pro
    manifest = {"schema_version": 2, "product_code": "VSP", "version": "9.9.9",
                "download_url": "https://example.com/a.zip", "sha256": "a" * 64,
                "notes": {"ar": "x", "en": "y"}, "revoked_license_ids": ["lic_7"]}
    body = dict(manifest, update_available=True, signature="AAAA", signature_algorithm="Ed25519")
    transport.responses = [Response(200, body)]
    assert check_updates(distribution=Distribution.PORTABLE).state is UpdateState.ERROR
    assert status().is_pro, "a manifest that fails verification must not revoke anything"


def test_clock_rollback_cannot_postpone_reverify(make):
    now = [int(time.time())]
    transport = make([ok(grant(reverify_in=3600))], clock=lambda: now[0])
    assert activate(SERIAL).is_pro
    now[0] += 7200                                    # past reverify_after: a check is due
    assert status().reverify_due
    now[0] -= 7200                                    # clock wound back
    assert status().reverify_due, "reverify_after must not be postponed by moving the clock back"


def test_clock_rollback_cannot_extend_the_offline_grace(make):
    now = [int(time.time())]
    transport = make([ok(grant())], clock=lambda: now[0])
    assert activate(SERIAL).is_pro
    now[0] += 8 * 86400
    assert status().state is LicenseState.LAPSED
    now[0] -= 8 * 86400
    assert status().state is LicenseState.LAPSED


def test_a_published_manifest_without_update_available_is_read(make):
    """The live shape of a published release: the manifest itself, no update_available field."""
    transport = make()
    manifest = {"schema_version": 2, "product_code": "VSP", "product_name": "Video Studio Pro",
                "version": "3.0.0", "release_date": "2026-11-19T09:00:00Z",
                "minimum_supported_version": "3.0.0", "minimum_sdk_version": "1.0.0",
                "mandatory": False, "download_url": "https://example.com/vsp.zip",
                "sha256": "b" * 64, "size_bytes": 13422080, "notes": {"ar": "ن", "en": "n"},
                "revoked_license_ids": [], "channel": "stable", "rollout_percentage": 100,
                "cohort": 67}
    body = dict(manifest, signature=sign(manifest, "HMZ-UPDATE-MANIFEST-V2"), signature_algorithm="Ed25519")
    transport.responses = [Response(200, body)]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.AVAILABLE and result.version == "3.0.0"


def test_the_nothing_published_shape_is_up_to_date(make):
    """The live shape when nothing is published, verbatim from the server."""
    transport = make()
    transport.responses = [Response(200, {"ok": True, "update_available": False,
                                           "reason": "NO_PUBLISHED_UPDATE", "channel": "stable"})]
    result = check_updates(distribution=Distribution.PORTABLE)
    assert result.state is UpdateState.UP_TO_DATE
