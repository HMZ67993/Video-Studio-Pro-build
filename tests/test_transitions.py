# -*- coding: utf-8 -*-
"""The transitions library: every transition has to arrive.

A still frame hides transition bugs: a wipe that opens almost instantly looks like a wipe in a
screenshot, and a reveal that finishes at the halfway point looks like a reveal. So each transition
is rendered at five points through its duration and checked for three things - it starts hidden, it
gets monotonically more visible, and it is completely there when the transition ends.
"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_timeline as timeline  # noqa: E402

SAMPLES = (0.05, 0.25, 0.5, 0.75, 1.0)


class TransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.source = str(Path(cls.tmp.name) / "white.png")
        Image.new("RGB", (64, 36), (255, 255, 255)).save(cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _project(self, transition: str, duration: float = 2.0, transition_duration: float = 1.0):
        project = core.VideoStudioProject(aspect_ratio="16:9")
        clip = core.TimelineClip(clip_type="video", source_path=self.source,
                                 timeline_start=0.0, duration=duration, source_out=duration)
        clip.transition_in = transition
        clip.transition_duration = transition_duration
        next(t for t in project.tracks if t.track_type == "video").clips.append(clip)
        return project

    def _frame(self, project, t):
        return project.render_composite_frame(t, 0.25)

    def test_every_transition_is_listed_with_a_label(self):
        keys = [key for key, _label in timeline.TRANS_KEYS]
        self.assertIn("none", keys)
        self.assertGreaterEqual(len(keys), 15)

    def test_every_transition_starts_hidden_and_ends_complete(self):
        for key, _label in timeline.TRANS_KEYS:
            if key == "none":
                continue
            project = self._project(key)
            start = float(self._frame(project, 0.02).mean())
            end = float(self._frame(project, 1.0).mean())
            self.assertLess(start, 200.0, f"{key} is almost fully visible at the start")
            self.assertGreater(end, 250.0, f"{key} never reaches the whole picture")

    def test_every_transition_reveals_monotonically(self):
        """A transition that goes backwards mid-way reads as a glitch."""
        for key, _label in timeline.TRANS_KEYS:
            if key == "none":
                continue
            project = self._project(key)
            values = [float(self._frame(project, t).mean()) for t in SAMPLES]
            for earlier, later in zip(values, values[1:]):
                self.assertGreaterEqual(later, earlier - 1.0, f"{key} dips: {values}")

    def test_wipe_up_reveals_from_the_bottom(self):
        frame = self._frame(self._project("wipe_up"), 0.5)
        height = frame.shape[0]
        self.assertGreater(float(frame[int(height * 0.8):].mean()), 200.0, "the bottom should be in")
        self.assertLess(float(frame[: int(height * 0.2)].mean()), 60.0, "the top should still be out")

    def test_wipe_down_reveals_from_the_top(self):
        frame = self._frame(self._project("wipe_down"), 0.5)
        height = frame.shape[0]
        self.assertGreater(float(frame[: int(height * 0.2)].mean()), 200.0)
        self.assertLess(float(frame[int(height * 0.8):].mean()), 60.0)

    def test_circle_reveal_opens_from_the_centre_and_finishes_at_the_corners(self):
        halfway = self._frame(self._project("circle_reveal"), 0.5)
        height, width = halfway.shape[:2]
        centre = float(halfway[height // 2 - 10: height // 2 + 10, width // 2 - 10: width // 2 + 10].mean())
        corner = float(halfway[:10, :10].mean())
        self.assertGreater(centre, 200.0, "the centre opens first")
        self.assertLess(corner, 60.0, "the corners are still closed at halfway")

    def test_blinds_and_checkerboard_do_not_leave_half_the_picture_out(self):
        for key in ("blinds", "checkerboard"):
            project = self._project(key)
            values = [float(self._frame(project, t).mean()) for t in SAMPLES]
            self.assertGreater(values[-1], 250.0, key)
            self.assertGreater(values[3], values[1], key)

    def test_a_transition_shorter_than_a_frame_is_harmless(self):
        project = self._project("crossfade", duration=2.0, transition_duration=0.01)
        self.assertGreater(float(self._frame(project, 0.5).mean()), 250.0)

    def test_no_transition_means_no_change(self):
        project = self._project("none")
        self.assertGreater(float(self._frame(project, 0.05).mean()), 250.0)


if __name__ == "__main__":
    unittest.main()
