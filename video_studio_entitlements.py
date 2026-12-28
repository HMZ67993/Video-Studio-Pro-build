# -*- coding: utf-8 -*-
"""Single authorization point for local and server-signed VSP feature entitlements."""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import video_studio_entitlement_document as entitlement_document
import video_studio_entitlement_state as entitlement_state
import video_studio_feature_registry as registry

FREE, PRO = "free", "pro"
FREE_FONTS: Tuple[str, ...] = ("Segoe UI", "Tahoma", "Arial")
FREE_STICKER_PREFIXES: Tuple[str, ...] = ("basic_",)


@dataclass(frozen=True)
class Gate:
    key: str
    name_ar: str
    name_en: str
    reason_ar: str
    reason_en: str


def _gate(key, name_ar, name_en, reason_ar, reason_en):
    return key, Gate(key, name_ar, name_en, reason_ar, reason_en)


GATES: Dict[str, Gate] = dict([
    _gate("export_4k", "تصدير 4K", "4K export",
          "التصدير بدقة 4K متاح في Pro. التصدير بدقة 1080p مجاني وبلا حدود.",
          "4K export is part of Pro. Export at 1080p is free and unlimited."),
    _gate("export_nvenc", "ترميز NVENC", "NVENC hardware encoding",
          "الترميز بكرت الشاشة (NVENC) متاح في Pro. الترميز بالمعالج مجاني.",
          "NVENC hardware encoding is part of Pro. CPU encoding is free."),
    _gate("ai_tools", "أدوات الذكاء الاصطناعي", "The AI tools",
          "أدوات الذكاء الاصطناعي الثمانية متاحة في Pro.",
          "The eight AI tools are part of Pro."),
    _gate("audio_curve", "منحنى مستوى الصوت", "The audio curve",
          "منحنى مستوى الصوت متاح في Pro. مستوى الصوت والتلاشي والسرعة مجانية.",
          "The audio curve is part of Pro. Level, fades and speed are free."),
    _gate("speed_curve", "منحنى السرعة", "The speed curve",
          "منحنى السرعة المتغيرة متاح في Pro. السرعة الثابتة مجانية.",
          "The speed ramp is part of Pro. A constant speed change is free."),
    _gate("ducking", "خفض الموسيقى تلقائياً", "Auto ducking",
          "خفض الموسيقى تلقائياً متاح في Pro.", "Automatic ducking is part of Pro."),
    _gate("eq", "معادل الصوت", "The equaliser",
          "معادل الصوت متاح في Pro.", "The equaliser is part of Pro."),
    _gate("subtitles", "محرر الترجمة", "The subtitle editor",
          "محرر الترجمة الأساسي متاح مجانًا. الأنماط الإضافية والترجمة الثنائية متاحة في Pro.",
          "The basic subtitle editor is free. Additional styles and bilingual cues are part of Pro."),
    _gate("subtitle_styles", "أنماط الترجمة", "Subtitle styles",
          "أنماط الترجمة الإضافية متاحة في Pro. النمط الأساسي يظل مجانيًا.",
          "Additional subtitle styles are part of Pro. The clean default remains free."),
    _gate("subtitles_bilingual", "الترجمة الثنائية", "Bilingual subtitles",
          "إضافة العربية والإنجليزية معًا في نفس الترجمة متاحة في Pro. لغة واحدة مجانية.",
          "Arabic and English in the same subtitle cue are part of Pro. One language is free."),
    _gate("templates", "القوالب", "Templates", "القوالب متاحة في Pro.", "Templates are part of Pro."),
    _gate("social_presets", "إعدادات النشر الاجتماعي", "The social export presets",
          "إعدادات النشر الاجتماعي متاحة في Pro.", "Social export presets are part of Pro."),
    _gate("custom_fonts", "الخطوط المخصصة", "Custom fonts",
          "ثلاثة خطوط مجانية. بقية الخطوط متاحة في Pro.",
          "Three fonts are free. The rest of the font list is part of Pro."),
    _gate("text_shadow", "ظل النص", "Text shadow", "ظل النص متاح في Pro.", "Text shadow is part of Pro."),
    _gate("text_outline", "حدود النص", "Text outline",
          "حدود النص متاحة في Pro.", "Text outline is part of Pro."),
    _gate("sticker_library", "مكتبة الملصقات الكاملة", "The full sticker library",
          "المكتبة الكاملة للملصقات متاحة في Pro. المجموعة الأساسية مجانية.",
          "The full sticker library is part of Pro. The basic set is free."),
    _gate("sticker_own_image", "إضافة صورك كملصقات", "Adding your own sticker images",
          "إضافة صورك كملصقات متاحة في Pro.", "Adding your own images as stickers is part of Pro."),
])

