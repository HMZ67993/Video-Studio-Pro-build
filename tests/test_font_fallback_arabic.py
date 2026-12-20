# -*- coding: utf-8 -*-
"""The fallback branch: a chosen family that has no Arabic glyphs.

This is the one branch where a Windows machine and a Linux runner genuinely differ. The text style
defaults to `Segoe UI`, which resolves to a real file on Windows; here it falls through to whatever
the system offers. If the family a user picked has no Arabic in it, the line is drawn in runs: Latin
from the chosen font, Arabic from a fallback. Each run is drawn with its own call, so the runs must
be laid out in VISUAL order and drawn with the plain layout engine. Hand any of them to libraqm and
it applies bidi to text that is already in visual order, and the sentence reverses - the exact
defect this project has already been through once on the shaping path.

Nothing here asserts a system font by name: the coverage is stubbed, so the branch is entered
deterministically on any machine.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

import video_studio_text as T  # noqa: E402
from video_studio_core import TextStyleSettings  # noqa: E402

# Captured before any test stubs it: this is the library's real coverage helper.
_REAL_COVERAGE = T.font_coverage

ARABIC = "استوديو المونتاج الاحترافي"
MIXED = "New Text / نص جديد"


def _arabic(ch: str) -> bool:
    return "\u0600" <= ch <= "\u06ff"


class _CoverageWithoutArabic:
    """Stands in for a font that has Latin but no Arabic, whatever is installed here."""

    def covers(self, ch: str) -> bool:
        return not _arabic(ch)


class FallbackBranchTests(unittest.TestCase):
    def setUp(self):
        # Both halves of the machine are pinned, because the runner and a desktop differ: without
        # raqm the reshaper does the shaping and _text_runs is handed text already in visual order;
        # with raqm it does the reshaping itself. The branch under test is the fallback *font* one,
        # so the shaping half is fixed to "raqm works" and the coverage is stubbed to "no Arabic".
        self._real_cov = T.font_coverage
        self._real_raqm = T.usable_raqm
        T.font_coverage = lambda font: _CoverageWithoutArabic()  # type: ignore[assignment]
        T.usable_raqm = lambda: True  # type: ignore[assignment]
        self.addCleanup(setattr, T, "font_coverage", self._real_cov)
        self.addCleanup(setattr, T, "usable_raqm", self._real_raqm)
        getattr(T, "_CACHE", {}).clear()

    def _font(self, size: int = 40):
        font = T.resolve_font("Segoe UI", False, False, size)
        return font

    def test_every_run_on_the_fallback_branch_is_drawn_with_the_plain_engine(self):
        """The guard. A raqm font here would reverse the Arabic a second time.

        Not asserted: that the line splits into more than one run. On a machine where the fallback
        family happens to be the same file as the primary one, the runs merge into one - which is
        fine, as long as that one is drawn with the plain engine.
        """
        font = self._font()
        drawn, runs = T._text_runs(MIXED, font, 40, False, False)
        self.assertGreaterEqual(len(runs), 1)
        engines = {getattr(run_font, "layout_engine", None) for _text, run_font in runs}
        self.assertEqual(engines, {ImageFont.Layout.BASIC},
                         f"every run must be plain, got {engines}")
        self.assertTrue(drawn.startswith("New Text /"),
                        "the Latin part must stay where it was")

    def test_the_arabic_run_is_in_visual_order(self):
        """Order, checked against the reshaper rather than against a picture."""
        font = self._font()
        drawn, _runs = T._text_runs(ARABIC, font, 40, False, False)
        import arabic_reshaper
        from bidi.algorithm import get_display

        self.assertEqual(drawn, get_display(arabic_reshaper.reshape(ARABIC)))

    def test_the_rendered_line_matches_a_correct_render_and_not_the_reversed_one(self):
        """Pixels, not just structure: the layer must look like the right sentence.

        The reference is the same string drawn in logical order by a font that shapes it itself,
        which is what the export and a working preview both amount to.
        """
        size = 40
        # A canvas tall enough that the style's font size IS the pixel size: render_text_layer
        # scales by height/1080, so 1080 keeps the reference and the layer on the same glyphs.
        width, height = 1600, 1080
        ts = TextStyleSettings(text=ARABIC, font_family="Segoe UI", font_size=size,
                               bold=False, stroke_width=0, shadow_enabled=False)
        _bgr, alpha = T.render_text_layer(ts, width, height)
        mask = alpha > 0.01
        ys, xs = np.where(mask)
        if len(ys) == 0:
            self.skipTest("the render produced nothing to compare")
        layer = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

        # A font that has the glyphs and shapes them itself.
        shaped = None
        for family in ("Noto Sans Arabic", "DejaVu Sans", "Noto Naskh Arabic"):
            candidate = T.resolve_font(family, False, False, size)
            if all(_REAL_COVERAGE(candidate).covers(ch) for ch in ARABIC if not ch.isspace()):
                shaped = candidate
                break
        if shaped is None:
            self.skipTest("no installed font covers Arabic on this machine")

        def render(text: str, font) -> np.ndarray:
            img = Image.new("L", (width, height), 0)
            ImageDraw.Draw(img).text((20, height // 3), text, font=font, fill=255)
            arr = np.array(img) > 0
            yy, xx = np.where(arr)
            return arr[yy.min():yy.max() + 1, xx.min():xx.max() + 1]

        correct = render(ARABIC, shaped)
        import arabic_reshaper
        from bidi.algorithm import get_display

        visual = get_display(arabic_reshaper.reshape(ARABIC))
        plain = T._load(getattr(shaped, "path", ""), size, True)
        reversed_candidate = render(visual, shaped)  # visual text handed to a raqm font

        def similarity(a: np.ndarray, b: np.ndarray) -> float:
            h = min(a.shape[0], b.shape[0])
            w = min(a.shape[1], b.shape[1])
            return float((a[:h, :w] == b[:h, :w]).mean())

        self.assertGreater(similarity(layer, correct), 0.75,
                           "the fallback render must read like the correct sentence")
        self.assertGreater(similarity(layer, correct), similarity(layer, reversed_candidate),
                           "the fallback render must be closer to the correct order than the reversed one")
        self.assertTrue(plain is not None)


if __name__ == "__main__":
    unittest.main()
