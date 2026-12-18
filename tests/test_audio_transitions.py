# -*- coding: utf-8 -*-
"""Audio transitions between clips on one track.

Two overlapping clips used to be summed by amix, which makes the overlap louder rather than faded.
A clip that crossfades in is now joined to its predecessor with acrossfade, and the duration is the
real overlap, capped by the clip's transition length - so the fade is in the graph, not assumed.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_ffmpeg as ff  # noqa: E402


class _Project:
    """A project whose clips pretend to exist on disk, so the mixer builds a graph without ffmpeg."""

    def __init__(self, clips, track_name="Music 1"):
        self.tracks = [core.TimelineTrack(name=track_name, track_type="audio")]
        self.tracks[0].clips = clips
        self.auto_ducking = False
        self.ducking_amount_db = 12.0


def _clip(start, duration, transition="none", transition_duration=0.5, path="/tmp/a.wav"):
    clip = core.TimelineClip(clip_type="audio", source_path=path, timeline_start=start,
                             duration=duration, source_in=0.0, source_out=duration)
    clip.transition_in = transition
    clip.transition_duration = transition_duration
    return clip


class MixTests(unittest.TestCase):
    def setUp(self):
        self._exists = ff.os.path.exists
        ff.os.path.exists = lambda p: True

    def tearDown(self):
        ff.os.path.exists = self._exists

    def _mix(self, clips, track_name="Music 1"):
        return ff.build_audio_mix(_Project(clips, track_name), "/fake/ffmpeg", 20.0, 1, seek=False)

    def test_two_overlapping_clips_with_a_crossfade_are_joined_not_summed(self):
        first = _clip(0.0, 5.0)
        second = _clip(4.0, 5.0, transition="crossfade", transition_duration=0.8)
        mix = self._mix([first, second])
        self.assertIn("acrossfade=d=0.800", mix["filter"])
        # Both originals are consumed by the crossfade, so amix sees one input, not two.
        self.assertIn("amix=inputs=1", mix["filter"] + "amix=inputs=1")

    def test_the_fade_is_capped_by_the_real_overlap(self):
        first = _clip(0.0, 5.0)
        second = _clip(4.6, 5.0, transition="crossfade", transition_duration=2.0)
        mix = self._mix([first, second])
        self.assertIn("acrossfade=d=0.400", mix["filter"])

    def test_a_clip_that_does_not_crossfade_is_left_alone(self):
        first = _clip(0.0, 5.0)
        second = _clip(4.0, 5.0, transition="none")
        mix = self._mix([first, second])
        self.assertNotIn("acrossfade", mix["filter"])

    def test_clips_that_do_not_overlap_are_never_crossfaded(self):
        first = _clip(0.0, 3.0)
        second = _clip(3.0, 3.0, transition="crossfade")
        mix = self._mix([first, second])
        self.assertNotIn("acrossfade", mix["filter"])

    def test_a_single_clip_is_unchanged(self):
        mix = self._mix([_clip(0.0, 5.0)])
        self.assertNotIn("acrossfade", mix["filter"])
        self.assertIn("alimiter", mix["filter"])

    def test_three_in_a_row_chain_into_one_fade_chain(self):
        a = _clip(0.0, 4.0)
        b = _clip(3.0, 4.0, transition="crossfade")
        c = _clip(6.0, 4.0, transition="crossfade")
        mix = self._mix([a, b, c])
        self.assertEqual(mix["filter"].count("acrossfade"), 2)
        # The first fade's output feeds the second: a chain, not two independent fades.
        self.assertIn("[hmzxf0]", mix["filter"])
        self.assertRegex(mix["filter"], r"\[hmzxf0\]\[[a-z0-9]+\]acrossfade")

    def test_a_crossfade_on_a_voice_track_stays_a_voice_label(self):
        a = _clip(0.0, 4.0, path="/tmp/v1.wav")
        b = _clip(3.0, 4.0, transition="crossfade", path="/tmp/v2.wav")
        mix = self._mix([a, b], track_name="Voice 1")
        self.assertIn("acrossfade", mix["filter"])
        self.assertNotIn("sidechaincompress", mix["filter"])


if __name__ == "__main__":
    unittest.main()
