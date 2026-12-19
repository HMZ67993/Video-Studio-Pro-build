# -*- coding: utf-8 -*-
"""Where the AI plugins put their output on the timeline.

Every plugin that analyses a clip gets its answers in source seconds and has to say which timeline
second that is. The picture is drawn by reading `speed_source_offset`, the integral of the speed
curve, so the mapping back has to be the same integral inverted. It used to be a division by one
speed, which is only right for a clip that never changes speed: beat markers, scene cuts and silence
spans all landed on the wrong second of any clip with a curve.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_ffmpeg as ffmpeg_mod  # noqa: E402
import video_studio_plugins as plugins  # noqa: E402


class PluginTimingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / "clip.mp4"
        self.source.write_bytes(b"\x00" * 64)

    def tearDown(self):
        self.tmp.cleanup()

    def make_clip(self, **kwargs):
        clip = core.TimelineClip(clip_type="video", name="c", source_path=str(self.source),
                                 duration=5.0, source_in=0.0, source_out=5.0,
                                 timeline_start=3.0)
        for key, value in kwargs.items():
            setattr(clip, key, value)
        return clip

    def beats(self, clip, beat_times, **kwargs):
        """Run the beat plugin with the decoder and the detector stubbed out."""
        plugin = plugins.AutoBeatDetectionPlugin()
        info = {"bpm": 120.0, "beats": list(beat_times), "confidence": 0.9}
        with mock.patch.object(ffmpeg_mod, "decode_pcm_mono", lambda *a, **k: np.zeros(44100, dtype=np.float32)), \
                mock.patch.object(plugins, "detect_beats", lambda x, rate, cancel=None: info):
            return plugin.analyze(clip, {"ffmpeg": "ffmpeg"}, progress=None, cancel=None)

    def cuts(self, clip, source_times):
        plugin = plugins.AutoSceneSplitPlugin()
        with mock.patch.object(plugins, "detect_scene_cuts",
                               lambda path, start, length, progress=None, cancel=None: list(source_times)):
            return plugin.analyze(clip, {"ffmpeg": "ffmpeg"}, progress=None, cancel=None)


class BeatTimingTests(PluginTimingBase):
    def test_beats_on_a_constant_speed_clip_land_where_the_speed_puts_them(self):
        clip = self.make_clip(speed=2.0, speed_curve="constant")
        result = self.beats(clip, [0.5, 1.0, 1.5])
        # 2x: a beat half a source second in is a quarter of a timeline second in.
        for got, source_t in zip(result["beats"], (0.5, 1.0, 1.5)):
            self.assertAlmostEqual(got, 3.0 + source_t / 2.0, places=4)

    def test_beats_on_a_montage_curve_follow_the_integral(self):
        clip = self.make_clip(speed=1.0, speed_curve="montage")
        result = self.beats(clip, [0.5, 1.0, 2.0])
        for got, source_t in zip(result["beats"], (0.5, 1.0, 2.0)):
            expected = 3.0 + core.source_offset_to_timeline(clip, source_t)
            self.assertAlmostEqual(got, expected, places=4)
        # The shortcut this replaced was a division by the clip speed, which for a curve is a
        # different answer: if the two ever agree the test is not looking at a curve any more.
        shortcut = 3.0 + 2.0 / max(0.05, clip.speed)
        self.assertNotAlmostEqual(result["beats"][-1], shortcut, places=3)


class SceneTimingTests(PluginTimingBase):
    def test_scene_cuts_on_a_variable_speed_clip_follow_the_integral(self):
        clip = self.make_clip(speed=1.0, speed_curve="hero", source_in=0.5, source_out=5.5)
        result = self.cuts(clip, [1.0, 2.5, 4.0])
        for got, source_t in zip(result["cuts"], (1.0, 2.5, 4.0)):
            expected = 3.0 + core.source_offset_to_timeline(clip, source_t - clip.source_in)
            self.assertAlmostEqual(got, expected, places=4)


class CaptionTimingTests(PluginTimingBase):
    def test_whisper_captions_on_a_variable_speed_clip_follow_the_integral(self):
        project = core.VideoStudioProject()
        clip = self.make_clip(speed=1.0, speed_curve="montage", source_in=0.5, source_out=5.5)
        project.add_clip_to_track(project.tracks[0].id, clip)
        segments = [{"start": 0.0, "end": 1.0, "text": "first line"},
                    {"start": 1.0, "end": 2.5, "text": "second line"}]
        plugins.captions_to_timeline(project, clip, segments)
        track = next(t for t in project.tracks if t.name == "AI Subtitles")
        # Whisper's seconds are seconds into the decoded audio, which began at source_in.
        for made, seg in zip(track.clips, segments):
            # The segment starts seg["start"] seconds into the decoded audio, which began at
            # source_in, so the source offset to invert is that same seg["start"].
            expected = 3.0 + core.source_offset_to_timeline(clip, seg["start"])
            self.assertAlmostEqual(made.timeline_start, round(expected, 3), delta=0.01)


class AgreementTests(PluginTimingBase):
    def test_every_mapping_inverts_the_position_the_renderer_reads(self):
        """The renderer reads source_in + integral(t); the plugins must map that back to t."""
        clip = self.make_clip(speed=1.0, speed_curve="hero", source_in=0.5, source_out=5.5)
        for local_t in (0.0, 0.5, 1.25, 2.5, 4.0, 5.0):
            shown_source = clip.source_in + core.speed_source_offset(clip, local_t)
            mapped = plugins._src_to_timeline(clip, shown_source)
            self.assertAlmostEqual(mapped, clip.timeline_start + local_t, delta=0.02,
                                   msg=f"a cut at timeline {local_t} would be placed at {mapped}")

    def test_the_duplicate_mapping_is_gone(self):
        self.assertFalse(hasattr(plugins.BaseAIPlugin, "_src_to_timeline"),
                         "a per-plugin mapping is how the two drifted apart")
        self.assertFalse(hasattr(plugins, "_source_offset_to_timeline"))


if __name__ == "__main__":
    unittest.main()
