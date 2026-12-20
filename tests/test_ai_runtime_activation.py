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


def test_the_download_url_is_the_public_hugging_face_file():
    """One constant decides where the runtime lives, and the URL is derived from it."""
    expected = ("https://huggingface.co/HMZ-Bytes/hmz-video-studio-pro-ai-runtime"
                "/resolve/main/HMZ_AI_Runtime_Windows_Py312.zip")
    assert runtime.runtime_base_url() + "/" + runtime.ASSET_NAME == expected


def test_the_base_url_can_be_moved_without_touching_code(monkeypatch):
    monkeypatch.setenv("HMZ_AI_BASE_URL", "https://example.invalid/files/")
    assert runtime.runtime_base_url() == "https://example.invalid/files"


def test_a_checksum_that_cannot_be_read_stops_the_install_before_the_download(tmp_path, monkeypatch):
    """Fail closed: no published hash means no download, not a download without a check."""
    calls = []

    class Response:
        def __init__(self, body):
            self.body = body
            self.sent = False

        def read(self, _n=-1):
            if self.sent:
                return b""
            self.sent = True
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        calls.append(request.full_url)
        if request.full_url.endswith(".sha256"):
            return Response(b"not a checksum, just a page")
        return Response(b"PK\x03\x04 pretend zip")

    monkeypatch.setattr(runtime.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(runtime, "activate_runtime", lambda: False)
    monkeypatch.setattr(runtime, "runtime_dir", lambda: tmp_path / "ai_runtime")
    with patch.object(runtime, "_log_failure", lambda *a, **k: None):
        try:
            runtime.install_runtime()
        except runtime.AIRuntimeUnavailable as exc:
            assert exc.reason == "runtime_checksum_missing"
        else:
            raise AssertionError("an unreadable checksum must stop the install")
    assert all(url.endswith(".sha256") for url in calls), f"the package was downloaded anyway: {calls}"


def test_a_wrong_checksum_refuses_the_package(tmp_path, monkeypatch):
    class Response:
        def __init__(self, body):
            self.body = body
            self.sent = False

        def read(self, _n=-1):
            if self.sent:
                return b""
            self.sent = True
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        if request.full_url.endswith(".sha256"):
            return Response(b"0" * 64 + b"  HMZ_AI_Runtime_Windows_Py312.zip\n")
        return Response(b"PK\x03\x04 a package that is not what the hash describes")

    monkeypatch.setattr(runtime.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(runtime, "activate_runtime", lambda: False)
    monkeypatch.setattr(runtime, "runtime_dir", lambda: tmp_path / "ai_runtime")
    with patch.object(runtime, "_log_failure", lambda *a, **k: None):
        try:
            runtime.install_runtime()
        except runtime.AIRuntimeUnavailable as exc:
            assert exc.reason == "runtime_checksum_mismatch"
        else:
            raise AssertionError("a package whose hash does not match must be refused")


def test_the_checksum_falls_back_to_the_api_record_when_the_sidecar_is_not_served():
    """Measured on 20 Dec: the `.sha256` beside the package answered 404 while the package itself
    answered 200. The API records the same hash as the LFS object id, so a sidecar that is not
    served must not stop an install."""
    import io
    import json as _json

    tree = [
        {"type": "file", "path": "README.md", "size": 10},
        {"type": "file", "path": runtime.ASSET_NAME, "size": 96747212,
         "lfs": {"oid": "52D0F24DE9F83E9A241DA50F578349BE8D475A4EFF953A9B0CDBC4D5433E68BF", "size": 96747212}},
    ]

    class Response(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=0):
        return Response(_json.dumps(tree).encode())

    with patch("urllib.request.urlopen", fake_urlopen):
        got = runtime.published_sha256_from_api("HMZ-Bytes/hmz-video-studio-pro-ai-runtime")
    assert got == "52d0f24de9f83e9a241da50f578349be8d475a4eff953a9b0cdbc4d5433e68bf"

    def broken(request, timeout=0):
        raise OSError("no network")

    with patch("urllib.request.urlopen", broken):
        assert runtime.published_sha256_from_api("HMZ-Bytes/hmz-video-studio-pro-ai-runtime") == ""


def test_the_repository_is_the_account_that_can_actually_publish_it():
    """The owner in the constant must be the account the publishing token belongs to.

    It was `hmzbytes`, which is the name we expected; the token belongs to `HMZ-Bytes`. A create
    call in one namespace then reported success while the upload, asking for the other, answered
    404 "Repository not found" - two builds spent on a difference of letter case.
    """
    root = Path(__file__).parents[1]
    source = (root / "video_studio_ai_runtime.py").read_text(encoding="utf-8")
    assert 'AI_RUNTIME_REPO = "HMZ-Bytes/hmz-video-studio-pro-ai-runtime"' in source
    assert 'AI_RUNTIME_REPO = "hmzbytes' not in source
    with patch.dict("os.environ", {}, clear=False):
        import os
        os.environ.pop("HMZ_AI_BASE_URL", None)
        os.environ.pop("HMZ_AI_REPOSITORY", None)
        assert runtime.runtime_base_url() == (
            "https://huggingface.co/HMZ-Bytes/hmz-video-studio-pro-ai-runtime/resolve/main"
        )


def test_the_workflow_publishes_to_hugging_face_and_proves_it_is_public():
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "tools/publish_ai_runtime.py" in workflow
    assert "secrets.HF_TOKEN" in workflow
    assert "resolve/main/HMZ_AI_Runtime_Windows_Py312.zip" in workflow
    # The probe must use the repository the script actually published to, not the constant.
    assert 'https://huggingface.co/$repoId/resolve/main/HMZ_AI_Runtime_Windows_Py312.zip' in workflow
    # The hand-rolled HTTP create/upload pair is gone: it reported a create that had not happened.
    assert "huggingface.co/api/repos/create" not in workflow
    assert "upload/main/$file" not in workflow
    # The old GitHub-release route for the runtime must be gone, not merely unused.
    assert "tag_name: ai-runtime" not in workflow


def test_the_publish_step_only_runs_for_a_release_tag_or_a_manual_dispatch():
    """A push to main or a release branch builds, but it must not republish the runtime.

    This is what he was told, so it is pinned here: widening the guard would start pushing the
    runtime on every commit, which is traffic on his account for a file that did not change.
    """
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    lines = workflow.splitlines()
    step = next(i for i, line in enumerate(lines) if "Publish the AI runtime bundle" in line)
    guard = next(line.strip() for line in lines[step:step + 12] if line.strip().startswith("if:"))
    assert guard == (
        "if: startsWith(github.ref, 'refs/tags/v') || github.event_name == 'workflow_dispatch'"
    )


def test_no_expression_is_written_inside_a_workflow_comment():
    """GitHub evaluates `${{ ... }}` even inside a YAML comment.

    A comment explaining that a step cannot read its own output quoted the expression verbatim, with
    `<id>` as a placeholder. That is not a valid expression, so the whole workflow became
    unparseable, and the next four pushes produced runs that failed in the same second with zero
    jobs - a red board with nothing in it to read.
    """
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    offenders = [
        f"line {number}: {line.strip()}"
        for number, line in enumerate(workflow.splitlines(), start=1)
        if line.strip().startswith("#") and "${{" in line
    ]
    assert not offenders, (
        "an expression inside a comment is still evaluated by GitHub:\n" + "\n".join(offenders))


def test_no_powershell_string_interpolates_a_variable_before_a_colon():
    """`"$file: ..."` is a parse error in PowerShell, and it kills the whole step.

    The publish step shipped with `Write-Host "uploaded $file: HTTP $code"`. PowerShell reads
    `$file:` as a scope-qualified variable, refuses to parse the script at all, and the job fails
    before the first line runs: no repository created, no upload, no probe. The step had never been
    executed, so nothing caught it. `$env:` and the other scope prefixes are the only legitimate
    form; everything else needs `${name}`.
    """
    import re

    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    scopes = ("env", "global", "local", "script", "private", "using", "variable", "function")
    bad = []
    for number, line in enumerate(workflow.splitlines(), start=1):
        for match in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*):", line):
            if match.group(1).lower() not in scopes:
                bad.append(f"line {number}: {match.group(0)} in {line.strip()}")
    assert not bad, "a $name: inside a PowerShell string is a parse error, use ${name}:\n" + "\n".join(bad)


def test_an_identical_runtime_is_not_uploaded_again():
    """The upload is skipped when the file already there is the same bytes.

    The comparison has to be able to fail open: a file list that cannot be read must lead to an
    upload, never to a skipped upload, because a skipped upload of a changed bundle leaves the app
    downloading an old package whose hash then does not match.
    """
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "tools/publish_ai_runtime.py" in workflow
    script = (root / "tools" / "publish_ai_runtime.py").read_text(encoding="utf-8")
    assert "upload skipped" in script
    assert "could not read the existing" in script
    # Fail open: an unreadable listing returns None, and None never skips.
    assert "return None" in script
