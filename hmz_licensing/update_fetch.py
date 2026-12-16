"""Verified update transport for the HMZ suite.

This module is deliberately self-contained: standard library plus ``requests``, no Qt, no app
imports, no globals beyond the module constants. It is the download-and-verify half of the
shared ``hmz_licensing`` package, extracted from Image Toolkit Pro, which already ships this
path. Everything it needs from an app comes in through arguments.

What it guarantees
------------------
* A download URL must be https, on a public address, and every redirect hop must stay https on a
  public address. Private, loopback and link-local targets are refused even when the manifest is
  correctly signed, because a signed manifest can still be made to point somewhere local.
* The bytes are hashed while they stream. The file is written to ``<name>.part`` and only
  renamed to its final name after the declared size and the SHA-256 both match. Any failure
  deletes the partial file, so a half-download can never be mistaken for an update.
* An existing file is never overwritten: the new download gets " (1)", " (2)" like Windows does.
* A manifest is only accepted with a valid Ed25519 signature over ``<prefix> + canonical JSON``.
  Canonical JSON here means sorted keys, compact separators, and integers only, which is what the
  HMZ server signs. A float anywhere makes the manifest invalid rather than silently
  unverifiable, because that is how a signature check fails open in other clients.
* A cached manifest is re-verified on every read, so a tampered cache is treated as no cache.

What the caller supplies
------------------------
``public_key_b64`` (verify-only), ``prefix`` (the signed-message prefix, e.g.
``b"HMZ-UPDATE-MANIFEST-V2\\n"``), the expected ``product_code``, the field names the caller's
manifest schema uses, and a ``user_agent``. Nothing else is hard-coded here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

import requests

__all__ = [
    "ManifestError", "DownloadError",
    "canonical_json", "verify_ed25519", "verify_manifest",
    "safe_https_url", "host_is_public", "chain_is_https",
    "download_verified", "ManifestCache",
]

DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024          # 2 GiB: an app image, not a video
DEFAULT_CHUNK = 256 * 1024
_SHA_RE = re.compile(r"[0-9a-fA-F]{64}")


class ManifestError(Exception):
    """The manifest is not trustworthy. ``reason`` is a stable code, safe to log."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason + (f": {detail}" if detail else ""))
        self.reason = reason
        self.detail = detail


class DownloadError(Exception):
    """The file could not be fetched or did not match the signed values."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason + (f": {detail}" if detail else ""))
        self.reason = reason
        self.detail = detail


# --------------------------------------------------------------------------- canonical form
def canonical_json(value: Any) -> bytes:
    """Sorted keys, compact separators, integers only. Raises ValueError on anything else."""
    def validate(item: Any) -> None:
        if item is None or isinstance(item, (str, bool)):
            return
        if isinstance(item, int) and not isinstance(item, bool):
            return
        if isinstance(item, float):
            raise ValueError("non-integer number in canonical JSON")
        if isinstance(item, list):
            for child in item:
                validate(child)
            return
        if isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                raise ValueError("non-string key in canonical JSON")
            for child in item.values():
                validate(child)
            return
        raise ValueError("unsupported value in canonical JSON")

    validate(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _b64(value: str) -> bytes:
    text = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_+/=-]+", text):
        raise ValueError("invalid base64")
    text = text.replace("-", "+").replace("_", "/")
    return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)


def verify_ed25519(message: bytes, signature_b64: str, public_key_b64: str) -> bool:
    """True only for a valid signature by that key. Never raises."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        raw = _b64(public_key_b64)
        if len(raw) != 32:
            return False
        Ed25519PublicKey.from_public_bytes(raw).verify(_b64(signature_b64), message)
        return True
    except Exception:
        return False


