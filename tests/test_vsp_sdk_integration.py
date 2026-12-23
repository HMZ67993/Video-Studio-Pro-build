from __future__ import annotations

import video_studio_entitlements as gates


def test_sdk_feature_decision_uses_exact_registry_id(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "video_studio_licensing.feature_entitlement_allows",
        lambda feature_id: seen.append(feature_id) or feature_id == "ai_auto_cutout",
    )
    assert gates._sdk_feature_decision("ai_auto_cutout") == (True, "sdk")
    assert seen == ["ai_auto_cutout"]


def test_sdk_feature_decision_maps_legacy_group_gate(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "video_studio_licensing.feature_entitlement_allows",
        lambda feature_id: seen.append(feature_id) or feature_id == "ai_auto_cutout",
    )
    assert gates._sdk_feature_decision("ai_tools") == (True, "sdk")
    assert "ai_auto_cutout" in seen
    assert "ai_whisper_captions" in seen


def test_sdk_feature_decision_defers_to_legacy_when_no_snapshot(monkeypatch):
    monkeypatch.setattr("video_studio_licensing.feature_entitlement_allows", lambda _feature_id: None)
    assert gates._sdk_feature_decision("export_4k") is None


def test_sdk_snapshot_is_authoritative_and_preserves_signed_overrides(monkeypatch):
    monkeypatch.setattr(gates, "_blocked", lambda _feature_id: False)
    monkeypatch.setattr(gates, "_sdk_feature_decision", lambda _feature_id: (True, "sdk"))
    monkeypatch.setattr(gates, "_state", lambda: {"_status": "absent"})
    monkeypatch.setattr(gates, "_identity", lambda: ("VSP", "", "device-123456"))
    monkeypatch.setattr(gates, "_verified_override", lambda *_args: None)
    assert gates.feature_decision("export_4k") == (True, "sdk")
    monkeypatch.setattr(gates, "_verified_override", lambda *_args: False)
    assert gates.feature_decision("export_4k") == (False, "override_denied")


def test_sdk_snapshot_does_not_require_legacy_entitlement_state(monkeypatch):
    monkeypatch.setattr(gates, "_blocked", lambda _feature_id: False)
    monkeypatch.setattr(gates, "_sdk_feature_decision", lambda _feature_id: (True, "sdk"))
    monkeypatch.setattr(gates, "_state", lambda: {"_status": "corrupt"})
    assert gates.feature_decision("export_4k") == (True, "sdk")
