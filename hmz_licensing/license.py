# -*- coding: utf-8 -*-
"""Licence state, server calls, and the local signed grant.

Public functions (module level, exactly as the shared contract specifies):
    status(), activate(serial), reverify(), deactivate_this_device(),
    start_background_refresh(), pro_entitlement(snapshot), masked(serial), clear()

Invariants this module is built around:
  * Nothing is Pro without a locally verified Ed25519 grant matching this serial, this device
    and this product. There is no local serial check and no pattern decides validity.
  * A network or server failure never deletes or downgrades a valid grant. Only a signed
    negative answer, or the grant's own expiry, changes the state.
  * The offline window lives inside the signed grant; it cannot be extended locally.
  * No request is made just because someone asked: `reverify()` honours the server's own
    `reverify_after`, and a `RATE_LIMITED` answer silences the client for six hours.

Device identity (deliberate, do not "fix"): the id is a random value minted on first use and
stored with the licence state. It carries no hardware fingerprint, and no app in the suite has
sold a licence, so there is no existing value to preserve and no migration path. The server binds
a grant to `sha256(device_id)`, which makes the id what a device is: regenerating it would make
the same installation look like a new device and, with a two-device limit, lock the user out of
their own licence. Mint once, keep forever.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import platform
import re
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import appconfig
from .http import HttpsTransport, Response, Transport, TransportError
from .profile import AppProfile

GRANT_PREFIX = "HMZ-LICENSE-GRANT-V1"
GRANT_SCHEMA_VERSION = 1
RATE_LIMIT_BACKOFF_SECONDS = 6 * 3600
MAX_OFFLINE_GRACE_SLACK = 300      # seconds of clock slack accepted on top of the signed window
STATE_SCHEMA = 1
STATE_FILE = "license_state.bin"
MIRROR_DIR_SUFFIX = "_Guard"
MIRROR_FILE = "license_mirror.bin"


class LicenseState(str, Enum):
    UNLICENSED = "unlicensed"
    LICENSED = "licensed"
    OFFLINE_VALID = "offline_valid"
    LAPSED = "lapsed"
    EXPIRED = "expired"
    REVOKED = "revoked"
    REFUNDED = "refunded"
    DISPUTED = "disputed"
    SUBSCRIPTION_ENDED = "subscription_ended"
    INVALID = "invalid"
    WRONG_PRODUCT = "wrong_product"
    DEVICE_LIMIT = "device_limit"
    DEVICE_NOT_REGISTERED = "device_not_registered"
    RATE_LIMITED = "rate_limited"
    NETWORK_ERROR = "network_error"
    SERVER_ERROR = "server_error"
    MAINTENANCE = "maintenance"


PRO_STATES = (LicenseState.LICENSED, LicenseState.OFFLINE_VALID)

# 2100-01-01. A larger timestamp is not a date this app can format, and letting one through would
# raise in the UI rather than fail closed.
_MAX_TIMESTAMP = 4102444800

# Server code -> state. Unknown codes become SERVER_ERROR and keep the raw code in the snapshot.
_CODE_STATES: Dict[str, LicenseState] = {
    "INVALID_LICENSE": LicenseState.INVALID,
    "INVALID_REQUEST": LicenseState.INVALID,
    "UNKNOWN_PRODUCT": LicenseState.INVALID,
    "WRONG_PRODUCT": LicenseState.WRONG_PRODUCT,
    "DEVICE_LIMIT_REACHED": LicenseState.DEVICE_LIMIT,
    "DEVICE_NOT_REGISTERED": LicenseState.DEVICE_NOT_REGISTERED,
    "LICENSE_REVOKED": LicenseState.REVOKED,
    "LICENSE_REFUNDED": LicenseState.REFUNDED,
    "LICENSE_DISPUTED": LicenseState.DISPUTED,
    "SUBSCRIPTION_ENDED": LicenseState.SUBSCRIPTION_ENDED,
    "EXPIRED_LICENSE": LicenseState.EXPIRED,
    "RATE_LIMITED": LicenseState.RATE_LIMITED,
    "SERVER_ERROR": LicenseState.SERVER_ERROR,
    "NOT_FOUND": LicenseState.SERVER_ERROR,
    "FORBIDDEN": LicenseState.REVOKED,
    "MAINTENANCE": LicenseState.MAINTENANCE,
}
_CLEARING_STATES = (
    LicenseState.INVALID, LicenseState.REVOKED, LicenseState.REFUNDED, LicenseState.DISPUTED,
    LicenseState.SUBSCRIPTION_ENDED, LicenseState.EXPIRED,
)


@dataclass(frozen=True)
class LicenseSnapshot:
    state: LicenseState
    product_code: str
    source: str = ""
    expires_at: Optional[int] = None
    verified_at: Optional[int] = None
    reverify_after: Optional[int] = None
    offline_grace_until: Optional[int] = None
    device_limit: Optional[int] = None
    active_devices: Optional[int] = None
    reverify_due: bool = False
    grace_days_left: Optional[int] = None
    last_error_code: str = ""
    tampered: bool = False
    # Appended to preserve the positional constructor contract used by other suite apps.
    license_id: str = ""

    @property
    def is_pro(self) -> bool:
        return self.state in PRO_STATES

    @property
    def needs_server(self) -> bool:
        return self.reverify_due or not self.is_pro


# --------------------------------------------------------------------------- configured profile
_profile: Optional[AppProfile] = None
_transport: Optional[Transport] = None
_clock: Callable[[], float] = time.time
_lock = threading.RLock()


def configure(profile: AppProfile, transport: Optional[Transport] = None,
              clock: Optional[Callable[[], float]] = None) -> None:
    """Bind the package to one app. Safe to call again in tests."""
    global _profile, _transport, _clock
    with _lock:
        _profile = profile
        _transport = transport
        _clock = clock or time.time


def _p() -> AppProfile:
    if _profile is None:
        raise RuntimeError("hmz_licensing.configure(AppProfile(...)) must be called first")
    return _profile


def _t() -> Transport:
    global _transport
    profile = _p()
    if _transport is None:
        _transport = HttpsTransport(profile.origin, profile.user_agent)
    return _transport


# --------------------------------------------------------------------------- device identity
def new_device_id() -> str:
    """A random identifier for this installation, in the HMZ display form.

    Random on purpose: the server binds a grant to sha256(device_id), and a random id carries no
    hardware fingerprint. It is stored on first use and never regenerated.
    """
    raw = uuid.uuid4().hex.upper()
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"


def device_id() -> str:
    profile = _p()
    if profile.device_id:
        return profile.device_id
    stored = _read_state().get("device_id")
    if isinstance(stored, str) and stored:
        return stored
    generated = new_device_id()
    with _lock:
        state = _read_state()
        state["device_id"] = generated
        state["product_code"] = profile.product_code
        state["last_seen"] = int(_clock())
        _write_state(state)
    return generated


def device_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def license_fingerprint(serial: str) -> str:
    return hashlib.sha256(serial.strip().upper().encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- storage
def _state_paths() -> Tuple[Path, Path]:
    profile = _p()
    base = Path(profile.data_dir)
    base.mkdir(parents=True, exist_ok=True)
    mirror = base.parent / (base.name + MIRROR_DIR_SUFFIX)
    mirror.mkdir(parents=True, exist_ok=True)
    return base / STATE_FILE, mirror / MIRROR_FILE


def _dpapi(data: bytes, protect: bool) -> Optional[bytes]:
    """Windows DPAPI round-trip. Returns None when unavailable (non-Windows, or API failure)."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        buffer = ctypes.create_string_buffer(data, len(data))
        blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
        extra = None
        if protect:
            ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
        else:
            ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
        if not ok:
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _salt_path() -> Path:
    return Path(_p().data_dir) / "install.salt"


