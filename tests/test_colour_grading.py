# -*- coding: utf-8 -*-
"""Colour grading: an identity LUT must cost nothing, and a real LUT must not band.

Two things are tested here that a screenshot cannot show. The first is cost: most projects have no
LUT, so a LUT path that is present but neutral has to be detected once and skipped, not paid for on
every frame. The second is quality: sampling a LUT at the nearest node steps every gradient into
bands, and the number of bands is the LUT's resolution.
"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402


def write_cube(path: Path, size: int, fn) -> str:
    rows = [f"LUT_3D_SIZE {size}"]
    for b in range(size):
        for g in range(size):
            for r in range(size):
                rr, gg, bb = fn(r / (size - 1), g / (size - 1), b / (size - 1))
                rows.append(f"{rr:.6f} {gg:.6f} {bb:.6f}")
    path.write_text("\n".join(rows), encoding="utf-8")
    return str(path)


def ramp_frame():
    """A horizontal 0..255 ramp in every channel."""
    row = np.arange(0, 256, dtype=np.uint8)[None, :, None]
    return np.repeat(np.repeat(row, 3, axis=2), 4, axis=0)


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.identity = write_cube(base / "identity.cube", 5, lambda r, g, b: (r, g, b))
        cls.warm = write_cube(base / "warm.cube", 3, lambda r, g, b: (min(1.0, r * 1.1), g, b * 0.8))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_an_identity_lut_is_recognised(self):
        size, table = core.parse_cube_lut(self.identity)
        self.assertTrue(core.lut_is_identity(size, table))
        self.assertTrue(core.lut_identity_for_path(self.identity))

    def test_a_real_lut_is_not_mistaken_for_an_identity(self):
        size, table = core.parse_cube_lut(self.warm)
        self.assertFalse(core.lut_is_identity(size, table))
        self.assertFalse(core.lut_identity_for_path(self.warm))

    def test_an_unreadable_lut_changes_nothing(self):
        self.assertTrue(core.lut_identity_for_path("/nonexistent/lut.cube"))
        self.assertIsNone(core.parse_cube_lut("/nonexistent/lut.cube"))

    def test_a_clip_with_only_an_identity_lut_takes_the_fast_path(self):
        """The whole point: no colour conversion, no lookups, no copy."""
        clip = core.TimelineClip(clip_type="video", source_path="/tmp/x.png")
        clip.color.lut_path = self.identity
        self.assertFalse(core._clip_needs_effects(clip))
        clip.color.lut_path = self.warm
        self.assertTrue(core._clip_needs_effects(clip))

    def test_an_identity_lut_returns_the_frame_untouched(self):
        frame = ramp_frame()
        size, table = core.parse_cube_lut(self.identity)
        self.assertTrue(np.array_equal(core.apply_cube_lut_to_frame(frame, size, table), frame))

    def test_the_identity_verdict_is_cached(self):
        core._LUT_IDENTITY_CACHE.clear()
        core.lut_identity_for_path(self.identity)
        calls = []
        original = core.lut_is_identity
        core.lut_is_identity = lambda *a, **k: calls.append(1) or original(*a, **k)
        try:
            for _ in range(10):
                core.lut_identity_for_path(self.identity)
        finally:
            core.lut_is_identity = original
        self.assertEqual(calls, [], "the verdict must be computed once per file, not per frame")


class InterpolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        # Three nodes with a square curve: nearest sampling can only produce three levels.
        cls.curve = write_cube(Path(cls.tmp.name) / "curve.cube", 3,
                               lambda r, g, b: (r * r, g * g, b * b))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_gradient_does_not_step_into_bands(self):
        size, table = core.parse_cube_lut(self.curve)
        out = core.apply_cube_lut_to_frame(ramp_frame(), size, table)
        levels = len(np.unique(out[..., 0]))
        self.assertGreater(levels, 150, f"only {levels} levels: the LUT is being sampled nearest-node")

    def test_the_curve_is_followed_at_the_ends_and_the_middle(self):
        size, table = core.parse_cube_lut(self.curve)
        frame = np.zeros((2, 3, 3), dtype=np.uint8)
        frame[:, :, 0] = [0, 128, 255]
        out = core.apply_cube_lut_to_frame(frame, size, table)
        blue = out[0, :, 0].astype(int)
        self.assertLessEqual(abs(blue[0] - 0), 2)
        self.assertLessEqual(abs(blue[2] - 255), 2)
        # Half-way on the ramp, the square curve gives about a quarter of the way up.
        self.assertLessEqual(abs(blue[1] - 64), 6)

    def test_a_ramp_in_one_channel_does_not_bleed_into_the_others(self):
        size, table = core.parse_cube_lut(self.curve)
        frame = np.zeros((2, 8, 3), dtype=np.uint8)
        frame[..., 0] = np.linspace(0, 255, 8).astype(np.uint8)
        out = core.apply_cube_lut_to_frame(frame, size, table)
        self.assertEqual(int(out[..., 1].max()), 0)
        self.assertEqual(int(out[..., 2].max()), 0)


class FfmpegFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.identity = write_cube(base / "identity.cube", 3, lambda r, g, b: (r, g, b))
        cls.warm = write_cube(base / "warm.cube", 3, lambda r, g, b: (min(1.0, r * 1.2), g, b))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _filters(self, lut_path):
        clip = core.TimelineClip(clip_type="video", source_path="/tmp/x.mp4", duration=2.0)
        clip.color.lut_path = lut_path
        video, _audio = core.build_ffmpeg_clip_filters(clip)
        return " ".join(video)

    def test_the_ffmpeg_path_skips_a_neutral_lut(self):
        """A no-op lut3d is a full-frame filter per frame for no reason."""
        self.assertNotIn("lut3d", self._filters(self.identity))
        self.assertIn("lut3d", self._filters(self.warm))


if __name__ == "__main__":
    unittest.main()
