# -*- coding: utf-8 -*-
"""Arabic subtitle logic that does not need a model or a video file.

Why this is its own module: the things that make Arabic subtitles look wrong on screen are not
transcription problems. They are line breaking, direction, and how two languages sit together, and
all three are decidable from the text alone. That means they can be built and proved now, while
word-level timing waits for the AI runtime to be exercisable.

Two rules this module exists to keep:

  * Text stays in LOGICAL order here. Arabic shaping (joining letters, reversing runs for display)
    happens in the renderer at draw time. Shaped text written into an .srt is unreadable and
    unsearchable - it is a one-way conversion, so `looks_shaped()` exists to catch it before it
    reaches a file.
  * A subtitle line is measured in display columns, not characters. An Arabic letter and a Latin
    letter are both one column; a combining mark is zero; an emoji is two. Counting characters
    gives lines that overflow on screen for one language and look empty for the other.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

# Ranges that make a text "Arabic" for direction purposes: Arabic, Arabic Supplement, Extended-A,
# Presentation Forms-A/B, and the Arabic mathematical alphabetic symbols.
_ARABIC_RANGES = (
    ("\u0600", "\u06ff"),
    ("\u0750", "\u077f"),
    ("\u08a0", "\u08ff"),
    ("\ufb50", "\ufdff"),
    ("\ufe70", "\ufeff"),
)

# Presentation forms only exist in already-shaped text: their presence means somebody shaped a
# string that should have stayed logical.
_SHAPED_RANGES = (("\ufb50", "\ufdff"), ("\ufe70", "\ufefc"))

# Arabic punctuation, used as preferred break points.
_ARABIC_BREAK_PUNCT = "\u060c\u061b\u061f\u06d4"   # ، ؛ ؟ ۔
_LATIN_BREAK_PUNCT = ",;:!?."

# A line should not begin with a bare connector: in Arabic the conjunction "و" and the prepositions
# "ب" and "ل" attach to the following word, and a line starting with one reads as a mistake.
_ARABIC_CONNECTORS = ("و", "ف", "ب", "ل", "ك")


def is_arabic(ch: str) -> bool:
    return any(lo <= ch <= hi for lo, hi in _ARABIC_RANGES)


def has_arabic(text: str) -> bool:
    return any(is_arabic(ch) for ch in text or "")


def looks_shaped(text: str) -> bool:
    """True when the text is in Arabic presentation forms, i.e. already shaped for drawing."""
    return any(any(lo <= ch <= hi for lo, hi in _SHAPED_RANGES) for ch in text or "")


def base_direction(text: str, default: str = "rtl") -> str:
    """Direction of the first strong character, which is what a renderer should lay the line out in.

    Digits and punctuation are direction-neutral, so a line beginning with "3" is not automatically
    left-to-right: the first letter decides, and only if there is no letter at all does the default
    apply.
    """
    for ch in text or "":
        if ch.isspace() or ch.isdigit():
            continue
        if is_arabic(ch):
            return "rtl"
        category = unicodedata.category(ch)
        if category.startswith("L"):        # a letter of some other script
            return "ltr"
        if category.startswith("P") or category.startswith("S"):
            continue
    return default


def display_width(text: str) -> int:
    """Width in columns: combining marks cost nothing, wide characters cost two."""
    total = 0
    for ch in text or "":
        if unicodedata.combining(ch):
            continue
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += 2
        elif ch in "\u200f\u200e\u2066\u2067\u2068\u2069\u202a\u202b\u202c":   # bidi controls
            continue
        else:
            total += 1
    return total


def _break_penalty(line: str, next_line: str) -> int:
    """Lower is better. Prefers punctuation, then any space; punishes a line that starts badly."""
    score = 0
    if line.endswith(tuple(_ARABIC_BREAK_PUNCT + _LATIN_BREAK_PUNCT)):
        score -= 3
    first_word = next_line.split(" ", 1)[0] if next_line else ""
    if first_word in _ARABIC_CONNECTORS:
        score += 5
    # An orphan: one short word alone on the last line looks like a mistake.
    if len(next_line.split()) == 1 and display_width(next_line) <= 6:
        score += 4
    return score


def wrap(text: str, max_width: int = 42) -> List[str]:
    """Break one subtitle into lines that fit, never splitting a word.

    Words are the unit. If a single word is wider than the line the word is left long rather than
    cut, because a cut Arabic word is unreadable and a slightly wide line is not.
    """
    words = (text or "").split()
    if not words:
        return []
    lines: List[str] = []
    current: List[str] = []
    for word in words:
        candidate = " ".join(current + [word])
        if current and display_width(candidate) > max_width:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    # Rebalance a short tail against the line before it, so the last line is not a lone word.
    if len(lines) >= 2 and len(lines[-1].split()) == 1 and len(lines[-2].split()) > 1:
        moved = lines[-2].rsplit(" ", 1)
        if len(moved) == 2:
            lines[-2], lines[-1] = moved[0], moved[1] + " " + lines[-1]
    return lines


def best_break(text: str, max_width: int = 42) -> Tuple[str, str]:
    """Split at the best-scoring word boundary near the middle, for a two-line cue.

    Both halves fit only if the text genuinely fits in two lines. When it does not, the first line
    is returned with the rest whole rather than a cut word: a caller with longer text should use
    chunk_caption, which makes as many cues as it needs.
    """
    words = (text or "").split()
    if len(words) < 2:
        return text or "", ""
    best: Optional[Tuple[int, int, str, str]] = None
    for i in range(1, len(words)):
        left, right = " ".join(words[:i]), " ".join(words[i:])
        if display_width(left) > max_width or display_width(right) > max_width:
            continue
        score = _break_penalty(left, right) + abs(display_width(left) - display_width(right)) // 4
        if best is None or score < best[0]:
            best = (score, i, left, right)
    if best is None:                      # nothing fits in two lines: let wrap() have it
        lines = wrap(text, max_width)
        if len(lines) == 1:
            return lines[0], ""
        return lines[0], " ".join(lines[1:])
    return best[2], best[3]


def chunk_caption(text: str, max_width: int = 42, max_lines: int = 2) -> List[List[str]]:
    """Split a paragraph into cues of at most `max_lines` lines each, in reading order.

    Sentences first (Arabic full stop, question mark, exclamation, and the Latin ones), then each
    sentence into lines. No word is dropped or reordered: joining the result with spaces returns the
    original words in their original order.
    """
    text = (text or "").strip()
    if not text:
        return []
    sentences = _split_sentences(text)
    cues: List[List[str]] = []
    for sentence in sentences:
        lines = wrap(sentence, max_width)
        if len(lines) <= max_lines:
            cues.append(lines)
            continue
        # A long sentence is split into balanced cues rather than greedy ones: greedy slicing leaves
        # a final cue holding a fragment like "على سطرين." while the cue before it is full, which is
        # exactly what looks careless on screen.
        cues.extend(_balanced_cues(sentence, max_width, max_lines))
    return cues


def _balanced_cues(sentence: str, max_width: int, max_lines: int) -> List[List[str]]:
    words = sentence.split()
    if not words:
        return []
    total = display_width(" ".join(words))
    capacity = max(1, max_width * max_lines)
    groups = max(1, -(-total // capacity))          # ceiling division
    target = total / groups
    out: List[List[str]] = []
    current: List[str] = []
    current_width = 0
    for word in words:
        width = display_width(word)
        extra = width + (1 if current else 0)
        if current and (current_width + extra > capacity or
                        (len(out) < groups - 1 and current_width + extra / 2 > target)):
            out.append(current)
            current = [word]
            current_width = width
        else:
            current.append(word)
            current_width += extra
    if current:
        out.append(current)
    # Each group still has to fit the line budget; wrap anything that does not.
    result: List[List[str]] = []
    for group in out:
        lines = wrap(" ".join(group), max_width)
        for start in range(0, len(lines), max_lines):
            result.append(lines[start:start + max_lines])
    return result


def _split_sentences(text: str) -> List[str]:
    terminators = set("\u06d4\u061f.!?\u061b;")
    out: List[str] = []
    current = ""
    for ch in text:
        current += ch
        if ch in terminators:
            piece = current.strip()
            if piece:
                out.append(piece)
            current = ""
    tail = current.strip()
    if tail:
        out.append(tail)
    return out


@dataclass(frozen=True)
class SubtitleLine:
    text: str
    align: str          # left | center | right
    direction: str      # ltr | rtl


@dataclass(frozen=True)
class BilingualCue:
    lines: Tuple[SubtitleLine, ...]

    def as_text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def bilingual_cue(arabic: str, english: str, primary: str = "ar",
                  max_width: int = 42) -> BilingualCue:
    """Two languages in one cue, each on its own side.

    The primary language goes first (top). Arabic is right-aligned and English left-aligned even
    when the pair sits in one box, because that is where each language's reader looks; centring both
    makes the Arabic look shifted and the English look ragged.
    """
    ar_lines = wrap(arabic, max_width) if arabic else []
    en_lines = wrap(english, max_width) if english else []
    ordered: List[SubtitleLine] = []
    blocks = [(ar_lines, "rtl"), (en_lines, "ltr")]
    if primary.lower() != "ar":
        blocks.reverse()
    for lines, direction in blocks:
        for line in lines:
            align = "right" if direction == "rtl" else "left"
            ordered.append(SubtitleLine(line, align, direction))
    return BilingualCue(tuple(ordered))


def cues_to_srt(cues: Sequence[Tuple[float, float, Iterable[SubtitleLine]]]) -> str:
    """SRT text from timed cues, in LOGICAL order.

    The shaped-text guard is here rather than in the exporter because this is the last point where
    the original strings are still available to check.
    """
    blocks: List[str] = []
    for index, (start, end, lines) in enumerate(cues, start=1):
        body = [line.text for line in lines]
        for line in body:
            if looks_shaped(line):
                raise ValueError("subtitle text is shaped (presentation forms); SRT needs logical order")
        blocks.append(f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n" + "\n".join(body))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _srt_time(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def line_direction_note(text: str) -> str:
    """Short human-readable description, used by the UI to explain why a line is laid out so."""
    direction = base_direction(text)
    mixed = has_arabic(text) and any(ch.isascii() and ch.isalpha() for ch in text)
    if mixed:
        return f"{direction} (mixed Arabic and Latin)"
    return direction


# ---------------------------------------------------------------------------------------------
# Named subtitle styles
#
# A style is a named set of the things a viewer actually notices: how big the text is, how heavy,
# how thick the outline, whether it sits on a box, and how far it stays from the edges. Presets beat
# a screen full of sliders for the same reason templates do: most people want it to look right, not
# to design it. Applying one rewrites the look of a cue and leaves its words and timing alone.
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SubtitleStyle:
    key: str
    name_ar: str
    name_en: str
    size_fraction: float          # of the frame's short side
    bold: bool
    outline_fraction: float       # stroke width as a fraction of the font size
    color_hex: str
    background: bool
    bg_hex: str = "#000000"
    bg_opacity: int = 62
    bg_padding_fraction: float = 0.35   # of the font size
    safe_margin_fraction: float = 0.05  # of the frame width / bottom


STYLES: Tuple[SubtitleStyle, ...] = (
    SubtitleStyle("clean", "نظيف", "Clean", 0.045, True, 0.07, "#FFFFFF", False),
    SubtitleStyle("box", "خلفية داكنة", "Dark box", 0.045, True, 0.05, "#FFFFFF", True),
    SubtitleStyle("bold", "عريض بحدود", "Bold outline", 0.050, True, 0.11, "#FFFFFF", False),
    SubtitleStyle("highlight", "تظليل أصفر", "Yellow highlight", 0.047, True, 0.09, "#FFD60A", False),
    SubtitleStyle("broadcast", "بث تلفزيوني", "Broadcast", 0.043, True, 0.06, "#FFFFFF", True,
                  bg_hex="#0D3B42", bg_opacity=88, bg_padding_fraction=0.45, safe_margin_fraction=0.06),
    SubtitleStyle("minimal", "بسيط", "Minimal", 0.040, False, 0.00, "#FFFFFF", False,
                  safe_margin_fraction=0.07),
)


def subtitle_style(key: str) -> SubtitleStyle:
    for item in STYLES:
        if item.key == key:
            return item
    return STYLES[0]


def style_of(clips: Sequence["object"]) -> str:
    """Best guess at which style a cue already uses, by comparing its size and box."""
    for clip in clips:
        meta = getattr(clip, "ai_metadata", {}) or {}
        if meta.get("subtitle_style"):
            return str(meta["subtitle_style"])
    return STYLES[0].key


def restyle_clips(clips: Sequence["object"], style_key: str, project=None) -> List["object"]:
    """Rebuild the given cue clips in a new style, keeping their words, timing and cue id.

    The clip objects are returned new rather than mutated: the caller puts them back on the track in
    one undo step, so a style applied by mistake is one undo away.
    """
    from video_studio_core import ASPECT_RATIOS, TextStyleSettings, TimelineClip

    chosen = subtitle_style(style_key)
    rebuilt: List["object"] = []
    for clip in clips:
        meta = dict(getattr(clip, "ai_metadata", {}) or {})
        base_w, base_h = ASPECT_RATIOS.get(
            getattr(project, "aspect_ratio", "16:9") if project is not None else "16:9", (1920, 1080))
        size = max(14, int(round(min(base_w, base_h) * chosen.size_fraction)))
        text = clip.text_style.text
        rebuilt.append(TimelineClip(
            id=clip.id,
            name=clip.name,
            clip_type="text",
            timeline_start=clip.timeline_start,
            duration=clip.duration,
            source_out=clip.source_out,
            pos_x=clip.pos_x,
            pos_y=clip.pos_y,
            text_style=TextStyleSettings(
                text=text,
                font_family=clip.text_style.font_family,
                font_size=size,
                bold=chosen.bold,
                align=clip.text_style.align,
                text_color_hex=chosen.color_hex,
                stroke_color_hex="#000000",
                stroke_width=max(0, int(round(size * chosen.outline_fraction))),
                bg_enabled=chosen.background,
                bg_color_hex=chosen.bg_hex,
                bg_opacity=chosen.bg_opacity,
                bg_padding=chosen.bg_padding_fraction * size,
            ),
            ai_metadata={**meta, "subtitle_style": chosen.key},
        ))
    return rebuilt


# ---------------------------------------------------------------------------------------------
# Cue clips: what the module's decisions look like once they are on the timeline
# ---------------------------------------------------------------------------------------------

CUE_KEY = "subtitle_cue"          # ai_metadata key that ties a language pair to one cue
LANG_KEY = "subtitle_lang"

# Subtitle block size as a fraction of the frame's short side, and where the block sits.
SIZE_FRACTION = 0.045
BOTTOM_MARGIN_FRACTION = 0.05
GAP_FRACTION = 0.010
SIDE_MARGIN_FRACTION = 0.05


# ---------------------------------------------------------------------------------------------
# Where each language sits. One choice per language, because Arabic reads right-to-left and English
# left-to-right: pinning both to one side pushes one of them against the edge of the picture.
# ---------------------------------------------------------------------------------------------

# key -> (arabic name, english name, x fraction, y fraction, alignment or "" for the language's own)
POSITION_PRESETS = (
    ("auto", "تلقائي (أسفل، العربية يمين)", "Automatic (bottom, Arabic right)", None, None, ""),
    ("bottom_right", "أسفل اليمين", "Bottom right", 1.0, 1.0, "right"),
    ("bottom_center", "أسفل الوسط", "Bottom centre", 0.5, 1.0, "center"),
    ("bottom_left", "أسفل اليسار", "Bottom left", 0.0, 1.0, "left"),
    ("middle_right", "وسط اليمين", "Middle right", 1.0, 0.5, "right"),
    ("middle_center", "وسط الشاشة", "Middle centre", 0.5, 0.5, "center"),
    ("middle_left", "وسط اليسار", "Middle left", 0.0, 0.5, "left"),
    ("top_right", "أعلى اليمين", "Top right", 1.0, 0.0, "right"),
    ("top_center", "أعلى الوسط", "Top centre", 0.5, 0.0, "center"),
    ("top_left", "أعلى اليسار", "Top left", 0.0, 0.0, "left"),
    ("custom", "مخصص", "Custom", None, None, ""),
)
POSITION_KEYS = tuple(item[0] for item in POSITION_PRESETS)


def position_name(key: str, lang: str = "ar") -> str:
    for item in POSITION_PRESETS:
        if item[0] == key:
            return item[1] if lang == "ar" else item[2]
    return key


def resolve_position(key: str, custom=None):
    """(x fraction, y fraction, align) for a preset, or None for the automatic layout.

    `custom` is a pair of fractions 0..1 for the key "custom"; anything outside the frame is pulled
    back inside it, because a subtitle placed off the picture is a subtitle nobody can read.
    """
    key = str(key or "auto")
    if key == "custom":
        try:
            x = float(custom[0])
            y = float(custom[1])
        except (TypeError, ValueError, IndexError):
            return None
        return (min(1.0, max(0.0, x)), min(1.0, max(0.0, y)), "")
    for item in POSITION_PRESETS:
        if item[0] == key and item[3] is not None:
            return (item[3], item[4], item[5])
    return None


def _place_block(block, target_x: float, target_y: float, margin: float,
                 base_w: int, base_h: int, align: str = "") -> Tuple[float, float]:
    """Offsets that put this block's anchor at (target_x, target_y) in frame pixels."""
    box = block["box"]
    direction = block["direction"]
    if align:
        block["style"].align = align
    alignment = align or block["style"].align
    if box:
        half_w = box[2]
        if alignment == "right":
            pos_x = target_x - (box[0] + half_w)
        elif alignment == "left":
            pos_x = target_x - (box[0] - half_w)
        else:
            pos_x = target_x - box[0]
        pos_y = target_y - box[1]
    else:
        pos_x = target_x - base_w / 2.0
        pos_y = target_y - 0.78 * base_h
    return round(pos_x, 2), round(pos_y, 2)


