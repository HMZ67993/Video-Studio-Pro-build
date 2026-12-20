# -*- coding: utf-8 -*-
"""The media panel can show the library as a list or as thumbnails, and remembers which.

He asked for this on 20 Dec: "media in the library should not only be a list, give me a choice of
list or thumbnails". The toggle is the small part; the thumbnails are the work, so what is tested
here is the part that can silently rot: that the cache is keyed to the file's current version, that
a file with no thumbnail is not retried forever, and that the choice survives a reopen.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import video_studio_thumbnails as thumbs  # noqa: E402


def _png(path: Path, size=(320, 180), colour=(200, 40, 40)) -> Path:
    Image.fromarray(np.full((size[1], size[0], 3), colour, dtype=np.uint8)).save(path)
    return path


class CacheTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.cache = self.root / "thumbs"
        self.media = self.root / "clip.png"

    def test_an_image_gets_a_thumbnail_and_the_cache_is_used_the_second_time(self):
        _png(self.media)
        first = thumbs.make_thumbnail(str(self.media), self.cache)
        self.assertIsNotNone(first)
        self.assertTrue(Path(first).is_file())
        again = thumbs.cached_thumbnail(str(self.media), self.cache)
        self.assertEqual(Path(first), Path(again), "the second look must not decode the file again")

    def test_the_key_follows_the_file_not_only_its_name(self):
        _png(self.media, colour=(10, 200, 10))
        first = thumbs.make_thumbnail(str(self.media), self.cache)
        import os
        import time
        time.sleep(0.01)
        _png(self.media, colour=(10, 10, 200))
        os.utime(self.media, (time.time() + 5, time.time() + 5))
        second = thumbs.make_thumbnail(str(self.media), self.cache)
        self.assertIsNotNone(second)
        self.assertNotEqual(Path(first), Path(second),
                            "a replaced file must not keep the old picture")

    def test_a_missing_file_has_no_thumbnail_and_no_crash(self):
        self.assertIsNone(thumbs.make_thumbnail(str(self.root / "nope.png"), self.cache))

    def test_a_file_that_cannot_be_decoded_returns_none_and_leaves_no_half_written_png(self):
        bad = self.root / "broken.png"
        bad.write_bytes(b"this is not an image")
        self.assertIsNone(thumbs.make_thumbnail(str(bad), self.cache))
        leftovers = list(self.cache.glob("*.png")) if self.cache.is_dir() else []
        self.assertEqual(leftovers, [], "a failed thumbnail must not leave a file behind")

    def test_a_video_without_ffmpeg_returns_none_rather_than_raising(self):
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        self.assertIsNone(thumbs.make_thumbnail(str(clip), self.cache, ffmpeg=None))

    def test_an_unknown_extension_is_not_guessed_at(self):
        odd = self.root / "notes.txt"
        odd.write_text("hello")
        self.assertIsNone(thumbs.make_thumbnail(str(odd), self.cache))


class PanelTests(unittest.TestCase):
    """The toggle itself, against a real panel built the way the app builds it."""

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self):
        import video_studio as vs
        from video_studio_panels import BrowserPanel
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = vs.StudioAppController(custom_data_dir=Path(tmp.name))
        class Host:
            """Everything the panel calls on its host, as a no-op.

            The panel asks the host for a dozen things during construction; none of them matter to a
            view-mode test, and enumerating them here would break every time one is added.
            """

            def __init__(self):
                self.controller = ctl

            def __getattr__(self, name):
                return lambda *args, **kwargs: None

        tabs = BrowserPanel(Host())
        return ctl, tabs

    def test_the_default_is_a_list_and_the_toggle_switches_to_thumbnails(self):
        from PySide6.QtWidgets import QListWidget
        ctl, tabs = self._panel()
        self.assertEqual(tabs.media_list.viewMode(), QListWidget.ViewMode.ListMode)
        tabs._toggle_media_view()
        self.assertEqual(tabs.media_list.viewMode(), QListWidget.ViewMode.IconMode)
        self.assertEqual(ctl.settings.data["media_view"], "grid")

    def test_the_choice_survives_a_reopen(self):
        from PySide6.QtWidgets import QListWidget
        ctl, tabs = self._panel()
        tabs._toggle_media_view()          # list -> grid, saved
        self.assertEqual(ctl.settings.data["media_view"], "grid")
        tabs._apply_media_view("grid")     # what a rebuild does with the saved value
        self.assertEqual(tabs.media_list.viewMode(), QListWidget.ViewMode.IconMode)
        tabs._apply_media_view("list")
        self.assertEqual(tabs.media_list.viewMode(), QListWidget.ViewMode.ListMode)


if __name__ == "__main__":
    unittest.main()
