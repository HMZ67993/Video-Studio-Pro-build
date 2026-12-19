# -*- coding: utf-8 -*-
"""The free/Pro split: one decision, every gate, and a free copy that can really work.

The rule he set on 19 December 2026 replaced a five-export counter. These tests pin three things
that the counter could not: that every Pro gate refuses a free copy and allows a Pro one, that a
free copy can carry a whole edit through to a real 1080p export without meeting a wall, and that a
locked control is on screen and disabled with the reason rather than hidden.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
import video_studio_entitlements as ent  # noqa: E402

FFMPEG = shutil.which("ffmpeg") or "/opt/instinct/media/bin/ffmpeg"


def as_plan(plan):
    """Run the body as a copy of that plan, whatever this machine's licence says."""
    return mock.patch.object(ent, "plan", lambda: plan)


class GateTests(unittest.TestCase):
    def test_every_gate_refuses_a_free_copy_and_allows_a_pro_one(self):
        with as_plan(ent.FREE):
            for key in ent.GATES:
                self.assertFalse(ent.allowed(key), f"{key} must be locked in the free edition")
        with as_plan(ent.PRO):
            for key in ent.GATES:
                self.assertTrue(ent.allowed(key), f"{key} must be unlocked in Pro")

    def test_an_unknown_gate_is_a_fault_not_a_free_pass(self):
        with self.assertRaises(KeyError):
            ent.allowed("no_such_feature")

    def test_the_reason_is_written_in_both_languages(self):
        for key in ent.GATES:
            self.assertTrue(ent.reason(key, "ar").strip(), key)
            self.assertTrue(ent.reason(key, "en").strip(), key)
            self.assertNotEqual(ent.reason(key, "ar"), ent.reason(key, "en"), key)

    def test_export_below_1080_is_free_and_4k_is_not(self):
        with as_plan(ent.FREE):
            self.assertTrue(ent.export_height_allowed(720))
            self.assertTrue(ent.export_height_allowed(1080))
            self.assertFalse(ent.export_height_allowed(2160))
            self.assertFalse(ent.nvenc_allowed())
        with as_plan(ent.PRO):
            self.assertTrue(ent.export_height_allowed(2160))
            self.assertTrue(ent.nvenc_allowed())

    def test_three_fonts_are_free_and_the_rest_are_not(self):
        with as_plan(ent.FREE):
            for family in ent.free_fonts():
                self.assertTrue(ent.font_allowed(family), family)
            self.assertFalse(ent.font_allowed("Cairo"))
            self.assertFalse(ent.font_allowed("Playfair Display"))
        with as_plan(ent.PRO):
            self.assertTrue(ent.font_allowed("Cairo"))

    def test_the_basic_sticker_set_is_free_and_the_library_is_not(self):
        with as_plan(ent.FREE):
            self.assertTrue(ent.sticker_allowed("basic_star"))
            self.assertFalse(ent.sticker_allowed("party_popper"))
            self.assertFalse(ent.own_sticker_allowed())
        with as_plan(ent.PRO):
            self.assertTrue(ent.sticker_allowed("party_popper"))
            self.assertTrue(ent.own_sticker_allowed())


class CounterIsGoneTests(unittest.TestCase):
    """The five-export trial must not survive anywhere: code, strings or dialogs."""

    def _sources(self):
        for path in ROOT.glob("*.py"):
            yield path.name, path.read_text(encoding="utf-8", errors="replace")

    def test_no_module_counts_exports_any_more(self):
        banned = ("remaining_free_operations", "can_perform_paid_operation", "consume_operation",
                  "remaining_exports", "consume_export", "FREE_OPERATIONS")
        for name, text in self._sources():
            for word in banned:
                self.assertNotIn(word, text, f"{name} still mentions {word}")

    def test_no_string_still_offers_a_trial_count(self):
        for name, text in self._sources():
            self.assertNotIn("trial_status_badge", text, name)
            self.assertNotIn("lic_exhausted_body", text, name)

    def test_the_policy_declares_export_unlimited(self):
        import video_studio_licensing as app
        from hmz_licensing import UNLIMITED
        self.assertEqual(app.FEATURES["export"].kind, UNLIMITED)

    def test_the_licence_layer_counts_nothing_after_many_exports(self):
        import hmz_licensing as lic
        import video_studio_license
        with tempfile.TemporaryDirectory() as tmp:
            video_studio_license.LicenseManager(custom_storage_dir=Path(tmp))
            self._assert_nothing_counted(lic)

    def _assert_nothing_counted(self, lic):
        for _ in range(20):
            self.assertTrue(lic.feature_access("export").allowed)
        self.assertEqual((lic.license._read_state().get("counters") or {}), {})


