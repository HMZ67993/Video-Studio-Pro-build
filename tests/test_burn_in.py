# -*- coding: utf-8 -*-
"""Burn-in: the subtitles reach the exported frames, and by which route.

There is no ffmpeg text or subtitle filter in this app. Export pipes raw frames into ffmpeg, and
each frame is composited in Python - so a subtitle is burned in because it is a text clip in the
frame, not because a filter draws it. That is worth a test in both directions: the cues must appear
in the frames, and the encoder command must NOT also draw text, or every subtitle would be burned
twice. A real encode is still unproven here; what is proved is the frames the encoder receives.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_subtitles as sub  # noqa: E402


class BurnInTests(unittest.TestCase):
    def _project_with_cue(self):
        project = core.VideoStudioProject(aspect_ratio="16:9")
        clips = sub.subtitle_clips(project, "ترجمة عربية للاختبار", "An English subtitle line", 2.0, 2.0)
        track = next(t for t in project.tracks if t.track_type == "text")
        for clip in clips:
            track.clips.append(clip)
        return project

    def test_the_export_frame_path_is_the_compositor(self):
        project = self._project_with_cue()
        frame = project._frame_for_export(int(3.0 * 30), 30, 1.0, 1920, 1080)
        self.assertEqual(frame.shape, (1080, 1920, 3))
        self.assertEqual(frame.dtype, np.uint8)

    def test_the_cue_is_in_the_frames_inside_its_time_range_and_absent_outside(self):
        project = self._project_with_cue()
        inside = project._frame_for_export(int(3.0 * 30), 30, 1.0, 1920, 1080)
        outside = project._frame_for_export(int(0.5 * 30), 30, 1.0, 1920, 1080)
        inside_ink = int((inside.max(axis=2) > 40).sum())
        outside_ink = int((outside.max(axis=2) > 40).sum())
        self.assertGreater(inside_ink, 500, "the cue must be burned into the frame")
        self.assertEqual(outside_ink, 0, "and must not appear before it starts")

    def test_the_burned_text_sits_in_the_lower_part_of_the_frame(self):
        project = self._project_with_cue()
        frame = project._frame_for_export(int(3.0 * 30), 30, 1.0, 1920, 1080)
        ys, _xs = np.nonzero(frame.max(axis=2) > 40)
        self.assertGreater(ys.min() / frame.shape[0], 0.55)

    def test_both_languages_reach_the_frame(self):
        project = self._project_with_cue()
        frame = project._frame_for_export(int(3.0 * 30), 30, 1.0, 1920, 1080)
        mask = frame.max(axis=2) > 40
        _ys, xs = np.nonzero(mask)
        middle = (xs.min() + xs.max()) / 2
        self.assertGreater(int((xs < middle).sum()), 200, "English on the left")
        self.assertGreater(int((xs >= middle).sum()), 200, "Arabic on the right")

    def test_the_encoder_command_does_not_draw_text_itself(self):
        """A subtitle filter here would burn every cue a second time."""
        import inspect
        source = inspect.getsource(core.VideoStudioProject._export_with_ffmpeg)
        for forbidden in ("subtitles=", "ass=", "drawtext"):
            self.assertNotIn(forbidden, source,
                             "the frames already contain the text; a filter would duplicate it")
        self.assertIn("rawvideo", source)
        self.assertIn("_frame_for_export", source)


if __name__ == "__main__":
    unittest.main()
