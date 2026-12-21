# -*- coding: utf-8 -*-
"""Audio templates: a mix recipe for clips the user already has.

Two principles carried over from the video library: named roles rather than fixed content, and
nothing that silently does nothing. An audio template inserts no media, so a role with no clips is
reported, not ignored.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_audio_templates as audio_tpl  # noqa: E402
import video_studio_core as core  # noqa: E402
import video_studio_entitlements as entitlements  # noqa: E402


def _clip(name, clip_type="audio", duration=5.0):
    return core.TimelineClip(name=name, clip_type=clip_type, source_path=f"/tmp/{name}.wav",
                             duration=duration, source_out=duration)


class TemplateTableTests(unittest.TestCase):
    def test_the_templates_are_bilingual_and_distinct(self):
        ids = [t.id for t in audio_tpl.TEMPLATES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 3)
        for item in audio_tpl.TEMPLATES:
            self.assertTrue(item.name_ar and item.name_en, item.id)
            self.assertTrue(item.description_ar and item.description_en, item.id)
            self.assertNotEqual(item.name_ar, item.name_en, item.id)
            self.assertTrue(item.roles(), item.id)

    def test_an_unknown_template_raises_rather_than_doing_nothing(self):
        with self.assertRaises(KeyError):
            audio_tpl.apply_template("no_such_template", core.VideoStudioProject())

    def test_the_voice_role_is_always_at_zero_and_music_is_below_it(self):
        for item in audio_tpl.TEMPLATES:
            if audio_tpl.MUSIC in item.levels:
                self.assertLess(item.levels[audio_tpl.MUSIC], item.levels.get(audio_tpl.VOICE, 0.0), item.id)


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.project = core.VideoStudioProject()
        self.music_track = next(t for t in self.project.tracks if t.track_type == "audio")
        self.music = _clip("bed")
        self.music_track.clips.append(self.music)
        self.voice_track = self.project.add_track("audio", "Voice 1")
        self.voice = _clip("talk")
        self.voice_track.clips.append(self.voice)
        self._eq = mock.patch.object(entitlements, "eq_allowed", return_value=True)
        self._ducking = mock.patch.object(entitlements, "ducking_allowed", return_value=True)
        self._eq.start()
        self._ducking.start()
        self.addCleanup(self._eq.stop)
        self.addCleanup(self._ducking.stop)

    def test_levels_fades_and_ducking_are_applied_to_the_right_roles(self):
        result = audio_tpl.apply_template("voice_over_music", self.project)
        self.assertEqual(self.music.volume_db, -18.0)
        self.assertEqual(self.music.fade_in, 0.8)
        self.assertEqual(self.music.fade_out, 1.2)
        self.assertEqual(self.voice.volume_db, 0.0)
        self.assertEqual(self.voice.eq_preset, "voice")
        self.assertTrue(self.project.auto_ducking)
        self.assertEqual(self.project.ducking_amount_db, 12.0)
        self.assertEqual(result.warnings, [])

    def test_free_template_keeps_levels_but_skips_pro_eq_and_ducking(self):
        with mock.patch.object(entitlements, "eq_allowed", return_value=False), mock.patch.object(
                entitlements, "ducking_allowed", return_value=False):
            result = audio_tpl.apply_template("voice_over_music", self.project)
        self.assertEqual(self.music.volume_db, -18.0)
        self.assertEqual(self.voice.volume_db, 0.0)
        self.assertEqual(self.voice.eq_preset, "flat")
        self.assertFalse(self.project.auto_ducking)
        self.assertTrue(any("EQ" in warning for warning in result.warnings))
        self.assertTrue(any("ducking" in warning.lower() for warning in result.warnings))


    def test_a_role_with_no_clips_is_reported_not_ignored(self):
        self.voice_track.clips.clear()
        result = audio_tpl.apply_template("voice_over_music", self.project)
        self.assertTrue(result.warnings)
        self.assertIn("voice", result.warnings[0].lower())
        # The music is still configured: a partial apply is reported, not rolled back silently.
        self.assertEqual(self.music.volume_db, -18.0)

    def test_a_template_without_music_leaves_music_alone(self):
        result = audio_tpl.apply_template("interview_clean", self.project)
        self.assertEqual(self.music.volume_db, 0.0)
        self.assertFalse(self.project.auto_ducking)
        # Music is not a role of this template, so leaving it alone is correct and not a warning:
        # a warning here would teach the user to ignore warnings.
        self.assertEqual(result.warnings, [])

    def test_explicit_assignments_win_over_track_classification(self):
        other = _clip("second")
        self.music_track.clips.append(other)
        result = audio_tpl.apply_template(
            "voice_over_music", self.project,
            assignments={audio_tpl.MUSIC: [self.music], audio_tpl.VOICE: [self.voice]})
        self.assertEqual(self.music.volume_db, -18.0)
        self.assertEqual(other.volume_db, 0.0, "a clip not assigned to a role must not be touched")
        self.assertTrue(result.changed)

    def test_applying_twice_changes_nothing_the_second_time(self):
        audio_tpl.apply_template("ad_energetic", self.project)
        second = audio_tpl.apply_template("ad_energetic", self.project)
        self.assertFalse([c for c in second.changed if "level" in c])

    def test_the_change_is_undoable(self):
        self.project.push_undo_snapshot()
        audio_tpl.apply_template("voice_over_music", self.project)
        self.assertEqual(self.music.volume_db, -18.0)
        self.project.undo()
        self.assertEqual(next(t for t in self.project.tracks if t.track_type == "audio").clips[0].volume_db, 0.0)


if __name__ == "__main__":
    unittest.main()
