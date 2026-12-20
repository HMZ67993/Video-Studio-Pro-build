"""Tests for activation/validation of the optional per-user AI runtime."""
import re
from pathlib import Path
from unittest.mock import patch

import video_studio_ai_runtime as runtime


def test_runtime_marker_without_required_packages_is_not_accepted(tmp_path):
    root = tmp_path / "ai_runtime"
    root.mkdir()
    (root / ".hmz_ai_runtime_ready").write_text("ai-runtime", encoding="utf-8")
    with patch.object(runtime, "runtime_dir", return_value=root):
        assert runtime.activate_runtime() is False


def test_runtime_activation_adds_root_to_path_and_is_idempotent(tmp_path):
    root = tmp_path / "ai_runtime"
    (root / "faster_whisper").mkdir(parents=True)
    (root / "ctranslate2").mkdir()
    (root / "faster_whisper" / "__init__.py").write_text("", encoding="utf-8")
    (root / "ctranslate2" / "__init__.py").write_text("", encoding="utf-8")
    (root / ".hmz_ai_runtime_ready").write_text("ai-runtime", encoding="utf-8")
    root_s = str(root)
    with patch.object(runtime, "runtime_dir", return_value=root):
        original = list(runtime.sys.path)
        try:
            assert runtime.activate_runtime() is True
            assert runtime.activate_runtime() is True
            assert runtime.sys.path.count(root_s) == 1
        finally:
            runtime.sys.path[:] = original



def test_windows_build_explicitly_bundles_asyncio_for_lazy_ai_imports():
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    source = (root / "video_studio.py").read_text(encoding="utf-8")
    requirements = (root / "requirements-ai.txt").read_text(encoding="utf-8")
    build_bat = (root / "build.bat").read_text(encoding="utf-8")
    assert "--include-package=asyncio" in workflow
    assert "--include-module=ctypes.wintypes" in workflow
    assert "--include-module=ctypes.wintypes" in build_bat
    # The build includes it explicitly, which is why the source no longer carries a Windows-only
    # import at module top level: that import was dead, and it made an unconditional Windows
    # dependency out of something the packaging already handles by name.
    assert "from ctypes import wintypes" not in source
    assert "import asyncio" in source
    # Pinned exactly now (the build must be reproducible), still inside the 0.x range the runtime
    # was tested against. The old assertion required the range string itself.
    assert re.search(r"^huggingface-hub==0\.\d+\.\d+$", requirements, re.MULTILINE), requirements


def test_ai_runtime_workflow_smoke_tests_optional_runtime_imports():
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "import asyncio, faster_whisper, ctranslate2, onnxruntime" in workflow
    assert "Self-test the built EXE with the optional AI runtime" in workflow
    assert '"--selftest", "--require-ai"' in workflow
    assert '.hmz_ai_runtime_ready' in workflow
    assert "activate_runtime()" in (root / "video_studio.py").read_text(encoding="utf-8")


def test_a_missing_release_is_a_reason_the_panel_can_translate(tmp_path):
    """A 404 used to escape as "HTTP Error 404: Not Found" and land in the AI panel raw."""
    import urllib.error

    def explode(*args, **kwargs):
        raise urllib.error.HTTPError("https://api.github.com/x", 404, "Not Found", None, None)

    with patch.object(runtime, "_repository", return_value="owner/repo"), \
         patch.object(runtime, "activate_runtime", return_value=False), \
         patch.object(runtime, "runtime_dir", return_value=tmp_path / "ai_runtime"), \
         patch.object(runtime.urllib.request, "urlopen", explode):
        try:
            runtime.install_runtime()
        except runtime.AIRuntimeUnavailable as exc:
            assert exc.reason == "runtime_not_found"
            assert "404" in exc.detail
        else:
            raise AssertionError("a missing release must raise AIRuntimeUnavailable")


def test_a_network_failure_has_its_own_reason(tmp_path):
    import urllib.error

    def explode(*args, **kwargs):
        raise urllib.error.URLError("no route to host")

    with patch.object(runtime, "_repository", return_value="owner/repo"), \
         patch.object(runtime, "activate_runtime", return_value=False), \
         patch.object(runtime, "runtime_dir", return_value=tmp_path / "ai_runtime"), \
         patch.object(runtime.urllib.request, "urlopen", explode):
        try:
            runtime.install_runtime()
        except runtime.AIRuntimeUnavailable as exc:
            assert exc.reason == "runtime_unreachable"
        else:
            raise AssertionError("a network failure must raise AIRuntimeUnavailable")


def test_the_failure_detail_goes_to_a_log_and_not_into_the_message(tmp_path):
    log = tmp_path / "HMZVideoStudioPro" / "ai_runtime.log"
    with patch.object(runtime, "runtime_dir", return_value=tmp_path / "HMZVideoStudioPro" / "ai_runtime"), \
         patch.object(runtime, "_repository", return_value=""):
        try:
            runtime.install_runtime()
        except runtime.AIRuntimeUnavailable as exc:
            assert exc.reason == "runtime_not_configured"
            # The panel shows the reason through i18n; the detail stays out of the user's way.
            assert exc.detail and exc.detail != exc.reason
        else:
            raise AssertionError("an unconfigured build must raise AIRuntimeUnavailable")
    assert log.is_file(), "the technical detail must be kept somewhere for diagnosis"
    assert "runtime_not_configured" in log.read_text(encoding="utf-8")


def test_every_runtime_reason_has_a_message_in_both_languages():
    """A reason with no string shows the user a raw code."""
    import video_studio_i18n as i18n
    reasons = [
        "runtime_not_found", "runtime_unreachable", "runtime_checksum_missing",
        "runtime_checksum_mismatch", "runtime_not_configured", "runtime_cancelled",
        "runtime_package_unsafe",
    ]
    for reason in reasons:
        for lang in ("en", "ar"):
            text = i18n.tr(f"ai_reason_{reason}", lang)
            assert text != f"ai_reason_{reason}", f"{reason} has no {lang} message"
            assert text.strip()
