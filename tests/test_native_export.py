# -*- coding: utf-8 -*-
"""The FFmpeg-native export path, and the H.264 encoder choice that decides whether it can run.

These tests are about the decision, not the pixels: which timelines are allowed down the native
path, that a refused timeline falls back instead of losing a feature, and that the app never names
an encoder this FFmpeg does not have.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from video_studio_core import TextStyleSettings, TimelineClip, VideoStudioProject
from video_studio_ffmpeg import encoder_args, pick_h264_encoder
from video_studio_native import (build_ass, build_command, escape_filter_path, text_centre,
                                 unsupported_reason, visual_clips)
from video_studio_subtitles import (POSITION_PRESETS, reposition_clips, resolve_position,
                                    subtitle_clips)

FFMPEG = shutil.which("ffmpeg")
FONT = "DejaVu Sans"


def _source(directory: str, seconds: float = 2.0) -> str:
    """A tiny real video, so the graph builder is given something it could actually open."""
    path = os.path.join(directory, "clip.mp4")
    if not os.path.exists(path):
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                        "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path],
                       check=True)
    return path


def _project(path: str, seconds: float = 2.0) -> VideoStudioProject:
    project = VideoStudioProject(name="native", aspect_ratio="16:9", fps=30)
    project.tracks[0].clips.append(TimelineClip(
        name="v", clip_type="video", source_path=path,
        timeline_start=0.0, duration=seconds, source_in=0.0, source_out=seconds))
    return project


class UnsupportedReasonTests(unittest.TestCase):
    def test_a_plain_timeline_is_native(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(unsupported_reason(_project(_source(tmp))), "")

    def test_subtitles_do_not_stop_the_native_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.extend(subtitle_clips(project, "مرحبا", "Hello", 0.0, 1.5))
            self.assertEqual(unsupported_reason(project), "")

    def test_a_keyframe_sends_the_whole_project_back_to_the_compositor(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].keyframes = {"pos_x": []}
            self.assertEqual(unsupported_reason(project), "keyframes")

    def test_a_transition_sends_the_whole_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].transition_in = "crossfade"
            self.assertEqual(unsupported_reason(project), "transition_in")

    def test_a_blend_mode_sends_the_whole_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].blend_mode = "screen"
            self.assertEqual(unsupported_reason(project), "blend_mode")

    def test_text_with_a_blurred_shadow_sends_the_whole_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", shadow_enabled=True)))
            self.assertEqual(unsupported_reason(project), "text_shadow")

    def test_a_sticker_sends_the_whole_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks.append(type(project.tracks[0])(name="S", track_type="sticker"))
            project.tracks[-1].clips.append(TimelineClip(
                name="s", clip_type="sticker", timeline_start=0.0, duration=1.0))
            self.assertTrue(unsupported_reason(project).startswith("clip_type_"))

    def test_a_missing_source_sends_the_whole_project_back(self):
        project = VideoStudioProject()
        project.tracks[0].clips.append(TimelineClip(
            name="v", clip_type="video", source_path="/nope/missing.mp4", duration=1.0))
        self.assertEqual(unsupported_reason(project), "missing_source")


class AssTests(unittest.TestCase):
    def test_every_text_clip_becomes_one_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.extend(subtitle_clips(project, "سطر", "Line", 0.0, 1.5))
            path = os.path.join(tmp, "o.ass")
            events = build_ass(project, path, 1920, 1080)
            body = Path(path).read_text(encoding="utf-8")
            self.assertEqual(events, 2)
            self.assertEqual(body.count("Dialogue:"), 2)
            self.assertIn("PlayResY: 1080", body)
            self.assertIn("سطر", body)

    def test_a_brace_in_the_words_cannot_start_an_ass_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = VideoStudioProject()
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", duration=1.0,
                text_style=TextStyleSettings(text="{\\b1}not bold", font_family=FONT)))
            path = os.path.join(tmp, "o.ass")
            build_ass(project, path, 640, 360)
            line = [l for l in Path(path).read_text(encoding="utf-8").splitlines()
                    if l.startswith("Dialogue:")][0]
            self.assertNotIn("{\\b1}", line.split("}", 1)[1])

    def test_the_text_centre_comes_from_the_real_renderer(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = VideoStudioProject()
            clip = TimelineClip(name="t", clip_type="text", duration=1.0,
                                text_style=TextStyleSettings(text="Hi", font_family=FONT,
                                                             font_size=48))
            cx, cy = text_centre(clip, 640, 360)
            self.assertTrue(0 <= cx <= 640)
            # The renderer anchors the block at 0.78 of the height, not at the middle.
            self.assertGreater(cy, 360 * 0.6)


class CommandTests(unittest.TestCase):
    def test_the_command_names_the_chosen_encoder_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            cmd, inputs = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                        "balanced", False, None)
            self.assertEqual(inputs, 1)
            self.assertIn("-c:v", cmd)
            self.assertEqual(cmd[cmd.index("-c:v") + 1], pick_h264_encoder(FFMPEG, False))
            self.assertIn("-progress", cmd)
            # A single full-frame clip is the picture, so it needs no overlay; a second layer does.
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", font_family=FONT)))
            project.tracks.append(type(project.tracks[0])(name="V2", track_type="video"))
            project.tracks[-1].clips.append(TimelineClip(
                name="v2", clip_type="video", source_path=project.tracks[0].clips[0].source_path,
                timeline_start=0.0, duration=1.0, source_out=1.0))
            cmd2, _ = build_command(project, FFMPEG, Path(tmp) / "o2.mp4", 320, 180, 30, 2.0,
                                    "balanced", False, None)
            self.assertIn("overlay", " ".join(cmd2))

    def test_an_opaque_layer_stays_in_the_encoders_pixel_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            cmd, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                   "balanced", False, None)
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertNotIn("format=rgba", graph)

    def test_a_half_transparent_layer_gets_an_alpha_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].opacity = 50.0
            cmd, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                   "balanced", False, None)
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("colorchannelmixer=aa=0.5000", graph)


class FilterPathTests(unittest.TestCase):
    def test_a_windows_path_cannot_be_read_as_a_filter_option(self):
        # This failed on the Windows runner: "C:\Users\RUNNER~1\..." reached FFmpeg as an option
        # called C, and the export died with "Unable to parse original_size option value".
        escaped = escape_filter_path(r"C:\Users\RUNNER~1\AppData\Local\Temp\x\overlay.ass")
        self.assertNotIn(":", escaped.replace("\\:", ""))
        self.assertNotIn("\\", escaped.replace("\\:", ""))

    def test_a_bare_file_name_is_left_alone(self):
        self.assertEqual(escape_filter_path("overlay.ass"), "overlay.ass")

    def test_the_graph_uses_the_bare_name_and_runs_in_its_own_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", font_family=FONT)))
            cmd, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                   "balanced", False, "overlay.ass")
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("ass=overlay.ass", graph)


class EncoderTests(unittest.TestCase):
    def test_the_chosen_encoder_is_one_this_ffmpeg_really_runs(self):
        name = pick_h264_encoder(FFMPEG, False)
        self.assertIn(name, ("libx264", "h264_nvenc", "h264_mf", "libopenh264"))
        probe = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                                "color=c=black:s=64x64:d=0.1", "-frames:v", "1",
                                "-c:v", name, "-f", "null", "-"], capture_output=True)
        self.assertEqual(probe.returncode, 0)

    def test_a_gpu_request_that_cannot_be_honoured_still_gets_a_working_encoder(self):
        self.assertTrue(pick_h264_encoder(FFMPEG, True))

    def test_openh264_is_told_not_to_drop_frames(self):
        args = encoder_args("balanced", "libopenh264", 1920, 1080)
        self.assertIn("-allow_skip_frames", args)
        self.assertIn("-b:v", args)

    def test_the_bitrate_follows_the_frame_size(self):
        small = encoder_args("balanced", "libopenh264", 960, 540)
        large = encoder_args("balanced", "libopenh264", 1920, 1080)
        self.assertLess(int(small[small.index("-b:v") + 1]), int(large[large.index("-b:v") + 1]))

    def test_libx264_still_uses_constant_quality(self):
        args = encoder_args("balanced", "libx264")
        self.assertIn("-crf", args)
        self.assertNotIn("-b:v", args)


class SubtitlePositionTests(unittest.TestCase):
    def test_auto_keeps_the_layout_that_existed_before_positions_were_a_setting(self):
        project = VideoStudioProject()
        auto = subtitle_clips(project, "عربي", "English", 0.0, 2.0)
        explicit = subtitle_clips(project, "عربي", "English", 0.0, 2.0,
                                  ar_position="auto", en_position="auto")
        self.assertEqual([(c.pos_x, c.pos_y) for c in auto],
                         [(c.pos_x, c.pos_y) for c in explicit])

    def test_each_language_can_be_pinned_independently(self):
        project = VideoStudioProject()
        clips = subtitle_clips(project, "عربي", "English", 0.0, 2.0,
                               ar_position="top_center", en_position="bottom_left")
        ar = next(c for c in clips if c.ai_metadata["subtitle_lang"] == "rtl")
        en = next(c for c in clips if c.ai_metadata["subtitle_lang"] == "ltr")
        self.assertNotEqual(ar.pos_y, en.pos_y)

    def test_a_custom_position_lands_inside_the_frame(self):
        self.assertEqual(resolve_position("custom", (0.3, 0.2)), (0.3, 0.2, ""))
        self.assertEqual(resolve_position("custom", (-4, 9)), (0.0, 1.0, ""))
        self.assertIsNone(resolve_position("custom", None))

    def test_every_preset_has_a_name_in_both_languages(self):
        for key, name_ar, name_en, *_rest in POSITION_PRESETS:
            self.assertTrue(key and name_ar and name_en, key)

    def test_repositioning_moves_the_cues_already_on_the_timeline(self):
        project = VideoStudioProject()
        clips = subtitle_clips(project, "عربي", "English", 0.0, 2.0)
        before = [(c.pos_x, c.pos_y) for c in clips]
        reposition_clips(clips, project, ar_position="top_right", en_position="top_left")
        after = [(c.pos_x, c.pos_y) for c in clips]
        self.assertNotEqual(before, after)
        for clip in clips:
            self.assertLess(clip.pos_y, 0.0)   # above the block's own anchor

    def test_the_position_survives_a_save_and_load(self):
        project = VideoStudioProject()
        project.subtitle_positions = {"ar": "top_center", "en": "custom",
                                      "en_custom": [0.25, 0.75]}
        reopened = VideoStudioProject()
        reopened.load_from_json_string(project.to_json_string())
        self.assertEqual(reopened.subtitle_positions["ar"], "top_center")
        self.assertEqual(reopened.subtitle_positions["en_custom"], [0.25, 0.75])


if __name__ == "__main__":
    unittest.main()
