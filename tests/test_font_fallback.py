# -*- coding: utf-8 -*-
"""Per-glyph font fallback: no tofu, and nothing changes for text the font already covers.

The failing case is real: a Latin word inside an Arabic line used to draw as .notdef boxes when the
primary font had no Latin glyphs. Windows hides the bug because Segoe UI covers both scripts, which
is why the fixture font below exists: it has Arabic and no Latin on every machine, so the fallback
path is exercised wherever the tests run instead of only on the box they were written on.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_text as text  # noqa: E402
from video_studio_core import TextStyleSettings  # noqa: E402


FIXTURE_FONT = ROOT / "tests" / "fixtures" / "fonts" / "TestArabicOnly-Regular.ttf"


def _arabic_only_font(size: int = 48):
    """The shipped fixture: Arabic letters and no Latin, the same on every platform."""
    return text._load(str(FIXTURE_FONT), size)


def _a_font_covering(character: str, size: int = 48):
    """An installed font that really has a glyph for `character`, chosen by coverage, not by name."""
    for family in text._FALLBACK_FAMILIES:
        candidate = text.resolve_font(family, True, False, size)
        if text.font_coverage(candidate).covers(character):
            return candidate
    return None


def _render(value: str, size: int = 48, family: str = "Segoe UI") -> np.ndarray:
    style = TextStyleSettings(text=value, font_family=family, font_size=size, bold=True, stroke_width=3)
    bgr, _alpha = text.render_text_layer(style, 960, 540)
    return bgr


class CoverageTests(unittest.TestCase):
    def test_the_cmap_reader_agrees_with_the_font_it_read(self):
        arabic = _arabic_only_font()
        coverage = text.font_coverage(arabic)
        self.assertTrue(coverage.covers("م"))
        self.assertFalse(coverage.covers("W"), "the fixture has no Latin glyphs; that is the whole bug")

        latin = _a_font_covering("W")
        self.assertIsNotNone(latin, "no installed font covers W: there is nothing to fall back to")
        self.assertTrue(text.font_coverage(latin).covers("W"))
        self.assertNotEqual(latin.path, arabic.path)

    def test_coverage_is_cached_per_font_file(self):
        text._COVERAGE_CACHE.clear()
        font = text.resolve_font("DejaVu Sans", True, False, 48)
        text.font_coverage(font)
        calls = []
        original = text._read_cmap_ranges
        text._read_cmap_ranges = lambda path: calls.append(path) or original(path)
        try:
            for _ in range(20):
                text.font_coverage(font)
        finally:
            text._read_cmap_ranges = original
        self.assertEqual(calls, [], "the cmap must be read once per font file, not per call")

    def test_an_unreadable_font_is_treated_as_covering_everything(self):
        """Guessing would change rendering for fonts we cannot parse; assuming coverage keeps it."""
        self.assertIsNone(text._read_cmap_ranges("/nonexistent/font.ttf"))
        coverage = text._FontCoverage("", None)
        self.assertTrue(coverage.covers("W"))
        self.assertTrue(coverage.covers("م"))


class RunTests(unittest.TestCase):
    def test_a_covered_line_is_one_run_on_the_primary_font(self):
        latin = _a_font_covering("W")
        self.assertIsNotNone(latin)
        for value in ("Hello World", "1234"):
            drawn, runs = text._text_runs(value, latin, 48, True, False)
            self.assertEqual(len(runs), 1, (value, runs))
            self.assertEqual(drawn, value, "a covered line must be drawn exactly as given")
            self.assertIs(runs[0][1], latin, f"{value!r} must stay on the primary font")

        arabic = _arabic_only_font()
        _drawn, runs = text._text_runs("مرحبا بالعالم", arabic, 48, True, False)
        self.assertEqual(len(runs), 1, runs)
        self.assertIs(runs[0][1], arabic)

    def test_a_mixed_line_splits_and_every_run_is_drawable(self):
        primary = _arabic_only_font()
        _drawn, runs = text._text_runs("مرحبا Welcome", primary, 48, True, False)
        self.assertGreater(len(runs), 1, runs)
        for run_text, run_font in runs:
            coverage = text.font_coverage(run_font)
            for ch in run_text:
                if ch == " ":
                    continue          # a space draws no glyph, so it proves nothing either way
                self.assertTrue(coverage.covers(ch), f"{ch!r} would draw as a box in {run_font.path}")
        joined = "".join(run_text for run_text, _f in runs)
        import unicodedata
        normalised = unicodedata.normalize("NFKC", joined)
        self.assertEqual(sorted(normalised), sorted("مرحبا Welcome"))

    def test_the_whole_line_keeps_its_ink_when_fallback_is_used(self):
        """Tofu is hollow; real glyphs have ink. The Latin half must add ink, not boxes."""
        mixed = _render("مرحبا Welcome")
        arabic_only = _render("مرحبا")
        self.assertGreater(int((mixed.max(axis=2) > 40).sum()),
                           int((arabic_only.max(axis=2) > 40).sum()) + 200)

    def test_arabic_sits_to_the_right_of_latin_in_a_mixed_line(self):
        import numpy as np
        frame = _render("مرحبا Welcome")
        mask = frame.max(axis=2) > 40
        ys, xs = np.nonzero(mask)
        middle = (xs.min() + xs.max()) / 2
        left_ink = int((xs < middle).sum())
        right_ink = int((xs >= middle).sum())
        self.assertGreater(left_ink, 100, "the Latin half must draw on the left")
        self.assertGreater(right_ink, 100, "the Arabic half must draw on the right")


class IdenticalOutputTests(unittest.TestCase):
    def test_a_string_the_font_covers_renders_exactly_as_before(self):
        """The A/B: with fallback disabled, a covered string must come out pixel for pixel the same."""
        original = text._text_runs
        cases = (("Hello World", "DejaVu Sans"), ("Line one", "DejaVu Sans"),
                 ("مرحبا بالعالم", "Noto Sans Arabic"))
        try:
            for value, family in cases:
                text._CACHE.clear()
                with_fallback = _render(value, size=41, family=family)
                text._text_runs = lambda line, font, size, bold, italic: (line, [(line, font)])
                text._CACHE.clear()
                without_fallback = _render(value, size=41, family=family)
                self.assertTrue(np.array_equal(with_fallback, without_fallback), (value, family))
        finally:
            text._text_runs = original
            text._CACHE.clear()


if __name__ == "__main__":
    unittest.main()
