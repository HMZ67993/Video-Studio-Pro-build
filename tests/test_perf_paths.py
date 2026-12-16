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

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from video_studio_core import (  # noqa: E402
    Keyframe, TimelineClip, VideoStudioProject, process_frame_effects, _VideoReaderPool, close_reader_pool,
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


if __name__ == "__main__":
    unittest.main()
