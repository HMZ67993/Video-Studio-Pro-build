from __future__ import annotations

import base64
import hashlib
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import video_studio_entitlement_document as document
import video_studio_entitlement_state as state
import video_studio_entitlements as gates
import video_studio_feature_registry as registry
from hmz_licensing.license import canonical_json


def signed_payload(private_key, device_id="preview-device", sequence=1, expires_at=2_000_000_000,
                   features=None):
    body = {
        "product_code": "VSP",
        "plan_code": "free",
        "license_id": None,
        "device_fingerprint": hashlib.sha256(device_id.encode()).hexdigest(),
        "issued_at": 1_700_000_000,
        "expires_at": expires_at,
        "sequence": sequence,
        "features": features or {"export_video": True, "ai_auto_cutout": False},
    }
    signature = private_key.sign(
        document.ENTITLEMENT_PREFIX.encode() + b"\n" + canonical_json(body))
    return {"ok": True, "algorithm": "Ed25519", "entitlements": body,
            "signature": base64.b64encode(signature).decode()}


@pytest.fixture
def signing():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, base64.b64encode(public).decode()


def test_signed_document_parses_and_verifies(signing):
    private, public = signing
    payload = signed_payload(private)
    parsed, problem = document.parse(payload, {"export_video", "ai_auto_cutout"})
    assert problem == ""
    assert parsed is not None
    assert document.verify(parsed, public)
    result = document.evaluate(payload, public_key_b64=public, product_code="VSP",
                               license_id="", device_id="preview-device",
                               known_features={"export_video", "ai_auto_cutout"}, now=1_800_000_000)
    assert result.usable
    assert result.document.allows("export_video")
    assert not result.document.allows("ai_auto_cutout")


def test_document_rejects_wrong_key_identity_expiry_and_sequence(signing):
    private, public = signing
    payload = signed_payload(private)
    args = dict(product_code="VSP", license_id="", device_id="preview-device",
                known_features={"export_video", "ai_auto_cutout"}, now=1_800_000_000)
    assert document.evaluate(payload, public_key_b64="", **args).state is document.DocumentState.BAD_SIGNATURE
    assert document.evaluate(payload, public_key_b64=public, **{**args, "product_code": "OTHER"}).state is document.DocumentState.MISMATCH
    assert document.evaluate(payload, public_key_b64=public, **{**args, "last_sequence": 1}).state is document.DocumentState.STALE_SEQUENCE
    expired = signed_payload(private, expires_at=1_750_000_000)
    assert document.evaluate(expired, public_key_b64=public, **args).state is document.DocumentState.EXPIRED


def test_document_rejects_unknown_feature_and_tampering(signing):
    private, public = signing
    unknown = signed_payload(private, features={"not_registered": True})
    parsed, _ = document.parse(unknown, {"export_video"})
    assert parsed is None
    payload = signed_payload(private)
    payload["entitlements"]["features"]["export_video"] = False
    result = document.evaluate(payload, public_key_b64=public, product_code="VSP",
                               license_id="", device_id="preview-device",
                               known_features={"export_video", "ai_auto_cutout"}, now=1_800_000_000)
    assert result.state is document.DocumentState.BAD_SIGNATURE


def test_document_rejects_unknown_plan_and_non_hex_device_fingerprint(signing):
    private, _public = signing
    bad_plan = signed_payload(private)
    bad_plan["entitlements"]["plan_code"] = "trial"
    parsed, problem = document.parse(bad_plan, {"export_video", "ai_auto_cutout"})
    assert parsed is None
    assert "plan_code" in problem

    bad_fingerprint = signed_payload(private)
    bad_fingerprint["entitlements"]["device_fingerprint"] = "z" * 64
    parsed, problem = document.parse(bad_fingerprint, {"export_video", "ai_auto_cutout"})
    assert parsed is None
    assert "device_fingerprint" in problem


def test_state_mirrors_and_refuses_corrupt_reinitialization(tmp_path):
    assert state.load(tmp_path)["_status"] == "absent"
    initial = {"mode": state.MANDATORY, "mode_version": 2, "accepted": {},
               "overrides": {}, "override_documents": {}, "document": None}
    assert state.save(tmp_path, initial)
    loaded = state.load(tmp_path)
    assert loaded["_status"] == "ok"
    assert loaded["mode"] == state.MANDATORY
    primary, mirror = state._paths(tmp_path)
    assert primary.exists() and mirror.exists()
    primary.write_text("{broken", encoding="utf-8")
    mirror.unlink()
    assert state.load(tmp_path)["_status"] == "corrupt"
    assert not state.save(tmp_path, initial)


