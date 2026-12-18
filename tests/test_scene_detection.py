# -*- coding: utf-8 -*-
"""Scene detection: telling a dissolve from a camera pan.

The review's point was that gradual transitions are missed. The trap in fixing it is the opposite
failure: a long tracking shot also produces a run of medium frame differences, and cutting a pan into
pieces silently destroys shots. These tests drive the detector with synthetic difference sequences,
which is exactly the shape its input has, so the discrimination is proved rather than assumed.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_plugins as plugins  # noqa: E402

STEP = 1.0 / 6.0


def seq(values, step=STEP):
    return [(i * step, v) for i, v in enumerate(values)]


class GradualTransitionTests(unittest.TestCase):
    def test_a_dissolve_is_one_cut_in_the_middle_of_it(self):
        diffs = seq([0.01] * 5 + [0.11] * 8 + [0.01] * 5)
        cuts = plugins.detect_gradual_transition_times(diffs, 0.0, 20.0)
        self.assertEqual(len(cuts), 1, cuts)
        # The run covers samples 5..12, i.e. 0.83s to 2.0s; the middle is about 1.3s.
        self.assertAlmostEqual(cuts[0], 1.33, delta=0.2)

    def test_a_camera_pan_is_not_a_transition(self):
        """Calm at both ends is not enough: a pan is long, and length is what separates them."""
        diffs = seq([0.01] * 3 + [0.15] * 40 + [0.01] * 3)
        self.assertEqual(plugins.detect_gradual_transition_times(diffs, 0.0, 20.0), [])

    def test_a_whip_pan_is_not_a_transition(self):
        diffs = seq([0.01] * 3 + [0.30] * 14 + [0.01] * 3)
        self.assertEqual(plugins.detect_gradual_transition_times(diffs, 0.0, 20.0), [])

    def test_a_fade_out_and_back_is_two_transitions(self):
        diffs = seq([0.01] * 4 + [0.09] * 6 + [0.005] * 3 + [0.09] * 6 + [0.01] * 4)
        cuts = plugins.detect_gradual_transition_times(diffs, 0.0, 20.0)
        self.assertEqual(len(cuts), 2, cuts)

    def test_two_dissolves_are_two_cuts(self):
        diffs = seq([0.01] * 4 + [0.12] * 7 + [0.01] * 6 + [0.12] * 7 + [0.01] * 4)
        cuts = plugins.detect_gradual_transition_times(diffs, 0.0, 20.0)
        self.assertEqual(len(cuts), 2, cuts)

    def test_noise_is_not_a_transition(self):
        diffs = seq([0.01, 0.07, 0.06, 0.01] * 3)
        self.assertEqual(plugins.detect_gradual_transition_times(diffs, 0.0, 20.0), [])

    def test_a_transition_too_close_to_the_clip_edges_is_dropped(self):
        diffs = seq([0.11] * 6 + [0.01] * 20)
        self.assertEqual(plugins.detect_gradual_transition_times(diffs, 0.0, 20.0, min_scene=0.8), [])

    def test_an_empty_or_tiny_sequence_is_safe(self):
        self.assertEqual(plugins.detect_gradual_transition_times([], 0.0, 10.0), [])
        self.assertEqual(plugins.detect_gradual_transition_times(seq([0.11, 0.12]), 0.0, 10.0), [])


class MergeTests(unittest.TestCase):
    def test_a_dissolve_on_top_of_a_cut_is_counted_once(self):
        merged = plugins.merge_cut_candidates([2.0], [2.05], min_scene=0.8)
        self.assertEqual(merged, [2.0])

    def test_separate_cuts_are_kept_in_order(self):
        merged = plugins.merge_cut_candidates([5.0, 1.0], [3.0], min_scene=0.8)
        self.assertEqual(merged, [1.0, 3.0, 5.0])

    def test_an_empty_side_changes_nothing(self):
        self.assertEqual(plugins.merge_cut_candidates([], [4.0]), [4.0])
        self.assertEqual(plugins.merge_cut_candidates([4.0], []), [4.0])


if __name__ == "__main__":
    unittest.main()