REGISTRY_TO_GATE = {
    "clip_speed_curve": "speed_curve", "audio_volume_curve": "audio_curve",
    "audio_equalizer": "eq", "audio_ducking": "ducking", "templates_library": "templates",
    "social_export_presets": "social_presets", "sticker_own_images": "sticker_own_image",
    "subtitles_editor": "subtitles", "subtitles_arabic_layout": "subtitles", "subtitles_srt_io": "subtitles",
    "ai_auto_cutout": "ai_tools", "ai_auto_reframe": "ai_tools", "ai_beat_detection": "ai_tools",
    "ai_motion_tracking": "ai_tools", "ai_noise_reduction": "ai_tools", "ai_scene_split": "ai_tools",
    "ai_silence_remover": "ai_tools", "ai_whisper_captions": "ai_tools",
}


def gate_key(feature_id: str) -> str:
    return REGISTRY_TO_GATE.get(feature_id, feature_id)


def plan() -> str:
    try:
        from video_studio_licensing import is_pro
        return PRO if is_pro() else FREE
    except Exception:
        return FREE


def is_pro() -> bool:
    return plan() == PRO


def _app_dir() -> Optional[Path]:
    try:
        import video_studio_licensing as licensing
        return licensing.data_dir()
    except Exception:
        return None


def _state():
    directory = _app_dir()
    if directory is None:
        return {"_status": "unavailable", "mode": "transitional", "mode_version": 0,
                "accepted": {}, "overrides": {}, "override_documents": {}, "document": None}
    state = entitlement_state.load(directory)
    if state.get("_status") == "absent":
        try:
            import os
            if not os.access(str(directory), os.W_OK):
                state = dict(state, _status="unavailable")
        except Exception:
            state = dict(state, _status="unavailable")
    return state


def _identity():
    try:
        import video_studio_licensing as licensing
        return licensing.PRODUCT_CODE, licensing.license_id(), licensing.device_id()
    except Exception:
        return "", "", ""


def entitlement_mode() -> str:
    state = _state()
    if state.get("_status") in ("corrupt", "unavailable"):
        return entitlement_state.MANDATORY
    return entitlement_state.mode(state)


def set_entitlement_mode(mode: str, version: int) -> None:
    directory = _app_dir()
    if directory is None or mode not in (entitlement_state.TRANSITIONAL, entitlement_state.MANDATORY):
        return
    state = entitlement_state.load(directory)
    if state.get("_status") in ("corrupt", "unavailable"):
        return
    current = int(state.get("mode_version") or 0)
    if int(version) < current:
        return
    if entitlement_state.mode(state) == entitlement_state.MANDATORY and mode == entitlement_state.TRANSITIONAL and int(version) <= current:
        return
    state["mode"], state["mode_version"] = mode, int(version)
    entitlement_state.save(directory, state)


def set_override(feature_id: str, allowed: Optional[bool]) -> None:
    """A local device may add a deny, but a local file can never grant a feature."""
    directory = _app_dir()
    if directory is None or feature_id not in registry.ALL_IDS and feature_id not in GATES:
        return
    state = entitlement_state.load(directory)
    if state.get("_status") in ("corrupt", "unavailable"):
        return
    product, licence, device = _identity()
    key = entitlement_state.override_key(product, licence, device, feature_id)
    values = dict(state.get("overrides") or {})
    if allowed is None:
        values.pop(key, None)
    elif allowed is False:
        values[key] = False
    else:
        _log("ignored local allow override; grants require a signed document")
        return
    state["overrides"] = values
    entitlement_state.save(directory, state)


def _free_document_has_pro_grants(doc) -> bool:
    if doc is None:
        return False
    plan_code = str(doc.body.get("plan_code") or "")
    # A legacy document without plan_code is Free when it has no active licence id.
    if plan_code != FREE and doc.license_id:
        return False
    return any(doc.features.get(feature_id) is True for feature_id in registry.PRO_ONLY_FEATURE_IDS)