def _anchor_pixels(key: str, custom, base_w: int, base_h: int, direction: str):
    """Frame pixels for a preset: the margins keep the block off the edge of the picture."""
    resolved = resolve_position(key, custom)
    if resolved is None:
        return None
    x_frac, y_frac, align = resolved
    margin_x = base_w * SIDE_MARGIN_FRACTION
    margin_y = base_h * BOTTOM_MARGIN_FRACTION
    if x_frac <= 0.001:
        x = margin_x
    elif x_frac >= 0.999:
        x = base_w - margin_x
    else:
        x = base_w * x_frac
    if y_frac <= 0.001:
        y = margin_y
    elif y_frac >= 0.999:
        y = base_h - margin_y
    else:
        y = base_h * y_frac
    if not align:
        align = "right" if direction == "rtl" else "left"
    return x, y, align


def _render_box(style, width: int, height: int):
    """(centre x, centre y, half width, half height) of where this text really draws."""
    from video_studio_core import TextStyleSettings  # local import: keeps the module importable alone
    from video_studio_text import alpha_bounds, render_text_layer

    if not isinstance(style, TextStyleSettings):
        return None
    try:
        _bgr, alpha = render_text_layer(style, width, height)
        x0, y0, x1, y1 = alpha_bounds(alpha)
    except Exception:
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0)


