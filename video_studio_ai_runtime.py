# -*- coding: utf-8 -*-
"""On-demand, per-user AI runtime installer for HMZ Video Studio Pro.

The main EXE stays small. Optional native Python wheels are downloaded as a
separate ZIP from a public Hugging Face repository and activated from the user
data folder; no system Python or pip installation is required on customer PCs.

Hugging Face rather than a GitHub release: a release asset is reached through the GitHub API,
which rate-limits an unauthenticated caller and cannot serve a private repository at all, while a
public Hugging Face file is a plain HTTPS GET with no API call and no token. The package and its
.sha256 are published side by side by the build, and a package whose checksum cannot be fetched is
refused before it is downloaded.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

APP_NAME = "HMZVideoStudioPro"
# Where the optional runtime package lives. One constant, so moving it again is one edit: the
# download URL is derived from these two, and HMZ_AI_BASE_URL overrides both at runtime.
# The token that publishes this file belongs to the account HMZ-Bytes, so the repository lives
# there. A namespace is not a preference: a token can only write inside its own account, and
# asking for another one produced a create call that reported success and an upload that could
# not find the repository. Verified against the published file, not against the plan.
AI_RUNTIME_REPO = "HMZ-Bytes/hmz-video-studio-pro-ai-runtime"
AI_RUNTIME_REVISION = "main"


class AIRuntimeUnavailable(RuntimeError):
    """A download failure with a reason the UI can translate, and the technical detail kept apart.

    The panel shows `reason` through its i18n table and never shows `detail`; `detail` goes to
    ai_runtime.log next to the runtime, where a support case can read it.
    """

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def _log_failure(reason: str, detail: str) -> None:
    """Append one line to the AI runtime log. Never raises: a log must not break an install."""
    try:
        root = runtime_dir().parent
        root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (root / "ai_runtime.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp}\t{reason}\t{detail}\n")
    except Exception:
        pass
ASSET_NAME = "HMZ_AI_Runtime_Windows_Py312.zip"
USER_AGENT = "HMZ-VideoStudio-Pro-AI-Runtime"
_DLL_HANDLES = []


def runtime_base_url() -> str:
    """The directory the runtime package and its checksum are fetched from.

    Hugging Face serves a public file at /<owner>/<repo>/resolve/<revision>/<path> with no
    authentication and no API call, which is why the package lives there rather than in a GitHub
    release: a release needs an API request and, for a private repository, a token the app does not
    have. HMZ_AI_BASE_URL overrides the whole thing, so the next move is one environment variable
    or one edit to AI_RUNTIME_REPO.
    """
    override = os.environ.get("HMZ_AI_BASE_URL", "").strip()
    if override:
        return override.rstrip("/")
    repo = os.environ.get("HMZ_AI_REPOSITORY", "").strip() or AI_RUNTIME_REPO
    return f"https://huggingface.co/{repo}/resolve/{AI_RUNTIME_REVISION}"


def _repository() -> str:
    """The hosting repository, for the log and for the error text. Never used to build a URL."""
    repo = os.environ.get("HMZ_AI_REPOSITORY", "").strip()
    cfg = Path(__file__).with_name("hmz_ai_config.json")
    try:
        if cfg.is_file():
            repo = str(json.loads(cfg.read_text(encoding="utf-8")).get("repository") or repo).strip()
    except Exception:
        pass
    return repo or AI_RUNTIME_REPO


def published_sha256_from_api(repo: str, asset: str = ASSET_NAME,
                              revision: str = AI_RUNTIME_REVISION) -> str:
    """The sha256 Hugging Face records for the published package, read from its public API.

    This exists because the `.sha256` file beside the package is not always served: measured on
    20 Dec, `/resolve/` and `/raw/` answered 404 for it while the package itself answered 200, and
    minutes earlier both answered 200. A checksum that flaps between present and absent must not
    decide whether a user can install the runtime, so the API's own record of the file - the LFS
    object id, which is its sha256 - is the fallback. Both are public and need no token.

    Returns "" when nothing could be read; the caller then refuses the download, as before.
    """
    if not repo or "/" not in repo:
        return ""
    url = f"https://huggingface.co/api/models/{repo}/tree/{revision}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as response:
            entries = json.loads(response.read().decode("utf-8", errors="ignore") or "[]")
    except Exception as exc:
        _log_failure("runtime_checksum_unavailable", f"{url} -> {type(exc).__name__}: {exc}")
        return ""
    if not isinstance(entries, list):
        return ""
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("path") != asset:
            continue
        lfs = entry.get("lfs") or {}
        digest = str(lfs.get("oid") or "").strip().lower()
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            return digest
    return ""


def runtime_dir() -> Path:
    root = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
    return root / APP_NAME / "ai_runtime"


def swap_runtime_tree(source: Path, target: Path) -> Path:
    """Replace `target` with a validated copy of `source`, atomically, never losing the good tree.

    Build the new tree beside the live one, check it, then swap with renames. The previous sequence
    deleted the last good copy first, renamed the live tree away and only then copied, so between
    those two steps the expected path was empty - and a crash there cost the user a re-download, or
    left a partial tree for the next attempt to overwrite the good one with.
    """
    source = Path(source)
    target = Path(target)
    incoming = target.with_name(target.name + ".incoming")
    previous = target.with_name(target.name + ".old")
    if incoming.exists():
        shutil.rmtree(incoming, ignore_errors=True)
    # A .old with no live tree is what an update killed between its two renames leaves behind. Put
    # it back before doing anything else: it is the last working runtime the user has.
    if previous.exists() and not target.exists():
        os.replace(previous, target)
    shutil.copytree(source, incoming)
    if not (incoming / ".hmz_ai_runtime_ready").is_file():
        shutil.rmtree(incoming, ignore_errors=True)
        raise RuntimeError("AI runtime staging tree is incomplete")
    # The swap itself: renames only, so the expected path is empty for an instant rather than for a
    # whole copy. The previous tree is removed only after the new one is in place and validated.
    moved_away = False
    try:
        if target.exists():
            if previous.exists():
                shutil.rmtree(previous, ignore_errors=True)
            os.replace(target, previous)
            moved_away = True
        os.replace(incoming, target)
    except OSError:
        # The live path is empty right now. Put the previous tree back before raising, so a failed
        # swap leaves a runtime that works instead of none at all.
        if moved_away and previous.exists() and not target.exists():
            os.replace(previous, target)
        shutil.rmtree(incoming, ignore_errors=True)
        raise
    shutil.rmtree(previous, ignore_errors=True)
    return target


def extract_runtime_archive(archive: Path, staging: Path) -> Path:
    """Unpack a downloaded runtime package into `staging` and return the tree that holds it.

    Two rules, both about not trusting the package: an entry that would land outside `staging` is
    refused before anything is written, and the archive must be a readable ZIP (a truncated
    download is the common failure, not a rare one). pip --target produces a flat archive; a
    hand-made one sometimes has a single enclosing folder, which is unwrapped here.
    """
    staging = Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            member = PurePosixPath(name)
            if member.is_absolute() or ".." in member.parts:
                raise AIRuntimeUnavailable("runtime_package_unsafe", f"unsafe entry in package: {name}")
        zf.extractall(staging)
    entries = [entry for entry in staging.iterdir()]
    return entries[0] if len(entries) == 1 and entries[0].is_dir() else staging


def activate_runtime() -> bool:
    """Add an already downloaded runtime to sys.path and register native DLL dirs."""
    root = runtime_dir()
    marker = root / ".hmz_ai_runtime_ready"
    if not marker.is_file():
        return False
    # A marker alone is not proof of a usable runtime (old/incomplete ZIPs
    # could leave the marker behind). Validate the mandatory Whisper stack.
    required_packages = ("faster_whisper", "ctranslate2")
    if any(not (root / package / "__init__.py").is_file() for package in required_packages):
        return False
    root_s = str(root)
    if root_s not in sys.path:
        sys.path.insert(0, root_s)
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for dll in root.rglob("*.dll"):
            folder = str(dll.parent)
            try:
                _DLL_HANDLES.append(os.add_dll_directory(folder))
            except OSError:
                continue
    return True


def install_runtime(progress: Optional[Callable[[int], None]] = None,
                    cancel: Optional[Callable[[], bool]] = None) -> Path:
    """Download/extract the optional runtime atomically into the current user's profile."""
    if activate_runtime():
        return runtime_dir()
    repo = _repository()
    if not repo or "/" not in repo or repo.startswith("http"):
        _log_failure("runtime_not_configured", f"repository={repo!r}")
        raise AIRuntimeUnavailable("runtime_not_configured", "no AI repository is configured for this build")
    base = runtime_base_url()
    url = f"{base}/{ASSET_NAME}"
    checksum_url = f"{url}.sha256"

    def fetch_checksum() -> str:
        """The published sha256 for the package, or "" when the host has none. Never guessed."""
        req = urllib.request.Request(checksum_url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                body = response.read(4096).decode("ascii", errors="ignore")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 404):
                # Hugging Face answers 401 for a repository that does not exist, so "not there" and
                # "not public" arrive as the same thing: either way the package is not available to
                # this user, and the message should say so rather than blame the connection.
                _log_failure("runtime_not_found", f"{checksum_url} -> HTTP {exc.code}")
                raise AIRuntimeUnavailable(
                    "runtime_not_found", f"{checksum_url} returned HTTP {exc.code}") from None
            _log_failure("runtime_unreachable", f"{checksum_url} -> HTTP {exc.code}")
            raise AIRuntimeUnavailable("runtime_unreachable",
                                       f"{checksum_url} returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            _log_failure("runtime_unreachable", f"{checksum_url} -> {type(exc).__name__}: {exc}")
            raise AIRuntimeUnavailable("runtime_unreachable",
                                       f"{checksum_url}: {type(exc).__name__}: {exc}") from None
        import re
        match = re.search(r"\b([0-9a-fA-F]{64})\b", body)
        return match.group(1).lower() if match else ""

    # The package itself is fetched by the download loop below, so a missing file is discovered
    # there; the checksum is fetched first because a package with no published hash is refused
    # before a single byte of it is downloaded.
    try:
        expected_hash = fetch_checksum()
    except AIRuntimeUnavailable as exc:
        # The checksum file was not served. Before refusing, ask the API what hash it records for
        # the package: the file and the API are two views of the same publication, and the API is
        # the one that did not flap when the file did.
        if exc.reason != "runtime_not_found":
            raise
        expected_hash = published_sha256_from_api(repo)
        if not expected_hash:
            # Neither the file nor the API knows this package. "Not found" is the honest reason
            # then: there is nothing published to verify, not a checksum that is wrong.
            raise
        _log_failure("runtime_checksum_from_api",
                     f"{checksum_url} was not served; using the API record")
    if not expected_hash:
        # Refused before a single byte of the package is downloaded: a package nobody published a
        # hash for cannot be verified, and an unverified native runtime is not something to install.
        _log_failure("runtime_checksum_missing", f"{checksum_url} has no sha256 in it")
        raise AIRuntimeUnavailable("runtime_checksum_missing",
                                   f"no sha256 published at {checksum_url}")

    target = runtime_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_root = Path(tempfile.mkdtemp(prefix="hmz_ai_", dir=str(target.parent)))
    archive = temp_root / "runtime.zip"
    staging = temp_root / "runtime"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        total = 0
        done = 0
        try:
            response_ctx = urllib.request.urlopen(request, timeout=60)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 404):
                _log_failure("runtime_not_found", f"{url} -> HTTP {exc.code}")
                raise AIRuntimeUnavailable(
                    "runtime_not_found", f"{url} returned HTTP {exc.code}: {repo} has no public {ASSET_NAME}") from None
            _log_failure("runtime_unreachable", f"{url} -> HTTP {exc.code}")
            raise AIRuntimeUnavailable("runtime_unreachable", f"{url} returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            _log_failure("runtime_unreachable", f"{url} -> {type(exc).__name__}: {exc}")
            raise AIRuntimeUnavailable("runtime_unreachable",
                                       f"{url}: {type(exc).__name__}: {exc}") from None
        with response_ctx as response, archive.open("wb") as out:
            while True:
                if cancel and cancel():
                    raise AIRuntimeUnavailable("runtime_cancelled", "the download was cancelled")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(85, int(done * 85 / total)))
        if not expected_hash:
            _log_failure("runtime_checksum_missing", f"{url} has no sha256 sidecar or digest")
            raise AIRuntimeUnavailable("runtime_checksum_missing", f"no checksum published for {ASSET_NAME}")
        hasher = hashlib.sha256()
        with archive.open("rb") as downloaded:
            for block in iter(lambda: downloaded.read(1024 * 1024), b""):
                hasher.update(block)
        if hasher.hexdigest().lower() != expected_hash:
            _log_failure("runtime_checksum_mismatch", f"expected {expected_hash}, got {hasher.hexdigest()}")
            raise AIRuntimeUnavailable("runtime_checksum_mismatch",
                                       f"sha256 mismatch: expected {expected_hash}, got {hasher.hexdigest()}")
        staging.mkdir()
        source = extract_runtime_archive(archive, staging)
        marker = source / ".hmz_ai_runtime_ready"
        # The marker names what was installed, from the same two constants the URL came from. It
        # used to read `release.get("tag_name")`, left over from the GitHub-release route: `release`
        # no longer exists there, so every successful download would have died at this line with a
        # NameError, after the bytes had arrived and the hash had matched.
        marker.write_text(f"{repo}@{AI_RUNTIME_REVISION} {expected_hash}", encoding="utf-8")
        # Build the new tree beside the live one, validate it, then swap in one rename. The old
        # sequence deleted the last good copy first, renamed the live tree away, and only then
        # copied: between those two steps the expected path was empty, and a crash there cost the
        # user a re-download - or left a partial tree that the next attempt would overwrite the good
        # copy with. Nothing here removes the previous tree until the new one is validated and in
        # place.
        swap_runtime_tree(source, target)
        if progress:
            progress(100)
        activate_runtime()
        return target
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