def verify_manifest(payload: object, public_key_b64: str, *, prefix: bytes,
                    product_code: str = "", product_field: str = "product_code",
                    signature_field: str = "signature",
                    algorithm_field: str = "signature_algorithm",
                    algorithm: str = "Ed25519",
                    required: Iterable[str] = ()) -> dict:
    """Check a signed manifest and return it without the signature fields.

    ``required`` names the fields the caller's schema cannot work without; a missing one is a
    rejection, not a default. Unknown extra fields are kept and ignored, because the signature
    already binds the exact bytes and a server may add a field without breaking older clients.
    """
    if not isinstance(payload, dict):
        raise ManifestError("not_an_object")
    signature = payload.get(signature_field)
    if payload.get(algorithm_field) != algorithm or not isinstance(signature, str) or not signature:
        raise ManifestError("signature_missing")
    manifest = {key: value for key, value in payload.items()
                if key not in (signature_field, algorithm_field)}
    if product_code and manifest.get(product_field) != product_code:
        raise ManifestError("product_mismatch", f"{manifest.get(product_field)!r}")
    for name in required:
        if name not in manifest:
            raise ManifestError("field_missing", name)
    try:
        head = prefix.encode("utf-8") if isinstance(prefix, str) else bytes(prefix)
        signed = head + canonical_json(manifest)
    except (TypeError, ValueError) as exc:
        raise ManifestError("manifest_not_canonical", str(exc)) from None
    if not verify_ed25519(signed, signature, public_key_b64):
        raise ManifestError("signature_invalid")
    return manifest


# --------------------------------------------------------------------------- URL policy
def safe_https_url(value: object) -> str:
    """The URL when it is an https URL with a host and no credentials, otherwise ''."""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""                      # credentials in a download URL end up in logs
    return text


def host_is_public(host: str, *, allow_private: bool = False) -> bool:
    """False for localhost, private, loopback and link-local targets.

    ``allow_private`` exists for tests and for a self-hosted mirror on a LAN; shipped clients
    must leave it False.
    """
    name = (host or "").strip().lower().rstrip(".")
    if not name or name == "localhost" or name.endswith(".localhost") or name.endswith(".local"):
        return allow_private
    try:
        address = ipaddress.ip_address(name)
        return allow_private or address.is_global
    except ValueError:
        pass
    try:
        for info in socket.getaddrinfo(name, None):
            address = ipaddress.ip_address(info[4][0])
            if not address.is_global and not allow_private:
                return False
    except OSError:
        return True                    # unresolvable: the request itself will fail
    return True


def chain_is_https(response: object, *, allow_private: bool = False,
                   allow_insecure: bool = False) -> bool:
    """Every hop of a followed redirect must be https on a public address, final hop included.

    ``allow_insecure`` skips the scheme rule for the test harness; the host rule still applies
    unless ``allow_private`` is also set.
    """
    hops = list(getattr(response, "history", None) or [])
    final = getattr(response, "url", None)
    urls = [getattr(hop, "url", "") for hop in hops]
    if final is not None:
        urls.append(str(final))
    for url in urls:
        parsed = urlparse(str(url))
        if not allow_insecure and parsed.scheme.lower() != "https":
            return False
        if not host_is_public(parsed.hostname or "", allow_private=allow_private):
            return False
    return True


# --------------------------------------------------------------------------- download
def _unique_file(directory: Path, name: str) -> Path:
    """Never overwrite an existing file: add " (1)", " (2)" the way Windows does."""
    candidate = directory / name
    stem, suffix = candidate.stem, candidate.suffix
    index = 1
    while candidate.exists():
        candidate = directory / f"{stem} ({index}){suffix}"
        index += 1
    return candidate


def _default_deadline(size_bytes: int) -> float:
    """A deadline scaled to the artefact: a 60 s floor plus one second per 20 kB declared.

    At that rate a 100 MB image gets about 84 minutes and a 3 MB one about 3, which is generous
    for a slow connection and still stops a server that has effectively stopped sending.
    """
    return 60.0 + (max(0, int(size_bytes)) / 20_000.0)


def _safe_name(url: str) -> str:
    name = Path(urlparse(url).path).name or "update.bin"
    name = re.sub(r"[^A-Za-z0-9._\-]", "_", name)[:120]
    return name or "update.bin"


