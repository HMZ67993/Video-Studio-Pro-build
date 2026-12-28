# -*- coding: utf-8 -*-
"""A gate with two entry points is a gate with a hole: the sticker gate proved it.

Adding a built-in sticker with the panel's button was refused on a free copy, and dragging the same
sticker onto the preview was accepted, because the gate lived in the button and the drop went
straight to the controller. The gate now sits where the clip is created, so every path - button,
preview drop, timeline drop, and anything added later - is refused the same way.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from conftest import pro_snapshot_patch

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio as vs  # noqa: E402
import video_studio_entitlements as entitlements  # noqa: E402
from video_studio_stickers import sticker_file  # noqa: E402


def _sticker_clips(ctl) -> int:
    return len([c for t in ctl.project.tracks for c in t.clips if c.clip_type == "sticker"])


class FreeCopyRefusesEveryStickerPath(unittest.TestCase):
    def setUp(self):
        self._free = mock.patch.object(entitlements, "is_pro", return_value=False)
        self._free.start()
        self.addCleanup(self._free.stop)
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.ctl = vs.StudioAppController(custom_data_dir=Path(self._dir.name))

    def test_a_builtin_sticker_is_refused_when_the_controller_is_called_directly(self):
        """This is the drop path: it calls the controller, not the button."""
        path = sticker_file("star", self.ctl.stickers_dir(), "#FFD60A")
        placed = self.ctl.add_sticker_to_timeline(str(path), 0.0, meta={"sticker_id": "star"})
        self.assertFalse(placed, "a free copy must not place a Pro sticker, however it was asked")
        self.assertEqual(_sticker_clips(self.ctl), 0)

    def test_an_own_image_sticker_is_refused_when_the_controller_is_called_directly(self):
        path = sticker_file("heart", self.ctl.stickers_dir(), "#FF3B30")
        placed = self.ctl.add_sticker_to_timeline(str(path), 0.0)
        self.assertFalse(placed, "an own-image sticker is Pro and the drop must not bypass it")
        self.assertEqual(_sticker_clips(self.ctl), 0)

    def test_the_refusal_leaves_the_project_untouched(self):
        path = sticker_file("star", self.ctl.stickers_dir(), "#FFD60A")
        before = [t.track_type for t in self.ctl.project.tracks]
        self.ctl.add_sticker_to_timeline(str(path), 2.0, meta={"sticker_id": "star"})
        self.assertEqual([t.track_type for t in self.ctl.project.tracks], before,
                         "a refused sticker must not create a sticker track")


class ProCopyStillPlacesStickers(unittest.TestCase):
    def test_a_pro_copy_places_the_same_sticker(self):
        with pro_snapshot_patch(), \
                tempfile.TemporaryDirectory() as d:
            ctl = vs.StudioAppController(custom_data_dir=Path(d))
            path = sticker_file("star", ctl.stickers_dir(), "#FFD60A")
            self.assertTrue(ctl.add_sticker_to_timeline(str(path), 0.0, meta={"sticker_id": "star"}))
            self.assertEqual(_sticker_clips(ctl), 1)


if __name__ == "__main__":
    unittest.main()
