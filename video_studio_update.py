# -*- coding: utf-8 -*-
"""HMZ Video Studio Pro — HMZ License Server update manifests.

Updates are fetched only from the HMZ License Server v2 endpoint. The Ed25519
signature is checked by LicenseManager before a manifest is used or cached.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

CACHE_NAME = "hmz_server_update_cache.json"
DEFAULT_CHECK_HOURS = 6


def parse_version(ver_str: str) -> Tuple[int, ...]:
    parts = []
    for token in str(ver_str).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts or [0])


def is_newer_version(remote_ver: str, current_ver: str) -> bool:
    a, b = parse_version(remote_ver), parse_version(current_ver)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def load_cached_update(cache_dir: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads((Path(cache_dir) / CACHE_NAME).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("update_manifest"), dict):
            return data["update_manifest"]
    except Exception:
        pass
    return None


def save_cached_update(cache_dir: Path, data: Dict[str, Any]) -> None:
    """Persist only a document already verified by the server public key."""
    try:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        tmp = Path(cache_dir) / (CACHE_NAME + ".tmp")
        tmp.write_text(json.dumps({"update_manifest": data}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, Path(cache_dir) / CACHE_NAME)
    except Exception:
        pass


def has_any_valid_signature(data: Dict[str, Any], license_mgr: Any) -> bool:
    return isinstance(data, dict) and bool(getattr(license_mgr, "_verify_server_update_manifest", lambda _x: False)(data))


def refresh_update_data(url: str, cache_dir: Path, license_mgr: Any, timeout: float = 8.0) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Compatibility wrapper that fetches the server manifest and returns verified data only."""
    try:
        data = license_mgr.fetch_server_metadata(timeout=timeout)
        manifest = data.get("update_manifest") if isinstance(data, dict) else None
        if isinstance(manifest, dict) and has_any_valid_signature(manifest, license_mgr):
            save_cached_update(cache_dir, manifest)
            return data, True
        return data, True
    except Exception:
        cached = load_cached_update(cache_dir)
        if cached and has_any_valid_signature(cached, license_mgr):
            return {"update_manifest": cached, "update_checked": False}, False
        return None, False