def auto_max_width(base_w: int, font_size: int) -> int:
    """How many display columns fit inside the side margins at this font size.

    A fixed 42 is right for 1080p wide and wrong for a vertical 1080-wide frame, where it produces
    lines wider than the picture. The wrap width has to come from the frame, not from a habit.
    """
    usable = base_w * (1.0 - 2.0 * SIDE_MARGIN_FRACTION)
    # Measured on the real renderer: a column of Arabic at 48px advances about 30px, and Latin is
    # much the same (0.62-0.65 of the font size). Guessing 0.55 produced lines 1077px wide in a
    # 1080px frame, i.e. text running off the picture.
    per_column = max(1.0, font_size * 0.66)
    return max(12, int(usable / per_column))


def subtitle_clips(project, arabic: str, english: str, start: float, duration: float,
                   primary: str = "ar", max_width: Optional[int] = None, color_hex: str = "",
                   cue_id: str = "", style_key: str = "clean",
                   ar_position: str = "auto", en_position: str = "auto",
                   ar_custom=None, en_custom=None) -> List["object"]:
    """Build the text clips for one bilingual cue, laid out as they will be burned in.

    One clip per language, because a clip carries a single alignment and Arabic needs the right
    edge while English needs the left. They are stacked as a block anchored to the bottom of the
    frame: the primary language on top, the other underneath, both measured rather than assumed.
    """
    import uuid

    from video_studio_core import ASPECT_RATIOS, TextStyleSettings, TimelineClip

    cue = cue_id or uuid.uuid4().hex[:10]
    base_w, base_h = ASPECT_RATIOS.get(getattr(project, "aspect_ratio", "16:9"), (1920, 1080))
    chosen = subtitle_style(style_key)
    size = max(14, int(round(min(base_w, base_h) * chosen.size_fraction)))
    color_hex = color_hex or chosen.color_hex
    if not max_width:
        max_width = auto_max_width(base_w, size)
    gap = base_h * GAP_FRACTION
    bottom = base_h * (1.0 - max(BOTTOM_MARGIN_FRACTION, chosen.safe_margin_fraction))

    blocks = []
    for text, direction in ((arabic, "rtl"), (english, "ltr")):
        if not (text or "").strip():
            continue
        lines = wrap(text, max_width)
        style = TextStyleSettings(
            text="\n".join(lines),
            font_size=size,
            bold=chosen.bold,
            align="right" if direction == "rtl" else "left",
            text_color_hex=color_hex,
            stroke_color_hex="#000000",
            stroke_width=max(0, int(round(size * chosen.outline_fraction))),
            bg_enabled=chosen.background,
            bg_color_hex=chosen.bg_hex,
            bg_opacity=chosen.bg_opacity,
            bg_padding=chosen.bg_padding_fraction * size,
        )
        # A column count is an estimate; the renderer is the truth. Narrow the wrap until the drawn
        # block fits between the margins, so a line can never run off the picture.
        usable = base_w * (1.0 - 2.0 * SIDE_MARGIN_FRACTION)
        width_limit = max_width
        box = _render_box(style, base_w, base_h)
        for _attempt in range(4):
            if box is None or box[2] * 2.0 <= usable:
                break
            width_limit = max(8, int(width_limit * 0.85))
            lines = wrap(text, width_limit)
            style.text = "\n".join(lines)
            box = _render_box(style, base_w, base_h)
        blocks.append({"direction": direction, "lines": lines, "style": style, "box": box})

    if not blocks:
        return []
    if primary.lower() != "ar":
        blocks.reverse()          # English on top when English is the primary language

    # Each language can be pinned where its reader expects it. When neither is pinned the two
    # blocks stack from the bottom up, which is the layout this module has always produced.
    pinned = {}
    for block in blocks:
        key = ar_position if block["direction"] == "rtl" else en_position
        custom = ar_custom if block["direction"] == "rtl" else en_custom
        anchor = _anchor_pixels(key, custom, base_w, base_h, block["direction"])
        if anchor is not None:
            pinned[block["direction"]] = (block, anchor)
    free = [b for b in blocks if b["direction"] not in pinned]

    # Stack from the bottom up, so the block grows upwards instead of pushing off the frame.
    cursor = bottom
    clips = []
    for block in reversed(free):
        box = block["box"]
        height = (box[3] * 2.0) if box else size * len(block["lines"]) * 1.2
        centre_y = cursor - height / 2.0
        cursor -= height + gap
        margin = max(SIDE_MARGIN_FRACTION, chosen.safe_margin_fraction)
        if block["direction"] == "rtl":
            target_x = base_w * (1.0 - margin)
        else:
            target_x = base_w * margin
        if box:
            pos_x = target_x - (box[0] + box[2] if block["direction"] == "rtl" else box[0] - box[2])
            pos_y = centre_y - box[1]
        else:
            pos_x = 0.0 if block["direction"] == "rtl" else 0.0
            pos_y = centre_y - base_h / 2.0
        clips.append(TimelineClip(
            name=f"Subtitle {block['direction'].upper()}",
            clip_type="text",
            timeline_start=max(0.0, float(start)),
            duration=max(0.3, float(duration)),
            source_out=max(0.3, float(duration)),
            pos_x=round(pos_x, 2),
            pos_y=round(pos_y, 2),
            text_style=block["style"],
            ai_metadata={CUE_KEY: cue, LANG_KEY: block["direction"],
                         "subtitle_text": " ".join(block["lines"]),
                         "subtitle_style": chosen.key},
        ))

    for direction, (block, (target_x, target_y, align)) in pinned.items():
        pos_x, pos_y = _place_block(block, target_x, target_y,
                                    max(SIDE_MARGIN_FRACTION, chosen.safe_margin_fraction),
                                    base_w, base_h, align)
        clips.append(TimelineClip(
            name=f"Subtitle {direction.upper()}",
            clip_type="text",
            timeline_start=max(0.0, float(start)),
            duration=max(0.3, float(duration)),
            source_out=max(0.3, float(duration)),
            pos_x=pos_x,
            pos_y=pos_y,
            text_style=block["style"],
            ai_metadata={CUE_KEY: cue, LANG_KEY: direction,
                         "subtitle_text": " ".join(block["lines"]),
                         "subtitle_style": chosen.key},
        ))
    return clips


