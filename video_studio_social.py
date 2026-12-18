# -*- coding: utf-8 -*-
"""Ready export settings for the platforms people actually publish to.

The export dialog has always offered a resolution, a frame rate and a quality level, which is the
right vocabulary for someone who knows what those mean. It is the wrong vocabulary for someone who
wants to post a Reel. This module holds the platform table, and the dialog applies it.

Two things it deliberately does not do:

* It does not promise a file size. The encoder runs at a constant quality (CRF), so the size
  depends on the content: a locked-off talking head and a fast cut of confetti at the same settings
  differ by several times. The number this module returns is an estimate from a typical bitrate for
  that resolution and quality, and the UI says "estimate".
* It does not promise an export duration. That depends on the machine, the codec and whether the GPU
  encoder is in use. The export already reports the measured rate and a live ETA once it starts,
  which is a fact; a number invented here would be a guess wearing a decimal point.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

# Audio at 128 kbit/s, the AAC default used by the export path.
AUDIO_MBPS = 0.128


@dataclass(frozen=True)
class SocialPreset:
    """One platform's export shape.

    resolution_label must be a key of video_studio_core.RESOLUTION_PRESETS: the export path looks
    the label up in that table, so a label that is not there silently exports at 1080p.
    """

    key: str
    label_en: str
    label_ar: str
    resolution_label: str
    fps: int
    quality: str
    aspect: str
    max_duration_s: Optional[int]
    typical_mbps: float
    note_en: str = ""

    def expected_size_mb(self, duration_s: float) -> float:
        """Estimate only: typical bitrate x duration. See the module docstring."""
        seconds = max(0.0, float(duration_s))
        return round((self.typical_mbps + AUDIO_MBPS) * seconds / 8.0, 1)

    def over_length(self, duration_s: float) -> bool:
        return self.max_duration_s is not None and duration_s > self.max_duration_s + 0.5


# Typical bitrates are for libx264 at the quality level named, 1080p30 and 2160p30, on ordinary
# footage. They are estimates by construction: CRF encoding does not have a bitrate target.
PRESETS: Tuple[SocialPreset, ...] = (
    SocialPreset("youtube_1080", "YouTube 1080p", "يوتيوب 1080p",
                 "1080p (Full HD)", 30, "high", "16:9", None, 8.0),
    SocialPreset("youtube_4k", "YouTube 4K", "يوتيوب 4K",
                 "4K (2160p)", 30, "high", "16:9", None, 35.0),
    SocialPreset("shorts", "YouTube Shorts", "يوتيوب شورتس",
                 "1080p (Full HD)", 30, "balanced", "9:16", 60, 8.0,
                 note_en="Vertical, 60 seconds"),
    SocialPreset("reels", "Instagram Reels", "إنستجرام ريلز",
                 "1080p (Full HD)", 30, "balanced", "9:16", 90, 8.0,
                 note_en="Vertical, 90 seconds"),
    SocialPreset("tiktok", "TikTok", "تيك توك",
                 "1080p (Full HD)", 30, "balanced", "9:16", 180, 8.0,
                 note_en="Vertical, 3 minutes"),
    SocialPreset("facebook", "Facebook", "فيسبوك",
                 "1080p (Full HD)", 30, "balanced", "16:9", None, 8.0),
    SocialPreset("product_ad", "Product / ad video", "فيديو منتج أو إعلان",
                 "1080p (Full HD)", 30, "high", "16:9", 60, 10.0,
                 note_en="Short, high quality"),
)


def presets() -> Tuple[SocialPreset, ...]:
    return PRESETS


def preset(key: str) -> Optional[SocialPreset]:
    for item in PRESETS:
        if item.key == key:
            return item
    return None


def aspect_mismatch(project_aspect: str, target: SocialPreset) -> bool:
    """True when the project is not the shape the platform wants.

    A 16:9 project exported with a vertical preset is letterboxed or cropped, not converted, and
    people notice after they post it. The dialog warns instead of silently changing the project:
    the aspect belongs to the edit, not to the export.
    """
    return project_aspect != target.aspect


def human_size(mb: float) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB"
