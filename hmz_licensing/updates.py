# -*- coding: utf-8 -*-
"""App updates — HMZ Direct Updater for portable/setup, Store-managed for a packaged copy.

The download-and-verify half is the shared `update_fetch` module (vendored next to this file,
extracted from Image Toolkit Pro and already shipping there). It owns the transport rules that
matter: https and public host on every redirect hop, streaming to a `.part` file, running
SHA-256, declared-size check, delete on every failure, never overwrite an existing file, and a
manifest cache that re-verifies on every read.

This module only adds the app-level questions: which feed, is it newer, and what does a packaged
copy do (nothing — the Store owns its updates).

TWO RESPONSE SHAPES, BOTH MEASURED AGAINST THE LIVE SERVER (do not "simplify" this):

  1. Nothing published:
     {"ok": true, "update_available": false, "reason": "NO_PUBLISHED_UPDATE", "channel": "stable"}
  2. A release exists - the signed manifest itself, with NO `update_available` field:
     {"schema_version": 2, "product_code": "OMNI", "version": "3.0.0", ...,
      "signature_algorithm": "Ed25519", "signature": "..."}
     (verified live on 2026-12-16 against /api/v2/updates/OMNI.json)

The rule: only an explicit `update_available: false` means "nothing to do". A missing field means
"this is the manifest" and it must go through signature verification. An earlier version of this
module required `update_available is True`, which silently reported "up to date" for every real
published release - the mocked tests had baked in the same wrong assumption, so they agreed with
the bug. If you change this logic, keep both shapes in the tests.

`install()` is deliberately not implemented yet: the v2 feed carries a single artefact, so a
portable copy and a setup copy would receive the same file. Choosing per distribution and
architecture needs a server-side answer that does not exist, and guessing it would ship a
self-replacing updater that corrupts installs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode

from . import appconfig, update_fetch
from .pinned import PinnedSession
from .distribution import Distribution, detect
from .http import TransportError
from .license import _p, _t, device_id, record_revocations

# The signature prefix is derived from the document's own schema_version, never guessed. A new
# schema adds one line here; a version this build does not know is refused before any crypto runs,
# so a v3 document can never be checked against the v2 prefix and fail in a way that looks like a
# bad signature. (UPDATE_PREFIX stays as the newest version's prefix for older callers.)
MANIFEST_PREFIXES = {2: b"HMZ-UPDATE-MANIFEST-V2\n"}
MANIFEST_SCHEMA_VERSION = max(MANIFEST_PREFIXES)
UPDATE_PREFIX = MANIFEST_PREFIXES[MANIFEST_SCHEMA_VERSION]


def prefix_for(schema_version: Any) -> bytes:
    """The signature prefix for a document's schema_version. Refuses anything unknown."""
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise update_fetch.ManifestError("manifest_schema", "schema_version is not an integer")
    prefix = MANIFEST_PREFIXES.get(schema_version)
    if prefix is None:
        raise update_fetch.ManifestError("manifest_schema", f"unsupported schema_version {schema_version}")
    return prefix
REQUIRED_FIELDS = ("schema_version", "version", "download_url", "sha256")


class UpdateState(str, Enum):
    UP_TO_DATE = "up_to_date"
    AVAILABLE = "available"
    STORE_MANAGED = "store_managed"
    ERROR = "error"


@dataclass(frozen=True)
class UpdateCheck:
    state: UpdateState
    version: Optional[str] = None
    notes: Optional[Dict[str, str]] = None
    mandatory: bool = False
    manifest: Optional[Dict[str, Any]] = None
    error_code: str = ""


class UpdateInstallUnsupported(RuntimeError):
    """install() cannot choose an artefact for this distribution yet."""


def parse_version(text: str) -> tuple:
    parts = []
    for token in str(text).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts or [0])


