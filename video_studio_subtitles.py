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