def test_legacy_high_water_mark_migrates_only_for_same_binding(tmp_path, signing, monkeypatch):
    private, public = signing
    device_id = "preview-device"
    payload = signed_payload(private, device_id=device_id, sequence=4)
    legacy_state = {
        "mode": state.TRANSITIONAL, "mode_version": 0, "accepted": {},
        "overrides": {}, "override_documents": {}, "sequence_by_binding": {},
        "digest_by_binding": {}, "last_sequence": 4,
        "document": dict(payload["entitlements"], signature=payload["signature"]),
    }
    assert state.save(tmp_path, legacy_state)
    monkeypatch.setattr(gates, "_app_dir", lambda: tmp_path)
    monkeypatch.setattr(gates, "_identity", lambda: ("VSP", "", device_id))
    monkeypatch.setattr(gates, "_public_key", lambda: public)
    monkeypatch.setattr(gates, "is_pro", lambda: False)
    result = gates.accept_document(payload, public_key_b64=public, now=1_800_000_000)
    assert result.state is document.DocumentState.STALE_SEQUENCE


def test_feature_decision_uses_signed_document_and_fails_closed(tmp_path, signing, monkeypatch):
    private, public = signing
    monkeypatch.setattr(gates, "_app_dir", lambda: tmp_path)
    monkeypatch.setattr(gates, "_identity", lambda: ("VSP", "", "preview-device"))
    monkeypatch.setattr(gates, "_public_key", lambda: public)
    monkeypatch.setattr(gates, "is_pro", lambda: False)
    payload = signed_payload(private, features={"export_video": True, "ai_auto_cutout": False})
    assert gates.accept_document(payload, public_key_b64=public, now=1_800_000_000).usable
    assert gates.feature_decision("export_video", now=1_800_000_000) == (True, "ok")
    assert gates.feature_decision("ai_auto_cutout", now=1_800_000_000) == (False, "not_in_document")
    assert gates.accept_document(payload, public_key_b64=public, now=1_800_000_001).state is document.DocumentState.STALE_SEQUENCE


def test_pro_only_features_are_not_required_free():
    assert not (registry.PRO_ONLY_FEATURE_IDS & registry.REQUIRED_FREE_FEATURE_IDS)
    assert {"export_nvenc", "sticker_own_images"}.issubset(registry.PRO_ONLY_FEATURE_IDS)
    assert registry.PRO_ONLY_FEATURE_IDS.issubset(registry.ALL_IDS)


def test_pro_only_registry_features_are_never_required_free():
    assert registry.PRO_ONLY_FEATURE_IDS.issubset(registry.ALL_IDS)
    assert not (registry.PRO_ONLY_FEATURE_IDS & registry.REQUIRED_FREE_FEATURE_IDS)


def test_free_signed_document_cannot_grant_pro_only_features_or_reuse_old_cached_grants(
    tmp_path, signing, monkeypatch
):
    private, public = signing
    monkeypatch.setattr(gates, "_app_dir", lambda: tmp_path)
    monkeypatch.setattr(gates, "_identity", lambda: ("VSP", "", "preview-device"))
    monkeypatch.setattr(gates, "_public_key", lambda: public)
    monkeypatch.setattr(gates, "is_pro", lambda: False)
    features = {feature_id: False for feature_id in registry.ALL_IDS}
    features["export_video"] = True
    features["export_nvenc"] = True
    features["sticker_own_images"] = True
    payload = signed_payload(private, features=features)

    rejected = gates.accept_document(payload, public_key_b64=public, now=1_800_000_000)
    assert rejected.state is document.DocumentState.MISMATCH
    assert "Pro-only" in rejected.detail

    # Simulate a validly signed but policy-unsafe document cached by an older app build.
    cached = dict(payload["entitlements"], signature=payload["signature"])
    assert state.save(tmp_path, {
        "mode": state.TRANSITIONAL, "mode_version": 0, "accepted": {},
        "overrides": {}, "override_documents": {}, "sequence_by_binding": {},
        "digest_by_binding": {}, "document": cached,
    })
    assert gates.document_state(now=1_800_000_000) == document.DocumentState.MISMATCH.value
    assert gates.feature_decision("export_nvenc", now=1_800_000_000) == (
        False, "entitlement_document_mismatch"
    )