def is_newer(remote: str, current: str) -> bool:
    a, b = parse_version(remote), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def verify_manifest(payload: Any) -> Dict[str, Any]:
    """The signed part of an update answer. Unknown extra fields are kept and ignored."""
    if not isinstance(payload, dict):
        raise update_fetch.ManifestError("manifest_malformed", "not an object")
    prefix = prefix_for(payload.get("schema_version"))
    return update_fetch.verify_manifest(
        payload, _p().update_public_key_b64, prefix=prefix,
        product_code=_p().product_code, required=REQUIRED_FIELDS,
    )


def check_interval_hours(default: int = 6, timeout: float = 8.0) -> int:
    """How often the app may check for updates, as the server publishes it. Blocking.

    The number belongs to the config document, not to the app: one product checks daily and another
    hourly, and a hardcoded default in the client silently overrides the server's own choice.
    """
    try:
        config = appconfig.fetch(_t(), _p().origin, _p().product_code, timeout)
    except (appconfig.ConfigError, TransportError):
        return max(1, int(default))
    value = config.check_interval_hours
    return max(1, int(value)) if isinstance(value, int) and not isinstance(value, bool) else max(1, int(default))


def check(channel: str = "stable", distribution=None, timeout: float = 8.0) -> UpdateCheck:
    """Ask the server for a release. Blocking: call from a worker thread."""
    dist = distribution if distribution is not None else detect()
    if dist is Distribution.STORE or dist == "store":
        return UpdateCheck(UpdateState.STORE_MANAGED)      # no request, ever
    profile = _p()
    try:
        config = appconfig.fetch(_t(), profile.origin, profile.product_code, timeout)
    except (appconfig.ConfigError, TransportError):
        config = None
    if config is None or not config.update_endpoint_v2:
        return UpdateCheck(UpdateState.ERROR, error_code="update_feed_unavailable")
    query = urlencode({"channel": channel, "device_id": device_id(), "sdk_version": profile.app_version})
    url = f"{config.update_endpoint_v2}?{query}"
    try:
        response = _t().request("GET", url, None, timeout)
    except TransportError as exc:
        return UpdateCheck(UpdateState.ERROR, error_code=exc.code)
    body = response.body or {}
    if response.status >= 400:
        # Surfaced, never swallowed: a 400 here used to be invisible in the shipped client.
        return UpdateCheck(UpdateState.ERROR, error_code=str(body.get("code") or f"HTTP_{response.status}"))
    # Two shapes come back from this endpoint, both measured: with nothing published it is
    # {"ok": true, "update_available": false, "reason": "NO_PUBLISHED_UPDATE"}; with a release it is
    # the signed manifest itself and carries no update_available field at all. So only an explicit
    # false means "nothing to do" - treating a missing field as "no update" would hide every
    # published release.
    if body.get("update_available") is False:
        return UpdateCheck(UpdateState.UP_TO_DATE)
    try:
        manifest = verify_manifest(body)
    except update_fetch.ManifestError as exc:
        return UpdateCheck(UpdateState.ERROR, error_code=exc.reason)
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        return UpdateCheck(UpdateState.ERROR, error_code="manifest_schema")
    # The manifest is a signed document, so its revocation list is authoritative for the licence
    # check too. Trade, written down on purpose: a revoked licence can keep working offline until
    # the next manifest or the next check, at most until the grant's offline grace ends.
    record_revocations(manifest.get("revoked_license_ids") or [])
    notes = manifest.get("notes") if isinstance(manifest.get("notes"), dict) else {}
    return UpdateCheck(
        UpdateState.AVAILABLE if is_newer(str(manifest.get("version")), profile.app_version) else UpdateState.UP_TO_DATE,
        version=str(manifest.get("version")),
        notes={k: str(v) for k, v in notes.items()},
        mandatory=bool(manifest.get("mandatory")),
        manifest=manifest,
    )


