# -*- coding: utf-8 -*-
"""Fail-closed persistent state for signed feature entitlement documents."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

STATE_NAME = "entitlement-state.json"
STATE_SCHEMA = 1
MIRROR_SUFFIX = "-mirror"
TRANSITIONAL = "transitional"
MANDATORY = "mandatory"
_lock = threading.RLock()


class StateUnavailable(RuntimeError):
    pass


def _paths(data_dir: Path) -> Tuple[Path, Path]:
    base = Path(data_dir)
    return base / STATE_NAME, base.parent / (base.name + MIRROR_SUFFIX) / STATE_NAME


def _read(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "absent"
    except (OSError, ValueError):
        return None, "corrupt"
    return (value, "ok") if isinstance(value, dict) else (None, "corrupt")


def _validated(raw: Dict[str, Any]):
    if raw.get("schema", STATE_SCHEMA) != STATE_SCHEMA:
        return None
    state = dict(raw)
    if state.get("mode", TRANSITIONAL) not in (TRANSITIONAL, MANDATORY):
        return None
    for name in ("mode_version", "last_sequence", "written_at", "last_seen_wall",
                 "override_sequence"):
        value = state.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
    for name in ("accepted", "overrides", "override_documents", "sequence_by_binding",
                 "digest_by_binding"):
        value = state.get(name, {})
        if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
            return None
    if any(not isinstance(v, bool) for v in state.get("accepted", {}).values()):
        return None
    if any(not isinstance(v, bool) for v in state.get("overrides", {}).values()):
        return None
    if any(not isinstance(v, dict) for v in state.get("override_documents", {}).values()):
        return None
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0
           for v in state.get("sequence_by_binding", {}).values()):
        return None
    if any(not isinstance(v, str) for v in state.get("digest_by_binding", {}).values()):
        return None
    for name in ("last_digest", "signature", "override_digest"):
        if not isinstance(state.get(name, ""), str):
            return None
    if state.get("document") is not None and not isinstance(state.get("document"), dict):
        return None
    state.setdefault("mode", TRANSITIONAL)
    state.setdefault("mode_version", 0)
    state.setdefault("accepted", {})
    state.setdefault("overrides", {})
    state.setdefault("override_documents", {})
    state.setdefault("sequence_by_binding", {})
    state.setdefault("digest_by_binding", {})
    state.setdefault("last_sequence", 0)
    state.setdefault("last_digest", "")
    state.setdefault("signature", "")
    state.setdefault("written_at", 0)
    state.setdefault("last_seen_wall", 0)
    state.setdefault("document", None)
    return state


def load(data_dir: Path) -> Dict[str, Any]:
    if data_dir is None:
        return {"_status": "unavailable"}
    primary, mirror = _paths(data_dir)
    with _lock:
        first, fs = _read(primary)
        second, ss = _read(mirror)
    valid = []
    invalid = False
    for raw in (first, second):
        if raw is not None:
            checked = _validated(raw)
            if checked is None:
                invalid = True
            else:
                valid.append(checked)
    if valid:
        best = max(valid, key=lambda item: int(item.get("written_at", 0)))
        best["_status"] = "ok"
        return best
    corrupt = invalid or "corrupt" in (fs, ss)
    return {"_status": "corrupt" if corrupt else "absent", "mode": TRANSITIONAL,
            "mode_version": 0, "accepted": {}, "overrides": {}, "override_documents": {},
            "sequence_by_binding": {}, "digest_by_binding": {}, "last_sequence": 0,
            "last_digest": "", "signature": "", "written_at": 0, "last_seen_wall": 0,
            "document": None}


def save(data_dir: Path, state: Dict[str, Any]) -> bool:
    if data_dir is None or state.get("_status") in ("corrupt", "unavailable"):
        return False
    previous = load(data_dir)
    if previous.get("_status") == "corrupt":
        return False
    payload = {k: v for k, v in state.items() if not k.startswith("_")}
    payload["schema"] = STATE_SCHEMA
    payload["written_at"] = max(int(time.time()), int(previous.get("written_at", 0)) + 1)
    if _validated(payload) is None:
        return False
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    primary, mirror = _paths(data_dir)
    written = 0
    with _lock:
        for path in (primary, mirror):
            try:
                if path.exists() and _read(path)[1] == "corrupt":
                    path.with_suffix(".corrupt.json").write_text(
                        path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            except OSError:
                pass
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_text(encoded, encoding="utf-8")
                os.replace(tmp, path)
                written += 1
            except OSError:
                continue
    return written > 0


def binding_key(product_code: str, license_id: str, device_id: str) -> str:
    return f"{product_code}|{license_id}|{device_id}"


def override_key(product_code: str, license_id: str, device_id: str, feature_id: str) -> str:
    return binding_key(product_code, license_id, device_id) + "|" + feature_id


def mode(state: Dict[str, Any]) -> str:
    return MANDATORY if state.get("mode") == MANDATORY else TRANSITIONAL


def ever_accepted(state: Dict[str, Any], product_code: str, license_id: str, device_id: str) -> bool:
    return bool((state.get("accepted") or {}).get(binding_key(product_code, license_id, device_id)))


def override(state: Dict[str, Any], product_code: str, license_id: str, device_id: str,
             feature_id: str) -> Optional[bool]:
    value = (state.get("overrides") or {}).get(override_key(product_code, license_id, device_id, feature_id))
    return value if isinstance(value, bool) else None


def override_document(state: Dict[str, Any], feature_id: str):
    value = (state.get("override_documents") or {}).get(feature_id)
    return value if isinstance(value, dict) else None