def accept_document(payload, *, public_key_b64: str, now: int = 0):
    product, licence, device = _identity()
    state = _state()
    binding = entitlement_state.binding_key(product, licence, device)
    sequences = dict(state.get("sequence_by_binding") or {})
    last_sequence = int(sequences.get(binding) or 0)
    # Migrate the previous single high-water mark only when its document is bound to this exact
    # product, active licence and device. Another licence must never block a new binding.
    if not last_sequence and isinstance(state.get("document"), dict):
        previous, _problem = entitlement_document.parse(state["document"], registry.ALL_IDS)
        if (previous is not None and previous.product_code == product
                and previous.license_id == licence
                and previous.device_id == entitlement_document.device_fingerprint(device)):
            last_sequence = int(state.get("last_sequence") or 0)
    evaluation = entitlement_document.evaluate(
        payload, public_key_b64=public_key_b64, product_code=product, license_id=licence,
        device_id=device, known_features=registry.ALL_IDS, last_sequence=last_sequence,
        last_digest=str((state.get("digest_by_binding") or {}).get(binding) or ""), now=now)
    if evaluation.usable and evaluation.document is not None:
        doc = evaluation.document
        plan_code = str(doc.body.get("plan_code") or "")
        if plan_code == "pro" and (not licence or not is_pro()):
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "no valid Pro licence")
        if plan_code == "free" and (licence or is_pro()):
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "plan does not match current licence")
        if not plan_code and (not licence or not is_pro()):
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "legacy document needs a valid Pro licence")
        if _free_document_has_pro_grants(doc):
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "Free entitlement grants Pro-only features")
        directory = _app_dir()
        if directory is None:
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "no writable data directory")
        state["document"] = dict(doc.body, signature=doc.signature)
        state["signature"], state["last_sequence"], state["last_digest"] = doc.signature, doc.sequence, doc.digest()
        sequences[binding] = doc.sequence
        digests = dict(state.get("digest_by_binding") or {})
        digests[binding] = doc.digest()
        state["sequence_by_binding"], state["digest_by_binding"] = sequences, digests
        accepted = dict(state.get("accepted") or {})
        accepted[binding] = True
        state["accepted"] = accepted
        state["last_seen_wall"] = max(int(state.get("last_seen_wall") or 0), int(now or 0))
        if not entitlement_state.save(directory, state):
            return entitlement_document.Evaluation(entitlement_document.DocumentState.MISMATCH,
                                                   doc, "entitlement state could not be persisted")
    return evaluation


def clock_floor(now: int = 0) -> int:
    return max(int(now or 0), int(_state().get("last_seen_wall") or 0))


def document_state(now: int = 0) -> str:
    state = _state()
    if state.get("_status") == "corrupt":
        return entitlement_document.DocumentState.CORRUPT.value
    payload = state.get("document")
    if not isinstance(payload, dict):
        return entitlement_document.DocumentState.ABSENT.value
    product, licence, device = _identity()
    result = entitlement_document.evaluate(
        payload, public_key_b64=_public_key(), product_code=product, license_id=licence,
        device_id=device, known_features=registry.ALL_IDS, now=clock_floor(now or int(time.time())))
    if result.usable and _free_document_has_pro_grants(result.document):
        return entitlement_document.DocumentState.MISMATCH.value
    return result.state.value


def _public_key() -> str:
    try:
        import video_studio_licensing as licensing
        return str(licensing.entitlement_public_key() or "")
    except Exception:
        return ""


def _document_features() -> Dict[str, bool]:
    payload = _state().get("document")
    if not isinstance(payload, dict):
        return {}
    document, _ = entitlement_document.parse(payload, registry.ALL_IDS)
    return dict(document.features) if document is not None else {}


def _log(note: str) -> None:
    try:
        import logging
        logging.getLogger("hmz.vsp.entitlements").warning("%s", note)
    except Exception:
        pass


OVERRIDE_PREFIX = "HMZ-VSP-OVERRIDE-V1"


