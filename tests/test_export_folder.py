# -*- coding: utf-8 -*-
"""Where an export goes, and what happens when that place is gone.

His first successful export landed at C:\\Users\\hamza.mansour\\hmz_exported_video.mp4 - the root of
his user folder, next to Documents and Downloads - because the default was Path.home(). The default
is his Videos folder now, the folder he picks is remembered across restarts, and a remembered folder
that no longer exists falls back to Videos with a sentence saying so instead of failing at the end of
a nine-minute export.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio as vs  # noqa: E402


class ExportFolderTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.addCleanup(self._home.cleanup)
        self.home = Path(self._home.name)
        self.videos = self.home / "Videos"
        self.videos.mkdir()
        self._real_home = Path.home
        Path.home = staticmethod(lambda: self.home)          # type: ignore[assignment]
        self.addCleanup(setattr, Path, "home", self._real_home)

    def test_the_default_is_the_videos_folder_not_the_user_folder_root(self):
        path = vs.default_export_path({})
        self.assertEqual(path.parent, self.videos)
        self.assertNotEqual(path.parent, self.home)

    def test_the_default_name_says_what_it_is_and_carries_no_hmz_prefix(self):
        self.assertEqual(vs.default_export_path({}).name, "video_studio_export.mp4")

    def test_a_chosen_folder_is_remembered(self):
        chosen = self.home / "My Renders"
        chosen.mkdir()
        self.assertEqual(vs.default_export_folder({"export_dir": str(chosen)}), chosen)

    def test_a_remembered_folder_that_is_gone_falls_back_to_videos(self):
        gone = self.home / "Unplugged Drive" / "Renders"
        self.assertEqual(vs.default_export_folder({"export_dir": str(gone)}), self.videos)

    def test_a_remembered_folder_that_is_a_file_falls_back_to_videos(self):
        not_a_folder = self.home / "notes.txt"
        not_a_folder.write_text("x", encoding="utf-8")
        self.assertEqual(vs.default_export_folder({"export_dir": str(not_a_folder)}), self.videos)

    def test_without_a_videos_folder_the_user_folder_is_the_floor(self):
        self.videos.rmdir()
        self.assertEqual(vs.default_export_folder({}), self.home)

    def test_the_export_dialog_opens_on_the_remembered_folder(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])  # noqa: F841
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        controller = vs.StudioAppController(custom_data_dir=Path(tmp.name))
        chosen = self.home / "Renders"
        chosen.mkdir()
        controller.settings.data["export_dir"] = str(chosen)
        dialog = vs.ExportDialog(controller)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(Path(dialog.txt_path.text()).parent, chosen)

    def test_the_fallback_sentence_exists_in_both_languages(self):
        from video_studio_i18n import TRANSLATIONS

        for text in TRANSLATIONS["export_folder_fallback"]:
            self.assertIn("{folder}", text)


if __name__ == "__main__":
    unittest.main()
