# -*- coding: utf-8 -*-
"""Arabic must read the same through every path that can draw it.

He reported the preview showing "استوديو المونتاج الاحترافي" as "يفارتحلا جاتنوملا ويدوتسلا" while the
properties field and the timeline label read correctly. The preview and the export share one
renderer, so the disagreement was not between preview and export: it was between the renderer and
every other place the same string appears. These tests compare the renderer's own paths against each
other rather than against a stored picture, because a stored picture would have frozen whichever
answer the machine that produced it happened to give.

The three paths, and what each must produce:

* raqm present and reordering: one shaping pass, correct order.
* raqm absent, or present and not reordering: arabic_reshaper plus python-bidi put the string into
  visual order, and the drawing must then use the plain layout engine. Handing visual-order text to
  raqm applies bidi a second time and reverses it.
* a mixed line (Arabic with Latin or digits) drawn in runs: same rule, the runs are already visual.
"""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import video_studio_core as core  # noqa: E402
import video_studio_text as text_mod  # noqa: E402

ARABIC = "استوديو المونتاج الاحترافي"
MIXED = "مشروع 4K رقم 2 - Final Cut"
FIXTURE = str(ROOT / "tests" / "fixtures" / "fonts" / "TestArabicOnly-Regular.ttf")


def render(text: str, family: str = "DejaVu Sans", size: int = 64) -> np.ndarray:
    """The alpha channel of one rendered line, cropped to its ink."""
    text_mod._CACHE.clear()
    # Fonts are cached per family and style, and the layout engine is decided when they are loaded,
    # so a path change without clearing these would draw with the previous path's fonts.
    text_mod.resolve_font.cache_clear()
    text_mod._COVERAGE_CACHE.clear()
    text_mod._FALLBACK_FONT_CACHE.clear()
    style = core.TextStyleSettings(text=text, font_family=family, font_size=size, bold=False,
                                   stroke_width=0)
    _bgr, alpha = text_mod.render_text_layer(style, 1920, 1080)
    ys, xs = np.nonzero(alpha > 0.15)
    if not len(xs):
        raise AssertionError("nothing was drawn")
    return alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def difference(a: np.ndarray, b: np.ndarray):
    """Mean absolute difference between two ink crops, and against the mirror of the second."""
    b2 = np.array(Image.fromarray((b * 255).astype(np.uint8)).resize((a.shape[1], a.shape[0]))) / 255.0
    return float(np.abs(a - b2).mean()), float(np.abs(a - b2[:, ::-1]).mean())


class ShapingStateTests(unittest.TestCase):
    def test_every_path_draws_arabic_in_the_same_order(self):
        """The three ways this machine can reach a picture, and they must agree.

        raqm doing the work; the reshaper doing it with a plain layout engine; and raqm present but
        not reordering, which is the dangerous one because it looks like it worked. The defect he
        reported was the reshaper path being drawn by a raqm font, which reorders text that is
        already in visual order and puts the sentence backwards.
        """
        if not text_mod.usable_raqm():
            self.skipTest("no reordering raqm here, so there is only one path to compare")
        baseline = render(ARABIC, "DejaVu Sans")
        saved = text_mod._RAQM_BIDI_VERIFIED
        try:
            for label, value in (("reshaper path", False), ("raqm not reordering", False)):
                text_mod._RAQM_BIDI_VERIFIED = value
                other = render(ARABIC, "DejaVu Sans")
                direct, flipped = difference(baseline, other)
                self.assertLess(direct, 0.25, f"{label}: different picture")
                self.assertGreater(flipped, direct * 1.2,
                                   f"{label}: the picture is a mirror of the correct one")
        finally:
            text_mod._RAQM_BIDI_VERIFIED = saved
            text_mod.resolve_font.cache_clear()
            text_mod._FALLBACK_FONT_CACHE.clear()

    def test_this_machine_can_shape_arabic_somehow(self):
        state = text_mod.text_shaping_state()
        self.assertTrue(state["shapes_arabic"],
                        f"neither raqm nor the reshaper is usable here: {state}")

    def test_a_raqm_that_does_not_reorder_is_not_trusted(self):
        """The dangerous case: libraqm present, letters joined, order left as logical."""
        saved = text_mod._RAQM_BIDI_VERIFIED
        try:
            text_mod._RAQM_BIDI_VERIFIED = False
            self.assertFalse(text_mod.usable_raqm())
            state = text_mod.text_shaping_state()
            self.assertFalse(state["raqm_reorders"])
            self.assertTrue(state["reshaper"], "the reshaper has to be there to take over")
        finally:
            text_mod._RAQM_BIDI_VERIFIED = saved


