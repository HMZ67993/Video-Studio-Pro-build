# -*- coding: utf-8 -*-
"""Nothing in the media panel may clip its own Arabic.

He circled the small view-toggle button on 30 Dec: at 34 pixels wide it held the words "صور مصغرة"
and showed "مد..", which reads as nothing at all. The panel is where he works on every project, so a
control whose only meaning is the word it cannot fit is a broken control, not a cosmetic one. These
tests hold the panel to that: the toggle is a glyph with the words on its tooltip, and every other
control in the panel has room for the text it carries.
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
from video_studio_panels import BrowserPanel  # noqa: E402

PANEL_WIDTH = 260          # a narrow dock, the case that broke
PANEL_HEIGHT = 700


def _panel(lang: str = "ar"):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    tmp = tempfile.TemporaryDirectory()
    ctl = vs.StudioAppController(custom_data_dir=Path(tmp.name))

    class Host:
        def __init__(self):
            self.controller = ctl

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    tabs = BrowserPanel(Host())
    tabs.retranslate()          # the panel applies its strings here, not in the constructor
    tabs.resize(PANEL_WIDTH, PANEL_HEIGHT)
    tabs.show()
    app.processEvents()
    return tmp, ctl, tabs, app


class MediaPanelLabelTests(unittest.TestCase):
    def test_the_view_toggle_is_a_glyph_and_the_words_are_on_the_tooltip(self):
        tmp, ctl, tabs, _app = _panel()
        self.addCleanup(tmp.cleanup)
        tabs.retranslate()
        for mode in ("list", "grid"):
            tabs._apply_media_view(mode)
            button = tabs.btn_media_view
            self.assertEqual(button.text(), "", f"{mode}: the button still carries text")
            self.assertFalse(button.icon().isNull(), f"{mode}: no icon")
            self.assertTrue(button.toolTip().strip(), f"{mode}: no tooltip to say what it does")
            self.assertGreaterEqual(button.width(), 24, f"{mode}: the button is too small to hit")

    def test_the_tooltip_says_the_view_it_switches_to(self):
        from video_studio_i18n import tr

        tmp, ctl, tabs, _app = _panel()
        self.addCleanup(tmp.cleanup)
        lang = ctl.lang
        tabs._apply_media_view("list")     # list now, so the button offers thumbnails
        self.assertEqual(tabs.btn_media_view.toolTip(), tr("media_view_grid", lang))
        tabs._apply_media_view("grid")
        self.assertEqual(tabs.btn_media_view.toolTip(), tr("media_view_list", lang))

    def test_no_control_in_the_media_panel_clips_its_own_text(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        tmp, ctl, tabs, app = _panel()
        self.addCleanup(tmp.cleanup)
        app.processEvents()
        clipped = []
        for widget in tabs.media_list.parentWidget().findChildren(QPushButton) + tabs.media_list.parentWidget().findChildren(QLabel):
            if not widget.isVisible() or not widget.text():
                continue
            if isinstance(widget, QLabel) and widget.wordWrap():
                continue          # wrapping is how a paragraph gets room; it is not clipped
            # Qt elides a button's label when the widget is narrower than the size it asks for,
            # so that is the rule to hold: a control must be at least as wide as it wants to be.
            needed = widget.sizeHint().width()
            available = widget.width()
            if needed > available:
                clipped.append(f"{type(widget).__name__}({widget.text()!r}) wants {needed}px, "
                               f"has {available}px")
        self.assertEqual(clipped, [], "clipped text in the media panel:\n" + "\n".join(clipped))

    def test_the_two_side_actions_are_glyphs_that_explain_themselves(self):
        tmp, ctl, tabs, _app = _panel()
        self.addCleanup(tmp.cleanup)
        from video_studio_i18n import tr

        buttons = tabs.media_list.parentWidget().findChildren(type(tabs.btn_media_view))
        glyphs = [b for b in buttons if not b.text() and not b.icon().isNull()]
        tooltips = {b.toolTip() for b in glyphs}
        self.assertIn(tr("media_import_short", ctl.lang), tooltips)
        self.assertIn(tr("media_proxy_hint", ctl.lang), tooltips)
        for button in glyphs:
            self.assertTrue(button.accessibleName().strip(), "a glyph with no spoken name")


class RailIconTests(unittest.TestCase):
    """The side rail must not depend on a font being installed.

    Its sections used to be labelled with emoji and symbol characters (film, note, sparkle, brain,
    smiley). Those draw as empty boxes wherever the emoji font is missing, which is exactly the
    failure the truncated Arabic was: a control whose only meaning is a picture that did not render.
    """

    def test_every_section_has_a_drawn_shape_and_no_symbol_character(self):
        tmp, ctl, tabs, _app = _panel()
        self.addCleanup(tmp.cleanup)
        for index, button in enumerate(tabs._buttons):
            self.assertFalse(button.icon().isNull(), f"section {index} has no icon")
            text = button.text()
            self.assertTrue(text.strip(), f"section {index} has no word")
            for character in text:
                self.assertLess(ord(character), 0x2000,
                                f"section {index} still carries the symbol {character!r}")

    def test_the_shapes_are_drawn_so_they_are_never_empty(self):
        from video_studio_panels import rail_icon

        for shape in ("media", "audio", "text", "effects", "transitions", "ai", "stickers"):
            pixmap = rail_icon(shape).pixmap(18, 18)
            self.assertFalse(pixmap.isNull(), shape)
            image = pixmap.toImage()
            painted = sum(1 for x in range(image.width()) for y in range(image.height())
                          if image.pixelColor(x, y).alpha() > 0)
            self.assertGreater(painted, 12, f"{shape} draws almost nothing")


if __name__ == "__main__":
    unittest.main()


class PrepProgressTests(unittest.TestCase):
    """The minute before encoding must say what it is doing.

    He watched "preparing" for about a minute with no number on it. That minute is 351 subtitle
    pictures being drawn in Python (13 s here, a minute on his machine), so the export now counts
    them instead of waiting in silence.
    """

    def test_the_overlay_build_reports_its_progress(self):
        import tempfile

        from video_studio_core import TimelineClip, VideoStudioProject
        from video_studio_native import build_text_overlays
        from video_studio_subtitles import subtitle_clips

        project = VideoStudioProject(name="p", aspect_ratio="16:9", fps=30)
        for i in range(12):
            project.tracks[1].clips.extend(
                subtitle_clips(project, f"سطر {i}", f"Line {i}", i * 0.5, 0.5))
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            overlays = build_text_overlays(project, tmp, 320, 180,
                                           progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(overlays)
        # subtitle_clips makes two layers per cue (Arabic and English), so 12 cues is 24 pictures.
        self.assertEqual(seen[0], (0, 24))
        self.assertEqual(seen[-1], (24, 24))
        self.assertEqual(seen, sorted(seen))

    def test_the_result_reports_how_long_the_preparation_took(self):
        import inspect

        import video_studio_core as core

        source = inspect.getsource(core.VideoStudioProject._export_native)
        self.assertIn("prep_seconds", source)
        self.assertIn("progress=prep_callback", source)


class ProductNameTests(unittest.TestCase):
    """The product is "Video Studio Pro". The HMZ prefix was internal and showed up everywhere.

    It was in the window title, the about box, the splash, every dialog caption and the crash log
    header. The owner asked for it gone from anything he sees. Internal identifiers, the licence and
    entitlement keys and the %APPDATA% folder keep their names on purpose: renaming those would
    orphan his settings and break the feature gate.
    """

    def test_the_window_title_has_no_prefix(self):
        from video_studio_i18n import tr

        for lang in ("ar", "en"):
            title = tr("app_title", lang)
            self.assertNotIn("HMZ", title)
            self.assertIn("Video Studio Pro", title)

    def test_the_app_name_constants_have_no_prefix(self):
        from video_studio_i18n import APP_NAME_AR, APP_NAME_EN

        self.assertEqual(APP_NAME_EN, "Video Studio Pro")
        self.assertNotIn("HMZ", APP_NAME_AR)
        self.assertNotIn("إتش إم زد", APP_NAME_AR)

    def test_no_source_file_uses_the_prefix_as_a_dialog_caption(self):
        import pathlib

        root = pathlib.Path(__file__).parents[1]
        offenders = []
        for path in root.glob("video_studio*.py"):
            text = path.read_text(encoding="utf-8")
            if '"HMZ"' in text:
                offenders.append(path.name)
        self.assertEqual(offenders, [], "the old caption is still in: " + ", ".join(offenders))

    def test_the_data_folder_keeps_its_name_on_purpose(self):
        # Renaming this would move his settings, projects and licence state to a folder the app
        # never reads again. It is internal, so it stays.
        import pathlib

        root = pathlib.Path(__file__).parents[1]
        self.assertIn("HMZVideoStudioPro", (root / "video_studio.py").read_text(encoding="utf-8"))


class ProgressRateTests(unittest.TestCase):
    """The fps on screen must be the rate now, not the average since the process started.

    He watched the export start at 2 fps and climb to 50. Measured on the same project: the true
    rate was 87-104 fps the whole time, while the running average climbed 39 -> 71 as it caught up.
    The ramp was the number, not the encoder, so the number is now measured over the last half
    second with a little smoothing.
    """

    def test_the_progress_rate_is_measured_over_a_window(self):
        import inspect

        import video_studio as vs

        source = inspect.getsource(vs.ExportWorkerThread.run)
        self.assertIn("window", source)
        self.assertIn("0.6 * window", source)          # smoothed, not a single jittery sample
        self.assertNotIn("rate = done / elapsed if elapsed > 0", source)
