# -*- coding: utf-8 -*-
"""Strict verifier for signed per-device feature entitlement documents."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Set, Tuple

from hmz_licensing.license import canonical_json, verify_signature

ENTITLEMENT_PREFIX = "HMZ-FEATURE-ENTITLEMENTS-V1"
LEGACY_ENTITLEMENT_PREFIX = "HMZ-VSP-ENTITLEMENT-V1"
ACCEPTED_PREFIXES = (ENTITLEMENT_PREFIX, LEGACY_ENTITLEMENT_PREFIX)
ALGORITHM = "Ed25519"
REQUIRED_FIELDS = ("product_code", "license_id", "issued_at", "expires_at", "sequence", "features")


class DocumentState(str, Enum):
    ABSENT = "absent"
    VALID = "valid"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    BAD_SIGNATURE = "bad_signature"
    STALE_SEQUENCE = "stale_sequence"
    MISMATCH = "mismatch"
    MALFORMED = "malformed"
    CORRUPT = "corrupt"


@dataclass(frozen=True)
class EntitlementDocument:
    product_code: str
    license_id: str
    device_id: str
    issued_at: int
    expires_at: int
    sequence: int
    features: Dict[str, bool]
    signature: str
    body: Dict[str, Any] = field(default_factory=dict)

    def digest(self) -> str:
        raw = canonical_json(self.body)
        return hashlib.sha256(raw if isinstance(raw, bytes) else raw.encode("utf-8")).hexdigest()

    def allows(self, feature_id: str) -> bool:
        return self.features.get(feature_id) is True


@dataclass(frozen=True)
class Evaluation:
    state: DocumentState
    document: Optional[EntitlementDocument]
    detail: str = ""

    @property
    def usable(self) -> bool:
        return self.state is DocumentState.VALID and self.document is not None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unwrap(payload: Any):
    if not isinstance(payload, Mapping):
        return None, None, "payload is not an object"
    body = dict(payload)
    if "entitlements" in body:
        if body.get("ok") is False:
            return None, None, "server returned a negative response"
        if body.get("algorithm") not in (None, ALGORITHM):
            return None, None, "unsupported signature algorithm"
        inner = body.get("entitlements")
        if not isinstance(inner, Mapping):
            return None, None, "entitlements is not an object"
        signature = body.get("signature")
        return dict(inner), signature if isinstance(signature, str) else None, ""
    signature = body.pop("signature", None)
    return body, signature if isinstance(signature, str) else None, ""


def parse(payload: Any, known_features: Optional[Set[str]] = None):
    body, signature, problem = _unwrap(payload)
    if body is None:
        return None, problem
    for name in REQUIRED_FIELDS:
        if name not in body:
            return None, "missing " + name
    if not any(k in body for k in ("device_fingerprint", "device_id")):
        return None, "missing device identity"
    if not isinstance(body.get("product_code"), str) or not body["product_code"].strip():
        return None, "invalid product_code"
    plan_code = body.get("plan_code")
    if plan_code is not None and plan_code not in ("free", "pro"):
        return None, "unsupported plan_code"
    raw_license = body.get("license_id")
    if raw_license is None and plan_code == "free":
        license_id = ""
    elif isinstance(raw_license, str):
        license_id = raw_license
    else:
        return None, "invalid license_id"
    if plan_code == "pro" and not license_id.strip():
        return None, "Pro entitlement has no license_id"
    if plan_code == "free" and license_id.strip():
        return None, "Free entitlement unexpectedly has a license_id"
    for name in ("issued_at", "expires_at", "sequence"):
        if not _is_int(body.get(name)):
            return None, name + " must be an integer"
    if body["sequence"] < 1 or body["issued_at"] >= body["expires_at"]:
        return None, "invalid sequence or validity interval"
    raw_features = body.get("features")
    if not isinstance(raw_features, Mapping):
        return None, "features must be an object"
    features: Dict[str, bool] = {}
    for feature_id, value in raw_features.items():
        if not isinstance(feature_id, str) or not feature_id:
            return None, "invalid feature id"
        if known_features is not None and feature_id not in known_features:
            return None, "unknown feature " + feature_id
        if isinstance(value, bool):
            enabled = value
        elif isinstance(value, Mapping) and isinstance(value.get("enabled"), bool):
            if value.get("feature_id") not in (None, feature_id):
                return None, "feature id mismatch"
            enabled = value["enabled"]
        else:
            return None, "invalid feature value for " + feature_id
        features[feature_id] = enabled
    fingerprint = body.get("device_fingerprint")
    if fingerprint is None:
        legacy = body.get("device_id")
        if not isinstance(legacy, str) or not legacy:
            return None, "invalid device_id"
        fingerprint = device_fingerprint(legacy)
    if (not isinstance(fingerprint, str) or len(fingerprint) != 64
            or any(ch not in "0123456789abcdef" for ch in fingerprint.lower())):
        return None, "invalid device_fingerprint"
    if not isinstance(signature, str) or not signature:
        return None, "missing signature"
    return EntitlementDocument(body["product_code"], license_id, fingerprint,
                               body["issued_at"], body["expires_at"], body["sequence"],
                               features, signature, body), ""


def device_fingerprint(device_id: str) -> str:
    return hashlib.sha256(str(device_id).encode("utf-8")).hexdigest()


def verify(document: EntitlementDocument, public_key_b64: str) -> bool:
    if not public_key_b64:
        return False
    return any(verify_signature(public_key_b64, prefix, document.body, document.signature)
               for prefix in ACCEPTED_PREFIXES)


def evaluate(payload: Any, *, public_key_b64: str, product_code: str, license_id: str,
             device_id: str, known_features: Optional[Set[str]] = None,
             last_sequence: int = 0, last_digest: str = "", now: int = 0) -> Evaluation:
    if payload is None:
        return Evaluation(DocumentState.ABSENT, None, "no document")
    document, problem = parse(payload, known_features)
    if document is None:
        return Evaluation(DocumentState.MALFORMED, None, problem)
    if not public_key_b64 or not verify(document, public_key_b64):
        return Evaluation(DocumentState.BAD_SIGNATURE, document, "signature verification failed")
    if document.product_code != product_code or document.license_id != license_id:
        return Evaluation(DocumentState.MISMATCH, document, "product or licence identity mismatch")
    if document.device_id != device_fingerprint(device_id):
        return Evaluation(DocumentState.MISMATCH, document, "device fingerprint mismatch")
    if last_sequence and document.sequence <= last_sequence:
        return Evaluation(DocumentState.STALE_SEQUENCE, document, "sequence is not strictly increasing")
    if now and document.issued_at > now:
        return Evaluation(DocumentState.NOT_YET_VALID, document, "issued in the future")
    if now and document.expires_at <= now:
        return Evaluation(DocumentState.EXPIRED, document, "document expired")
    return Evaluation(DocumentState.VALID, document, "")
