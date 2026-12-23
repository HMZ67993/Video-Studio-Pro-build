from types import SimpleNamespace

import pytest

import video_studio_licensing as licensing


def _build_info(**overrides):
    values = {
        "RELEASE_CHANNEL": "preview",
        "API_BASE": licensing.PREVIEW_API_BASE,
        "LICENSE_PUBLIC_KEY_B64": "A" * 44,
        "ENTITLEMENT_PUBLIC_KEY_B64": "A" * 44,
        "UPDATE_PUBLIC_KEY_B64": "",
        "LICENSE_KEY_CHANNEL": "preview",
        "ENTITLEMENT_KEY_CHANNEL": "preview",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_missing_build_metadata_fails_closed_instead_of_selecting_production(monkeypatch):
    monkeypatch.setattr(licensing, "_build_info", lambda: None)

    with pytest.raises(RuntimeError, match="Build channel metadata is missing"):
        licensing._runtime_settings()


def test_preview_build_metadata_keeps_all_trust_roots_on_preview(monkeypatch):
    # 32-byte base64 public-key-shaped value; cryptographic verification is covered separately.
    key = "A" * 43 + "="
    monkeypatch.setattr(licensing, "_build_info", lambda: _build_info(
        LICENSE_PUBLIC_KEY_B64=key,
        ENTITLEMENT_PUBLIC_KEY_B64=key,
    ))

    settings = licensing._runtime_settings()

    assert settings["channel"] == "preview"
    assert settings["api_base"] == licensing.PREVIEW_API_BASE
    assert settings["license_key"] == key
    assert settings["entitlement_key"] == key
    assert settings["update_key"] == ""


@pytest.mark.parametrize("overrides", [
    {"API_BASE": licensing.PRODUCTION_API_BASE},
    {"LICENSE_KEY_CHANNEL": "production"},
    {"ENTITLEMENT_KEY_CHANNEL": "production"},
    {"ENTITLEMENT_PUBLIC_KEY_B64": ""},
])
def test_preview_rejects_missing_or_mixed_channel_trust(monkeypatch, overrides):
    key = "A" * 43 + "="
    values = {
        "LICENSE_PUBLIC_KEY_B64": key,
        "ENTITLEMENT_PUBLIC_KEY_B64": key,
    }
    values.update(overrides)
    monkeypatch.setattr(licensing, "_build_info", lambda: _build_info(**values))

    with pytest.raises(RuntimeError, match="Preview build configuration"):
        licensing._runtime_settings()


def test_production_build_remains_pinned_to_production(monkeypatch):
    monkeypatch.setattr(licensing, "_build_info", lambda: SimpleNamespace(
        RELEASE_CHANNEL="production",
        API_BASE=licensing.PRODUCTION_API_BASE,
        LICENSE_PUBLIC_KEY_B64=licensing.LICENSE_PUBLIC_KEY_B64,
        ENTITLEMENT_PUBLIC_KEY_B64=licensing.LICENSE_PUBLIC_KEY_B64,
        UPDATE_PUBLIC_KEY_B64=licensing.UPDATE_PUBLIC_KEY_B64,
        LICENSE_KEY_CHANNEL="production",
        ENTITLEMENT_KEY_CHANNEL="production",
    ))

    settings = licensing._runtime_settings()

    assert settings["channel"] == "production"
    assert settings["api_base"] == licensing.PRODUCTION_API_BASE
    assert settings["license_key"] == licensing.LICENSE_PUBLIC_KEY_B64