def download(manifest: Dict[str, Any], on_progress: Optional[Callable[[int, Optional[int]], None]] = None,
             cancel: Optional[Callable[[], bool]] = None,
             target_dir: Optional[str] = None,
             download_url_resolver: Optional[Callable[[Dict[str, Any]], str]] = None) -> str:
    """Download and verify a release. Returns the path, or raises update_fetch.DownloadError.

    `download_url_resolver` exists because `download_url` is not always a direct artefact. Some
    products' manifests point it at a landing page and the server hands out a short-lived signed
    URL on request (a POST with product_code, version and channel). When a resolver is supplied it
    is called with the verified manifest and returns the URL to stream; when it is absent the
    manifest's own `download_url` is used, exactly as before. The resolver only chooses the URL:
    the hash and size checks are the manifest's, and they are unchanged either way. The resolver
    runs before anything is written, so a resolver that raises leaves no partial file.
    """
    if not isinstance(manifest, dict):
        raise ValueError("manifest is required")
    url = str(manifest.get("download_url") or "")
    if download_url_resolver is not None:
        resolved = download_url_resolver(manifest)
        if not isinstance(resolved, str) or not resolved.strip():
            raise update_fetch.DownloadError("resolver_returned_no_url")
        url = resolved.strip()
    sha = str(manifest.get("sha256") or "")
    size = manifest.get("size_bytes")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        size = 0                      # the v2 document does not always carry a size; SHA-256 still binds it
    profile = _p()
    folder = Path(target_dir) if target_dir else Path(profile.data_dir) / "updates"

    def _progress(done: int, total: int) -> None:
        # Raw counters, never a percentage: a caller can compute a percentage from bytes, but not
        # bytes (or speed) from a percentage. total is None when the server sends no content length.
        if on_progress is None:
            return
        on_progress(int(done), int(total) if total else None)

    # PinnedSession resolves the host once, connects to the address it validated, keeps TLS
    # verification on the original hostname, and checks every redirect hop the same way.
    path = update_fetch.download_verified(
        url, sha, size, folder, user_agent=profile.user_agent,
        session=PinnedSession(), progress=_progress, cancel=cancel,
        preflight=lambda response: _refuse_non_file(response, size),
    )
    if on_progress:
        written = path.stat().st_size if isinstance(path, Path) and path.exists() else size
        on_progress(int(written), int(written) or None)
    return str(path)


# Content types that mean "this is a page, not the artefact". The published download_url has been
# a landing page in production, and without this the app downloaded HTML and reported a checksum
# mismatch - which reads to the user as a corrupt download rather than a broken link.
_NOT_A_FILE_TYPES = ("text/", "application/json", "application/xhtml", "application/xml", "text/xml")
_NOT_A_FILE_EXACT = ("application/xhtml+xml", "application/xml")


def _refuse_non_file(response: Any, signed_size: int = 0) -> None:
    """Raise DownloadError('not_a_file') when the response cannot be the artefact.

    Runs after the status and redirect checks and before the first byte is written, so a wrong
    link leaves nothing on disk. A missing or generic content type is allowed: servers do send
    application/octet-stream or nothing at all, and the hash is the real proof.
    """
    headers = getattr(response, "headers", {}) or {}
    content_type = str(headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if content_type and (content_type.startswith(_NOT_A_FILE_TYPES) or content_type in _NOT_A_FILE_EXACT):
        raise update_fetch.DownloadError("not_a_file", content_type)
    declared_length = str(headers.get("Content-Length") or "").strip()
    if signed_size > 0 and declared_length.isdigit() and int(declared_length) != signed_size:
        raise update_fetch.DownloadError(
            "not_a_file", f"content-length {declared_length} != signed {signed_size}")


def percent(done: Optional[int], total: Optional[int]) -> Optional[int]:
    """Helper for callers that want a percentage from the raw counters. None when unknown."""
    if not isinstance(done, int) or not isinstance(total, int) or total <= 0:
        return None
    return max(0, min(100, int(done * 100 / total)))


def install(path: str) -> None:
    """Not implemented in this pass, on purpose."""
    raise UpdateInstallUnsupported(
        "the v2 feed carries one artefact for every distribution, so a portable copy and a setup "
        "copy would receive the same file; install() waits for a per-distribution/per-architecture "
        "answer from the server"
    )