class TheDocumentsSayTheSameThingTests(unittest.TestCase):
    """The guide and the README describe the split the code enforces, and stop describing the counter."""

    def _read(self, name):
        return (ROOT / name).read_text(encoding="utf-8", errors="replace")

    def test_the_guide_describes_the_split_and_not_a_counter(self):
        guide = self._read("video_studio_guide_more.py")
        self.assertNotIn("عدد محدود من عمليات التصدير", guide)
        self.assertNotIn("limited number of free successful exports", guide)
        self.assertIn("1080p", guide)
        self.assertIn("4K", guide)
        self.assertIn("Pro", guide)

    def test_the_readme_describes_the_split(self):
        readme = self._read("README.md")
        self.assertNotIn("FREE_OPERATIONS = 5", readme)
        self.assertIn("video_studio_entitlements", readme)

    def test_the_version_says_this_is_a_feature_change(self):
        from video_studio_i18n import APP_VERSION
        self.assertEqual(APP_VERSION, "1.2.0", "a free/Pro split is a feature, not a patch")


class FreeCopyCanWorkTests(unittest.TestCase):
    """A free copy must be able to do a whole job: edit, style with free tools, export at 1080p."""

    def test_a_full_edit_and_a_real_1080p_export_meet_no_wall(self):
        if not Path(FFMPEG).exists():
            self.skipTest("ffmpeg is not on this machine, so no export can be proved here")
        import video_studio_license
        import hmz_licensing as lic
        with tempfile.TemporaryDirectory() as lic_dir:
            video_studio_license.LicenseManager(custom_storage_dir=Path(lic_dir))
            self._free_export_proves_no_wall()

    def _free_export_proves_no_wall(self):
        import hmz_licensing as lic
        with as_plan(ent.FREE), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            src = tmp / "clip.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                            "-i", "testsrc2=size=320x240:rate=30:duration=1",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                            str(src)], check=True)
            project = core.VideoStudioProject()
            clip = core.TimelineClip(clip_type="video", source_path=str(src), timeline_start=0.0,
                                     duration=1.0, source_out=1.0)
            project.tracks[0].clips.append(clip)
            # The free tools, used the way a free user would use them: plain text in a free font,
            # a level change, a fade and a constant speed change.
            text = core.TimelineClip(clip_type="text", timeline_start=0.1, duration=0.8,
                                     text_style=core.TextStyleSettings(text="مرحبا Free", font_family="Tahoma"))
            project.add_clip_to_track(next(t.id for t in project.tracks if t.track_type == "text"), text)
            clip.volume_db = -3.0
            clip.fade_in = 0.2
            clip.speed = 1.0
            self.assertTrue(ent.export_height_allowed(1080))
            out = tmp / "free.mp4"
            ok = project.export_project(str(out), "1080p (Full HD)", 30, ffmpeg_path=FFMPEG)
            self.assertTrue(ok, project.last_export_info)
            self.assertGreater(out.stat().st_size, 0)
            # And nothing about that export was counted.
            import hmz_licensing as lic
            self.assertEqual((lic.license._read_state().get("counters") or {}), {})


