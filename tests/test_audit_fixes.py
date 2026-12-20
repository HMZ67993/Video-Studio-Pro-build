# -*- coding: utf-8 -*-
"""The defects a deeper audit found under the finished work.

Each test here pins a failure that had a visible consequence: a speed ramp that ran backwards, audio
that lost its place in the mix, a preview that kept stale sound, a runtime update that could delete
the only good copy, a version that disagreed with itself, a filter that broke on an apostrophe.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_ffmpeg as ffmpeg_mod  # noqa: E402
import video_studio_plugins as plugins  # noqa: E402


def make_clip(**kwargs):
    clip = core.TimelineClip(clip_type="video", name="c", source_path="/tmp/x.mp4",
                             duration=5.0, source_in=0.0, source_out=5.0)
    for key, value in kwargs.items():
        setattr(clip, key, value)
    return clip


class SpeedIntegralTests(unittest.TestCase):
    """The picture reads the integral of the curve, not the curve's value times the time."""

    def test_the_source_position_never_runs_backwards(self):
        clip = make_clip(speed_curve="montage")
        previous = -1.0
        for step in range(0, 51):
            offset = core.speed_source_offset(clip, step / 10.0)
            self.assertGreaterEqual(offset, previous - 1e-9, "a ramp must not move the source backwards")
            previous = offset

    def test_the_offset_is_the_integral_not_the_product(self):
        # Enough source that the curve is not scaled down to fit: this test is about the integral,
        # not about the fit. (tests/test_duration_and_speed_curve.py owns the fit.)
        clip = make_clip(speed_curve="montage", source_out=30.0)
        # Midpoint sampling of the same curve, done here independently.
        duration, steps = 5.0, 320
        total = 0.0
        for i in range(steps):
            mid = (i + 0.5) * (duration / steps)
            total += core.evaluate_speed_curve("montage", mid / duration, 1.0) * (duration / steps)
        self.assertAlmostEqual(core.speed_source_offset(clip, duration), total, delta=0.05)

    def test_the_renderer_and_the_caption_mapper_agree(self):
        """They disagreed by construction: one multiplied, the other integrated."""
        clip = make_clip(speed_curve="hero")
        for source_offset in (0.5, 1.0, 2.5, 4.0):
            timeline = plugins._src_to_timeline(clip, clip.source_in + source_offset) - clip.timeline_start
            back = core.speed_source_offset(clip, timeline)
            self.assertAlmostEqual(back, source_offset, delta=0.05)

    def test_a_constant_clip_is_unchanged(self):
        clip = make_clip(speed=2.0, speed_curve="constant")
        self.assertAlmostEqual(core.speed_source_offset(clip, 2.0), 4.0, places=6)


class CurveAudioChainTests(unittest.TestCase):
    """A curve clip's audio keeps its reverse, its EQ and its place in the mix."""

    def _graph(self, **kwargs):
        clip = make_clip(**kwargs)
        return ffmpeg_mod._speed_curve_audio_graph(clip, 0, "out", seeked=False)

    def _tail(self, **kwargs):
        return ffmpeg_mod._post_speed_chain(make_clip(**kwargs), 5.0)

    def test_a_curve_clip_keeps_its_position_in_the_mix(self):
        graph = self._graph(speed_curve="montage", timeline_start=3.5)
        self.assertIn("adelay=3500|3500", graph)

    def test_a_curve_clip_keeps_its_equaliser(self):
        graph = self._graph(speed_curve="montage", eq_preset="voice")
        self.assertIn("equalizer=", graph)

    def test_a_reversed_curve_clip_is_reversed_once_before_the_warp(self):
        graph = self._graph(speed_curve="montage", reverse=True)
        self.assertEqual(graph.count("areverse"), 1, "reversing each slice would reverse the slices' order too")
        self.assertIn("asplit=", graph)

    def test_a_reversed_constant_clip_still_reverses(self):
        chain = ffmpeg_mod.clip_audio_chain(make_clip(reverse=True))
        self.assertIn("areverse", chain)

    def test_curve_and_pitch_are_both_applied(self):
        tail = self._tail(speed_curve="montage", pitch_semitones=4.0)
        self.assertIn("asetrate=", tail)

    def test_curve_with_fades_and_volume_automation(self):
        clip = make_clip(speed_curve="montage", fade_in=0.5, fade_out=0.5)
        clip.keyframes["volume_db"] = [core.Keyframe(time_offset=0.0, value=0.0),
                                       core.Keyframe(time_offset=4.0, value=-12.0)]
        tail = ffmpeg_mod._post_speed_chain(clip, 5.0)
        self.assertIn("afade=t=in", tail)
        self.assertIn("afade=t=out", tail)
        self.assertIn("volume='pow(10,", tail)
        self.assertIn("adelay=", tail)

    def test_the_slices_add_up_to_the_clip_length(self):
        graph = self._graph(speed_curve="jump_cut")
        lengths = [float(part.split("atrim=end=")[1].split(",")[0].split("[")[0])
                   for part in graph.split(";") if "atrim=end=" in part]
        self.assertAlmostEqual(sum(lengths), 5.0, delta=0.05, msg="the mixed audio must last the clip's length")