def reposition_clips(clips: Sequence["object"], project=None, ar_position: str = "auto",
                     en_position: str = "auto", ar_custom=None, en_custom=None) -> List["object"]:
    """Move existing subtitle clips to the chosen positions, in place, and return them.

    Choosing a position has to move the cues that are already on the timeline, not only the next one
    typed: a dialog that only affects future work looks broken to anyone who already has subtitles.
    """
    from video_studio_core import ASPECT_RATIOS

    base_w, base_h = ASPECT_RATIOS.get(
        getattr(project, "aspect_ratio", "16:9") if project is not None else "16:9", (1920, 1080))
    by_cue: dict = {}
    for clip in clips:
        meta = getattr(clip, "ai_metadata", {}) or {}
        if not meta.get(CUE_KEY):
            continue
        by_cue.setdefault(str(meta[CUE_KEY]), []).append(clip)

    for group in by_cue.values():
        blocks = {}
        for clip in group:
            direction = str((clip.ai_metadata or {}).get(LANG_KEY) or "rtl")
            blocks[direction] = {"clip": clip, "direction": direction,
                                 "box": _render_box(clip.text_style, base_w, base_h),
                                 "style": clip.text_style,
                                 "lines": clip.text_style.text.split("\n")}

        pinned = {}
        for direction, block in blocks.items():
            key = ar_position if direction == "rtl" else en_position
            custom = ar_custom if direction == "rtl" else en_custom
            anchor = _anchor_pixels(key, custom, base_w, base_h, direction)
            if anchor is not None:
                pinned[direction] = (block, anchor)

        cursor = base_h * (1.0 - BOTTOM_MARGIN_FRACTION)
        gap = base_h * GAP_FRACTION
        for direction in ("ltr", "rtl"):          # English at the bottom, Arabic above it
            block = blocks.get(direction)
            if block is None or direction in pinned:
                continue
            box = block["box"]
            height = (box[3] * 2.0) if box else float(block["style"].font_size) * 1.2
            centre_y = cursor - height / 2.0
            cursor -= height + gap
            margin = base_w * SIDE_MARGIN_FRACTION
            target_x = (base_w - margin) if direction == "rtl" else margin
            pos_x, pos_y = _place_block(block, target_x, centre_y, SIDE_MARGIN_FRACTION,
                                        base_w, base_h,
                                        "right" if direction == "rtl" else "left")
            block["clip"].pos_x = pos_x
            block["clip"].pos_y = pos_y

        for direction, (block, (target_x, target_y, align)) in pinned.items():
            pos_x, pos_y = _place_block(block, target_x, target_y, SIDE_MARGIN_FRACTION,
                                        base_w, base_h, align)
            block["clip"].pos_x = pos_x
            block["clip"].pos_y = pos_y
    return list(clips)


