# -*- coding: utf-8 -*-
"""Regression tests for the preview/export performance paths.

These cover the three changes that made preview usable: the project content signature used
instead of re-serialising the whole project per frame, the reader-pool frame cache, and the
"plain clip" fast path in process_frame_effects (which returns a None alpha marker).
"""
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core_module  # noqa: E402
from video_studio_core import (  # noqa: E402
    Keyframe, TimelineClip, VideoStudioProject, process_frame_effects, _VideoReaderPool, close_reader_pool,
    parse_cube_lut,
)


def _png(path: Path, color=(30, 60, 90)) -> str:
    import cv2
    img = np.zeros((90, 160, 3), np.uint8)
    img[:] = color
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return str(path)


class SignatureTests(unittest.TestCase):
    def test_signature_is_stable_and_changes_with_edits(self):
        p = VideoStudioProject()
        clip = TimelineClip(name="a", clip_type="video", timeline_start=0.0, duration=4.0)
        p.tracks[0].clips.append(clip)
        sig = p.content_signature()
        self.assertEqual(sig, p.content_signature(), "signature must be stable when nothing changed")
        clip.scale = 140.0
        self.assertNotEqual(sig, p.content_signature(), "a transform edit must invalidate the signature")
        sig = p.content_signature()
        # Text styling only affects text clips (it is ignored on video clips by the renderer,
        # so the signature deliberately ignores it there too).
        text_clip = TimelineClip(clip_type="text", timeline_start=0.0, duration=2.0)
        p.tracks[1].clips.append(text_clip)
        self.assertNotEqual(sig, p.content_signature(), "adding a text clip must invalidate the signature")
        sig = p.content_signature()
        text_clip.text_style.text = "caption"
        self.assertNotEqual(sig, p.content_signature(), "a text edit must invalidate the signature")
        sig = p.content_signature()
        text_clip.text_style.font_size = 96
        self.assertNotEqual(sig, p.content_signature(), "a font size edit must invalidate the signature")

    def test_signature_tracks_hidden_tracks_and_keyframes(self):
        p = VideoStudioProject()
        clip = TimelineClip(clip_type="video", timeline_start=0.0, duration=3.0)
        p.tracks[0].clips.append(clip)
        sig = p.content_signature()
        p.tracks[0].hidden = True
        self.assertNotEqual(sig, p.content_signature())
        p.tracks[0].hidden = False
        sig = p.content_signature()
        clip.keyframes["scale"] = [Keyframe(0.0, 100.0), Keyframe(2.0, 150.0)]
        self.assertNotEqual(sig, p.content_signature())


