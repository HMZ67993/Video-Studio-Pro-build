# -*- coding: utf-8 -*-
"""Check the HMZ License Server public endpoints used by Video Studio Pro."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_studio_licensing import PRODUCT_CODE, server_api_base  # noqa: E402
from video_studio_store import _server_json_request  # noqa: E402


def main() -> int:
    checks = {
        "health": "/health",
        "public_key": "/api/v1/public-key",
        "app_config": f"/api/v1/apps/{PRODUCT_CODE}/config.json",
        "payment_info": f"/api/v1/payment-info/{PRODUCT_CODE}.json",
        "purchase_catalog": f"/api/v1/purchase-catalog/{PRODUCT_CODE}.json",
    }
    print(f"HMZ License Server: {server_api_base()}")
    failed = False
    for name, path in checks.items():
        try:
            result = _server_json_request(path, timeout=8.0)
            print(f"[OK] {name}: ok={result.get('ok')} product={result.get('product_code', '-')}")
        except Exception as exc:
            failed = True
            print(f"[FAIL] {name}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