def cue_groups(clips: Iterable["object"]) -> List[dict]:
    """Group subtitle clips into cues, in timeline order.

    A clip with no cue metadata is its own single-language cue, so an ordinary text clip still
    exports rather than disappearing from the file.
    """
    groups: dict = {}
    for clip in clips:
        meta = getattr(clip, "ai_metadata", {}) or {}
        key = str(meta.get(CUE_KEY) or getattr(clip, "id", ""))
        entry = groups.setdefault(key, {"id": key, "start": clip.timeline_start,
                                        "end": clip.timeline_end, "lines": []})
        entry["start"] = min(entry["start"], clip.timeline_start)
        entry["end"] = max(entry["end"], clip.timeline_end)
        lang = str(meta.get(LANG_KEY) or ("rtl" if has_arabic(clip.text_style.text) else "ltr"))
        entry["lines"].append((lang, clip.text_style.text))
    ordered = sorted(groups.values(), key=lambda g: (g["start"], g["end"]))
    for entry in ordered:
        # Arabic (rtl) first, then any other language: the same order the cues are laid out in.
        entry["lines"].sort(key=lambda pair: 0 if pair[0] == "rtl" else 1)
    return ordered


def export_cues_to_srt(clips: Iterable["object"]) -> str:
    """Bilingual-aware SRT: one block per cue, both languages, logical order."""
    cues = []
    for entry in cue_groups(clips):
        lines = [SubtitleLine(text, "right" if lang == "rtl" else "left", lang)
                 for lang, text in entry["lines"]]
        cues.append((entry["start"], entry["end"], lines))
    return cues_to_srt(cues)