def accept_override_document(payload, *, public_key_b64: str, now: int = 0) -> str:
    if not isinstance(payload, dict) or not public_key_b64:
        return "absent"
    product, licence, device = _identity()
    body = dict(payload)
    signature = body.pop("signature", None)
    if body.get("product_code") != product or body.get("license_id") != licence or body.get("device_id") != device:
        return "mismatch"
    from hmz_licensing.license import canonical_json, verify_signature
    if not isinstance(signature, str) or not verify_signature(public_key_b64, OVERRIDE_PREFIX, body, signature):
        return "bad_signature"
    issued, expires, sequence = body.get("issued_at"), body.get("expires_at"), body.get("sequence")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (issued, expires, sequence)) or issued >= expires:
        return "malformed"
    if now and clock_floor(now) >= expires:
        return "expired"
    grants, denials = body.get("grants") or {}, body.get("denials") or {}
    if not isinstance(grants, dict) or not isinstance(denials, dict):
        return "malformed"
    directory = _app_dir()
    if directory is None:
        return "no_data_dir"
    import hashlib
    raw = canonical_json(body)
    digest = hashlib.sha256(raw if isinstance(raw, bytes) else raw.encode("utf-8")).hexdigest()
    state = entitlement_state.load(directory)
    if state.get("_status") in ("corrupt", "unavailable"):
        return "state_corrupt"
    last = int(state.get("override_sequence") or 0)
    if sequence < last or (sequence == last and state.get("override_digest") != digest):
        return "stale_sequence"
    values, docs = dict(state.get("overrides") or {}), dict(state.get("override_documents") or {})
    for feature_id, enabled in grants.items():
        if feature_id in registry.ALL_IDS and enabled is True:
            values[entitlement_state.override_key(product, licence, device, feature_id)] = True
            docs[feature_id] = dict(body, signature=signature)
    for feature_id, enabled in denials.items():
        if feature_id in registry.ALL_IDS and enabled is True:
            values[entitlement_state.override_key(product, licence, device, feature_id)] = False
            docs[feature_id] = dict(body, signature=signature)
    state.update(overrides=values, override_documents=docs, override_digest=digest, override_sequence=sequence)
    return "valid" if entitlement_state.save(directory, state) else "store_failed"


def _sdk_feature_decision(feature_id: str):
    """Use the generic SDK snapshot when available; preserve legacy aliases during migration."""
    try:
        import video_studio_licensing as licensing
        if feature_id in registry.ALL_IDS:
            names = {feature_id}
        else:
            key = gate_key(feature_id)
            names = {feature_id, key} | {
                registry_id for registry_id, mapped in REGISTRY_TO_GATE.items() if mapped == key
            }
        values = [licensing.feature_entitlement_allows(name) for name in sorted(names)]
    except Exception:
        return None
    if not any(value is not None for value in values):
        return None
    return any(value is True for value in values), "sdk"


def allowed(key: str) -> bool:
    key = gate_key(key)
    if key not in GATES and key not in registry.ALL_IDS:
        raise KeyError(f"unknown entitlement gate {key!r}")
    return allowed_feature(key)


def allowed_feature(feature_id: str, now: int = 0) -> bool:
    return feature_decision(feature_id, now=now)[0]


def feature_decision(feature_id: str, now: int = 0):
    if feature_id not in GATES and feature_id not in registry.ALL_IDS:
        raise KeyError(f"unknown entitlement gate {feature_id!r}")
    if registry.is_operational(feature_id):
        return True, "operational"
    key = gate_key(feature_id)
    if _blocked(key):
        return False, "blocked"
    sdk_decision = _sdk_feature_decision(feature_id)
    if sdk_decision is not None:
        if key not in GATES:
            # A Free feature is never gated by the server snapshot, not even by a snapshot that
            # disagrees with the local licence. The gate answers only for Pro.
            return True, "free"
        state = _state()
        if state.get("_status") not in ("corrupt", "unavailable"):
            product, licence, device = _identity()
            override = _verified_override(
                state, feature_id, product, licence, device,
                clock_floor(now or int(time.time())))
            if override is True:
                return True, "override_grant"
            if override is False:
                return False, "override_denied"
        return sdk_decision
    state = _state()
    product, licence, device = _identity()
    payload = state.get("document") if state.get("_status") not in ("corrupt", "unavailable") else None
    parsed, _ = entitlement_document.parse(payload, registry.ALL_IDS) if isinstance(payload, dict) else (None, "")
    stored = bool(parsed and parsed.product_code == product and parsed.license_id == licence
                  and parsed.device_id == entitlement_document.device_fingerprint(device))
    if stored:
        current = document_state(now or int(time.time()))
        if current != entitlement_document.DocumentState.VALID.value:
            # A document we hold but cannot vouch for is treated exactly like one we never had:
            # the machine is back to the no-snapshot decision instead of being locked. The reason
            # keeps naming the document problem so diagnostics stay useful.
            allowed, _ = _no_snapshot_decision(key)
            return allowed, "entitlement_document_" + current
        features = _document_features()
        base = _document_grants(features, feature_id)
        base_reason = "ok" if base else "not_in_document"
    else:
        return _no_snapshot_decision(key)
    if state.get("_status") not in ("corrupt", "unavailable"):
        override = _verified_override(state, feature_id, product, licence, device, clock_floor(now or int(time.time())))
        if override is True:
            return True, "override_grant"
        if override is False:
            return False, "override_denied"
    return base, base_reason


