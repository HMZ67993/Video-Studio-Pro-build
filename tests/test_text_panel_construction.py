# -*- coding: utf-8 -*-
"""Building the text panel must not open a dialog, and a locked font must keep its real name.

Two defects, both found by running the app on a Linux box whose default UI font is not one of the
three free families:

* Qt fills a QFontComboBox from the font database asynchronously and emits `currentFontChanged`
  when it does. With a default family that is not free, that signal opened a Pro upsell with nobody
  having touched anything: a free user on a Japanese, Korean or Chinese Windows (Yu Gothic UI,
  Malgun Gothic) would get an unprompted Pro dialog every time the editor opened. Unattended it is
  worse than rude: the build self-test builds this panel, so the gate hung instead of failing.
* `mark_locked_families` appends the lock mark to the item text, and QFontComboBox reports the
  current *family* from that text, so the allowlist was being asked about "DejaVu Sans <mark>".
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QFontComboBox, QMessageBox  # noqa: E402

import video_studio_entitlements as ent  # noqa: E402
import video_studio_locks as locks  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv[:1])


class NoDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        # Replace the box the locks module actually calls, rather than the Qt type: PySide6 does not
        # reliably honour an attribute set on the class, and a test that silently fails to record a
        # dialog would pass by not looking.
        self.dialogs = []
        recorder = self

        class Stub:
            StandardButton = QMessageBox.StandardButton

            @staticmethod
            def information(*args, **kwargs):
                recorder.dialogs.append(args[1] if len(args) > 1 else "")
                return QMessageBox.StandardButton.Ok

        self._patch = mock.patch.object(locks, "QMessageBox", Stub)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def _locked_family(self) -> str:
        """A family on this machine that a free copy may not use."""
        for family in QFontDatabase.families():
            if not ent.font_allowed(family):
                return family
        self.skipTest("every font on this machine is free; nothing to lock")

    def test_building_the_panel_opens_no_dialog(self):
        """The construction path, with a default family that is not free, and the event loop run
        so Qt's asynchronous font population actually delivers its signal."""
        from video_studio import StudioAppController
        from video_studio_textpanel import TextEditorPanel

        locked = self._locked_family()
        previous = self.app.font()
        self.app.setFont(QFont(locked))
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                controller = StudioAppController(custom_data_dir=Path(tmp))
                panel = TextEditorPanel(type("Host", (), {"controller": controller,
                                                          "refresh_preview_only": lambda self=None: None})())
                self.app.processEvents()
                panel.load_clip()
                self.app.processEvents()
        finally:
            self.app.setFont(previous)
        self.assertEqual(self.dialogs, [], f"construction raised a dialog: {self.dialogs}")

    def test_choosing_a_locked_family_by_hand_still_explains(self):
        """The upsell has to survive on the path where a person actually picked the family."""
        from video_studio import StudioAppController
        from video_studio_textpanel import TextEditorPanel

        locked = self._locked_family()
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            controller = StudioAppController(custom_data_dir=Path(tmp))
            panel = TextEditorPanel(type("Host", (), {"controller": controller,
                                                      "refresh_preview_only": lambda self=None: None})())
            self.dialogs.clear()
            panel.cmb_font.setCurrentFont(QFont(locked))     # what a user selection looks like
            panel._on_font_activated(locked)                 # what textActivated reports
        self.assertEqual(len(self.dialogs), 1, "a locked family chosen by hand must be explained")

    def test_a_programmatic_font_change_never_explains(self):
        """Loading a clip's own font into the box is not a user action."""
        from video_studio import StudioAppController
        from video_studio_textpanel import TextEditorPanel

        locked = self._locked_family()
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            controller = StudioAppController(custom_data_dir=Path(tmp))
            panel = TextEditorPanel(type("Host", (), {"controller": controller,
                                                      "refresh_preview_only": lambda self=None: None})())
            self.dialogs.clear()
            panel.cmb_font.setCurrentFont(QFont(locked))
            self.app.processEvents()
        self.assertEqual(self.dialogs, [])


class FamilyIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_the_lock_mark_is_visible_but_not_part_of_the_family_name(self):
        combo = QFontComboBox()
        locked = None
        for family in QFontDatabase.families():
            if not ent.font_allowed(family):
                locked = family
                break
        if locked is None:
            self.skipTest("every font on this machine is free; nothing to lock")
        locks.mark_locked_families(combo, "en")
        row = next(r for r in range(combo.count()) if combo.itemText(r).startswith(locked))
        combo.setCurrentIndex(row)
        self.assertIn(locks.LOCK_MARK, combo.currentText(), "the mark must stay visible")
        self.assertEqual(locks.family_name(combo), locked, "the family identity must be clean")
        self.assertFalse(ent.font_allowed(combo.currentFont().family()),
                         "this is the defect: the reported family carries the mark")

    def test_the_real_family_is_stored_for_free_families_too(self):
        combo = QFontComboBox()
        locks.mark_locked_families(combo, "en")
        free = [f for f in QFontDatabase.families() if ent.font_allowed(f)]
        if not free:
            self.skipTest("no free family on this machine")
        row = next(r for r in range(combo.count()) if combo.itemText(r) == free[0])
        combo.setCurrentIndex(row)
        self.assertEqual(locks.family_name(combo), free[0])

    def test_an_unmarked_box_still_reports_its_family(self):
        """A box that was never marked reports its own text, with nothing to strip.

        Built from an item rather than from QFontDatabase: the Windows runner populates no font
        database under the offscreen platform plugin, so indexing the family list died with
        IndexError on CI while passing on a desktop with fonts installed.
        """
        combo = QComboBox()
        combo.addItem("Comic Sans MS")
        combo.setCurrentIndex(0)
        self.assertEqual(locks.family_name(combo), "Comic Sans MS")

    def test_the_mark_never_reaches_the_family_name_without_a_font_database(self):
        """The original defect, proved without needing one installed font.

        `mark_locked_families` takes any QComboBox, so the whole mark-and-read cycle can run on a
        machine whose font database is empty. This is the test that has to hold on CI, where the
        three tests above can all skip for want of a real family.
        """
        combo = QComboBox()
        combo.addItem("Comic Sans MS")
        combo.setCurrentIndex(0)
        marked = locks.mark_locked_families(combo, "en")
        self.assertEqual(marked, 1, "a non-free family must be marked")
        self.assertIn(locks.LOCK_MARK, combo.currentText(), "the mark must stay visible")
        self.assertEqual(locks.family_name(combo), "Comic Sans MS",
                         "the family identity must carry no mark")
        self.assertFalse(ent.font_allowed(combo.currentText()),
                         "this is the defect: the reported family carries the mark")

    def test_font_permission_is_resolved_once_for_the_entire_list(self):
        combo = QComboBox()
        combo.addItems(["Segoe UI", "First Custom Family", "Second Custom Family",
                        "Third Custom Family"])
        with mock.patch.object(locks.ent, "allowed", return_value=False) as permission, \
             mock.patch.object(locks, "tooltip", return_value="Locked font"):
            marked = locks.mark_locked_families(combo, "en")
        self.assertEqual(permission.call_count, 1,
                         "all custom families share one signed custom_fonts policy decision")
        self.assertEqual(marked, 3)
        self.assertIn(locks.LOCK_MARK, combo.itemText(1))
        self.assertIn(locks.LOCK_MARK, combo.itemText(2))
        self.assertIn(locks.LOCK_MARK, combo.itemText(3))

    def test_cached_font_marks_are_removed_when_custom_fonts_become_allowed(self):
        combo = QComboBox()
        combo.addItems(["Segoe UI", "Custom Family"])
        with mock.patch.object(locks.ent, "allowed", return_value=False), \
             mock.patch.object(locks, "tooltip", return_value="Locked font"):
            locks.mark_locked_families(combo, "en")
        self.assertIn(locks.LOCK_MARK, combo.itemText(1))
        with mock.patch.object(locks.ent, "allowed", return_value=True):
            locks.mark_locked_families(combo, "en")
        self.assertNotIn(locks.LOCK_MARK, combo.itemText(1))
        combo.setCurrentIndex(1)
        self.assertEqual(locks.family_name(combo), "Custom Family")


if __name__ == "__main__":
    unittest.main()