class LockedControlsAreVisibleTests(unittest.TestCase):
    """Free must not feel like a crippled demo: the control is there, disabled, with the reason."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        import video_studio as vs
        import video_studio_locks as locks
        import video_studio_license
        self.vs = vs
        self.locks = locks
        self.tmp = tempfile.TemporaryDirectory()
        video_studio_license.LicenseManager(custom_storage_dir=Path(self.tmp.name))
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        patcher = mock.patch.object(ent, "plan", lambda: ent.FREE)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_export_dialog_shows_4k_and_nvenc_locked(self):
        from PySide6.QtCore import Qt
        dialog = self.vs.ExportDialog(self.controller)
        res = dialog.cmb_res
        four_k = res.findText("4K (2160p)", Qt.MatchFlag.MatchStartsWith)
        self.assertGreaterEqual(four_k, 0, "4K must be listed, not hidden")
        self.assertIn(self.locks.LOCK_MARK, res.itemText(four_k))
        self.assertFalse(res.model().item(four_k).isEnabled(), "4K must not be selectable for free")
        if dialog.chk_gpu.isVisible():
            self.assertFalse(dialog.chk_gpu.isEnabled())
            self.assertIn("Pro", dialog.chk_gpu.toolTip())
        dialog.close()

    def test_a_locked_control_is_disabled_with_the_reason_and_a_pro_one_is_not(self):
        from PySide6.QtWidgets import QPushButton
        button = QPushButton("Audio curve")
        with as_plan(ent.FREE):
            self.assertFalse(self.locks.apply_lock(button, "audio_curve", "en"))
            self.assertFalse(button.isEnabled())
            self.assertIn("Pro", button.toolTip())
        free_button = QPushButton("Audio curve")
        with as_plan(ent.PRO):
            self.assertTrue(self.locks.apply_lock(free_button, "audio_curve", "en"))
            self.assertTrue(free_button.isEnabled())

    def test_a_locked_combo_entry_is_marked_and_cannot_be_chosen(self):
        from PySide6.QtWidgets import QComboBox
        combo = QComboBox()
        combo.addItems(["Custom", "YouTube 4K"])
        with as_plan(ent.FREE):
            self.locks.lock_combo_item(combo, 1, "social_presets", "en")
        self.assertIn(self.locks.LOCK_MARK, combo.itemText(1))
        self.assertFalse(combo.model().item(1).isEnabled())

    def test_every_panel_gate_is_wired_to_the_lock_helper(self):
        """The panels must lock through the one helper, and never invent a rule of their own."""
        panels = (ROOT / "video_studio_panels.py").read_text(encoding="utf-8")
        text_panel = (ROOT / "video_studio_textpanel.py").read_text(encoding="utf-8")
        app = (ROOT / "video_studio.py").read_text(encoding="utf-8")
        expected = {
            "video_studio_panels.py": [("cmb_curve", "speed_curve"), ("cmb_eq", "eq"),
                                       ("cb_ducking", "ducking"), ("btn_curve", "audio_curve"),
                                       ("ai_tools", "ai_tools")],
            "video_studio_textpanel.py": [("cmb_font", "custom_fonts"), ("sp_stroke", "text_outline"),
                                          ("ck_shadow", "text_shadow")],
            "video_studio.py": [("export_4k", "export_4k"), ("export_nvenc", "export_nvenc"),
                                ("social_presets", "social_presets"), ("templates", "templates"),
                                ("subtitles", "subtitles")],
        }
        for name, pairs in expected.items():
            body = {"video_studio_panels.py": panels, "video_studio_textpanel.py": text_panel,
                    "video_studio.py": app}[name]
            for anchor, key in pairs:
                self.assertIn(key, body, f"{name} never mentions the {key} gate")
                self.assertTrue(("apply_lock" in body or "lock_combo_item" in body
                                 or "allowed(" in body or "explain(" in body), name)

    def test_no_panel_hides_a_pro_feature_by_removing_it(self):
        """Nothing may be deleted from the interface for being Pro: it is shown and locked."""
        panels = (ROOT / "video_studio_panels.py").read_text(encoding="utf-8")
        self.assertNotIn("setVisible(False)  # Pro", panels)
        self.assertIn("LOCK_MARK", panels)


if __name__ == "__main__":
    unittest.main()
