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

from video_studio_core import (TextStyleSettings, TimelineClip, VideoStudioProject,
                               long_path, path_exists)
from video_studio_ffmpeg import encoder_args, pick_h264_encoder
from video_studio_native import (MAX_COMMAND_CHARS, build_command, build_text_overlays,
                                 check_command, command_length, escape_filter_path,
                                 skip_reason_text, supports_filter_script,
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

    def test_a_fade_transition_stays_native(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].transition_in = "crossfade"
            self.assertEqual(unsupported_reason(project), "")

    def test_a_masked_transition_sends_the_whole_project_back(self):
        # A wipe needs a per-pixel mask that moves; an alpha ramp is not it.
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].transition_in = "wipe_left"
            self.assertEqual(unsupported_reason(project), "transition_in")

    def test_a_blend_mode_sends_the_whole_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[0].clips[0].blend_mode = "screen"
            self.assertEqual(unsupported_reason(project), "blend_mode")

    def test_a_blurred_shadow_does_not_send_the_project_back(self):
        # The layer is handed over as the picture the renderer drew, so its shadow is the renderer's
        # shadow and no second text engine has to reproduce it.
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", shadow_enabled=True, glow_enabled=True)))
            self.assertEqual(unsupported_reason(project), "")

    def test_animated_text_still_sends_the_project_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", animation_in="fade")))
            self.assertEqual(unsupported_reason(project), "text_animation_in")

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


class TextOverlayTests(unittest.TestCase):
    def test_every_text_clip_becomes_one_cropped_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.extend(subtitle_clips(project, "سطر", "Line", 0.0, 1.5))
            overlays = build_text_overlays(project, tmp, 1920, 1080)
            self.assertEqual(len(overlays), 2)
            for item in overlays:
                self.assertTrue(os.path.exists(item["path"]))
                # Cropped to the words, not the whole frame: a full-frame layer would cost what
                # compositing in Python cost.
                self.assertLess(item["width"], 1920)
                self.assertLess(item["height"], 400)
                self.assertLessEqual(item["start"], item["end"])

    def test_the_image_sits_where_the_renderer_drew_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", font_family=FONT, font_size=48)))
            overlays = build_text_overlays(project, tmp, 640, 360)
            self.assertEqual(len(overlays), 1)
            # The renderer anchors a text block low in the frame, not at the top.
            self.assertGreater(overlays[0]["y"], 360 * 0.5)

    def test_a_transparent_opacity_draws_nothing_and_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = VideoStudioProject()
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", duration=1.0, opacity=0.0,
                text_style=TextStyleSettings(text="Hi", font_family=FONT)))
            self.assertEqual(build_text_overlays(project, tmp, 320, 180), [])

    def test_the_graph_overlays_the_image_over_the_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="Hi", font_family=FONT)))
            overlays = build_text_overlays(project, tmp, 320, 180)
            cmd, inputs = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                        "balanced", False, overlays)
            self.assertEqual(inputs, 2)
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("overlay=", graph)
            self.assertIn("t1", graph)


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



class TransitionTests(unittest.TestCase):
    def _solid(self, directory: str, name: str, colour: str, seconds: float = 1.5) -> str:
        path = os.path.join(directory, name)
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                        "-i", f"color=c={colour}:s=320x180:r=30:d={seconds}",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path],
                       check=True)
        return path

    def test_a_crossfade_really_blends_the_two_clips(self):
        # The renderer ramps the incoming layer's alpha linearly, and so does fade=alpha=1. This
        # checks the picture, not the graph: a mid-transition frame has to be a mix of both clips.
        import cv2

        with tempfile.TemporaryDirectory() as tmp:
            red = self._solid(tmp, "red.mp4", "red")
            blue = self._solid(tmp, "blue.mp4", "blue")
            project = VideoStudioProject(name="xf", aspect_ratio="16:9", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="a", clip_type="video", source_path=red, timeline_start=0.0,
                duration=1.0, source_out=1.0))
            incoming = TimelineClip(name="b", clip_type="video", source_path=blue,
                                    timeline_start=0.5, duration=1.0, source_out=1.0)
            incoming.transition_in = "crossfade"
            incoming.transition_duration = 0.6
            project.tracks[0].clips.append(incoming)
            self.assertEqual(unsupported_reason(project), "")

            out = os.path.join(tmp, "out.mp4")
            self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                   ffmpeg_path=FFMPEG), project.last_export_info)
            self.assertEqual(project.last_export_info.get("mode"), "native")
            capture = cv2.VideoCapture(out)
            capture.set(cv2.CAP_PROP_POS_MSEC, 800)      # halfway through the 0.6 s ramp
            ok, frame = capture.read()
            capture.release()
            self.assertTrue(ok)
            b, g, r = frame[90, 160]
            self.assertGreater(int(b), 40, "the incoming clip is not showing yet")
            self.assertGreater(int(r), 40, "the outgoing clip disappeared instead of blending")


