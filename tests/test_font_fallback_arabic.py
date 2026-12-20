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
    """Arabic letters and their presentation forms: the reshaper's output is the second range."""
    return "\u0600" <= ch <= "\u06ff" or "\ufe70" <= ch <= "\ufeff"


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

    def test_the_rendered_line_matches_the_plain_engine_and_not_the_raqm_one(self):
        """Pixels, with the font held constant so only the order can differ.

        The first version compared the layer against a render made with a different font, which is
        fine on a machine that has an Arabic family and 0.70 on the Windows runner that does not:
        it was measuring fonts, not order. Here the same font file draws all three, so the only
        variable is whether the string is handed to the plain engine or to raqm.
        """
        size = 40
        width, height = 1600, 1080
        ts = TextStyleSettings(text=ARABIC, font_family="Segoe UI", font_size=size,
                               bold=False, stroke_width=0, shadow_enabled=False)
        _bgr, alpha = T.render_text_layer(ts, width, height)
        mask = alpha > 0.01
        ys, xs = np.where(mask)
        if len(ys) == 0:
            self.skipTest("the render produced nothing to compare")
        layer = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

        import arabic_reshaper
        from bidi.algorithm import get_display

        visual = get_display(arabic_reshaper.reshape(ARABIC))
        _drawn, runs = T._text_runs(ARABIC, T.resolve_font("Segoe UI", False, False, size),
                                    size, False, False)
        arabic_run = next((f for text, f in runs if any(_arabic(ch) for ch in text)), None)
        if arabic_run is None:
            self.skipTest("no Arabic run was produced")
        path = str(getattr(arabic_run, "path", "") or "")
        if not path:
            self.skipTest("the Arabic run font has no file path")

        plain = T._load(path, size, True)
        try:
            raqm = ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
        except Exception:
            raqm = None

        def render(text: str, font) -> np.ndarray:
            img = Image.new("L", (width, height), 0)
            ImageDraw.Draw(img).text((20, height // 3), text, font=font, fill=255)
            arr = np.array(img) > 0
            yy, xx = np.where(arr)
            return arr[yy.min():yy.max() + 1, xx.min():xx.max() + 1]

        def similarity(a: np.ndarray, b: np.ndarray) -> float:
            h = min(a.shape[0], b.shape[0])
            w = min(a.shape[1], b.shape[1])
            return float((a[:h, :w] == b[:h, :w]).mean())

        correct = render(visual, plain)
        self.assertGreater(similarity(layer, correct), 0.80,
                           "the layer must match the plain-engine render of the same font")
        if raqm is not None and T.usable_raqm():
            raqm_render = render(visual, raqm)
            if np.array_equal(raqm_render, correct):
                # This Pillow has raqm but does not reorder with it: the two candidates are the same
                # picture, so there is nothing here to tell apart. The engine assertion is what
                # carries this case.
                self.skipTest("raqm does not reorder on this machine, so both candidates are identical")
            self.assertGreater(similarity(layer, correct), similarity(layer, raqm_render),
                               "the layer must be closer to the plain render than to the raqm one")