def _install_salt() -> bytes:
    """A random per-installation salt, stored in clear next to the state file.

    It is not a secret: it only has to be stable, so the same install can reopen its own state.
    It must not come from the state itself - the state is encrypted with the key this feeds, so
    reading the state here would recurse forever.
    """
    path = _salt_path()
    try:
        raw = path.read_bytes()
        if len(raw) >= 16:
            return raw[:32]
    except Exception:
        pass
    raw = os.urandom(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".salt.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception as exc:
        _p().log_exception(exc, "install salt write failed")
    return raw


def _state_key() -> bytes:
    """AES key for the local state: installation-bound, product-bound, derived from the salt."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    ikm = _install_salt() + b"HMZ-LICENCE-STATE-V1"
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=_p().product_code.encode("utf-8"),
                info=b"hmz-licensing-state").derive(ikm)


def _seal(raw: bytes) -> bytes:
    """AES-256-GCM, then DPAPI on Windows. The serial is never written in clear, on any platform."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    sealed = nonce + AESGCM(_state_key()).encrypt(nonce, raw, b"hmz-licensing")
    protected = _dpapi(sealed, protect=True)
    return (b"HMZDPAPI1" + protected) if protected else (b"HMZAESGCM1" + sealed)


def _unseal(body: bytes) -> Optional[bytes]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if body.startswith(b"HMZDPAPI1"):
        inner = _dpapi(body[9:], protect=False)
        if inner is None:
            return None
        body = b"HMZAESGCM1" + inner
    if not body.startswith(b"HMZAESGCM1"):
        return None
    payload = body[10:]
    if len(payload) < 13:
        return None
    nonce, ciphertext = payload[:12], payload[12:]
    try:
        return AESGCM(_state_key()).decrypt(nonce, ciphertext, b"hmz-licensing")
    except Exception:
        return None


def _write_state(state: Dict[str, Any]) -> None:
    payload = dict(state)
    payload["schema"] = STATE_SCHEMA
    payload.setdefault("last_seen", int(_clock()))
    payload["last_seen"] = max(int(payload.get("last_seen") or 0), int(_clock()))
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    body = _seal(raw)
    for path in _state_paths():
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(body)
            os.replace(tmp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            _p().log_exception(exc, "license state write failed")


def _read_one(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not path.is_file():
            return None
        body = path.read_bytes()
    except Exception:
        return None
    try:
        plain = _unseal(body)
        if plain is None:
            return {"_unreadable": True}
        data = json.loads(plain.decode("utf-8"))
    except Exception:
        return {"_unreadable": True}
    if not isinstance(data, dict):
        return {"_unreadable": True}
    if data.get("product_code") not in (None, _p().product_code):
        return {"_unreadable": True}   # another product's file, never usable here
    return data


def record_revocations(license_ids) -> int:
    """Add licence ids revoked by a signed document (the v2 manifest carries them).

    The list is only ever accepted from a document that already passed Ed25519 verification; this
    function trusts its caller for that. Returns how many ids are now known.
    """
    if not isinstance(license_ids, (list, tuple, set)):
        return 0
    ids = {str(value) for value in license_ids if isinstance(value, str) and value}
    if not ids:
        return 0
    with _lock:
        state = _read_state()
        known = set(state.get("revoked") or [])
        state["revoked"] = sorted(known | ids)
        _write_state(state)
        return len(state["revoked"])


def revoked_ids() -> list:
    return list(_read_state().get("revoked") or [])


def _read_state() -> Dict[str, Any]:
    paths = _state_paths()
    good = [s for s in (_read_one(paths[0]), _read_one(paths[1])) if s is not None and not s.get("_unreadable")]
    bad = any(s is not None and s.get("_unreadable") for s in (_read_one(paths[0]), _read_one(paths[1])))
    if not good:
        return {"tampered": bool(bad)} if bad else {}
    state = dict(max(good, key=lambda s: int(s.get("last_seen") or 0)))
    if bad:   # one damaged copy: restore it from the good one, keep working
        state["tampered"] = True
    return state


# --------------------------------------------------------------------------- signatures
def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def b64_decode(value: str) -> bytes:
    """Decode base64 in either alphabet. The server emits standard base64; local tooling emits
    URL-safe. Both are the same 32/64 raw bytes, so a strict single-alphabet decode would reject
    valid signatures and keys."""
    text = "".join(str(value).split())
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, TypeError):
        return base64.urlsafe_b64decode(text)


def verify_signature(public_key_b64: str, prefix: str, document: Dict[str, Any], signature_b64: str) -> bool:
    try:
        key = b64_decode(public_key_b64)
        signature = b64_decode(signature_b64)
        if len(key) != 32 or len(signature) != 64:
            return False
        Ed25519PublicKey.from_public_bytes(key).verify(
            signature, prefix.encode("utf-8") + b"\n" + canonical_json(document))
        return True
    except (InvalidSignature, ValueError, TypeError, KeyError):
        return False


def as_number(value: Any, *, minimum: Optional[int] = None, maximum: Optional[int] = None) -> Optional[int]:
    """Read a number the way a JSON round-trip actually delivers it.

    The server is ours but the document is not always typed: a float, or a numeric string after a
    form round-trip, used to be refused outright, which silently dropped a paying customer out of
    Pro until the next good check. A bool is never a number here (True == 1 in Python), and
    anything that cannot be read as a finite number returns None.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        number = int(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            parsed = float(text)
        except ValueError:
            return None
        if parsed != parsed or parsed in (float("inf"), float("-inf")):
            return None
        number = int(parsed)
    else:
        return None
    if minimum is not None and number < minimum:
        return None
    if maximum is not None and number > maximum:
        return None
    return number


def _grant_is_valid(grant: Any, signature: Any, serial: str, device: str, public_key_b64: str) -> bool:
    if not isinstance(grant, dict) or not isinstance(signature, str):
        return False
    profile = _p()
    if grant.get("schema_version") != GRANT_SCHEMA_VERSION or grant.get("product_code") != profile.product_code:
        return False
    if grant.get("status") != "active":
        return False
    if not hmac_compare(str(grant.get("license_fingerprint") or ""), license_fingerprint(serial)):
        return False
    if not hmac_compare(str(grant.get("device_fingerprint") or ""), device_fingerprint(device)):
        return False
    # Numbers are coerced rather than required to be typed integers: a float or a numeric string is
    # the same instant, and refusing it would lock a paying customer out until the next good check.
    # The signature already binds the exact bytes, so this is about reading, not trusting.
    numbers: Dict[str, int] = {}
    for field_name in ("issued_at", "verified_at", "reverify_after", "offline_grace_until"):
        value = as_number(grant.get(field_name), minimum=0, maximum=_MAX_TIMESTAMP)
        if value is None:
            return False
        numbers[field_name] = value
    for field_name in ("device_limit", "active_devices"):
        raw = grant.get(field_name)
        if raw is None:
            continue
        value = as_number(raw, minimum=0, maximum=1_000_000)
        if value is None:
            return False
        numbers[field_name] = value
    expires = grant.get("license_expires_at")
    if expires is not None:
        value = as_number(expires, minimum=1, maximum=_MAX_TIMESTAMP)
        if value is None:
            return False
        numbers["license_expires_at"] = value
    if numbers["offline_grace_until"] < numbers["verified_at"]:
        return False
    if numbers["offline_grace_until"] - numbers["verified_at"] > 400 * 86400:
        return False
    key = public_key_b64 or profile.license_public_key_b64
    if not key:
        return False
    return verify_signature(key, GRANT_PREFIX, grant, signature)


def hmac_compare(left: str, right: str) -> bool:
    import hmac as _hmac

    return _hmac.compare_digest(left, right)


# --------------------------------------------------------------------------- snapshot
def _snapshot_from_state(state: Dict[str, Any]) -> LicenseSnapshot:
    profile = _p()
    now = effective_now(state)
    grant = state.get("grant") if isinstance(state.get("grant"), dict) else None
    signature = state.get("signature") if isinstance(state.get("signature"), str) else ""
    serial = state.get("serial") if isinstance(state.get("serial"), str) else ""
    device = state.get("device_id") if isinstance(state.get("device_id"), str) else device_id()
    public_key = state.get("public_key_b64") if isinstance(state.get("public_key_b64"), str) else ""
    last_result = state.get("last_result") if isinstance(state.get("last_result"), str) else ""
    last_error = state.get("last_error_code") if isinstance(state.get("last_error_code"), str) else ""

    if not grant and last_result == "maintenance":
        return LicenseSnapshot(state=LicenseState.MAINTENANCE, product_code=profile.product_code,
                               last_error_code=last_error or "MAINTENANCE",
                               tampered=bool(state.get("tampered")))
    if not grant:
        if last_result == "server":
            return LicenseSnapshot(state=LicenseState.SERVER_ERROR, product_code=profile.product_code,
                                   last_error_code=last_error, tampered=bool(state.get("tampered")))
        if last_result == "network":
            return LicenseSnapshot(state=LicenseState.NETWORK_ERROR, product_code=profile.product_code,
                                   last_error_code=last_error, tampered=bool(state.get("tampered")))
        if last_result == "rate_limited":
            # Its own state, never LAPSED: a rate limit says nothing about this licence, and telling
            # someone their offline window ran out when the server simply asked us to slow down is a
            # false statement about their purchase.
            return LicenseSnapshot(state=LicenseState.RATE_LIMITED, product_code=profile.product_code,
                                   last_error_code=last_error or "RATE_LIMITED",
                                   tampered=bool(state.get("tampered")))
        if last_result == "deactivated":
            # A deliberate removal by the user is not an expiry. Nothing is pending, nothing lapsed.
            return LicenseSnapshot(state=LicenseState.UNLICENSED, product_code=profile.product_code,
                                   last_error_code="DEACTIVATED", tampered=bool(state.get("tampered")))
        if not serial:
            state_name = LicenseState.UNLICENSED
        elif last_result == "rejected":
            # Keep the server's own reason (revoked, refunded, expired...), not a generic invalid.
            rejected = str(state.get("rejected_state") or "")
            state_name = _CODE_STATES.get(rejected.upper(), LicenseState.INVALID)
        else:
            state_name = LicenseState.LAPSED       # serial kept, needs the server to continue
        return LicenseSnapshot(
            state=state_name, product_code=profile.product_code, last_error_code=last_error,
            tampered=bool(state.get("tampered")),
        )
    if not _grant_is_valid(grant, signature, serial, device, public_key):
        return LicenseSnapshot(state=LicenseState.INVALID, product_code=profile.product_code,
                               last_error_code=last_error or "grant_invalid",
                               tampered=bool(state.get("tampered")))

    license_id = str(grant.get("license_id") or "")
    if license_id and license_id in (state.get("revoked") or []):
        return LicenseSnapshot(state=LicenseState.REVOKED, product_code=profile.product_code,
                               source=str(grant.get("license_source") or ""),
                               verified_at=as_number(grant.get("verified_at"), minimum=0) or None,
                               last_error_code="LICENSE_REVOKED", tampered=bool(state.get("tampered")))
    expires = as_number(grant.get("license_expires_at"))
    grace = as_number(grant.get("offline_grace_until"), minimum=0) or 0
    verified_at = as_number(grant.get("verified_at"), minimum=0) or 0
    reverify_after = as_number(grant.get("reverify_after"), minimum=0) or (verified_at + 7 * 86400)
    reverify_due = now >= reverify_after
    grace_days_left = max(0, int((grace - now) // 86400)) if grace else None

    if expires is not None and now > expires:
        state_name = LicenseState.EXPIRED
    elif grace and now > grace:
        state_name = LicenseState.LAPSED          # needs the server to continue
    elif last_result in ("network", "server", "rate_limited", "maintenance"):
        state_name = LicenseState.OFFLINE_VALID
    else:
        state_name = LicenseState.LICENSED
    return LicenseSnapshot(
        state=state_name, product_code=profile.product_code, license_id=license_id,
        source=str(grant.get("license_source") or state.get("source") or ""),
        expires_at=expires or None,
        verified_at=verified_at or None,
        reverify_after=reverify_after or None,
        offline_grace_until=grace or None,
        device_limit=as_number(grant.get("device_limit"), minimum=0),
        active_devices=as_number(grant.get("active_devices"), minimum=0),
        reverify_due=reverify_due, grace_days_left=grace_days_left,
        last_error_code=last_error, tampered=bool(state.get("tampered")),
    )


# --------------------------------------------------------------------------- public: local
def effective_now(state: Dict[str, Any]) -> int:
    """The clock the licence decisions use: the wall clock, never below the stored high-water mark.

    Without this, moving the system clock backwards extends an offline grant and postpones
    `reverify_after` - both are read from the clock. The mark only ever moves forward, and it is
    written with every state change (and at most hourly from status()).
    """
    return max(int(_clock()), int(state.get("last_seen") or 0))


def status() -> LicenseSnapshot:
    """Local only: one file read plus signature verification. Safe on a UI thread.

    The stored high-water timestamp advances here (at most once an hour) so that winding the
    clock backwards cannot revive an expired grace window.
    """
    with _lock:
        state = _read_state()
        now = int(_clock())
        if now - int(state.get("last_seen") or 0) > 3600:
            state["last_seen"] = now
            _write_state(state)
        return _snapshot_from_state(state)


def masked(serial: str) -> str:
    text = (serial or "").strip()
    if len(text) <= 8:
        return "…" if text else ""
    return f"{text[:4]}…{text[-4:]}"


def stored_serial_masked() -> str:
    """The stored serial, masked, for display. Local only: one file read, no network.

    Apps must never reach into the state file themselves, and must never show the full serial.
    """
    with _lock:
        return masked(str(_read_state().get("serial") or ""))


def pro_entitlement(snapshot: Optional[LicenseSnapshot] = None, distribution=None) -> bool:
    """Whether Pro features are unlocked.

    Policy: the Microsoft Store edition is the free edition. A packaged copy behaves exactly like a
    portable one - the same free allowance, and Pro only with a key bought outside the Store. The
    Store owns the listing and the updates, not the licence.

    This used to return True for a packaged copy, which gave the paid edition away to anyone who
    installed from the Store. `distribution` is still accepted so callers do not have to change,
    but the answer no longer depends on it.
    """
    snap = snapshot if snapshot is not None else status()
    return snap.is_pro


def clear() -> None:
    """Forget the local licence. No server call.

    Free-usage counters and the device id survive: wiping a licence must not hand anyone a fresh
    allowance, and the installation keeps its identity so the server still sees one device.
    """
    with _lock:
        state = _read_state()
        keep = {k: state[k] for k in ("counters", "device_id") if k in state}
        keep["product_code"] = _p().product_code
        keep["last_result"] = "cleared"
        keep["last_error_code"] = ""
        keep["last_seen"] = int(_clock())
        _write_state(keep)


# --------------------------------------------------------------------------- public: network
def _post(endpoint: str, body: Dict[str, Any], timeout: float = 8.0) -> Response:
    return _t().request("POST", endpoint, body, timeout)


def _type_hint(serial: str) -> str:
    """Which `license_type` the activate/check body should carry.

    Private on purpose: this is request routing, never validity. A wrong hint costs one rejected
    request; only a signed grant from the server can make a serial valid.
    """
    profile = _p()
    upper = serial.strip().upper()
    return "manual" if upper.startswith(f"HMZ-{profile.product_code}-") else "gumroad"


def _config(transport: Optional[Transport] = None, timeout: float = 8.0):
    profile = _p()
    try:
        return appconfig.fetch(transport or _t(), profile.origin, profile.product_code, timeout)
    except (appconfig.ConfigError, TransportError):
        return None


def _request_body(serial: str, operation: str) -> Dict[str, Any]:
    profile = _p()
    body = {
        "product_code": profile.product_code,
        "license_type": _type_hint(serial),
        "license_key": serial.strip(),
        "device_id": device_id(),
        "device_name": (platform.node() or "Windows Device")[:80],
        "app_version": profile.app_version,
    }
    if operation == "deactivate-device":
        body.pop("app_version", None)
    return body


def feature_entitlement_request_body() -> Dict[str, Any]:
    """Build the Worker request without exposing a serial to the UI or logs.

    Free devices identify themselves by product + device. Pro devices additionally send the
    serial in this in-memory HTTPS request so the Worker can resolve the issued license UUID.
    """
    profile = _p()
    with _lock:
        state = _read_state()
        serial = state.get("serial") if isinstance(state.get("serial"), str) else ""
        snapshot = _snapshot_from_state(state)
        if snapshot.is_pro and serial:
            return _request_body(serial, "check")
        return {"product_code": profile.product_code, "device_id": device_id(),
                "app_version": profile.app_version}


def _state_from_response(response: Response) -> Tuple[LicenseState, str, Optional[Dict[str, Any]], str]:
    """(state, code, grant, signature) from a server answer."""
    body = response.body or {}
    code = str(body.get("code") or "")
    if response.status >= 500:
        return LicenseState.SERVER_ERROR, code or f"HTTP_{response.status}", None, ""
    if response.status >= 400 or body.get("ok") is False:
        return _CODE_STATES.get(code.upper(), LicenseState.SERVER_ERROR), code, None, ""
    grant = body.get("grant")
    signature = body.get("signature")
    if body.get("ok") is not True or body.get("signature_algorithm") != "Ed25519" or not isinstance(grant, dict) or not isinstance(signature, str):
        return LicenseState.SERVER_ERROR, "malformed_grant", None, ""
    return LicenseState.LICENSED, "ok", grant, signature


def _store_grant(serial: str, grant: Dict[str, Any], signature: str, result: str, code: str = "ok") -> None:
    profile = _p()
    state = _read_state()
    state.update(
        product_code=profile.product_code,
        device_id=device_id(),
        serial=serial.strip(),
        source=str(grant.get("license_source") or _type_hint(serial)),
        grant=grant,
        signature=signature,
        public_key_b64=profile.license_public_key_b64,
        verified_at=int(grant.get("verified_at") or _clock()),
        reverify_after=int(grant.get("reverify_after") or 0) or None,
        offline_grace_until=int(grant.get("offline_grace_until") or 0) or None,
        last_result=result,
        last_error_code=code,
        backoff_until=0,
    )
    _write_state(state)


def _record_result(result: str, code: str, clear_grant: bool = False, serial: str = "") -> None:
    state = _read_state()
    state["last_result"] = result
    state["last_error_code"] = code
    if result == "rejected":
        state["rejected_state"] = code
    if serial and not state.get("serial"):
        state["serial"] = serial.strip()
        state["device_id"] = device_id()
        state["product_code"] = _p().product_code
    if clear_grant:
        state.pop("grant", None)
        state.pop("signature", None)
        state["rejected_at"] = int(_clock())
        state["rejected_state"] = code
    if result == "rate_limited":
        state["backoff_until"] = int(_clock()) + RATE_LIMIT_BACKOFF_SECONDS
    _write_state(state)


def _apply_answer(serial: str, response: Response) -> LicenseSnapshot:
    state_name, code, grant, signature = _state_from_response(response)
    if grant is not None:
        if not _grant_is_valid(grant, signature, serial, device_id(), _p().license_public_key_b64):
            _record_result("rejected", "grant_verification_failed", clear_grant=True, serial=serial)
            return _snapshot_from_state(_read_state())
        _store_grant(serial, grant, signature, "ok")
        return _snapshot_from_state(_read_state())
    if state_name is LicenseState.RATE_LIMITED:
        _record_result("rate_limited", code, serial=serial)
        return _snapshot_from_state(_read_state())
    if state_name is LicenseState.MAINTENANCE:
        _record_result("maintenance", code, serial=serial)
        return _snapshot_from_state(_read_state())
    _record_result("server" if state_name is LicenseState.SERVER_ERROR else "rejected", code,
                   clear_grant=state_name in _CLEARING_STATES, serial=serial)
    return _snapshot_from_state(_read_state())


def activate(serial: str) -> LicenseSnapshot:
    """Activate a serial with the server. Blocking: call from a worker thread."""
    text = str(serial).strip() if serial is not None else ""
    if not text or len(text) > 4096:
        _record_result("rejected", "empty_serial", clear_grant=False)
        return _snapshot_from_state(_read_state())
    with _lock:
        config = _config()
        if config is not None and config.maintenance:
            _record_result("maintenance", "MAINTENANCE")
            return _snapshot_from_state(_read_state())
        endpoint = config.activation_endpoint if config else _p().origin + "/api/v1/licenses/activate"
    try:
        response = _post(endpoint, _request_body(text, "activate"))
    except TransportError as exc:
        _record_result("network", exc.code)
        return _snapshot_from_state(_read_state())
    with _lock:
        return _apply_answer(text, response)


def reverify() -> LicenseSnapshot:
    """Re-check the stored serial with the server. Honours the server's reverify_after and backoff."""
    with _lock:
        state = _read_state()
        serial = state.get("serial") if isinstance(state.get("serial"), str) else ""
        if not serial:
            return _snapshot_from_state(state)
        snapshot = _snapshot_from_state(state)
        backoff_until = int(state.get("backoff_until") or 0)
        if int(_clock()) < backoff_until:
            return snapshot                      # still inside the rate-limit silence
        if not snapshot.reverify_due and snapshot.is_pro and not state.get("_force"):
            return snapshot                      # the policy says nothing is due
        config = _config()
        endpoint = config.check_endpoint if config else _p().origin + "/api/v1/licenses/check"
    try:
        response = _post(endpoint, _request_body(serial, "check"))
    except TransportError as exc:
        _record_result("network", exc.code)
        return _snapshot_from_state(_read_state())
    with _lock:
        snapshot = _apply_answer(serial, response)
        if snapshot.state is LicenseState.DEVICE_NOT_REGISTERED:
            # The server no longer knows this device: re-register by activating once.
            try:
                response = _post(_p().origin + "/api/v1/licenses/activate", _request_body(serial, "activate"))
                return _apply_answer(serial, response)
            except TransportError as exc:
                _record_result("network", exc.code)
                return _snapshot_from_state(_read_state())
        return snapshot


def deactivate_this_device() -> LicenseSnapshot:
    with _lock:
        state = _read_state()
        serial = state.get("serial") if isinstance(state.get("serial"), str) else ""
        if not serial:
            return _snapshot_from_state(state)
        config = _config()
        endpoint = config.deactivate_endpoint if config else _p().origin + "/api/v1/licenses/deactivate-device"
    try:
        response = _post(endpoint, _request_body(serial, "deactivate-device"))
    except TransportError as exc:
        _record_result("network", exc.code)
        return _snapshot_from_state(_read_state())
    body = response.body or {}
    if response.status < 400 and body.get("ok") is not False:
        with _lock:
            state = _read_state()
            state.pop("grant", None)
            state.pop("signature", None)
            # The serial goes too: keeping it would report "lapsed", as if a licence were pending
            # and the offline window had run out, to someone who just removed it on purpose.
            state.pop("serial", None)
            state.pop("source", None)
            state["last_result"] = "deactivated"
            state["last_error_code"] = "ok"
            _write_state(state)
    return status()


def start_background_refresh() -> LicenseSnapshot:
    """Return status() now and, if the policy says a check is due, do it on one worker thread."""
    snapshot = status()
    if not snapshot.needs_server:
        return snapshot

    def _work() -> None:
        try:
            reverify()
        except Exception as exc:          # never let a background thread surface anything
            _p().log_exception(exc, "background licence refresh")

    threading.Thread(target=_work, name="hmz-licence-refresh", daemon=True).start()
    return snapshot