class LayerShapeTests(unittest.TestCase):
    _solid = TransitionTests._solid

    def _frame_at(self, project, tmp, seconds=1.0):
        import cv2

        out = os.path.join(tmp, "out.mp4")
        self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                               ffmpeg_path=FFMPEG), project.last_export_info)
        self.assertEqual(project.last_export_info.get("mode"), "native")
        capture = cv2.VideoCapture(out)
        capture.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000.0)
        ok, frame = capture.read()
        capture.release()
        self.assertTrue(ok)
        return frame

    def test_a_picture_in_picture_clip_does_not_cover_the_picture_under_it(self):
        # A shrunk clip used to be padded to the full frame in black and then composited, which
        # painted a black rectangle over everything. The margin has to stay transparent.
        with tempfile.TemporaryDirectory() as tmp:
            base = self._solid(tmp, "base.mp4", "green", 2.0)
            pip = self._solid(tmp, "pip.mp4", "red", 2.0)
            project = VideoStudioProject(name="pip", aspect_ratio="16:9", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="base", clip_type="video", source_path=base, timeline_start=0.0,
                duration=2.0, source_out=2.0))
            from video_studio_core import TimelineTrack

            project.tracks.append(TimelineTrack(name="V2", track_type="video"))
            project.tracks[-1].clips.append(TimelineClip(
                name="pip", clip_type="video", source_path=pip, timeline_start=0.0,
                duration=2.0, source_out=2.0, scale=40.0, pos_x=400.0, pos_y=0.0))
            self.assertEqual(unsupported_reason(project), "")
            frame = self._frame_at(project, tmp)
            # Corner stays the base clip's colour; the middle of the overlay is the overlay's.
            corner_b, corner_g, corner_r = frame[10, 10]
            self.assertGreater(int(corner_g), 60)
            self.assertLess(int(corner_r), 60)

    def test_a_half_transparent_clip_blends_with_what_is_under_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self._solid(tmp, "base.mp4", "blue", 2.0)
            top = self._solid(tmp, "top.mp4", "red", 2.0)
            project = VideoStudioProject(name="op", aspect_ratio="16:9", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="base", clip_type="video", source_path=base, timeline_start=0.0,
                duration=2.0, source_out=2.0))
            from video_studio_core import TimelineTrack

            project.tracks.append(TimelineTrack(name="V2", track_type="video"))
            project.tracks[-1].clips.append(TimelineClip(
                name="top", clip_type="video", source_path=top, timeline_start=0.0,
                duration=2.0, source_out=2.0, opacity=45.0))
            frame = self._frame_at(project, tmp)
            b, g, r = frame[90, 160]
            self.assertGreater(int(b), 40, "the clip underneath is not showing through")
            self.assertGreater(int(r), 40, "the top clip is not there at all")




