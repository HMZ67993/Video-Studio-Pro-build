# -*- coding: utf-8 -*-
"""Speech-to-text captions: on the timeline, in the editor, and on the picture.

Three things were broken at once and each hid the other. The lines landed on an 'AI Subtitles'
track but carried no cue metadata, so the subtitle editor listed nothing; and their pos_y was set
to 0.36 of the canvas height on top of a renderer that already draws text near the bottom, which
pushed every caption below the frame - so playback and export showed no text at all.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio as vs  # noqa: E402
import video_studio_core as core  # noqa: E402
import video_studio_plugins as plugins  # noqa: E402
import video_studio_subtitles as subs  # noqa: E402

SEGMENTS = [{"start": 1.0, "end": 3.0, "text": "hello world from whisper"},
            {"start": 4.0, "end": 5.5, "text": "second line of speech"}]


def project_with_video(tmp: Path):
    """A project with one picture clip, so a caption has something to be drawn over."""
    image = tmp / "frame.png"
    arr = np.zeros((360, 640, 3), dtype=np.uint8)
    arr[:, :] = (40, 40, 40)
    from PIL import Image

    Image.fromarray(arr).save(image)
    project = core.VideoStudioProject()
    track = project.add_track("video", "Video 1")
    clip = core.TimelineClip(name="speech", clip_type="video", timeline_start=2.0,
                             duration=6.0, source_path=str(image))
    track.clips.append(clip)
    return project, clip


def captions(project, clip):
    return plugins.captions_to_timeline(project, clip, SEGMENTS)


def caption_clips(project):
    return [c for t in project.tracks if t.track_type == "text" for c in t.clips]


class CaptionCueTests(unittest.TestCase):
    def test_each_transcribed_line_is_a_cue_with_the_editors_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            project, clip = project_with_video(Path(d))
            captions(project, clip)
            clips = caption_clips(project)
            self.assertEqual(len(clips), 2)
            for clip in clips:
                meta = clip.ai_metadata
                self.assertTrue(meta.get(subs.CUE_KEY), "the editor lists cues by this key")
                self.assertIn(meta.get(subs.LANG_KEY), ("rtl", "ltr"))
                self.assertTrue(meta.get("caption"))

    def test_the_editor_groups_transcribed_lines_as_cues(self):
        with tempfile.TemporaryDirectory() as d:
            project, clip = project_with_video(Path(d))
            captions(project, clip)
            groups = subs.cue_groups(caption_clips(project))
            self.assertEqual(len(groups), 2)
            self.assertEqual(groups[0]["lines"][0][1], "hello world from whisper")

    def test_arabic_speech_is_marked_right_to_left(self):
        with tempfile.TemporaryDirectory() as d:
            project, clip = project_with_video(Path(d))
            plugins.captions_to_timeline(project, clip,
                                         [{"start": 1.0, "end": 2.0, "text": "مرحبا بالعالم"}])
            clip = caption_clips(project)[0]
            self.assertEqual(clip.ai_metadata[subs.LANG_KEY], "rtl")


class CaptionRenderingTests(unittest.TestCase):
    def _painted(self, project, time_sec, without_captions):
        saved = []
        if without_captions:
            for track in project.tracks:
                if track.track_type == "text":
                    saved.append((track, track.clips))
                    track.clips = []
        try:
            frame = project.render_composite_frame(time_sec, preview_scale=0.5, use_proxy=True)
        finally:
            for track, clips in saved:
                track.clips = clips
        return frame

    def test_a_caption_is_actually_drawn_over_the_picture(self):
        with tempfile.TemporaryDirectory() as d:
            project, clip = project_with_video(Path(d))
            captions(project, clip)
            with_caption = self._painted(project, 3.5, False)
            without = self._painted(project, 3.5, True)
            changed = int((np.abs(with_caption.astype(int) - without.astype(int)).sum(axis=2) > 10).sum())
            self.assertGreater(changed, 500, "the caption must change the picture, not sit below it")

    def test_the_caption_stays_inside_the_frame(self):
        with tempfile.TemporaryDirectory() as d:
            project, clip = project_with_video(Path(d))
            captions(project, clip)
            for clip in caption_clips(project):
                self.assertEqual(clip.pos_y, 0.0,
                                 "the renderer already draws text low; an extra offset pushes it out")
            frame = self._painted(project, 3.5, False)
            bright = frame.max(axis=2) > 200
            self.assertGreater(int(bright.sum()), 0)
            rows = np.flatnonzero(bright.any(axis=1))
            self.assertLess(int(rows.max()), frame.shape[0], "the text must not be clipped off the bottom")

    def test_a_caption_on_an_empty_project_still_renders(self):
        project = core.VideoStudioProject()
        track = project.add_track("text", "AI Subtitles")
        plugins.captions_to_timeline(project, None, [{"start": 1.0, "end": 3.0, "text": "alone"}])
        frame = project.render_composite_frame(2.0, preview_scale=0.5)
        self.assertGreater(int((frame.max(axis=2) > 200).sum()), 0)


class CaptionEditorTests(unittest.TestCase):
    """The dialog's own cue list, not a re-implementation of it."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication(sys.argv)
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_subtitle_editor_lists_transcribed_lines(self):
        project = self.controller.project
        track = project.add_track("video", "Video 1")
        track.clips.append(core.TimelineClip(name="speech", clip_type="video", timeline_start=0.0,
                                             duration=6.0, source_path=""))
        captions(project, track.clips[0])
        dialog = vs.SubtitlesDialog(self.controller)
        self.assertEqual(dialog.lst_cues.count(), 2,
                         "the lines are on the timeline, so they must be in the cue list too")
        dialog.lst_cues.setCurrentRow(0)
        self.assertIn("hello world", dialog.txt_en.toPlainText() + dialog.txt_ar.toPlainText())
        dialog.close()


if __name__ == "__main__":
    unittest.main()
