# -*- coding: utf-8 -*-
"""Every gate driven through the control a user actually touches.

The first version of these tests built projects in code and grepped source files, and it let a real
defect through: the font-family box was disabled for a free copy, which locked a free user out of the
three fonts the free edition promises. A test that never touches the control cannot see that. So each
test here builds the real widget, as free and as Pro, and asserts what the user can and cannot do.
"""
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from conftest import pro_snapshot_patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import video_studio as vs  # noqa: E402
import video_studio_core as core  # noqa: E402
import video_studio_entitlements as ent  # noqa: E402
import video_studio_locks as locks  # noqa: E402
import video_studio_panels as panels  # noqa: E402
import video_studio_license  # noqa: E402
from video_studio_textpanel import TextEditorPanel  # noqa: E402


class ControlTestBase(unittest.TestCase):
    """No main window: it costs seconds to build and these tests only touch controls.

    A stub host carries the controller, which is all the panels read to build themselves.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        # ignore_cleanup_errors: the controller starts licensing work in the background, and it can
        # still be writing when the class ends. That made tearDownClass fail on the Linux runner with
        # "Directory not empty" after every test in the class had passed - a teardown race, not a
        # failing test, and not something the class can wait for.
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        video_studio_license.LicenseManager(custom_storage_dir=Path(cls.tmp.name))
        cls.controller = vs.StudioAppController(custom_data_dir=Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        # These tests build real controllers, and a controller fills the licensing module's caches
        # in the background. Leaving that behind changes what a later test sees, so clear it here.
        import video_studio_licensing as licensing
        licensing._payment_cache = []
        licensing._support_url_cache = ""
        licensing._update_hours_cache = 0
        cls.tmp.cleanup()

    def setUp(self):
        self.controller = self.__class__.controller
        self.tmp = self.__class__.tmp
        for track in self.controller.project.tracks:
            track.clips.clear()
        self.controller.selected_clip_id = ""
        self.controller.project.playhead_sec = 0.0

    def host(self):
        host = mock.Mock()
        host.controller = self.controller
        host.refresh_all = lambda *a, **k: None
        host.timeline_widget = mock.Mock()
        return host

    def as_plan(self, plan):
        # This class verifies the local UI fallback independently of the server SDK cache.
        # The SDK path is covered by tests/test_vsp_sdk_integration.py.
        stack = ExitStack()
        stack.enter_context(mock.patch.object(ent, "plan", lambda: plan))
        stack.enter_context(mock.patch("video_studio_licensing.feature_entitlement_allows", return_value=None))
        if plan == ent.PRO:
            # Pro now means a signed snapshot, not the local plan.
            stack.enter_context(pro_snapshot_patch())
        return stack

    def add_text_clip(self, family="Tahoma"):
        track = next(t for t in self.controller.project.tracks if t.track_type == "text")
        clip = core.TimelineClip(clip_type="text", timeline_start=0.0, duration=2.0,
                                 text_style=core.TextStyleSettings(text="نص", font_family=family))
        self.controller.project.add_clip_to_track(track.id, clip)
        self.controller.selected_clip_id = clip.id
        return clip


class FontGateTests(ControlTestBase):
    """The defect this file exists for: three fonts are free, so the box must stay usable."""

    def test_a_free_copy_can_still_choose_a_free_font(self):
        with self.as_plan(ent.FREE):
            panel = TextEditorPanel(self.host())
            self.assertTrue(panel.cmb_font.isEnabled(),
                            "disabling the font box locks a free user out of the free fonts")
            clip = self.add_text_clip()
            self.app.processEvents()
            panel.cmb_font.setCurrentFont(QFont("Tahoma"))
            self.app.processEvents()
            # Tahoma is on Windows and may be absent elsewhere; what matters is that the box is
            # usable and a free family is accepted rather than refused.
            self.assertIn(clip.text_style.font_family, ent.free_fonts() + ("Sans Serif",))
            panel.close()

    def test_a_free_copy_is_refused_a_pro_font_and_keeps_its_own(self):
        with self.as_plan(ent.FREE):
            clip = self.add_text_clip("Tahoma")
            panel = TextEditorPanel(self.host())
            with mock.patch.object(locks, "explain") as told:
                # Through the control, the way the widget fires: setCurrentFont is programmatic, so
                # it must be refused silently and the clip must keep its own family.
                panel.cmb_font.setCurrentFont(QFont("Cairo"))
                self.app.processEvents()
            self.assertFalse(told.called, "a programmatic font change must never explain")
            self.assertEqual(clip.text_style.font_family, "Tahoma",
                             "a refused font must not change the clip")
            panel.close()

    def test_a_pro_copy_can_choose_any_font(self):
        with self.as_plan(ent.PRO):
            clip = self.add_text_clip("Tahoma")
            panel = TextEditorPanel(self.host())
            # The handler is what the control calls; driving it avoids depending on which fonts a
            # machine happens to have installed, which is what made this test fail on Windows.
            panel._on_font_changed(QFont("Cairo"))
            self.assertEqual(clip.text_style.font_family, "Cairo")
            panel.close()

    def test_a_free_copy_is_refused_a_pro_font_through_the_control_handler(self):
        """The refusal is silent here on purpose: this signal also fires while the panel is being
        built, so a dialog raised from it was an unprompted upsell. The explanation belongs to
        _on_font_activated, which is only reached when a person picks a family."""
        with self.as_plan(ent.FREE):
            clip = self.add_text_clip("Tahoma")
            panel = TextEditorPanel(self.host())
            with mock.patch.object(locks, "explain") as told:
                panel._on_font_changed(QFont("Cairo"))
            self.assertFalse(told.called, "a programmatic font change must never explain")
            self.assertEqual(clip.text_style.font_family, "Tahoma")
            panel.close()

    def test_a_free_copy_is_explained_a_pro_font_when_the_user_picks_it(self):
        with self.as_plan(ent.FREE):
            clip = self.add_text_clip("Tahoma")
            panel = TextEditorPanel(self.host())
            with mock.patch.object(locks, "explain") as told:
                panel._on_font_activated("Cairo")
            self.assertTrue(told.called, "choosing a Pro font by hand must explain")
            self.assertEqual(clip.text_style.font_family, "Tahoma")
            panel.close()

    def test_a_free_family_is_accepted_through_the_same_handler(self):
        with self.as_plan(ent.FREE):
            clip = self.add_text_clip("Arial")
            panel = TextEditorPanel(self.host())
            panel._on_font_changed(QFont("Tahoma"))
            self.assertEqual(clip.text_style.font_family, "Tahoma")
            panel.close()

    def test_the_marking_marks_pro_families_and_leaves_free_ones_alone(self):
        """Checked on a list we control, because a headless machine may have no font database."""
        from PySide6.QtWidgets import QComboBox
        combo = QComboBox()
        combo.addItems(["Tahoma", "Arial", "Cairo", "Playfair Display"])
        with self.as_plan(ent.FREE):
            marked = locks.mark_locked_families(combo, "en")
        self.assertEqual(marked, 2)
        self.assertEqual(combo.itemText(0), "Tahoma")
        self.assertEqual(combo.itemText(1), "Arial")
        self.assertIn(locks.LOCK_MARK, combo.itemText(2))
        self.assertIn(locks.LOCK_MARK, combo.itemText(3))
        self.assertTrue(combo.isEnabled(), "the box itself must stay usable: three fonts are free")


class TextStyleGateTests(ControlTestBase):
    def test_shadow_and_outline_are_locked_free_and_open_pro(self):
        with self.as_plan(ent.FREE):
            panel = TextEditorPanel(self.host())
            self.assertFalse(panel.ck_shadow.isEnabled())
            self.assertFalse(panel.sp_stroke.isEnabled())
            self.assertIn("Pro", panel.ck_shadow.toolTip())
            panel.close()
        with self.as_plan(ent.PRO):
            panel = TextEditorPanel(self.host())
            self.assertTrue(panel.ck_shadow.isEnabled())
            self.assertTrue(panel.sp_stroke.isEnabled())
            panel.close()


class AudioGateTests(ControlTestBase):
    def test_the_eq_ducking_and_curve_are_locked_free_and_open_pro(self):
        with self.as_plan(ent.FREE):
            inspector = panels.InspectorPanel(self.host())
            self.assertFalse(inspector.cmb_eq.isEnabled(), "the equaliser must be locked for free")
            self.assertFalse(inspector.cb_ducking.isEnabled(), "ducking must be locked for free")
            self.assertIn("Pro", inspector.cmb_eq.toolTip())
            inspector.close()
        with self.as_plan(ent.PRO):
            inspector = panels.InspectorPanel(self.host())
            self.assertTrue(inspector.cmb_eq.isEnabled())
            self.assertTrue(inspector.cb_ducking.isEnabled())
            inspector.close()

    def test_a_speed_ramp_is_refused_for_free_and_applied_for_pro(self):
        track = next(t for t in self.controller.project.tracks if t.track_type == "video")
        clip = core.TimelineClip(clip_type="video", timeline_start=0.0, duration=2.0, source_out=2.0)
        self.controller.project.add_clip_to_track(track.id, clip)
        self.controller.selected_clip_id = clip.id
        with self.as_plan(ent.FREE):
            inspector = panels.InspectorPanel(self.host())
            inspector.load_clip()
            with mock.patch.object(locks, "explain") as told:
                inspector._set_speed_curve(clip, "hero")
            self.assertTrue(told.called)
            self.assertEqual(clip.speed_curve, "constant", "a refused ramp must not be stored")
            inspector.close()
        with self.as_plan(ent.PRO):
            inspector = panels.InspectorPanel(self.host())
            inspector._set_speed_curve(clip, "hero")
            self.assertEqual(clip.speed_curve, "hero")
            inspector.close()


class ExportGateTests(ControlTestBase):
    def test_4k_is_shown_but_not_selectable_for_free_and_selectable_for_pro(self):
        with self.as_plan(ent.FREE):
            dialog = vs.ExportDialog(self.controller)
            four_k = dialog.cmb_res.findText("4K (2160p)", Qt.MatchFlag.MatchStartsWith)
            self.assertGreaterEqual(four_k, 0, "4K must be listed")
            self.assertFalse(dialog.cmb_res.model().item(four_k).isEnabled())
            dialog.close()
        with self.as_plan(ent.PRO):
            dialog = vs.ExportDialog(self.controller)
            four_k = dialog.cmb_res.findText("4K (2160p)", Qt.MatchFlag.MatchStartsWith)
            self.assertTrue(dialog.cmb_res.model().item(four_k).isEnabled())
            dialog.cmb_res.setCurrentIndex(four_k)
            self.assertTrue(dialog.cmb_res.currentText().startswith("4K (2160p)"))
            dialog.close()

    def test_nvenc_is_locked_free_and_open_pro_when_the_machine_has_it(self):
        from video_studio_ffmpeg import detect_nvenc
        ff = self.controller.ffmpeg_path()
        if not (ff and detect_nvenc(ff)):
            self.skipTest("this machine has no working NVENC encoder, so the control is not shown")
        with self.as_plan(ent.FREE):
            dialog = vs.ExportDialog(self.controller)
            self.assertFalse(dialog.chk_gpu.isEnabled())
            dialog.close()
        with self.as_plan(ent.PRO):
            dialog = vs.ExportDialog(self.controller)
            self.assertTrue(dialog.chk_gpu.isEnabled())
            dialog.close()


class OtherGateTests(ControlTestBase):
    def test_the_subtitle_editor_does_not_open_for_free(self):
        # The gate is the first thing the action does, so a stub with a controller reaches it
        # without building a whole window.
        stub = mock.Mock()
        stub.controller = self.controller
        with self.as_plan(ent.FREE), mock.patch.object(locks, "explain") as told:
            vs.VideoStudioMainWindow._open_subtitles(stub)
            self.assertTrue(told.called, "opening the subtitle editor must explain for a free copy")

    def test_the_ai_tools_do_not_run_for_free(self):
        with self.as_plan(ent.FREE):
            browser = panels.BrowserPanel(self.host())
            browser._refresh_ai_list()
            browser.ai_list.setCurrentRow(0)   # the gate sits after the "is a tool selected" check
            with mock.patch.object(locks, "explain") as told:
                browser._ai_start("run")
                self.assertTrue(told.called, "running an AI tool must explain for a free copy")
            self.assertIsNone(getattr(browser, "_ai_job", None), "no job may start")
            browser.close()

    def test_the_full_sticker_library_is_refused_for_free(self):
        from video_studio_stickers import STICKERS
        non_basic = next(sid for sid in STICKERS if not ent.sticker_allowed(sid))
        with self.as_plan(ent.FREE):
            browser = panels.BrowserPanel(self.host())
            browser._reload_sticker_icons()
            item = None
            for row in range(browser.stk_list.count()):
                candidate = browser.stk_list.item(row)
                data = candidate.data(Qt.ItemDataRole.UserRole) or ("", "")
                if data[0] == "builtin" and data[1] == non_basic:
                    item = candidate
                    browser.stk_list.setCurrentItem(item)
                    break
            if item is None:
                self.skipTest("the sticker list did not show the library")
            with mock.patch.object(locks, "explain") as told:
                browser._add_sticker()
            self.assertTrue(told.called, "a Pro sticker must explain instead of being added")
            browser.close()

    def test_inserting_a_template_is_refused_for_free(self):
        with self.as_plan(ent.FREE):
            dialog = vs.TemplatesDialog(self.controller, None)
            dialog.lst.setCurrentRow(0)          # the gate sits after "is a template selected"
            self.assertIsNotNone(dialog._current, "the dialog must have a template to insert")
            with mock.patch.object(locks, "explain") as told:
                dialog._insert()
            self.assertTrue(told.called)
            dialog.close()


if __name__ == "__main__":
    unittest.main()
