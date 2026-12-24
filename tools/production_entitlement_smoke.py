# -*- coding: utf-8 -*-
"""Read-only end-to-end smoke test for the Production VSP feature-entitlement API.

Uses a fresh synthetic Free device identity. It never submits a licence serial, activates
anything, changes a policy, or writes to the production database.
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# Running this file directly makes tools/ sys.path[0]; add the repository root so the
# generated build-info module and the SDK/app modules are importable.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio_build_info as build
from hmz_entitlements import HMZEntitlementsClient
from video_studio_i18n import APP_VERSION


def main() -> int:
    expected_origin = "https://hmz-license-server.hmz-bytes.workers.dev"
    if build.RELEASE_CHANNEL != "production" or build.API_BASE != expected_origin:
        raise SystemExit("Production entitlement smoke test refused a non-production build channel")
    key = build.ENTITLEMENT_PUBLIC_KEY_B64
    if not key or key != build.LICENSE_PUBLIC_KEY_B64:
        raise SystemExit("Production entitlement key does not match the pinned licence trust root")

    def diagnostic_transport(url, data, headers, timeout, max_bytes):
        # Use the same branded User-Agent as the shipped SDK, while retaining a safe
        # diagnostic for blocks that happen before the Worker executes.
        request_headers = dict(headers)
        request = urllib.request.Request(url, data=data, headers=request_headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
                raw = response.read(max_bytes + 1)
                response_headers = response.headers
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read(max_bytes + 1)
            response_headers = exc.headers
        if status < 200 or status >= 300:
            try:
                parsed = __import__("json").loads(raw.decode("utf-8"))
                safe_body = {"code": parsed.get("code"), "message": parsed.get("message")} if isinstance(parsed, dict) else None
            except Exception:
                safe_body = raw[:500].decode("utf-8", errors="replace")
            print(
                "Production entitlement HTTP diagnostic:",
                {
                    "status": status,
                    "content_type": response_headers.get("content-type"),
                    "cf_ray": response_headers.get("cf-ray"),
                    "server": response_headers.get("server"),
                    "body": safe_body,
                },
                flush=True,
            )
        return status, raw

    client = HMZEntitlementsClient(
        base_url=expected_origin,
        product_code="VSP",
        device_id="CI-VSP-" + uuid.uuid4().hex.upper(),
        app_version=APP_VERSION,
        public_key_b64=key,
        timeout=45.0,
        transport=diagnostic_transport,
    )
    snapshot = client.refresh()
    payload = snapshot.payload
    features = snapshot.features
    if payload.get("product_code") != "VSP":
        raise SystemExit("Production endpoint returned a different product")
    if payload.get("plan_code") != "free" or payload.get("license_id") is not None:
        raise SystemExit("Synthetic smoke-test identity unexpectedly received non-Free access")
    if len(features) < 78:
        raise SystemExit(f"Production endpoint returned only {len(features)} VSP features")
    required = ("export_4k", "export_nvenc", "ai_auto_cutout")
    missing = [name for name in required if name not in features]
    if missing:
        raise SystemExit("Production snapshot is missing required VSP registry IDs: " + ", ".join(missing))
    if any(features[name].get("enabled") is not False for name in required):
        raise SystemExit("Production Free snapshot unexpectedly grants a Pro-only feature")
    print(
        "Production VSP entitlement API: signature valid; "
        f"registry={payload.get('registry_version')}; policy={payload.get('policy_version')}; "
        f"features={len(features)}; Pro-only Free gates correctly denied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