class FastPathTests(unittest.TestCase):
    def test_plain_clip_returns_none_alpha_and_the_same_pixels(self):
        frame = np.full((40, 60, 3), 70, np.uint8)
        clip = TimelineClip(clip_type="video")
        img, alpha = process_frame_effects(frame, clip)
        self.assertIsNone(alpha, "a clip with no effects must report an opaque layer")
        self.assertTrue(np.array_equal(img, frame))

    def test_any_effect_disables_the_fast_path(self):
        frame = np.full((40, 60, 3), 70, np.uint8)
        cases = []
        c = TimelineClip(clip_type="video"); c.flip_h = True; cases.append(c)
        c = TimelineClip(clip_type="video"); c.crop_left = 0.1; cases.append(c)
        c = TimelineClip(clip_type="video"); c.color.saturation = 40; cases.append(c)
        c = TimelineClip(clip_type="video"); c.visual_effect = "invert"; cases.append(c)
        c = TimelineClip(clip_type="video"); c.chroma.enabled = True; cases.append(c)
        c = TimelineClip(clip_type="video"); c.mask.shape = "circle"; cases.append(c)
        c = TimelineClip(clip_type="video"); c.opacity = 50.0; cases.append(c)
        c = TimelineClip(clip_type="video"); c.keyframes["color.brightness"] = [Keyframe(0.0, 0.0), Keyframe(1.0, 40.0)]; cases.append(c)
        for clip in cases:
            img, alpha = process_frame_effects(frame, clip)
            self.assertIsNotNone(alpha, f"effect {clip} must produce a real alpha layer")

    def test_opaque_layer_replaces_canvas_in_composite(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = VideoStudioProject(aspect_ratio="16:9")
            path = _png(Path(tmp) / "solid.png", (10, 200, 30))
            clip = TimelineClip(clip_type="image", source_path=path, timeline_start=0.0, duration=5.0)
            p.tracks[0].clips.append(clip)
            frame = p.render_composite_frame(1.0, preview_scale=0.1)
            b, g, r = frame[frame.shape[0] // 2, frame.shape[1] // 2]
            self.assertGreater(int(g), 150, "the plain layer must be visible (fast path copy)")
            self.assertLess(int(r), 60)
            close_reader_pool()


class ReaderPoolCacheTests(unittest.TestCase):
    def test_repeated_reads_hit_the_cache_and_return_independent_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _png(Path(tmp) / "still.png")
            pool = _VideoReaderPool()
            first = pool.read(path, 0.0)
            self.assertIsNotNone(first)
            cached = pool.frames.get((path, 0))
            self.assertIsNotNone(cached, "the decoded frame must be cached")
            second = pool.read(path, 0.0)
            self.assertIsNotNone(second)
            self.assertIsNot(second, cached, "a cache hit must not hand out the cached buffer itself")
            second[:] = 255
            self.assertFalse(np.array_equal(pool.frames[(path, 0)], second), "mutating a returned frame must not corrupt the cache")
            pool.close()
            self.assertEqual(len(pool.frames), 0)

    def test_cache_is_disabled_when_flag_is_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _png(Path(tmp) / "still2.png")
            pool = _VideoReaderPool()
            pool.cache_enabled = False
            self.assertIsNotNone(pool.read(path, 0.0))
            self.assertEqual(len(pool.frames), 0, "export mode must not pay for a cache copy per frame")
            pool.close()


def _cube_file(path: Path, size: int = 9) -> Path:
    lines = [f"LUT_3D_SIZE {size}"]
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lines.append(f"{r / (size - 1):.6f} {g / (size - 1):.6f} {b / (size - 1):.6f}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


class LutCacheTests(unittest.TestCase):
    """A .cube file used to be re-read and re-parsed on every rendered frame."""

    def test_the_same_lut_is_parsed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _cube_file(Path(tmp) / "grade.cube")
            first = parse_cube_lut(str(path))
            second = parse_cube_lut(str(path))
            self.assertIsNotNone(first)
            self.assertIs(first, second, "the parsed table must come from the cache, not a second parse")

    def test_an_edited_lut_is_read_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _cube_file(Path(tmp) / "grade.cube")
            first = parse_cube_lut(str(path))
            _cube_file(path, size=17)          # different size -> different file length
            second = parse_cube_lut(str(path))
            self.assertIsNot(first, second, "an edited LUT must not be served from the cache")
            self.assertEqual(second[0], 17)

    def test_a_missing_lut_is_none_and_does_not_raise(self):
        self.assertIsNone(parse_cube_lut("/nonexistent/none.cube"))


class ExportTimingTests(unittest.TestCase):
    """Composition time and encoding time are now recorded separately, so they can be improved."""

    def test_composition_time_is_accumulated_per_frame(self):
        """Driven by a fake clock, not by wall time.

        A stubbed render returns in microseconds, and Windows' timer can report a 0.0 delta for all
        three frames, so `> 0.0` failed there while saying nothing about accumulation. A clock that
        advances a fixed step per reading makes the arithmetic the assertion: three frames of 0.125
        must add up to 0.375, which is only true if every frame is counted separately.
        """
        project = VideoStudioProject()
        project.render_composite_frame = lambda *a, **k: np.zeros((48, 64, 3), dtype=np.uint8)
        project.last_export_info = {"frames": 0}
        project._compose_seconds = 0.0
        readings = iter(index * 0.125 for index in range(32))

        class FixedStepClock:
            @staticmethod
            def monotonic():
                return next(readings)

        with mock.patch.object(core_module, "time", FixedStepClock):
            for idx in range(3):
                project._frame_for_export(idx, 30, 1.0, 64, 48)
        self.assertEqual(project.last_export_info["frames"], 3)
        self.assertAlmostEqual(project._compose_seconds, 0.375, places=9)

    def test_export_project_records_both_timings_even_when_it_fails(self):
        project = VideoStudioProject()          # empty timeline: refuses, and must still report timings
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "out.mp4")
            self.assertFalse(project.export_project(output_path=out))
            info = project.last_export_info
            self.assertEqual(info["error"], "empty_timeline")
            self.assertIn("compose_seconds", info)
            self.assertIn("total_seconds", info)


if __name__ == "__main__":
    unittest.main()