class AudioSignatureTests(unittest.TestCase):
    def test_changing_only_the_ramp_rebuilds_the_preview(self):
        import video_studio_audio as audio
        project = core.VideoStudioProject(name="p", aspect_ratio="16:9", fps=30)
        clip = make_clip(speed_curve="montage")
        next(t for t in project.tracks if t.track_type == "video").clips.append(clip)
        before = audio.audio_signature(project)
        clip.speed_curve = "hero"
        self.assertNotEqual(audio.audio_signature(project), before,
                            "a preview that does not notice the ramp keeps stale sound")


class RuntimeSwapTests(unittest.TestCase):
    """The update must never delete the last good tree before the new one is validated."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _tree(self, name, marker):
        path = self.root / name
        path.mkdir(parents=True)
        (path / ".hmz_ai_runtime_ready").write_text(marker, encoding="utf-8")
        return path

    def test_a_validated_tree_replaces_the_old_one(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        source = self._tree("staged", "new")
        runtime.swap_runtime_tree(source, target)
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "new")
        self.assertFalse((self.root / "live.old").exists())
        self.assertFalse((self.root / "live.incoming").exists())

    def test_an_incomplete_tree_leaves_the_good_one_alone(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        staged = self.root / "staged"
        staged.mkdir()
        with self.assertRaises(RuntimeError):
            runtime.swap_runtime_tree(staged, target)
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "old",
                         "a failed update must not touch the working runtime")
        self.assertFalse((self.root / "live.incoming").exists())

    def test_the_expected_path_is_never_left_empty_by_a_failed_copy(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        with self.assertRaises(Exception):
            runtime.swap_runtime_tree(self.root / "does-not-exist", target)
        self.assertTrue((target / ".hmz_ai_runtime_ready").is_file())

    def _failing_os(self, runtime, fail_on):
        """A shim for the module's os whose replace() fails on the call number `fail_on`."""
        real_os = runtime.os
        calls = {"n": 0}

        class Shim:
            def __getattr__(self, name):
                return getattr(real_os, name)

            @staticmethod
            def replace(src, dst):
                calls["n"] += 1
                if calls["n"] == fail_on:
                    raise OSError(f"simulated failure on replace #{fail_on}")
                return real_os.replace(src, dst)

        return Shim()

    def test_a_failure_moving_the_live_tree_away_leaves_it_in_place(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        source = self._tree("staged", "new")
        with mock.patch.object(runtime, "os", self._failing_os(runtime, 1)):
            with self.assertRaises(OSError):
                runtime.swap_runtime_tree(source, target)
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "old")
        self.assertFalse((self.root / "live.incoming").exists(), "the failed staging copy must not be left behind")

    def test_a_failure_moving_the_new_tree_in_puts_the_old_one_back(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        source = self._tree("staged", "new")
        with mock.patch.object(runtime, "os", self._failing_os(runtime, 2)):
            with self.assertRaises(OSError):
                runtime.swap_runtime_tree(source, target)
        self.assertTrue(target.is_dir(), "the expected path must never be left empty")
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "old",
                         "the tree that was working before the failed swap must be back")

    def test_an_update_killed_between_its_renames_is_recovered(self):
        """An app closed mid-update leaves .old and no live tree; the next run must put it back."""
        import video_studio_ai_runtime as runtime
        orphan = self._tree("live.old", "old")
        source = self._tree("staged", "new")
        target = self.root / "live"
        runtime.swap_runtime_tree(source, target)
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "new")
        self.assertFalse(orphan.exists())

    def test_a_leftover_old_tree_from_an_earlier_update_is_cleared(self):
        import video_studio_ai_runtime as runtime
        target = self._tree("live", "old")
        stale = self._tree("live.old", "stale")
        source = self._tree("staged", "new")
        runtime.swap_runtime_tree(source, target)
        self.assertEqual((target / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "new")
        self.assertFalse(stale.exists())


class VersionTests(unittest.TestCase):
    def test_the_installer_takes_the_version_from_the_application(self):
        import importlib
        sys.path.insert(0, str(ROOT / "tools"))
        writer = importlib.import_module("write_version_iss")
        from video_studio_i18n import APP_VERSION
        self.assertEqual(writer.app_version(), APP_VERSION)
        writer.main()
        iss = (ROOT / "build" / "version.iss").read_text(encoding="utf-8")
        self.assertIn(f'#define MyAppVersion "{APP_VERSION}"', iss)

    def test_the_installer_no_longer_hardcodes_a_version(self):
        text = (ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("build\\version.iss", text)
        self.assertNotIn('#define MyAppVersion "1.1.0"', text)


    def test_the_msix_default_reads_the_file_that_holds_the_version(self):
        """video_studio.py imports APP_VERSION; only video_studio_i18n.py defines it."""
        text = (ROOT / "msix" / "build_msix.ps1").read_text(encoding="utf-8")
        self.assertIn('"video_studio_i18n.py"', text)
        self.assertNotIn('"video_studio.py")', text)
        source = (ROOT / "video_studio_i18n.py").read_text(encoding="utf-8")
        self.assertIsNotNone(re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', source, re.MULTILINE))


class DistributionDescriptionTests(unittest.TestCase):
    def test_the_manifest_does_not_describe_a_onefile_build(self):
        text = (ROOT / "msix" / "AppxManifest.xml").read_text(encoding="utf-8")
        self.assertNotIn("onefile", text)
        self.assertIn("standalone folder build", text)
        # an XML comment may not contain a double hyphen
        self.assertNotIn("--standalone", text)


class LutPathTests(unittest.TestCase):
    def test_an_apostrophe_in_the_path_is_escaped(self):
        escaped = core._escape_filter_path("/home/a/bob's luts/grade.cube")
        self.assertIn(r"\'", escaped)
        self.assertNotIn("''", escaped)

    def test_windows_separators_and_colons_are_escaped(self):
        escaped = core._escape_filter_path("C:\\Users\\me\\a.cube")
        self.assertNotIn("\\", escaped.replace("\\:", ""))
        self.assertIn("\\:", escaped)

    def test_filter_structure_characters_are_escaped(self):
        escaped = core._escape_filter_path("/x/[a];b,c.cube")
        for char in ("\\[", "\\]", "\\;", "\\,"):
            self.assertIn(char, escaped)


class DocumentedLimitsTests(unittest.TestCase):
    def test_the_guide_no_longer_says_audio_ignores_the_ramp(self):
        guide = (ROOT / "video_studio_guide_more.py").read_text(encoding="utf-8")
        self.assertNotIn("speed-ramp curves affect the picture only", guide)
        self.assertNotIn("منحنيات السرعة (Speed Ramp) تؤثر على الصورة فقط", guide)
        self.assertIn("the audio follows the curve too", guide)

    def test_the_readme_says_the_same(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("منحنيات السرعة (Speed Ramp) تؤثر على الصورة فقط", readme)
        self.assertIn("منحنيات السرعة (Speed Ramp) تؤثر على الصورة والصوت معاً", readme)
