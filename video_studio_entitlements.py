# -*- coding: utf-8 -*-
"""The one place in this program that decides what a free copy may do.

Every gate in the application asks this module, and this module asks the licence layer. Nothing
else compares a plan, checks a counter, or decides that a feature is Pro: one function decides, so a
gate cannot drift from the price list, and a test can prove that every gate agrees.

The split he set on 19 December 2026:

  Free, and deliberately usable: the whole editor with no limits, export at 1080p with no counter
  and no watermark, the basic audio controls (level, fades, speed), plain text with three fonts, and
  a basic sticker set.

  Pro: 4K and NVENC, the eight AI tools, the audio curve, the speed curve, ducking, the equaliser,
  the subtitle editor (which is how a cue reaches the picture), templates and the social presets,
  custom fonts with shadow and outline, the full sticker library and adding your own images.
  (There is no gradient control in this build, so there is no gradient gate either: a gate
  nothing enforces would be a promise the program does not keep.)

Two rules that are not obvious from that list, and that the interface depends on:

  * A locked feature is shown, not hidden. Free must not feel like a crippled demo: the control is
    there, it says what unlocks it, and pressing it explains rather than doing nothing.
  * Nothing already built becomes locked. The gates are at the moment a Pro feature is chosen or
    changed, never at render or export time, so a project that already carries a curve, a custom
    font or a template still opens, previews and exports. A free export of a 4K project is made at
    1080p with a notice, not refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

FREE = "free"
PRO = "pro"

# The three fonts a free copy may use. Chosen because they cover Arabic and Latin between them and
# are the ones the templates and the default text style already name, so a free user's captions look
# like the product rather than like a fallback.
FREE_FONTS: Tuple[str, ...] = ("Segoe UI", "Tahoma", "Arial")

# The basic sticker set: the shapes that ship as the default row. Everything else, and any image the
# user adds, is Pro. Kept as a prefix so adding a sticker to the basic set is one line in the
# sticker module, not a change here.
FREE_STICKER_PREFIXES: Tuple[str, ...] = ("basic_",)


@dataclass(frozen=True)
class Gate:
    key: str
    name_ar: str
    name_en: str
    reason_ar: str
    reason_en: str


def _gate(key: str, name_ar: str, name_en: str, reason_ar: str, reason_en: str) -> Tuple[str, Gate]:
    return key, Gate(key, name_ar, name_en, reason_ar, reason_en)


# Every Pro feature, in the order the report and the interface list them.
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
          "خفض الموسيقى تلقائياً متاح في Pro.",
          "Automatic ducking is part of Pro."),
    _gate("eq", "معادل الصوت", "The equaliser",
          "معادل الصوت متاح في Pro.",
          "The equaliser is part of Pro."),
    _gate("subtitles", "محرر الترجمة", "The subtitle editor",
          "محرر الترجمة متاح في Pro.",
          "The subtitle editor is part of Pro."),
    _gate("templates", "القوالب", "Templates",
          "القوالب متاحة في Pro.",
          "Templates are part of Pro."),
    _gate("social_presets", "إعدادات النشر الاجتماعي", "The social export presets",
          "إعدادات النشر الاجتماعي متاحة في Pro.",
          "The social export presets are part of Pro."),
    _gate("custom_fonts", "الخطوط المخصصة", "Custom fonts",
          "ثلاثة خطوط مجانية. بقية الخطوط متاحة في Pro.",
          "Three fonts are free. The rest of the font list is part of Pro."),
    _gate("text_shadow", "ظل النص", "Text shadow",
          "ظل النص متاح في Pro.",
          "Text shadow is part of Pro."),
    _gate("text_outline", "حدود النص", "Text outline",
          "حدود النص متاحة في Pro.",
          "Text outline is part of Pro."),
    _gate("sticker_library", "مكتبة الملصقات الكاملة", "The full sticker library",
          "المكتبة الكاملة للملصقات متاحة في Pro. المجموعة الأساسية مجانية.",
          "The full sticker library is part of Pro. The basic set is free."),
    _gate("sticker_own_image", "إضافة صورك كملصقات", "Adding your own sticker images",
          "إضافة صورك كملصقات متاحة في Pro.",
          "Adding your own images as stickers is part of Pro."),
])


# ------------------------------------------------------------------ the decision
def plan() -> str:
    """The plan in force right now: "pro" or "free". The only plan decision in the program."""
    try:
        from video_studio_licensing import is_pro
    except Exception:
        return FREE
    try:
        return PRO if is_pro() else FREE
    except Exception:
        return FREE


def is_pro() -> bool:
    return plan() == PRO


def allowed(key: str) -> bool:
    """May this Pro feature be used now? An unknown key is a programming fault, not a free pass."""
    if key not in GATES:
        raise KeyError(f"unknown entitlement gate {key!r}")
    return is_pro()


def reason(key: str, lang: str = "ar") -> str:
    gate = GATES[key]
    return gate.reason_ar if (lang or "ar").startswith("ar") else gate.reason_en


def name(key: str, lang: str = "ar") -> str:
    gate = GATES[key]
    return gate.name_ar if (lang or "ar").startswith("ar") else gate.name_en


def locked_keys() -> List[str]:
    """Every gate this copy cannot use. Empty for Pro."""
    return [] if is_pro() else list(GATES)


# ------------------------------------------------------------------ fonts and stickers
def font_allowed(family: str) -> bool:
    """A free copy may use the three free fonts; every other family is Pro."""
    if is_pro():
        return True
    wanted = (family or "").strip().lower()
    return any(wanted == free.lower() for free in FREE_FONTS)


def free_fonts() -> Tuple[str, ...]:
    return FREE_FONTS


def sticker_allowed(sticker_id: str) -> bool:
    """The basic set is free; the rest of the library is Pro. Own images are a separate gate."""
    if is_pro():
        return True
    return any(str(sticker_id).startswith(prefix) for prefix in FREE_STICKER_PREFIXES)


def own_sticker_allowed() -> bool:
    return allowed("sticker_own_image")


def export_height_allowed(height: int) -> bool:
    """1080p and below are free; anything taller is 4K-class and Pro."""
    return is_pro() or int(height) <= 1080


def nvenc_allowed() -> bool:
    return allowed("export_nvenc")
