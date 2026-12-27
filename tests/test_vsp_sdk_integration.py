from __future__ import annotations

import json
import pytest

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

def test_sdk_client_binds_the_active_pro_license_to_the_entitlement_request(monkeypatch, tmp_path):
    import base64
    import video_studio_licensing as licensing
    from hmz_licensing import license as license_core

    serial = "HMZ-VSP-MANUAL-TEST-SERIAL"
    public_key = base64.b64encode(b"\x11" * 32).decode("ascii")
    monkeypatch.setattr(licensing, "_configured", True)
    monkeypatch.setattr(licensing, "_data_dir", tmp_path)
    monkeypatch.setattr(licensing, "APP_VERSION", "1.2.0")
    monkeypatch.setattr(licensing, "license_id", lambda: "license-uuid-for-test")
    monkeypatch.setattr(licensing, "device_id", lambda: "ABCD-1234-EF56-7890")
    monkeypatch.setattr(licensing, "server_api_base", lambda: "https://hmz-license-server.hmz-bytes.workers.dev")
    monkeypatch.setattr(licensing, "entitlement_public_key", lambda: public_key)
    monkeypatch.setattr(
        license_core, "feature_entitlement_request_body",
        lambda: {
            "product_code": "VSP", "license_key": serial, "license_type": "manual",
            "device_id": "ABCD-1234-EF56-7890", "app_version": "1.2.0",
        },
    )
    monkeypatch.setattr(licensing, "_feature_sdk_client", None)
    monkeypatch.setattr(licensing, "_feature_sdk_identity", None)
    monkeypatch.setattr(licensing, "_feature_sdk_rejected", False)

    client = licensing._feature_entitlements_client()

    assert client.product_code == "VSP"
    assert client.license_key == serial
    assert client.license_type == "manual"
    assert client.expected_license_id == "license-uuid-for-test"

def test_server_metadata_uses_minimum_entitlement_timeout(monkeypatch):
    from types import SimpleNamespace
    import video_studio_license as adapter
    import video_studio_licensing as licensing

    calls = []
    monkeypatch.setattr(
        licensing, "refresh_feature_entitlements",
        lambda timeout: calls.append(timeout) or "valid",
    )
    monkeypatch.setattr(licensing, "payment_options", lambda: [])
    monkeypatch.setattr(licensing, "cached_payment_options", lambda: [])
    monkeypatch.setattr(licensing, "refresh_support_url", lambda: "")
    monkeypatch.setattr(licensing, "refresh_update_interval", lambda: 6)
    monkeypatch.setattr(licensing, "support_url", lambda: "")
    monkeypatch.setattr(
        licensing, "check_updates",
        lambda: SimpleNamespace(
            manifest=None, state=SimpleNamespace(value="current"),
            version="", error_code="",
        ),
    )
    monkeypatch.setattr(adapter._lic, "payment_fetch_status", lambda: {"ok": True, "updated_at": 1.0})
    monkeypatch.setattr(adapter._lic, "payment_data", lambda: {})

    manager = object.__new__(adapter.LicenseManager)
    result = manager.fetch_server_metadata(timeout=8.0)

    assert calls == [45.0]
    assert result["feature_entitlements_state"] == "valid"


def test_server_metadata_preserves_longer_entitlement_timeout(monkeypatch):
    from types import SimpleNamespace
    import video_studio_license as adapter
    import video_studio_licensing as licensing

    calls = []
    monkeypatch.setattr(
        licensing, "refresh_feature_entitlements",
        lambda timeout: calls.append(timeout) or "valid",
    )
    monkeypatch.setattr(licensing, "payment_options", lambda: [])
    monkeypatch.setattr(licensing, "cached_payment_options", lambda: [])
    monkeypatch.setattr(licensing, "refresh_support_url", lambda: "")
    monkeypatch.setattr(licensing, "refresh_update_interval", lambda: 6)
    monkeypatch.setattr(licensing, "support_url", lambda: "")
    monkeypatch.setattr(
        licensing, "check_updates",
        lambda: SimpleNamespace(
            manifest=None, state=SimpleNamespace(value="current"),
            version="", error_code="",
        ),
    )
    monkeypatch.setattr(adapter._lic, "payment_fetch_status", lambda: {"ok": True, "updated_at": 1.0})
    monkeypatch.setattr(adapter._lic, "payment_data", lambda: {})

    manager = object.__new__(adapter.LicenseManager)
    manager.fetch_server_metadata(timeout=60.0)

    assert calls == [60.0]

