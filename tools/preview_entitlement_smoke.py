# -*- coding: utf-8 -*-
"""Live, read-only-policy smoke test for the isolated Preview entitlement endpoint."""
from __future__ import annotations

import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_build_info as build
import video_studio_entitlement_document as document
import video_studio_feature_registry as registry
from hmz_licensing.http import HttpsTransport, TransportError
from video_studio_i18n import APP_VERSION
from video_studio_licensing import APP_NAME


def main() -> int:
    origin = "https://hmz-license-server-preview.hmz-bytes.workers.dev"
    if build.RELEASE_CHANNEL != "preview" or build.API_BASE.rstrip("/") != origin:
        raise SystemExit("Refusing a non-Preview build in the Preview Worker smoke test.")
    if build.ENTITLEMENT_KEY_CHANNEL != "preview" or build.LICENSE_KEY_CHANNEL != "preview":
        raise SystemExit("Preview build contains a mixed trust channel.")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", APP_VERSION):
        raise SystemExit("APP_VERSION is not a valid semantic version.")

    device_id = "preview-smoke-" + uuid.uuid4().hex
    body = {"product_code": "VSP", "device_id": device_id, "app_version": APP_VERSION}
    slug = "".join(ch for ch in APP_NAME if ch.isalnum() or ch in "-_")
    transport = HttpsTransport(origin, f"HMZ-{slug}/{APP_VERSION}")
    try:
        response = transport.request("POST", origin + "/api/v1/features/entitlements", body, 60.0)
    except TransportError as exc:
        raise SystemExit(f"Preview entitlement transport failed: {exc.code} ({exc.detail}).")
    if response.status != 200:
        code = str(response.body.get("code") or response.body.get("error") or "")
        message = str(response.body.get("message") or "")
        raise SystemExit(f"Preview entitlement endpoint returned HTTP {response.status} ({code}): {message}")
    payload = response.body

    now = int(time.time())
    evaluation = document.evaluate(
        payload, public_key_b64=build.ENTITLEMENT_PUBLIC_KEY_B64, product_code="VSP",
        license_id="", device_id=device_id, known_features=registry.ALL_IDS, now=now,
    )
    if not evaluation.usable or evaluation.document is None:
        raise SystemExit(f"Preview signature/document validation failed: {evaluation.state.value}: {evaluation.detail}")
    doc = evaluation.document
    if doc.body.get("plan_code") != "free" or doc.body.get("license_id") is not None:
        raise SystemExit("Free smoke test returned an unexpected plan or license identity.")
    if set(doc.features) != set(registry.ALL_IDS):
        raise SystemExit("Preview Worker feature map does not match the 78-ID application registry.")
    missing = sorted(feature for feature in registry.REQUIRED_FREE_FEATURE_IDS
                     if doc.features.get(feature) is not True)
    if missing:
        raise SystemExit("Preview Worker disabled required Free features: " + ", ".join(missing))
    disabled_ops = sorted(feature for feature in registry.OPERATIONAL_IDS
                          if doc.features.get(feature) is not True)
    if disabled_ops:
        raise SystemExit("Preview Worker disabled operational capabilities: " + ", ".join(disabled_ops))
    pro_only = ["export_4k","export_nvenc","ai_auto_cutout","ai_auto_reframe","ai_beat_detection","ai_motion_tracking","ai_noise_reduction","ai_scene_split","ai_silence_remover","ai_whisper_captions","audio_volume_curve","clip_speed_curve","audio_ducking","audio_equalizer","subtitle_styles","subtitles_bilingual","templates_library","social_export_presets","custom_fonts","text_shadow","text_outline","sticker_library","sticker_own_images"]
    enabled_pro = sorted(feature for feature in pro_only if doc.features.get(feature) is not False)
    if enabled_pro:
        raise SystemExit("Preview Worker enabled Pro-only Free features: " + ", ".join(enabled_pro))
    print(f"Preview entitlement E2E PASS: signed Free document, sequence={doc.sequence}, "
          f"{len(doc.features)} features, {len(registry.REQUIRED_FREE_FEATURE_IDS)} required Free enabled.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
