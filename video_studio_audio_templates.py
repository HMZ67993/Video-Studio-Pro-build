# -*- coding: utf-8 -*-
"""Audio templates: a mix recipe applied to clips the user already has.

The video library inserts a piece of timeline. An audio template cannot work that way - it would
have to invent a music file - so it works on the other side: the user puts their own voice and music
on the timeline, and the template sets the levels, fades, EQ and ducking that make the two sit
together. Nothing is inserted, so nothing can render nothing.

A template names the roles it needs (voice, music). A role with no clips is reported back as a
warning rather than quietly doing half the job, because a half-applied mix sounds wrong and looks
applied.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import video_studio_entitlements as entitlements

VOICE = "voice"
MUSIC = "music"

ROLE_NAMES = {
    VOICE: ("الكلام", "Voice"),
    MUSIC: ("الموسيقى", "Music"),
}


@dataclass(frozen=True)
class AudioTemplate:
    id: str
    name_ar: str
    name_en: str
    description_ar: str
    description_en: str
    levels: Dict[str, float]          # role -> dB
    fade_in: Dict[str, float]
    fade_out: Dict[str, float]
    eq: Dict[str, str]                # role -> equalizer preset name
    ducking_db: float                 # 0 means leave the project's ducking setting alone

    def roles(self) -> Tuple[str, ...]:
        return tuple(self.levels)


@dataclass
class AudioTemplateResult:
    template: AudioTemplate
    changed: List[str] = field(default_factory=list)   # human-readable, per clip
    warnings: List[str] = field(default_factory=list)


TEMPLATES: Tuple[AudioTemplate, ...] = (
    AudioTemplate(
        "voice_over_music", "تعليق فوق موسيقى", "Voice over music",
        "صوت التعليق واضح والموسيقى منخفضة وتنخفض أكثر أثناء الكلام",
        "Voice forward, music bed low, ducked further while speaking",
        levels={VOICE: 0.0, MUSIC: -18.0},
        fade_in={MUSIC: 0.8}, fade_out={MUSIC: 1.2},
        eq={VOICE: "voice"},
        ducking_db=12.0,
    ),
    AudioTemplate(
        "interview_clean", "مقابلة نظيفة", "Clean interview",
        "كلام فقط، بلا موسيقى، مع تحسين وضوح الصوت",
        "Voice only, no music, with the voice EQ",
        levels={VOICE: 0.0},
        fade_in={}, fade_out={},
        eq={VOICE: "voice"},
        ducking_db=0.0,
    ),
    AudioTemplate(
        "ad_energetic", "إعلان سريع", "Energetic ad",
        "موسيقى أعلى وكلام واضح، انتقالات قصيرة",
        "Louder music under a clear voice, short fades",
        levels={VOICE: 0.0, MUSIC: -12.0},
        fade_in={MUSIC: 0.3}, fade_out={MUSIC: 0.4},
        eq={VOICE: "voice"},
        ducking_db=9.0,
    ),
    AudioTemplate(
        "lesson_calm", "درس تعليمي", "Calm lesson",
        "موسيقى خافتة جداً وفواصل طويلة، مناسبة للشرح الطويل",
        "Very quiet music with long fades, for long explanations",
        levels={VOICE: 0.0, MUSIC: -24.0},
        fade_in={MUSIC: 1.5}, fade_out={MUSIC: 2.0},
        eq={VOICE: "voice"},
        ducking_db=15.0,
    ),
)


def get(template_id: str) -> Optional[AudioTemplate]:
    for item in TEMPLATES:
        if item.id == template_id:
            return item
    return None


def by_role(project, role: str) -> List[object]:
    """Clips that look like this role: voice on a video/voice track, music everywhere else."""
    out: List[object] = []
    for track in getattr(project, "tracks", []):
        if track.track_type not in ("audio", "video"):
            continue
        name = str(getattr(track, "name", "")).lower()
        is_voice = track.track_type == "video" or any(
            word in name for word in ("voice", "dialog", "speech", "حوار", "كلام", "تعليق"))
        if (role == VOICE) == is_voice:
            out.extend(track.clips)
    return out


def apply_template(template_id: str, project, assignments: Optional[Dict[str, Sequence[object]]] = None,
                   role_of: Optional[Dict[str, str]] = None) -> AudioTemplateResult:
    """Set levels, fades, EQ and ducking for the template's roles. The caller owns the undo step.

    `assignments` maps a role to the clips to treat as that role. Without it the clips are classified
    by track, which is what the app does everywhere else for ducking.
    """
    template = get(template_id)
    if template is None:
        raise KeyError(f"unknown audio template: {template_id}")
    result = AudioTemplateResult(template=template)
    eq_enabled = entitlements.eq_allowed()
    ducking_enabled = entitlements.ducking_allowed()
    eq_warning_added = False

    for role in template.roles():
        clips = list(assignments[role]) if assignments and role in assignments else by_role(project, role)
        if not clips:
            label_ar, label_en = ROLE_NAMES.get(role, (role, role))
            result.warnings.append(f"no {label_en.lower()} clips to apply to ({label_ar})")
            continue
        for clip in clips:
            level = float(template.levels.get(role, 0.0))
            if abs(float(getattr(clip, "volume_db", 0.0)) - level) > 0.01:
                clip.volume_db = level
                result.changed.append(f"{getattr(clip, 'name', 'clip')}: level {level:+.1f} dB")
            if role in template.fade_in:
                clip.fade_in = float(template.fade_in[role])
            if role in template.fade_out:
                clip.fade_out = float(template.fade_out[role])
            preset = template.eq.get(role)
            if preset and not eq_enabled:
                if not eq_warning_added:
                    result.warnings.append("EQ preset skipped: the equaliser is a Pro feature.")
                    eq_warning_added = True
            elif preset and getattr(clip, "eq_preset", "flat") != preset:
                clip.eq_preset = preset
                result.changed.append(f"{getattr(clip, 'name', 'clip')}: EQ {preset}")

    if template.ducking_db > 0.0:
        if ducking_enabled:
            project.auto_ducking = True
            project.ducking_amount_db = float(template.ducking_db)
            result.changed.append(f"ducking {template.ducking_db:.0f} dB")
        else:
            result.warnings.append("Automatic ducking skipped: it is a Pro feature.")
    return result


def describe(template: AudioTemplate, lang: str = "ar") -> str:
    return template.description_ar if lang == "ar" else template.description_en
