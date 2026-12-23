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


def test_stamp_release_production_uses_only_pinned_production_roots(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import stamp_release

    target = tmp_path / "video_studio_build_info.py"
    assert stamp_release.main([
        "--date", "2026-12-23", "--channel", "production", "--output", str(target)
    ]) == 0
    text = target.read_text(encoding="utf-8")
    assert f"API_BASE = {licensing.PRODUCTION_API_BASE!r}" in text
    assert f"LICENSE_PUBLIC_KEY_B64 = {licensing.LICENSE_PUBLIC_KEY_B64!r}" in text
    assert "RELEASE_CHANNEL = 'production'" in text
    assert "ENTITLEMENT_KEY_CHANNEL = 'production'" in text


def test_stamp_release_preview_refuses_production_origin(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import stamp_release

    target = tmp_path / "video_studio_build_info.py"
    key = "A" * 43 + "="
    result = stamp_release.main([
        "--date", "2026-12-23", "--channel", "preview",
        "--api-base", licensing.PRODUCTION_API_BASE,
        "--license-key-b64", key, "--entitlement-key-b64", key,
        "--output", str(target),
    ])
    assert result == 3
    assert not target.exists()


def test_local_build_script_requires_an_explicit_trust_channel():
    from pathlib import Path

    script = (Path(__file__).resolve().parents[1] / "build.bat").read_text(
        encoding="utf-8-sig", errors="replace"
    )
    assert 'set "BUILD_CHANNEL=%~2"' in script
    assert 'not "%BUILD_CHANNEL%"=="preview"' in script
    assert 'not "%BUILD_CHANNEL%"=="production"' in script
    assert 'set "GIT_BRANCH=%%b"' in script
    assert 'not "%GIT_BRANCH:~0,8%"=="preview/"' in script
    assert 'A preview/* branch cannot build against Production' in script
    assert "tools\\stamp_release.py --from-git --channel preview" in script
    assert "tools\\stamp_release.py --from-git --channel production" in script
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "video_studio_build_info.py" in gitignore


def test_workflow_rejects_preview_tags_and_never_publishes_runtime_on_manual_dispatch():
    from pathlib import Path

    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "fetch-depth: 0" in workflow
    assert "Validate Production release tag ancestry" in workflow
    assert "git branch -r --contains $env:GITHUB_SHA" in workflow
    assert "origin/release/" in workflow
    publish_line = next(line.strip() for line in workflow.splitlines()
                        if "if: false  # AI runtime publishing is disabled until explicitly approved." in line)
    assert publish_line == "if: false  # AI runtime publishing is disabled until explicitly approved. && env.BUILD_CHANNEL != 'preview'"
    assert "workflow_dispatch" not in publish_line
