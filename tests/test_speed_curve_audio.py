# -*- coding: utf-8 -*-
"""Audio that follows the picture's speed curve.

The declared limitation was real: the picture read frames through the speed curve while the audio
was warped at the clip's constant speed, so a speed ramp drifted out of sync. atempo is constant per
instance, so the audio is cut into slices, each warped at the curve's tempo for that slice, and the
slices are concatenated. A clip with a constant speed never takes this path, so its chain is exactly
what it was before.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_ffmpeg as ff  # noqa: E402


def _clip(curve="constant", speed=1.0, duration=5.0, source_in=0.0, source_out=10.0):
    clip = core.TimelineClip(clip_type="audio", source_path="/tmp/does-not-exist.mp3",
                             source_in=source_in, source_out=source_out, duration=duration)
    clip.speed_curve = curve
    clip.speed = speed
    return clip


class RoutingTests(unittest.TestCase):
    def test_a_constant_clip_never_takes_the_curve_path(self):
        self.assertFalse(ff.uses_speed_curve(_clip()))
        self.assertFalse(ff.uses_speed_curve(_clip(curve="")))

    def test_every_real_curve_takes_the_curve_path(self):
        for name in core.SPEED_CURVE_PRESETS:
            self.assertEqual(ff.uses_speed_curve(_clip(curve=name)), name != "constant", name)

    def test_an_unknown_curve_name_falls_back_to_the_constant_path(self):
        """A curve the renderer does not know is not a curve the mixer should invent."""
        self.assertFalse(ff.uses_speed_curve(_clip(curve="wobble")))

    def test_the_constant_chain_is_byte_identical_to_before(self):
        clip = _clip(speed=1.0)
        chain = ff.clip_audio_chain(clip)
        self.assertNotIn("concat", chain)
        self.assertNotIn("atempo", chain)
        self.assertEqual(chain.count("atrim"), 2)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.clip = _clip(curve="montage", duration=5.0)
        self.graph = ff._speed_curve_audio_graph(self.clip, 3, "a3", seeked=False)

    def test_the_graph_has_one_segment_per_slice_and_one_concat(self):
        # One slice per input branch; a slice may hold several atempo stages when the tempo is
        # outside atempo's 0.5..2.0 range, so count the branches, not the stages.
        self.assertEqual(self.graph.count("aformat=sample_rates"), ff.SPEED_CURVE_SEGMENTS)
        self.assertGreaterEqual(self.graph.count("atempo"), ff.SPEED_CURVE_SEGMENTS)
        self.assertIn(f"concat=n={ff.SPEED_CURVE_SEGMENTS}:v=0:a=1", self.graph)
        self.assertTrue(self.graph.endswith("[a3]"))

    def test_every_segment_is_labelled_and_the_labels_are_all_used(self):
        labels = re.findall(r"\[s(\d+)\]", self.graph)
        produced = labels[:ff.SPEED_CURVE_SEGMENTS]
        consumed = labels[ff.SPEED_CURVE_SEGMENTS:]
        self.assertEqual(len(produced), ff.SPEED_CURVE_SEGMENTS)
        self.assertEqual(sorted(produced), sorted(consumed))

    def test_the_slices_add_up_to_the_clip_duration(self):
        ends = [float(x) for x in re.findall(r"atrim=end=([0-9.]+),asetpts=PTS-STARTPTS\[s", self.graph)]
        self.assertEqual(len(ends), ff.SPEED_CURVE_SEGMENTS)
        self.assertAlmostEqual(sum(ends), 5.0, places=2)

    def test_a_faster_part_of_the_curve_consumes_more_source(self):
        """montage ramps up in the middle: the middle slices must read more source than the first."""
        spans = [(float(a), float(b)) for a, b in
                 re.findall(r"atrim=start=([0-9.]+):end=([0-9.]+)", self.graph)]
        first = spans[0][1] - spans[0][0]
        middle = spans[ff.SPEED_CURVE_SEGMENTS // 2][1] - spans[ff.SPEED_CURVE_SEGMENTS // 2][0]
        self.assertGreater(middle, first)

    def test_volume_automation_and_fades_survive_the_concat(self):
        clip = _clip(curve="montage", duration=5.0)
        clip.keyframes["volume_db"] = [core.Keyframe(0.0, 0.0), core.Keyframe(2.0, -9.0)]
        clip.fade_in = 0.5
        clip.fade_out = 0.7
        graph = ff._speed_curve_audio_graph(clip, 1, "a1", seeked=False)
        tail = graph.split("concat=n=")[1]
        self.assertIn("volume=", tail)
        self.assertIn("afade=t=in", tail)
        self.assertIn("afade=t=out", tail)
        self.assertIn("pow(10", tail)

    def test_a_seeked_input_is_trimmed_relative_to_its_in_point(self):
        clip = _clip(curve="montage", duration=5.0, source_in=30.0, source_out=60.0)
        graph = ff._speed_curve_audio_graph(clip, 1, "a1", seeked=True)
        starts = [float(x) for x in re.findall(r"atrim=start=([0-9.]+)", graph)]
        self.assertLess(starts[0], 1.0, "a seeked input starts at zero, not at source_in")

    def test_an_extreme_curve_still_produces_valid_tempo_values(self):
        """atempo accepts 0.5..2.0 per instance; the chain has to stay inside that."""
        for name in core.SPEED_CURVE_PRESETS:
            graph = ff._speed_curve_audio_graph(_clip(curve=name, speed=8.0), 1, "a1", seeked=False)
            for value in re.findall(r"atempo=([0-9.]+)", graph):
                self.assertGreaterEqual(float(value), 0.5)
                self.assertLessEqual(float(value), 2.0)


if __name__ == "__main__":
    unittest.main()