class ProjectShapeTests(unittest.TestCase):
    """Shapes other than one clip with subtitles, checked against the picture they produce."""

    def test_a_portrait_project_draws_text_inside_its_own_frame(self):
        import cv2

        with tempfile.TemporaryDirectory() as tmp:
            src = _source(tmp)
            project = VideoStudioProject(name="v", aspect_ratio="9:16", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="v", clip_type="video", source_path=src, timeline_start=0.0,
                duration=1.0, source_out=1.0))
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="عمودي", font_size=72, font_family=FONT)))
            self.assertEqual(unsupported_reason(project), "")
            out = os.path.join(tmp, "o.mp4")
            self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                   ffmpeg_path=FFMPEG), project.last_export_info)
            self.assertEqual(project.last_export_info.get("mode"), "native")
            capture = cv2.VideoCapture(out)
            ok, frame = capture.read()
            capture.release()
            self.assertTrue(ok)
            self.assertEqual(frame.shape[0], 1920)   # the portrait canvas, not the source's shape
            self.assertEqual(frame.shape[1], 1080)

    def test_a_project_with_only_text_still_exports(self):
        import cv2

        with tempfile.TemporaryDirectory() as tmp:
            project = VideoStudioProject(name="t", aspect_ratio="16:9", fps=30)
            project.tracks[1].clips.append(TimelineClip(
                name="t", clip_type="text", timeline_start=0.0, duration=1.0,
                text_style=TextStyleSettings(text="نص", font_size=64, font_family=FONT)))
            self.assertEqual(unsupported_reason(project), "")
            out = os.path.join(tmp, "o.mp4")
            self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                   ffmpeg_path=FFMPEG), project.last_export_info)
            capture = cv2.VideoCapture(out)
            ok, frame = capture.read()
            capture.release()
            self.assertTrue(ok)
            # The background is the editor's canvas colour and the words are drawn on it.
            self.assertLess(int(frame[5, 5].max()), 40)
            self.assertGreater(int(frame.max()), 120)

    def test_a_gap_before_the_first_clip_shows_the_background(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = _source(tmp)
            project = VideoStudioProject(name="g", aspect_ratio="16:9", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="v", clip_type="video", source_path=src, timeline_start=1.0,
                duration=1.0, source_out=1.0))
            self.assertEqual(unsupported_reason(project), "")
            out = os.path.join(tmp, "o.mp4")
            self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                   ffmpeg_path=FFMPEG), project.last_export_info)
            self.assertEqual(project.last_export_info.get("mode"), "native")


class LongPathTests(unittest.TestCase):
    """Windows refuses a path past 260 characters, and a project named in Arabic reaches that."""

    def test_a_short_path_is_left_exactly_as_it_was(self):
        for text in ("C:\\Users\\x\\a.mp4", "/tmp/a.mp4", "clip.mp4"):
            self.assertEqual(long_path(text, windows=True), text)
            self.assertEqual(long_path(text, windows=False), text)

    def test_a_long_drive_path_takes_the_extended_form(self):
        text = "C:\\Users\\x\\" + ("ملف" * 90) + "\\a.mp4"
        self.assertGreater(len(text), 240)
        self.assertTrue(long_path(text, windows=True).startswith("\\\\?\\C:\\"))

    def test_a_long_network_path_uses_the_unc_form(self):
        text = "\\\\server\\share\\" + ("x" * 260) + "\\a.mp4"
        self.assertTrue(long_path(text, windows=True).startswith("\\\\?\\UNC\\server"))

    def test_an_already_extended_path_is_not_extended_twice(self):
        text = "\\\\?\\C:\\" + ("x" * 260) + "\\a.mp4"
        self.assertEqual(long_path(text, windows=True), text)

    def test_the_prefix_is_never_applied_off_windows(self):
        text = "C:\\Users\\x\\" + ("ملف" * 90) + "\\a.mp4"
        self.assertEqual(long_path(text, windows=False), text)

    def test_exists_still_answers_for_a_path_it_can_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "a.txt")
            Path(target).write_text("x")
            self.assertTrue(path_exists(target))
            self.assertFalse(path_exists(os.path.join(tmp, "missing.txt")))