def download_verified(url: str, sha256: str, size_bytes: int, dest_dir: Path, *,
                      user_agent: str, session: Optional[requests.Session] = None,
                      timeout: float = 30.0, chunk: int = DEFAULT_CHUNK,
                      max_bytes: int = DEFAULT_MAX_BYTES,
                      progress: Optional[Callable[[int, int], None]] = None,
                      cancel: Optional[Callable[[], bool]] = None,
                      deadline_seconds: Optional[float] = None,
                      allow_insecure: bool = False,
                      preflight: Optional[Callable[[Any], None]] = None) -> Path:
    """Stream ``url`` into ``dest_dir`` and return the path only if size and SHA-256 match.

    On any failure the partial file is removed and ``DownloadError`` is raised, so a caller can
    never end up with a file it might run.

    ``deadline_seconds`` bounds the whole transfer, not each read: a per-read timeout resets on
    every chunk, so a server that dribbles bytes would otherwise hold the caller forever. Left as
    ``None`` it becomes ``_default_deadline(size_bytes)``, which is scaled to the artefact rather
    than fixed, because one short fixed number cancels a legitimate download on a bad connection.
    ``0`` disables the bound. A caller that knows its link should pass its own number.

    ``preflight`` runs after the status and redirect checks and before the file is opened, so a
    caller can refuse a response without writing anything. Raising ``DownloadError`` aborts.

    ``allow_insecure`` relaxes the https and public-host rules together. It exists for the test
    harness and for a LAN mirror, and a shipped client must never set it; a single grep for the
    name is enough to prove that.
    """
    if allow_insecure:
        if not str(url or "").startswith(("http://", "https://")):
            raise DownloadError("bad_url")
    elif not safe_https_url(url):
        raise DownloadError("not_https")
    if not _SHA_RE.fullmatch(str(sha256 or "")):
        raise DownloadError("bad_sha256_argument")
    host = urlparse(url).hostname or ""
    if not host_is_public(host, allow_private=allow_insecure):
        raise DownloadError("non_public_host", host)
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int):
        raise DownloadError("size_not_integer", type(size_bytes).__name__)
    declared = int(size_bytes)
    if declared < 0 or declared > max_bytes:
        raise DownloadError("size_out_of_range", str(declared))

    limit = _default_deadline(declared) if deadline_seconds is None else float(deadline_seconds)

    dest = Path(dest_dir)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DownloadError("dest_not_usable", type(exc).__name__) from None
    if not dest.is_dir():
        raise DownloadError("dest_not_directory", str(dest))
    final = _unique_file(dest, _safe_name(url))
    part = final.with_name(final.name + ".part")
    digest = hashlib.sha256()
    done = 0
    total = 0
    started = time.monotonic()
    getter = session.get if session is not None else requests.get
    try:
        with getter(url, stream=True, timeout=timeout,
                    headers={"User-Agent": user_agent}) as response:
            if response.status_code != 200:
                raise DownloadError("http_status", str(response.status_code))
            if not chain_is_https(response, allow_private=allow_insecure,
                                  allow_insecure=allow_insecure):
                raise DownloadError("redirect_off_https")
            total = int(response.headers.get("Content-Length") or 0)
            if preflight is not None:
                preflight(response)     # must raise before a single byte is written
            with open(part, "wb") as stream:
                for piece in response.iter_content(chunk):
                    if cancel is not None and cancel():
                        raise DownloadError("cancelled")
                    if limit and (time.monotonic() - started) > limit:
                        raise DownloadError("deadline_exceeded")
                    if not piece:
                        continue
                    done += len(piece)
                    if done > max_bytes:
                        raise DownloadError("too_large", str(done))
                    digest.update(piece)
                    stream.write(piece)
                    if progress is not None:
                        progress(done, total)
    except DownloadError:
        part.unlink(missing_ok=True)
        raise
    except requests.RequestException as exc:
        part.unlink(missing_ok=True)
        raise DownloadError("network", type(exc).__name__) from None
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if declared and done != declared:
        part.unlink(missing_ok=True)
        raise DownloadError("size_mismatch", f"{done} != {declared}")
    if not hmac.compare_digest(digest.hexdigest(), str(sha256).lower()):
        part.unlink(missing_ok=True)
        raise DownloadError("sha256_mismatch")
    os.replace(part, final)
    return final


# --------------------------------------------------------------------------- cache
class ManifestCache:
    """A verified manifest on disk, re-verified on every read.

    The cache exists so an offline launch can still report the last known version. It never
    grants anything by itself: a payload that fails verification is deleted and treated as absent.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def save(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        handle = tempfile.NamedTemporaryFile("wb", delete=False, dir=str(self.path.parent),
                                             prefix=self.path.name + ".", suffix=".tmp")
        try:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
        os.replace(handle.name, self.path)

    def load(self, verify: Callable[[object], dict]) -> Optional[dict]:
        """The stored payload if ``verify`` accepts it, else None. A bad cache is removed."""
        try:
            raw = self.path.read_bytes()
        except OSError:
            return None
        if len(raw) > 1024 * 1024:                 # a manifest is small; anything larger is junk
            self.clear()
            return None
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.clear()
            return None
        try:
            return verify(payload)
        except (ManifestError, ValueError, TypeError, KeyError):
            self.clear()
            return None

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass
