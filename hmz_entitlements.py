"""HMZ-Bytes generic feature-entitlements SDK (API v1)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import urlsplit

SDK_VERSION = "1.0.0"


class EntitlementError(RuntimeError):
    """Policy, validation, or server-response error."""


class EntitlementTransportError(EntitlementError):
    """Network or temporary server error for which a valid cache may be used."""


class SnapshotStore(Protocol):
    def load(self) -> Mapping[str, Any] | None: ...
    def save(self, value: Mapping[str, Any]) -> None: ...
    def clear(self) -> None: ...


class JsonFileSnapshotStore:
    """Atomic JSON cache. The SDK never writes the license serial into this file."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)

    def load(self) -> Mapping[str, Any] | None:
        try:
            if not self.path.is_file():
                return None
            raw = self.path.read_bytes()
            if len(raw) > 512 * 1024:
                return None
            value = json.loads(raw.decode("utf-8"))
            return value if isinstance(value, dict) else None
        except (OSError, UnicodeError, ValueError, TypeError):
            return None

    def save(self, value: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(dict(value), stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _canonical(value: Any) -> str:
    """Match the Worker's canon(): sorted keys, Unicode strings, integer JSON numbers."""
    if value is None or isinstance(value, (str, bool)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, int):
        if abs(value) > 9007199254740991:
            raise ValueError("canonical JSON integer exceeds JavaScript safe range")
        return str(value)
    if isinstance(value, float):
        raise ValueError("floating-point numbers are not allowed in canonical JSON")
    if isinstance(value, list):
        return "[" + ",".join(_canonical(v) for v in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise TypeError("canonical JSON keys must be strings")
        return "{" + ",".join(
            json.dumps(k, ensure_ascii=False, separators=(",", ":")) + ":" + _canonical(value[k])
            for k in sorted(value)
        ) + "}"
    raise TypeError(f"unsupported canonical JSON value: {type(value)!r}")


@dataclass(frozen=True)
class EntitlementSnapshot:
    payload: Mapping[str, Any]
    signature: str
    is_cached: bool = False

    @property
    def features(self) -> Mapping[str, Mapping[str, Any]]:
        value = self.payload.get("features", {})
        return value if isinstance(value, dict) else {}

    @property
    def is_expired(self) -> bool:
        """True when the snapshot is past its expires_at.

        Expired means stale, not untrusted. The payload is still signed by the server's key, so the
        gate keeps honouring it and keeps trying to refresh; expiry on its own never locks a
        feature. Only a missing or unverifiable snapshot changes the answer.
        """
        try:
            return int(time.time()) >= int(self.payload.get("expires_at", 0))
        except (TypeError, ValueError, OverflowError):
            return True

    def allows(self, feature_id: str, offline: bool | None = None) -> bool:
        # Expiry is deliberately not consulted here: a signed snapshot stays the server's word
        # until a refresh replaces it. What matters is the signature (checked before this object
        # exists) and the feature's own enabled flag.
        item = self.features.get(feature_id)
        if not isinstance(item, dict) or item.get("enabled") is not True:
            return False
        offline_now = self.is_cached if offline is None else bool(offline)
        return not offline_now or item.get("offline_allowed") is True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HMZEntitlementsClient:
    """Ed25519 verifier and v1 API client with optional persistent offline snapshots."""

    SIGNING_PREFIX = "HMZ-FEATURE-ENTITLEMENTS-V1"
    MAX_RESPONSE_BYTES = 256 * 1024
    MAX_ERROR_BYTES = 16 * 1024
    PRODUCT_RE = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")
    DEVICE_RE = re.compile(r"^[\x21-\x7E]{8,256}$")
    FEATURE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
    SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")

    def __init__(
        self, base_url: str, product_code: str, device_id: str, app_version: str,
        public_key_b64: str | None = None, license_key: str | None = None,
        license_type: str | None = None, expected_license_id: str | None = None,
        timeout: float = 8.0, cache_store: SnapshotStore | None = None,
        transport=None, clock=None, allow_insecure_http: bool = False,
    ) -> None:
        parsed = urlsplit(str(base_url).strip())
        schemes = ("https", "http") if allow_insecure_http else ("https",)
        if (parsed.scheme not in schemes or not parsed.netloc or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise EntitlementError("base_url must be a valid HTTPS server URL")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise EntitlementError("base_url contains an invalid port") from exc
        if parsed.path not in ("", "/"):
            raise EntitlementError("base_url must not contain a path prefix")
        self.base_url = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        self.product_code = str(product_code).upper()
        self.device_id = str(device_id)
        self.app_version = str(app_version)
        if not self.PRODUCT_RE.fullmatch(self.product_code):
            raise EntitlementError("Invalid product code")
        if not self.DEVICE_RE.fullmatch(self.device_id):
            raise EntitlementError("Invalid device identifier")
        if not self.SEMVER_RE.fullmatch(self.app_version):
            raise EntitlementError("Invalid application version")
        self.public_key_b64 = public_key_b64
        self.license_key = license_key.strip() if isinstance(license_key, str) and license_key.strip() else None
        self.license_type = license_type
        self.expected_license_id = str(expected_license_id).strip() if expected_license_id else None
        if self.license_key and self.license_type not in ("gumroad", "manual"):
            raise EntitlementError("license_type must be 'gumroad' or 'manual'")
        if not self.license_key and self.license_type is not None:
            raise EntitlementError("license_type requires a license_key")
        if self.license_key and len(self.license_key) > 512:
            raise EntitlementError("License key is too long")
        if not (0.5 <= float(timeout) <= 60.0):
            raise EntitlementError("timeout must be between 0.5 and 60 seconds")
        if cache_store is not None and not public_key_b64:
            raise EntitlementError("A pinned public_key_b64 is required for persistent offline caching")
        self.timeout = float(timeout)
        self.cache_store = cache_store
        self._transport = transport
        self._clock = clock or time.time
        self.snapshot: EntitlementSnapshot | None = None
        self.cache_write_error: str | None = None
        self._device_fingerprint = hashlib.sha256(self.device_id.encode("ascii")).hexdigest()
        self._license_fingerprint = hashlib.sha256(self.license_key.upper().encode("utf-8")).hexdigest() if self.license_key else None

    def _request(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        url = self.base_url + path
        headers = {
            "Accept": "application/json",
            "User-Agent": f"HMZ-Bytes-Entitlements/{SDK_VERSION} ({self.product_code}/{self.app_version})",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            if self._transport is not None:
                status, raw = self._transport(url, data, headers, self.timeout, self.MAX_RESPONSE_BYTES)
            else:
                req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
                opener = urllib.request.build_opener(_NoRedirect())
                try:
                    with opener.open(req, timeout=self.timeout) as response:
                        status, raw = response.status, response.read(self.MAX_RESPONSE_BYTES + 1)
                except urllib.error.HTTPError as exc:
                    status, raw = exc.code, exc.read(self.MAX_ERROR_BYTES + 1)
            if not isinstance(raw, (bytes, bytearray)) or len(raw) > self.MAX_RESPONSE_BYTES:
                raise EntitlementTransportError("License server response exceeded the size limit")
            if status == 429 or status >= 500:
                raise EntitlementTransportError(f"License server temporarily unavailable ({status})")
            if status < 200 or status >= 300:
                # Only surface the Worker's machine-readable error code. Never include its
                # response message/body, which could contain customer-supplied data.
                code = ""
                try:
                    error_body = json.loads(bytes(raw).decode("utf-8"))
                    candidate = error_body.get("code") if isinstance(error_body, dict) else ""
                    if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", candidate):
                        code = candidate.upper().replace("-", "_").replace(".", "_")
                except (UnicodeError, ValueError, TypeError):
                    pass
                raise EntitlementError("SERVER_" + (code or f"HTTP_{status}"))
        except EntitlementError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            # Never expose exception text: proxy/network diagnostics may contain credentials.
            raise EntitlementTransportError("License server unavailable") from exc
        try:
            result = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeError, ValueError, TypeError) as exc:
            raise EntitlementTransportError("Invalid JSON response from license server") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            code = result.get("code", "SERVER_ERROR") if isinstance(result, dict) else "SERVER_ERROR"
            raise EntitlementError(str(code)[:80])
        return result

    def _public_key(self) -> bytes:
        if not self.public_key_b64:
            result = self._request("/api/v1/public-key")
            self.public_key_b64 = str(result.get("public_key_b64", ""))
        try:
            key = base64.b64decode(self.public_key_b64, validate=True)
        except Exception as exc:
            raise EntitlementError("Invalid Ed25519 public key encoding") from exc
        if len(key) != 32:
            raise EntitlementError("Ed25519 public key must be 32 bytes")
        return key

    def _verify(self, payload: Mapping[str, Any], signature_b64: str) -> None:
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            key = Ed25519PublicKey.from_public_bytes(self._public_key())
            signature = base64.b64decode(signature_b64, validate=True)
            if len(signature) != 64:
                raise ValueError("invalid Ed25519 signature length")
            message = (self.SIGNING_PREFIX + "\n" + _canonical(dict(payload))).encode("utf-8")
            key.verify(signature, message)
        except ImportError as exc:
            raise EntitlementError("The cryptography package is required for Ed25519 verification") from exc
        except EntitlementError:
            raise
        except Exception as exc:
            raise EntitlementError("Entitlement signature verification failed") from exc

    def _validate(self, payload: Mapping[str, Any]) -> None:
        if payload.get("schema_version") != 1 or payload.get("product_code") != self.product_code:
            raise EntitlementError("Entitlement schema or product mismatch")
        if payload.get("device_fingerprint") != self._device_fingerprint:
            raise EntitlementError("Entitlement device mismatch")
        plan = "pro" if self.license_key else "free"
        if payload.get("plan_code") != plan:
            raise EntitlementError("Entitlement plan mismatch")
        license_id, fingerprint = payload.get("license_id"), payload.get("license_fingerprint")
        if plan == "pro":
            if not isinstance(license_id, str) or not license_id:
                raise EntitlementError("Pro entitlement has no license identity")
            if isinstance(fingerprint, str) and fingerprint:
                if fingerprint != self._license_fingerprint:
                    raise EntitlementError("Entitlement license mismatch")
            elif not self.expected_license_id or license_id != self.expected_license_id:
                raise EntitlementError("Legacy Pro entitlement is not bound to the expected license")
            if self.expected_license_id and license_id != self.expected_license_id:
                raise EntitlementError("Entitlement license ID mismatch")
        elif license_id is not None or fingerprint not in (None, ""):
            raise EntitlementError("Free entitlement unexpectedly contains a license identity")
        now, issued, expires = int(self._clock()), payload.get("issued_at"), payload.get("expires_at")
        if (not isinstance(issued, int) or isinstance(issued, bool)
                or not isinstance(expires, int) or isinstance(expires, bool)
                or issued > now + 300 or expires <= issued):
            # expires <= now is not a rejection any more: an expired snapshot is still a signed
            # one, and the gate keeps using it until a refresh succeeds.
            raise EntitlementError("Entitlement snapshot is not yet valid or has an impossible lifetime")
        for field in ("policy_version", "registry_version"):
            value = payload.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise EntitlementError(f"Invalid {field}")
        sequence = payload.get("sequence")
        if sequence is not None and (not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 1):
            raise EntitlementError("Invalid entitlement sequence")
        max_lifetime = 7 * 86400 + 300 if plan == "pro" else 86400 + 300
        if expires - issued > max_lifetime:
            raise EntitlementError("Entitlement validity exceeds the supported grace period")
        features = payload.get("features")
        if not isinstance(features, dict) or len(features) > 500:
            raise EntitlementError("Invalid entitlement feature map")
        for feature_id, item in features.items():
            if (not isinstance(feature_id, str) or not self.FEATURE_RE.fullmatch(feature_id)
                    or not isinstance(item, dict) or item.get("feature_id") != feature_id
                    or not isinstance(item.get("enabled"), bool)
                    or not isinstance(item.get("offline_allowed"), bool)):
                raise EntitlementError("Invalid feature policy")
            limit = item.get("limit_count")
            if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 1):
                raise EntitlementError("Invalid feature usage limit")
            if item.get("period") not in ("none", "day", "week", "month", "total"):
                raise EntitlementError("Invalid feature usage period")
            if item.get("scope") not in ("device", "license"):
                raise EntitlementError("Invalid feature usage scope")
            if item.get("offline_allowed") and limit is not None:
                raise EntitlementError("Metered features cannot be allowed offline")

    def _snapshot(self, payload: Mapping[str, Any], signature: str, cached: bool) -> EntitlementSnapshot:
        self._verify(payload, signature)
        self._validate(payload)
        return EntitlementSnapshot(dict(payload), signature, cached)

    def _cached(self) -> EntitlementSnapshot | None:
        if self.cache_store is None:
            return None
        try:
            raw = self.cache_store.load()
            if not isinstance(raw, Mapping):
                return None
            payload, signature = raw.get("entitlements"), raw.get("signature")
            if not isinstance(payload, dict) or not isinstance(signature, str):
                return None
            return self._snapshot(payload, signature, True)
        except Exception:
            return None

    def load_cached(self) -> EntitlementSnapshot | None:
        """Load and verify the persisted snapshot without making a network request."""
        self.snapshot = self._cached()
        return self.snapshot

    def _identity(self) -> dict[str, Any]:
        body = {"product_code": self.product_code, "device_id": self.device_id, "app_version": self.app_version}
        if self.license_key:
            body.update(license_key=self.license_key, license_type=self.license_type)
        return body

    def refresh(self) -> EntitlementSnapshot:
        try:
            result = self._request("/api/v1/features/entitlements", self._identity())
            payload, signature = result.get("entitlements"), result.get("signature")
            if result.get("algorithm") != "Ed25519" or not isinstance(payload, dict) or not isinstance(signature, str):
                raise EntitlementError("Malformed entitlement response")
            snapshot = self._snapshot(payload, signature, False)
            previous = self._cached()
            old_seq = previous.payload.get("sequence") if previous else None
            new_seq = snapshot.payload.get("sequence")
            if isinstance(old_seq, int) and isinstance(new_seq, int) and new_seq < old_seq:
                raise EntitlementError("Server entitlement sequence moved backwards")
            self.snapshot = snapshot
            if self.cache_store is not None:
                try:
                    self.cache_store.save({"entitlements": dict(payload), "signature": signature})
                    self.cache_write_error = None
                except OSError:
                    self.cache_write_error = "cache_write_failed"
            return snapshot
        except EntitlementTransportError:
            cached = self._cached()
            if cached is None:
                raise
            self.snapshot = cached
            return cached

    def allows(self, feature_id: str, offline: bool | None = None) -> bool:
        if not isinstance(feature_id, str) or not self.FEATURE_RE.fullmatch(feature_id):
            return False
        return bool(self.snapshot and self.snapshot.allows(feature_id, offline=offline))

    def consume(self, feature_id: str) -> dict[str, Any]:
        """Consume quota before running a metered operation; the current API does not refund failures."""
        if not isinstance(feature_id, str) or not self.FEATURE_RE.fullmatch(feature_id):
            raise EntitlementError("Invalid feature ID")
        if self.snapshot is None or self.snapshot.is_cached or self.snapshot.is_expired:
            self.refresh()
        if self.snapshot is None or self.snapshot.is_cached:
            raise EntitlementTransportError("Metered feature usage requires an online server check")
        result = self._request("/api/v1/features/consume", {**self._identity(), "feature_id": feature_id})
        if result.get("allowed") is not True:
            raise EntitlementError(str(result.get("code", "FEATURE_NOT_ALLOWED"))[:80])
        return result