def _no_snapshot_decision(key: str):
    """THE decision for a machine with no signed snapshot it can vouch for.

    This machine has never held a snapshot, or the one it holds does not verify. It behaves as
    Free: every Pro gate is off, every Free feature stays on. That is the owner's rule - Pro is
    activation over the network, so a paying customer cannot be in this state without having
    received a snapshot first, and a machine with nothing signed must not be able to grant Pro.

    This is the single place to change if that ever becomes "fall back to the local licence".
    """
    if key in GATES:
        return False, "no_snapshot"
    return True, "free"


def _document_grants(features: Dict[str, bool], feature_id: str) -> bool:
    if feature_id in registry.ALL_IDS:
        return features.get(feature_id) is True
    key = gate_key(feature_id)
    names = {feature_id, key} | {rid for rid, mapped in REGISTRY_TO_GATE.items() if mapped == key}
    return any(features.get(name) is True for name in names)


def _verified_override(state, feature_id, product, licence, device, now):
    local = entitlement_state.override(state, product, licence, device, feature_id)
    if local is None:
        local = entitlement_state.override(state, product, licence, device, gate_key(feature_id))
    document = entitlement_state.override_document(state, feature_id) or entitlement_state.override_document(
        state, gate_key(feature_id))
    if isinstance(document, dict):
        decision = _evaluate_override_document(document, feature_id, product, licence, device, now)
        if decision is not None:
            return decision
        return False if local is False else None
    return None if local is True else local


def _evaluate_override_document(document, feature_id, product, licence, device, now):
    body = dict(document)
    signature = body.pop("signature", None)
    key = _public_key()
    if not isinstance(signature, str) or not key:
        return None
    if body.get("product_code") != product or body.get("license_id") != licence or body.get("device_id") != device:
        return None
    from hmz_licensing.license import verify_signature
    if not verify_signature(key, OVERRIDE_PREFIX, body, signature):
        return None
    issued, expires = body.get("issued_at"), body.get("expires_at")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (issued, expires)) or issued >= expires or now >= expires:
        return None
    names = {feature_id, gate_key(feature_id)} | {
        rid for rid, mapped in REGISTRY_TO_GATE.items() if mapped == gate_key(feature_id)}
    grants, denials = body.get("grants") or {}, body.get("denials") or {}
    if any(grants.get(name) is True for name in names):
        return True
    if any(denials.get(name) is True for name in names):
        return False
    return None


def pro_content_decision(feature_ids, now: int = 0):
    for feature_id in sorted(set(feature_ids or ())):
        allowed, reason = feature_decision(feature_id, now=now)
        if not allowed:
            return False, reason
    return True, ""


def pro_capability_decision(now: int = 0):
    return feature_decision("export_4k", now=now)


def _blocked(feature_id: str) -> bool:
    return False


def reason(key: str, lang: str = "ar") -> str:
    return GATES[gate_key(key)].reason_ar if (lang or "ar").startswith("ar") else GATES[gate_key(key)].reason_en


def name(key: str, lang: str = "ar") -> str:
    return GATES[gate_key(key)].name_ar if (lang or "ar").startswith("ar") else GATES[gate_key(key)].name_en


def locked_keys() -> List[str]:
    return [key for key in GATES if not allowed_feature(key)]


def font_allowed(family: str) -> bool:
    wanted = (family or "").strip().lower()
    if any(wanted == free.lower() for free in FREE_FONTS):
        return True
    return allowed_feature("custom_fonts")


def free_fonts() -> Tuple[str, ...]:
    return FREE_FONTS


def sticker_allowed(sticker_id: str) -> bool:
    if any(str(sticker_id).startswith(prefix) for prefix in FREE_STICKER_PREFIXES):
        return True
    return allowed_feature("sticker_library")


def own_sticker_allowed() -> bool:
    return allowed("sticker_own_image")


def export_height_allowed(height: int) -> bool:
    return int(height) <= 1080 or allowed("export_4k")


def nvenc_allowed() -> bool:
    return allowed("export_nvenc")


def eq_allowed() -> bool:
    return allowed("eq")


def ducking_allowed() -> bool:
    return allowed("ducking")


def text_outline_allowed() -> bool:
    return allowed("text_outline")


def text_shadow_allowed() -> bool:
    return allowed("text_shadow")
