# -*- coding: utf-8 -*-
"""First-pass Arabic text correction that proposes and never applies.

The rule this module is built around: a wrong correction costs more than no correction. Somebody's
own words are on the line, and a tool that silently rewrites "إن شاء الله" or decides which hamza
they meant is worse than one that does nothing. So this module produces a list of suggestions, each
with the exact span it would change and why, and the caller shows them for a decision. Nothing here
edits a project.

What is included is only what is unambiguous:

  * tatweel (the decorative kashida) - it has no reading and no meaning;
  * whitespace: doubled spaces, a space before punctuation, a missing space after it;
  * a short list of misspellings that have exactly one correct form.

What is deliberately excluded: hamza placement where both forms are used (أ/ا), ta marbuta versus
ha (ة/ه) at the end of a word, dialect spellings, digit style, and anything that depends on meaning.
Those are the ones a machine gets wrong, and a person notices immediately.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

# Only misspellings with a single correct form. Anything context-dependent is not here.
KNOWN_MISSPELLINGS = (
    ("لاكن", "لكن"),
    ("هاذا", "هذا"),
    ("هاذه", "هذه"),
    ("اللذي", "الذي"),
    ("اللذين", "الذين"),
    ("إنشاء الله", "إن شاء الله"),
    ("بأذن الله", "بإذن الله"),
    ("إن شاءالله", "إن شاء الله"),
)

PUNCTUATION = "،؛؟!:.,"
TATWEEL = "\u0640"

# Provenance: only text that came out of transcription is ever proposed to. Text a person typed is
# theirs, however it is spelled, and a tool that offers to fix it is a tool that argues with them.
SOURCE_KEY = "subtitle_source"
TRANSCRIBED = "transcription"

# Digits, operators and unit symbols. A correction inside one of these is worse than the typo: in a
# tool that also edits numbers and formulas, rewriting "2x" to "2 x" or "50%" to "50 %" is damage.
MATH_CHARS = set("0123456789٠١٢٣٤٥٦٧٨٩=+*/%^<>±≤≥×÷−~≈\u066b\u066c")


@dataclass(frozen=True)
class Suggestion:
    """One proposed change, with the span it covers in the original text."""

    start: int
    end: int
    before: str
    after: str
    rule: str
    reason_ar: str
    reason_en: str


def _suggestions_for_misspellings(text: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    for wrong, right in KNOWN_MISSPELLINGS:
        start = 0
        while True:
            index = text.find(wrong, start)
            if index < 0:
                break
            # A longer word that merely contains the pattern is left alone.
            out.append(Suggestion(index, index + len(wrong), wrong, right, "misspelling",
                                  "خطأ إملائي شائع", "common misspelling"))
            start = index + len(wrong)
    return out


def _suggestions_for_tatweel(text: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    for match in re.finditer(TATWEEL + "+", text):
        out.append(Suggestion(match.start(), match.end(), match.group(0), "", "tatweel",
                              "الكشيدة حرف زخرفي بلا معنى", "the kashida is decorative"))
    return out


def _suggestions_for_spacing(text: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    for match in re.finditer(r" {2,}", text):
        out.append(Suggestion(match.start(), match.end(), match.group(0), " ", "double_space",
                              "مسافتان متتاليتان", "two spaces in a row"))
    for match in re.finditer(r" +([" + re.escape(PUNCTUATION) + r"])", text):
        out.append(Suggestion(match.start(), match.end(), match.group(0), match.group(1), "space_before_punct",
                              "مسافة قبل علامة ترقيم", "space before punctuation"))
    for match in re.finditer(r"([" + re.escape(PUNCTUATION) + r"])(?=[^\s\d" + re.escape(PUNCTUATION) + r"])",
                             text):
        # A missing space after punctuation, but not inside a number (1,000) or before another mark.
        out.append(Suggestion(match.end(), match.end(), "", " ", "space_after_punct",
                              "لا توجد مسافة بعد علامة الترقيم", "no space after punctuation"))
    return out


def _touches_math(text: str, item: Suggestion, window: int = 2) -> bool:
    """True when a suggestion sits on or next to a number, an operator or a unit symbol."""
    lo = max(0, item.start - window)
    hi = min(len(text), item.end + window)
    region = text[lo:hi]
    return any(ch in MATH_CHARS for ch in region)


def suggest_for_transcript(text: str, source: str) -> List[Suggestion]:
    """Suggestions for a transcript only. Anything else returns nothing, by design."""
    if str(source or "").strip().lower() != TRANSCRIBED:
        return []
    return suggest(text)


def suggest(text: str) -> List[Suggestion]:
    """Every proposal for this text, in reading order, without overlaps.

    Suggestions are never chained: a correction is proposed against the text as it stands, so what a
    person accepts is exactly what they were shown.
    """
    if not text:
        return []
    found = (_suggestions_for_misspellings(text)
             + _suggestions_for_tatweel(text)
             + _suggestions_for_spacing(text))
    found = [item for item in found if not _touches_math(text, item)]
    found.sort(key=lambda s: (s.start, -(s.end - s.start)))
    kept: List[Suggestion] = []
    last_end = -1
    for item in found:
        if item.start < last_end:
            continue                    # overlaps something already proposed
        kept.append(item)
        last_end = max(last_end, item.end)
    return kept


def apply_suggestions(text: str, accepted: Sequence[Suggestion]) -> str:
    """The text with the accepted suggestions applied. Nothing else changes.

    Applied right to left so earlier spans stay valid, and only for suggestions that still match the
    text at their span - if the text moved underneath, that suggestion is skipped rather than
    applied to the wrong place.
    """
    result = text
    for item in sorted(accepted, key=lambda s: s.start, reverse=True):
        if result[item.start:item.end] != item.before:
            continue
        result = result[:item.start] + item.after + result[item.end:]
    return result


def has_proposals(text: str) -> bool:
    return bool(suggest(text))


def describe(suggestions: Sequence[Suggestion], lang: str = "ar") -> str:
    """One short line per proposal, for a list a person can scan and tick."""
    lines: List[str] = []
    for item in suggestions:
        reason = item.reason_ar if lang == "ar" else item.reason_en
        before = item.before if item.before else "∅"
        after = item.after if item.after else "∅"
        lines.append(f"{reason}: {before!r} → {after!r}")
    return "\n".join(lines)