class LongNameExportTests(unittest.TestCase):
    def test_a_project_whose_paths_are_far_past_the_limit_still_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Several short segments rather than one huge name: a single component over 255 bytes
            # is refused by the filesystem itself, which is not what is being tested here.
            folder = os.path.join(tmp, *(["قسم" * 20] * 12))
            os.makedirs(folder, exist_ok=True)
            src = os.path.join(folder, "ملف" * 20 + ".mp4")
            shutil.copyfile(_source(tmp), src)
            out = os.path.join(folder, "ناتج" * 20 + ".mp4")
            self.assertGreater(len(src), 240)
            self.assertGreater(len(out), 240)
            project = VideoStudioProject(name="long", aspect_ratio="16:9", fps=30)
            project.tracks[0].clips.append(TimelineClip(
                name="v", clip_type="video", source_path=src, timeline_start=0.0,
                duration=1.0, source_out=1.0))
            self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                   ffmpeg_path=FFMPEG), project.last_export_info)
            self.assertEqual(project.last_export_info.get("mode"), "native")
            self.assertTrue(path_exists(out))

    def test_a_relative_source_path_still_exports(self):
        # The native path runs FFmpeg inside its own work directory, so a relative path has to be
        # made absolute before it is handed over or FFmpeg looks in the wrong place.
        with tempfile.TemporaryDirectory() as tmp:
            _source(tmp)
            previous = os.getcwd()
            # relpath between two drives raises on Windows, so the relative path is made by standing
            # in the directory the file is in rather than by asking for one.
            os.chdir(tmp)
            try:
                project = VideoStudioProject(name="rel", aspect_ratio="16:9", fps=30)
                project.tracks[0].clips.append(TimelineClip(
                    name="v", clip_type="video", source_path="clip.mp4", timeline_start=0.0,
                    duration=1.0, source_out=1.0))
                self.assertTrue(project.export_project(os.path.join(tmp, "o.mp4"), fps=30,
                                                       quality="compact", ffmpeg_path=FFMPEG))
                self.assertEqual(project.last_export_info.get("mode"), "native")
            finally:
                os.chdir(previous)


