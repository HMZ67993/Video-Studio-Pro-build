# -*- coding: utf-8 -*-
"""Platform export presets: the table, the arithmetic, and the dialog that applies them."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QComboBox  # noqa: E402

import video_studio as vs  # noqa: E402
import video_studio_core as core  # noqa: E402
import video_studio_entitlements as entitlements  # noqa: E402
import video_studio_social as social  # noqa: E402
from unittest import mock

from conftest import pro_snapshot_patch  # noqa: E402


class PresetTableTests(unittest.TestCase):
    def test_every_preset_uses_a_resolution_the_exporter_knows(self):
        """A label the exporter does not know falls back to 1080p without saying so."""
        for item in social.presets():
            self.assertIn(item.resolution_label, core.RESOLUTION_PRESETS, item.key)

    def test_every_preset_has_a_quality_the_encoder_knows(self):
        import video_studio_ffmpeg as ff
        for item in social.presets():
            self.assertIn(item.quality, ff.QUALITY_CRF, item.key)
            self.assertIn(str(item.fps), ("24", "30", "60"), item.key)

    def test_vertical_platforms_are_vertical(self):
        for key in ("shorts", "reels", "tiktok"):
            self.assertEqual(social.preset(key).aspect, "9:16", key)
            self.assertIsNotNone(social.preset(key).max_duration_s, key)
        for key in ("youtube_1080", "youtube_4k", "facebook", "product_ad"):
            self.assertEqual(social.preset(key).aspect, "16:9", key)

    def test_the_size_estimate_is_arithmetic_not_a_guess(self):
        p = social.preset("youtube_1080")
        # 60 s at 8 Mbit/s video + 128 kbit/s audio = 487.68 Mbit = 60.96 MB
        self.assertAlmostEqual(p.expected_size_mb(60), (8.0 + 0.128) * 60 / 8.0, delta=0.05)
        self.assertEqual(p.expected_size_mb(0), 0.0)
        self.assertEqual(p.expected_size_mb(-5), 0.0)

    def test_human_size_switches_to_gigabytes(self):
        self.assertEqual(social.human_size(46.2), "46 MB")
        self.assertEqual(social.human_size(2048), "2.0 GB")

    def test_over_length_and_aspect_mismatch(self):
        reels = social.preset("reels")
        self.assertFalse(reels.over_length(90))
        self.assertTrue(reels.over_length(91))
        self.assertFalse(social.preset("youtube_1080").over_length(7200))
        self.assertTrue(social.aspect_mismatch("16:9", reels))
        self.assertFalse(social.aspect_mismatch("9:16", reels))

    def test_an_unknown_key_is_none_not_a_default(self):
        """Silently falling back would export the wrong shape for a typo."""
        self.assertIsNone(social.preset(""))
        self.assertIsNone(social.preset("instagram_reels"))


class ExportDialogPresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        # The presets are a Pro feature; these tests are about the arithmetic and the dialog, so
        # they run as a Pro copy. The free copy's refusal has its own test below.
        patcher = mock.patch.object(entitlements, "plan", lambda: entitlements.PRO)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Pro now means a signed snapshot, not the local plan.
        snapshot = pro_snapshot_patch()
        snapshot.start()
        self.addCleanup(snapshot.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_choosing_a_preset_sets_resolution_fps_and_quality(self):
        dialog = vs.ExportDialog(self.controller)
        combo = dialog.findChild(QComboBox, "ExportPresetCombo")
        self.assertIsNotNone(combo)
        idx = combo.findData("youtube_4k")
        self.assertGreater(idx, 0)
        combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(dialog.cmb_res.currentText(), "4K (2160p)")
        self.assertEqual(dialog.cmb_fps.currentText(), "30")
        self.assertEqual(dialog.cmb_quality.currentData(), "high")
        dialog.close()

    def test_a_free_copy_is_offered_the_presets_and_refused_with_the_reason(self):
        """Shown but locked: choosing one explains, and the dialog stays on Custom."""
        with mock.patch.object(entitlements, "plan", lambda: entitlements.FREE), \
                mock.patch.object(entitlements, "_sdk_feature_decision", return_value=None):
            # No signed snapshot: the free copy's state, whatever the local plan says.
            dialog = vs.ExportDialog(self.controller)
            combo = dialog.findChild(QComboBox, "ExportPresetCombo")
            self.assertGreater(combo.count(), 1, "a free copy must still see the presets")
            with mock.patch.object(vs.locks.QMessageBox, "information") as told:
                combo.setCurrentIndex(combo.findData("youtube_4k"))
                self.app.processEvents()
            self.assertTrue(told.called, "choosing a locked preset must explain, not do nothing")
            self.assertEqual(combo.currentIndex(), 0, "the dialog must fall back to Custom")
            self.assertEqual(dialog.cmb_res.currentText(), "1080p (Full HD)")
            dialog.close()

    def test_the_hint_warns_about_a_vertical_platform_on_a_wide_project(self):
        self.controller.settings.data["lang"] = "en"
        self.controller.project.aspect_ratio = "16:9"
        dialog = vs.ExportDialog(self.controller)
        combo = dialog.findChild(QComboBox, "ExportPresetCombo")
        combo.setCurrentIndex(combo.findData("reels"))
        self.app.processEvents()
        hint = dialog.lbl_preset_hint.text()
        self.assertIn("9:16", hint)
        self.assertIn("16:9", hint)
        dialog.close()

    def test_the_hint_states_that_the_size_is_an_estimate(self):
        self.controller.settings.data["lang"] = "en"
        dialog = vs.ExportDialog(self.controller)
        combo = dialog.findChild(QComboBox, "ExportPresetCombo")
        combo.setCurrentIndex(combo.findData("youtube_1080"))
        self.app.processEvents()
        hint = dialog.lbl_preset_hint.text().lower()
        self.assertIn("estimate", hint)
        self.assertIn("mb", hint)
        dialog.close()

    def test_custom_leaves_the_settings_alone(self):
        dialog = vs.ExportDialog(self.controller)
        combo = dialog.findChild(QComboBox, "ExportPresetCombo")
        combo.setCurrentIndex(combo.findData("youtube_4k"))
        self.app.processEvents()
        combo.setCurrentIndex(0)  # Custom
        self.app.processEvents()
        self.assertEqual(dialog.lbl_preset_hint.text(), "")
        dialog.close()


if __name__ == "__main__":
    unittest.main()