class PathAgreementTests(unittest.TestCase):
    """The two shaping paths must draw the same string the same way round."""

    def _both_paths(self, text: str, family: str):
        natural = render(text, family)
        saved = text_mod._RAQM_BIDI_VERIFIED
        try:
            text_mod._RAQM_BIDI_VERIFIED = False      # forces the reshaper path
            reshaped = render(text, family)
        finally:
            text_mod._RAQM_BIDI_VERIFIED = saved
            text_mod.resolve_font.cache_clear()
            text_mod._FALLBACK_FONT_CACHE.clear()
        return natural, reshaped

    def test_pure_arabic_reads_the_same_through_raqm_and_through_the_reshaper(self):
        natural, reshaped = self._both_paths(ARABIC, "DejaVu Sans")
        direct, flipped = difference(natural, reshaped)
        # The two engines shape the letters slightly differently, so the pictures are not identical;
        # what matters is that one is not the mirror of the other.
        self.assertGreater(flipped, direct * 1.2, "the reshaper path drew a mirror image")
        self.assertLess(direct, 0.30, "the two paths are unrecognisably different")

    def test_mixed_arabic_latin_and_digits_read_the_same_both_ways(self):
        natural, reshaped = self._both_paths(MIXED, "DejaVu Sans")
        direct, flipped = difference(natural, reshaped)
        self.assertGreater(flipped, direct * 1.2, "the reshaper path drew a mirror image")
        self.assertLess(direct, 0.30)

    def test_a_font_without_the_latin_characters_does_not_reverse_the_arabic(self):
        """The run-splitting path: an Arabic-only font forces '4K' onto a fallback font, so the
        line is drawn in visual order, and it must not be reordered a second time."""
        if not Path(FIXTURE).is_file():
            self.skipTest("the Arabic-only test font is missing")
        natural, reshaped = self._both_paths(MIXED, FIXTURE)
        direct, flipped = difference(natural, reshaped)
        self.assertGreater(flipped, direct * 1.2, "a mixed line on an Arabic-only font came out "
                                                  "mirrored through the reshaper path")
        self.assertLess(direct, 0.35)


class FreshProcessTests(unittest.TestCase):
    """A machine without raqm takes the reshaper path, and that path must not draw a mirror.

    This runs in a separate process on purpose: the layout engine is chosen when a font is loaded,
    so switching the path inside one process proves less than starting there does. On the code this
    test was written against, the reshaper path handed visual-order text to a font that Pillow had
    loaded with raqm - the default engine whenever raqm is installed - and the sentence came out
    backwards.
    """

    SCRIPT = """
import sys
sys.path.insert(0, {root!r})
import numpy as np
from PIL import Image
import video_studio_text as T
T._HAS_RAQM = {raqm}
import video_studio_core as core
style = core.TextStyleSettings(text={text!r}, font_family="DejaVu Sans", font_size=64,
                               bold=False, stroke_width=0)
_b, alpha = T.render_text_layer(style, 1920, 1080)
ys, xs = np.nonzero(alpha > 0.15)
Image.fromarray((alpha[ys.min():ys.max()+1, xs.min():xs.max()+1] * 255).astype(np.uint8)).save({out!r})
"""

    def _render_in(self, raqm: bool, out: Path) -> np.ndarray:
        import subprocess
        script = self.SCRIPT.format(root=str(ROOT), raqm=raqm, text=ARABIC, out=str(out))
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        image = np.array(Image.open(out).convert("L")) / 255.0
        return image

    def test_a_machine_without_raqm_draws_the_same_order_as_one_with_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with_raqm = self._render_in(True, Path(tmp) / "raqm.png")
            without = self._render_in(False, Path(tmp) / "reshaper.png")
        direct, flipped = difference(with_raqm, without)
        self.assertGreater(flipped, direct * 1.2,
                           f"the reshaper path drew a mirror image: direct {direct:.3f}, "
                           f"flipped {flipped:.3f}")
        self.assertLess(direct, 0.30, "the two paths are unrecognisably different")


class CompositorTests(unittest.TestCase):
    def test_the_compositor_draws_the_text_layer_unchanged(self):
        """What the preview and the export show is this function's output; if the layer is right,
        both are right, which is the property that was missing when they disagreed."""
        style = core.TextStyleSettings(text=ARABIC, font_size=64, bold=False, stroke_width=0)
        layer_bgr, layer_alpha = text_mod.render_text_layer(style, 1920, 1080)
        project = core.VideoStudioProject()
        clip = core.TimelineClip(name="t", clip_type="text", timeline_start=0.0, duration=5.0,
                                 text_style=style)
        project.tracks[1].clips.append(clip)
        frame = project.render_composite_frame(0.5, preview_scale=1.0)
        self.assertEqual(frame.shape[:2], (1080, 1920))
        # The composited frame must carry ink where the layer has ink: no rotation, no flip.
        ys, xs = np.nonzero(layer_alpha > 0.15)
        cx, cy = int(xs.mean()), int(ys.mean())
        self.assertGreater(float(frame[max(0, cy - 8):cy + 8, max(0, cx - 8):cx + 8].max()), 40,
                           "the composited frame has no text where the layer drew it")


if __name__ == "__main__":
    unittest.main()
