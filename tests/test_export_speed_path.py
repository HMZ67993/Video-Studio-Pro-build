# -*- coding: utf-8 -*-
"""The export fast path, and the honest report when the GPU is asked for and not used.

A 12-minute 1080p export took about 40 minutes on a real machine. Most of the compose time for a
plain project was spent allocating a canvas and copying the only frame on screen into it, so a
project with one plain full-frame clip now hands that frame to the encoder untouched. These tests
pin the shortcut and, just as important, pin the cases where it must not be taken.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


def source_clip(tmp: Path) -> Path:
    """A real 1080p file, because the reader pool decodes real files."""
    path = tmp / "src.mp4"
    if not path.exists():
        import subprocess

        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=size=1920x1080:rate=30:duration=3", "-c:v", "libx264",
                        "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def project_with(path: Path):
    project = core.VideoStudioProject()
    track = project.add_track("video", "V")
    clip = core.TimelineClip(name="s", clip_type="video", timeline_start=0.0, duration=3.0,
                             source_path=str(path))
    track.clips.append(clip)
    return project, clip


class FastPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = source_clip(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_single_plain_clip_reaches_the_encoder_untouched(self):
        project, clip = project_with(self.src)
        frame = project.render_composite_frame(1.0, preview_scale=1.0)
        raw = project._read_clip_source_frame(clip, 1.0, 1920, 1080)
        self.assertEqual(frame.shape, raw.shape)
        self.assertTrue(np.array_equal(frame, raw),
                        "with nothing else on screen the decoded frame is the finished picture")

    def test_a_text_layer_takes_the_normal_path(self):
        project, clip = project_with(self.src)
        track = project.add_track("text", "T")
        track.clips.append(core.TimelineClip(name="t", clip_type="text", timeline_start=0.0,
                                             duration=3.0,
                                             text_style=core.TextStyleSettings(text="hello", font_size=60)))
        frame = project.render_composite_frame(1.0, preview_scale=1.0)
        raw = project._read_clip_source_frame(clip, 1.0, 1920, 1080)
        self.assertFalse(np.array_equal(frame, raw), "the text has to be composited on top")

    def test_an_effect_takes_the_normal_path(self):
        project, clip = project_with(self.src)
        clip.color.brightness = 40.0
        frame = project.render_composite_frame(1.0, preview_scale=1.0)
        raw = project._read_clip_source_frame(clip, 1.0, 1920, 1080)
        self.assertFalse(np.array_equal(frame, raw), "a graded clip is not the decoded frame")

    def test_a_keyframed_position_takes_the_normal_path(self):
        project, clip = project_with(self.src)
        clip.pos_x = 120.0
        frame = project.render_composite_frame(1.0, preview_scale=1.0)
        raw = project._read_clip_source_frame(clip, 1.0, 1920, 1080)
        self.assertFalse(np.array_equal(frame, raw), "a moved clip must be composited")

    @unittest.skipUnless(FFMPEG, "ffmpeg is needed to prove an export")
    def test_the_shortcut_still_writes_the_requested_size(self):
        project, _clip = project_with(self.src)
        out = Path(self.tmp.name) / "720.mp4"
        self.assertTrue(project.export_project(str(out), "720p (HD)", 30, quality="balanced",
                                               ffmpeg_path=FFMPEG), project.last_export_info)
        import cv2

        cap = cv2.VideoCapture(str(out))
        try:
            self.assertEqual((int(cap.get(3)), int(cap.get(4))), (1280, 720))
        finally:
            cap.release()

    @unittest.skipUnless(FFMPEG, "ffmpeg is needed to prove an export")
    def test_a_gpu_request_without_nvenc_is_reported_not_hidden(self):
        project, _clip = project_with(self.src)
        out = Path(self.tmp.name) / "gpu.mp4"
        self.assertTrue(project.export_project(str(out), "720p (HD)", 30, quality="balanced",
                                               use_gpu=True, ffmpeg_path=FFMPEG),
                        project.last_export_info)
        info = project.last_export_info
        if info.get("encoder") == "h264_nvenc":
            self.skipTest("this machine really has NVENC, so there is no fallback to report")
        self.assertTrue(info.get("gpu_requested"))
        self.assertTrue(info.get("gpu_fallback"),
                        "asking for the GPU and silently using the CPU is what made a slow export unreadable")
        self.assertEqual(info.get("encoder"), "libx264")


if __name__ == "__main__":
    unittest.main()