def test_entitlement_diagnostics_redact_serial_and_device_identity(monkeypatch):
    import video_studio_licensing as licensing
    from hmz_licensing import license as license_core

    secret = "HMZ-VSP-DO-NOT-EXPOSE-THIS-SERIAL"
    monkeypatch.setattr(licensing, "_runtime_settings", lambda: {
        "channel": "production",
        "api_base": "https://hmz-license-server.hmz-bytes.workers.dev",
        "entitlement_key": "A" * 44,
    })
    monkeypatch.setattr(licensing, "_local_plan_code", lambda: "pro")
    monkeypatch.setattr(licensing, "license_id", lambda: "private-license-uuid")
    monkeypatch.setattr(
        license_core, "feature_entitlement_request_body",
        lambda: {"product_code": "VSP", "license_key": secret, "license_type": "manual",
                 "device_id": "PRIVATE-DEVICE-ID"},
    )
    monkeypatch.setattr(licensing, "_feature_sdk_status", "network_error")
    monkeypatch.setattr(licensing, "_feature_sdk_error_code", "ENTITLEMENT_TRANSPORT_ERROR")
    monkeypatch.setattr(licensing, "_feature_sdk_checked_at", 123.0)
    monkeypatch.setattr(licensing, "_feature_sdk_identity_summary", {})
    monkeypatch.setattr(licensing, "_feature_sdk_rejected", False)
    monkeypatch.setattr(licensing, "_feature_sdk_client", None)

    result = licensing.feature_entitlement_diagnostics()
    rendered = repr(result)

    assert result["local_plan"] == "pro"
    assert result["request_has_license"] is True
    assert result["request_license_type"] == "manual"
    assert result["status"] == "network_error"
    assert secret not in rendered
    assert "PRIVATE-DEVICE-ID" not in rendered
    assert "private-license-uuid" not in rendered


def test_entitlement_refresh_reports_server_rejection_without_falling_back(monkeypatch):
    import hmz_entitlements
    import video_studio_licensing as licensing

    class DeniedClient:
        timeout = 45.0
        snapshot = object()

        def refresh(self):
            raise hmz_entitlements.EntitlementError("DEVICE_NOT_REGISTERED")

    client = DeniedClient()
    monkeypatch.setattr(licensing, "_feature_entitlements_client", lambda: client)
    monkeypatch.setattr(licensing, "_feature_sdk_client", client)
    monkeypatch.setattr(licensing, "_feature_sdk_rejected", False)

    assert licensing.refresh_feature_entitlements(timeout=45.0) == "invalid"
    assert licensing._feature_sdk_rejected is True
    assert client.snapshot is None
    assert licensing._feature_sdk_status == "invalid"
    assert licensing._feature_sdk_error_code == "DEVICE_NOT_REGISTERED"


def test_entitlement_refresh_detects_local_pro_vs_free_snapshot_mismatch(monkeypatch):
    import video_studio_licensing as licensing

    class Snapshot:
        payload = {"plan_code": "free", "license_id": None, "registry_version": 1, "policy_version": 2}
        features = {"export_4k": {"enabled": False}, "export_nvenc": {"enabled": False}}
        is_cached = False
        is_expired = False

    class Client:
        timeout = 45.0
        snapshot = Snapshot()

        def refresh(self):
            return self.snapshot

    client = Client()
    monkeypatch.setattr(licensing, "_local_plan_code", lambda: "pro")
    monkeypatch.setattr(licensing, "_feature_entitlements_client", lambda: client)
    monkeypatch.setattr(licensing, "_feature_sdk_client", client)
    monkeypatch.setattr(licensing, "_feature_sdk_rejected", False)

    assert licensing.refresh_feature_entitlements(timeout=45.0) == "plan_mismatch"
    assert licensing._feature_sdk_rejected is True
    assert client.snapshot is None
    assert licensing._feature_sdk_status == "plan_mismatch"
    assert licensing._feature_sdk_error_code == "LOCAL_PRO_BUT_SNAPSHOT_NOT_PRO"
    assert licensing._feature_sdk_identity_summary["snapshot_feature_count"] == 2

def test_sdk_preserves_safe_server_denial_code_without_response_message_or_serial():
    import base64
    from hmz_entitlements import EntitlementError, HMZEntitlementsClient

    serial = "HMZ-VSP-SECRET-TEST-SERIAL"
    private_message = "customer message must never appear in diagnostics"

    def transport(url, data, headers, timeout, max_bytes):
        body = json.loads(data.decode("utf-8"))
        assert headers["User-Agent"].startswith("HMZ-Bytes-Entitlements/1.0.0")
        assert body["license_key"] == serial
        return 403, json.dumps({
            "ok": False,
            "code": "DEVICE_NOT_REGISTERED",
            "message": private_message,
        }).encode("utf-8")

    client = HMZEntitlementsClient(
        base_url="https://hmz-license-server.hmz-bytes.workers.dev",
        product_code="VSP",
        device_id="ABCD-1234-EF56-7890",
        app_version="1.2.0",
        public_key_b64=base64.b64encode(b"\x22" * 32).decode("ascii"),
        license_key=serial,
        license_type="manual",
        expected_license_id="license-uuid-for-test",
        timeout=45.0,
        transport=transport,
    )
    with pytest.raises(EntitlementError) as error:
        client.refresh()

    assert str(error.value) == "SERVER_DEVICE_NOT_REGISTERED"
    assert serial not in str(error.value)
    assert private_message not in str(error.value)

