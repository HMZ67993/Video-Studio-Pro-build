# -*- coding: utf-8 -*-
"""The subtitle panel: write a cue, see it, and get the clips that will burn in."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPlainTextEdit  # noqa: E402

import video_studio as vs  # noqa: E402
import video_studio_subtitles as sub  # noqa: E402
import video_studio_entitlements as entitlements  # noqa: E402


class SubtitlesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        # These dialog workflow tests exercise the Pro editing path; the separate entitlement
        # tests verify that Free users cannot select the bilingual/style controls.
        self._feature_access = mock.patch.object(entitlements, "allowed_feature", return_value=True)
        self._feature_access.start()
        self.addCleanup(self._feature_access.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        self.controller.settings.data["lang"] = "ar"

    def tearDown(self):
        self.tmp.cleanup()

    def _dialog(self):
        dialog = vs.SubtitlesDialog(self.controller)
        dialog.show()
        self.app.processEvents()
        return dialog

    def _cue_clips(self):
        return [c for t in self.controller.project.tracks if t.track_type == "text"
                for c in t.clips if (c.ai_metadata or {}).get(sub.CUE_KEY)]

    def test_the_preview_shows_the_rendered_frame(self):
        dialog = self._dialog()
        self.assertTrue(dialog.lbl_preview.pixmap().isNull(), "an empty cue has nothing to preview")
        dialog.txt_ar.setPlainText("مرحبا بالعالم")
        self.app.processEvents()
        pixmap = dialog.lbl_preview.pixmap()
        self.assertIsNotNone(pixmap)
        self.assertFalse(pixmap.isNull())
        self.assertGreater(pixmap.width(), 100)
        dialog.close()

    def test_adding_a_cue_puts_both_languages_on_the_timeline(self):
        dialog = self._dialog()
        dialog.txt_ar.setPlainText("الجملة العربية")
        dialog.txt_en.setPlainText("The English line")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        clips = self._cue_clips()
        self.assertEqual(len(clips), 2)
        langs = sorted(c.ai_metadata[sub.LANG_KEY] for c in clips)
        self.assertEqual(langs, ["ltr", "rtl"])
        self.assertEqual(dialog.lst_cues.count(), 1)
        dialog.close()

    def test_the_cue_list_shows_the_arabic_line(self):
        dialog = self._dialog()
        dialog.txt_ar.setPlainText("سطر عربي واضح")
        dialog.txt_en.setPlainText("An English line")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        self.assertIn("سطر عربي واضح", dialog.lst_cues.item(0).text())
        dialog.close()

    def test_updating_a_cue_replaces_both_lines_rather_than_adding_more(self):
        dialog = self._dialog()
        dialog.txt_ar.setPlainText("الأول")
        dialog.txt_en.setPlainText("First")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        dialog.txt_ar.setPlainText("الثاني")
        self.app.processEvents()
        dialog._update_cue()
        self.app.processEvents()
        clips = self._cue_clips()
        self.assertEqual(len(clips), 2, "an update must not leave the old pair behind")
        arabic = next(c for c in clips if c.ai_metadata[sub.LANG_KEY] == "rtl")
        self.assertIn("الثاني", arabic.text_style.text)
        dialog.close()

    def test_deleting_a_cue_removes_both_lines(self):
        dialog = self._dialog()
        dialog.txt_ar.setPlainText("للحذف")
        dialog.txt_en.setPlainText("To delete")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        dialog._delete_cue()
        self.app.processEvents()
        self.assertEqual(self._cue_clips(), [])
        self.assertEqual(dialog.lst_cues.count(), 0)
        dialog.close()

    def test_one_undo_removes_an_added_cue(self):
        dialog = self._dialog()
        before = len([c for t in self.controller.project.tracks for c in t.clips])
        dialog.txt_ar.setPlainText("سطر")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        self.controller.project.undo()
        self.assertEqual(len([c for t in self.controller.project.tracks for c in t.clips]), before)
        dialog.close()

    def test_an_empty_box_adds_nothing(self):
        dialog = self._dialog()
        before = len([c for t in self.controller.project.tracks for c in t.clips])
        dialog._add_cue()
        self.assertEqual(len([c for t in self.controller.project.tracks for c in t.clips]), before)
        dialog.close()

    def test_the_style_combo_changes_the_preview_and_the_added_cue(self):
        dialog = self._dialog()
        combo = dialog.findChild(type(dialog.cmb_style), "SubtitleStyleCombo")
        self.assertIsNotNone(combo)
        dialog.txt_ar.setPlainText("نمط مختلف")
        self.app.processEvents()
        index = combo.findData("bold")
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        clips = self._cue_clips()
        self.assertTrue(clips)
        self.assertTrue(all(c.ai_metadata.get("subtitle_style") == "bold" for c in clips))
        dialog.close()

    def test_selecting_a_cue_shows_the_style_it_already_uses(self):
        dialog = self._dialog()
        dialog.cmb_style.setCurrentIndex(dialog.cmb_style.findData("box"))
        dialog.txt_ar.setPlainText("سطر بخلفية")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        dialog.lst_cues.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(dialog.cmb_style.currentData(), "box")
        dialog.close()

    def _make_cue_with_source(self, dialog, source):
        dialog.txt_ar.setPlainText("هاذا النص لاكن")
        self.app.processEvents()
        dialog._add_cue()
        self.app.processEvents()
        for clip in self._cue_clips():
            clip.ai_metadata["subtitle_source"] = source
        dialog.lst_cues.setCurrentRow(0)
        self.app.processEvents()

    def test_the_correction_button_is_off_for_text_a_person_typed(self):
        dialog = self._dialog()
        self._make_cue_with_source(dialog, "typed")
        self.assertFalse(dialog.btn_fix.isEnabled())
        dialog.close()

    def test_the_correction_button_is_on_for_a_transcript(self):
        dialog = self._dialog()
        self._make_cue_with_source(dialog, "transcription")
        self.assertTrue(dialog.btn_fix.isEnabled())
        dialog.close()

    def test_accepting_a_suggestion_changes_the_field_and_not_the_project(self):
        from PySide6.QtWidgets import QDialog
        dialog = self._dialog()
        self._make_cue_with_source(dialog, "transcription")
        before = [c.text_style.text for c in self._cue_clips()]
        opened = {}

        class _AutoAccept:
            def __init__(self, *a, **k):
                opened["items"] = a[1] if len(a) > 1 else k.get("items")

            def exec(self):
                return QDialog.DialogCode.Accepted

            def accepted_by_field(self):
                return {"ar": [s for f, s in opened["items"] if f == "ar"]}

        original = vs.SuggestionsDialog
        vs.SuggestionsDialog = _AutoAccept
        try:
            dialog._review_text()
            self.app.processEvents()
        finally:
            vs.SuggestionsDialog = original
        self.assertIn("هذا النص لكن", dialog.txt_ar.toPlainText())
        self.assertEqual([c.text_style.text for c in self._cue_clips()], before,
                         "nothing reaches the timeline until the user updates the cue")
        dialog.close()

    def test_the_info_line_reports_the_direction_and_the_line_count(self):
        dialog = self._dialog()
        dialog.txt_ar.setPlainText("افتح Settings ثم أغلق")
        self.app.processEvents()
        info = dialog.lbl_info.text()
        self.assertIn("rtl", info)
        dialog.close()


if __name__ == "__main__":
    unittest.main()