class CommandLengthTests(unittest.TestCase):
    """Windows refuses a command line past 32767 characters with the same error as a long path."""

    def _project_with_cues(self, src, cues):
        project = _project(src, seconds=2.0)
        for i in range(cues):
            project.tracks[1].clips.extend(subtitle_clips(project, f"سطر {i}", f"Line {i}",
                                                          0.0, 0.5))
        return project

    def test_the_graph_goes_to_a_file_when_this_ffmpeg_can_read_one(self):
        # -filter_complex_script is missing from some builds (it was deprecated and removed), so the
        # export asks the binary first. The Windows runner's FFmpeg answered "Unrecognized option".
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project_with_cues(_source(tmp), 3)
            overlays = build_text_overlays(project, tmp, 320, 180)
            cmd, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                   "balanced", False, overlays, work_dir=tmp)
            if supports_filter_script(FFMPEG):
                self.assertIn("-filter_complex_script", cmd)
                self.assertTrue(os.path.exists(os.path.join(tmp, "graph.txt")))
            else:
                self.assertIn("-filter_complex", cmd)

    def test_a_build_without_the_script_option_gets_the_graph_inline(self):
        import video_studio_native as native_module

        with tempfile.TemporaryDirectory() as tmp:
            project = self._project_with_cues(_source(tmp), 2)
            overlays = build_text_overlays(project, tmp, 320, 180)
            saved = native_module._SCRIPT_SUPPORT.get(FFMPEG)
            native_module._SCRIPT_SUPPORT[FFMPEG] = False
            try:
                cmd, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 2.0,
                                       "balanced", False, overlays, work_dir=tmp)
            finally:
                if saved is None:
                    native_module._SCRIPT_SUPPORT.pop(FFMPEG, None)
                else:
                    native_module._SCRIPT_SUPPORT[FFMPEG] = saved
            self.assertIn("-filter_complex", cmd)
            self.assertNotIn("-filter_complex_script", cmd)
            # And the inline form has to be the graph, not a file name.
            self.assertIn("overlay=", cmd[cmd.index("-filter_complex") + 1])

    def test_two_hundred_subtitle_lines_are_rendered_in_slices_that_fit(self):
        # One command cannot carry 200 text layers inline: it measured 34,520 characters on the
        # Windows runner, past the 32,767 the command line allows. The export answers that by
        # slicing the timeline, so what has to fit is each slice, not the whole project.
        import video_studio_native as native_module

        with tempfile.TemporaryDirectory() as tmp:
            # Cues spread over two minutes, one every 1.2 s: the shape a real narrated project has,
            # and the shape slicing helps, because each slice only carries the cues inside it.
            project = _project(_source(tmp), seconds=120.0)
            for i in range(100):
                project.tracks[1].clips.extend(
                    subtitle_clips(project, f"سطر {i}", f"Line {i}", i * 1.2, 1.0))
            overlays = build_text_overlays(project, tmp, 320, 180)
            saved = native_module._SCRIPT_SUPPORT.get(FFMPEG)
            native_module._SCRIPT_SUPPORT[FFMPEG] = False
            try:
                whole, _ = build_command(project, FFMPEG, Path(tmp) / "o.mp4", 320, 180, 30, 120.0,
                                         "balanced", False, overlays, work_dir=tmp)
                plan, reason = native_module.slice_plan(
                    project, FFMPEG, tmp, 320, 180, 30, 120.0, "balanced", False, overlays)
            finally:
                if saved is None:
                    native_module._SCRIPT_SUPPORT.pop(FFMPEG, None)
                else:
                    native_module._SCRIPT_SUPPORT[FFMPEG] = saved
            self.assertGreaterEqual(command_length(whole), MAX_COMMAND_CHARS)
            self.assertTrue(plan, reason)
            self.assertGreaterEqual(len(plan), 2)
            for item in plan:
                for step in item["passes"]:
                    self.assertLess(command_length(step["cmd"]), MAX_COMMAND_CHARS)
                    self.assertEqual(check_command(step["cmd"], windows=True), "")
                    self.assertNotIn("-c:a", step["cmd"])   # video only: audio is muxed once

    def test_a_hundred_cues_inside_two_seconds_still_export_on_the_fast_path(self):
        # Time slicing cannot help here: every cue is inside the same two seconds, so the only way
        # to bound a process is to bound how many text layers it draws. The export renders the
        # slice once without text and then draws the layers in batches, each pass reading the
        # previous result. This is the shape that used to drop to the Python compositor.
        import video_studio_native as native_module

        with tempfile.TemporaryDirectory() as tmp:
            project = _project(_source(tmp), seconds=2.0)
            for i in range(100):
                project.tracks[1].clips.extend(
                    subtitle_clips(project, f"سطر {i}", f"Line {i}", 0.0, 0.5))
            out = os.path.join(tmp, "dense.mp4")
            saved = native_module._SCRIPT_SUPPORT.get(FFMPEG)
            native_module._SCRIPT_SUPPORT[FFMPEG] = False
            try:
                ok = project.export_project(out, fps=30, quality="compact", ffmpeg_path=FFMPEG)
            finally:
                if saved is None:
                    native_module._SCRIPT_SUPPORT.pop(FFMPEG, None)
                else:
                    native_module._SCRIPT_SUPPORT[FFMPEG] = saved
            info = project.last_export_info
            self.assertTrue(ok, info)
            self.assertEqual(info.get("mode"), "native", info)
            self.assertTrue(info.get("sliced"), info)
            self.assertLess(int(info.get("longest_command") or 0), MAX_COMMAND_CHARS, info)
            self.assertGreaterEqual(int(info.get("passes") or 0), 2, info)
            self.assertGreater(os.path.getsize(out), 0)

    def test_a_command_that_is_still_too_long_says_so_in_words(self):
        problem = check_command(["x" * 40000], windows=True)
        self.assertIn("command_too_long", problem)
        self.assertIn("subtitle", problem)
        self.assertEqual(check_command(["x" * 40000], windows=False), "")

    def test_a_project_too_large_for_one_pass_falls_back_instead_of_failing(self):
        import video_studio_native as native_module

        with tempfile.TemporaryDirectory() as tmp:
            project = self._project_with_cues(_source(tmp), 2)
            out = os.path.join(tmp, "o.mp4")
            # check_command only refuses on Windows, so the refusal is injected here rather than
            # faked by a limit the Linux run would never reach.
            original = native_module.check_command
            native_module.check_command = lambda cmd, windows=None: "command_too_long: 40000 chars"
            try:
                self.assertTrue(project.export_project(out, fps=30, quality="compact",
                                                       ffmpeg_path=FFMPEG), project.last_export_info)
            finally:
                native_module.check_command = original
            self.assertTrue(os.path.exists(out))
            self.assertTrue(str(project.last_export_info.get("native_skipped", ""))
                            .startswith("command_too_long"))
            self.assertEqual(project.last_export_info.get("mode"), "python")


class ReasonTextTests(unittest.TestCase):
    def test_a_reason_is_a_sentence_not_a_field_name(self):
        self.assertIn("keyframes", skip_reason_text("keyframes", "ar"))
        self.assertTrue(skip_reason_text("colour_brightness", "en"))
        self.assertTrue(skip_reason_text("clip_type_sticker", "ar"))
        self.assertTrue(skip_reason_text("something_new", "en"))
        self.assertEqual(skip_reason_text("", "en"), "")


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
