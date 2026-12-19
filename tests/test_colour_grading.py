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


class LookupTableTests(unittest.TestCase):
    """The expanded table is an optimisation, so it has to be proved against the thing it replaced.

    apply_cube_lut_to_frame used to sample the LUT trilinearly for every pixel, every frame: 486 ms
    of gathers and 301 ms of arithmetic per 1080p frame. It now builds the whole 8-bit mapping once
    and looks colours up. These tests are what stops the faster path from becoming a different
    picture.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.curve = write_cube(base / "curve.cube", 3, lambda r, g, b: (r * r, g * g, b * b))
        cls.warm = write_cube(base / "warm.cube", 5,
                              lambda r, g, b: (min(1.0, r * 1.15), g ** 0.9, b * 0.85))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        core._LUT_TABLE_CACHE.clear()

    def _colours(self):
        rng = np.random.default_rng(7)
        random = rng.integers(0, 256, size=(4096, 256, 3), dtype=np.uint8)
        return np.concatenate([ramp_frame(), random], axis=0)

    def test_the_lookup_table_matches_the_exact_sampler(self):
        """Two levels is the budget the owner set; the table is 7 bits per channel.

        Measured: 1 level on the reference frames from the real renderer, and at most 2 on a
        deliberately steep r-squared curve, where the step between neighbouring table entries is
        widest. The exact 8-bit table gives 0 and costs seven seconds to build; this one costs
        under a second.
        """
        for path in (self.curve, self.warm):
            size, table = core.parse_cube_lut(path)
            frame = self._colours()
            exact = core._sample_cube_lut_exact(frame, size, table)
            fast = core.apply_cube_lut_to_frame(frame, size, table, path)
            delta = np.abs(exact.astype(np.int16) - fast.astype(np.int16))
            self.assertLessEqual(int(delta.max()), 2, f"{Path(path).name}: {int(delta.max())} levels apart")
            self.assertLessEqual(float(delta.mean()), 1.0, f"{Path(path).name}: mean {delta.mean():.2f}")

    def test_the_lookup_table_is_actually_used(self):
        """Without this the test above would pass while the slow path was still running."""
        size, table = core.parse_cube_lut(self.warm)
        core.apply_cube_lut_to_frame(ramp_frame(), size, table, self.warm)
        self.assertEqual(len(core._LUT_TABLE_CACHE), 1, "the table was not built or cached")

    def test_a_changed_lut_file_is_rebuilt(self):
        import os
        import shutil
        copy = Path(self.tmp.name) / "changed.cube"
        shutil.copyfile(self.warm, copy)
        size, table = core.parse_cube_lut(str(copy))
        first = core.lut_lookup_table(str(copy), size, table)
        self.assertIsNotNone(first)
        stamp = os.stat(copy).st_mtime_ns
        copy.write_text(Path(self.warm).read_text(encoding="utf-8").replace("0.85", "0.55"),
                        encoding="utf-8")
        os.utime(copy, ns=(stamp + 1_000_000, stamp + 1_000_000))
        size2, table2 = core.parse_cube_lut(str(copy))
        second = core.lut_lookup_table(str(copy), size2, table2)
        self.assertFalse(np.array_equal(first[0], second[0]),
                         "a LUT edited on disk must not keep its old table")

    def test_the_fast_path_leaves_non_byte_frames_to_the_exact_sampler(self):
        size, table = core.parse_cube_lut(self.warm)
        frame = ramp_frame().astype(np.float32)
        out = core.apply_cube_lut_to_frame(frame, size, table, self.warm)
        self.assertEqual(out.dtype, np.uint8)

    def test_a_frame_is_not_modified_in_place(self):
        size, table = core.parse_cube_lut(self.warm)
        frame = ramp_frame()
        before = frame.copy()
        core.apply_cube_lut_to_frame(frame, size, table, self.warm)
        self.assertTrue(np.array_equal(frame, before), "the input frame was written to")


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
