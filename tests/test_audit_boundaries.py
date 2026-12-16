# -*- coding: utf-8 -*-
"""Second-pass audit: boundary behaviour that the original suite did not cover.

Each test here corresponds to a failure mode found by hand:
  * a project file written by a newer build (unknown fields) used to raise and refuse to open
  * an empty timeline used to export five seconds of black and report success
  * a stuck FFmpeg used to hang the audio-only export thread with no timeout
  * a cancelled export must leave no partial file and no child process behind
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from video_studio_core import (  # noqa: E402
    PROJECT_SCHEMA_VERSION, SCHEMA_VERSION_KEY, TimelineClip, TimelineTrack, VideoStudioProject,
)

FFMPEG = shutil.which("ffmpeg") or "/opt/instinct/media/bin/ffmpeg"


def _video(path: Path, seconds: float = 1.0) -> str:
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"testsrc2=size=320x240:rate=30:duration={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


class ProjectSchemaTests(unittest.TestCase):
    def test_saved_project_records_its_schema_version(self):
        p = VideoStudioProject()
        data = json.loads(p.to_json_string())
        self.assertEqual(data[SCHEMA_VERSION_KEY], PROJECT_SCHEMA_VERSION)
        self.assertEqual(p.schema_version, PROJECT_SCHEMA_VERSION)

    def test_newer_project_with_unknown_fields_still_opens(self):
        p = VideoStudioProject()
        p.tracks[0].clips.append(TimelineClip(name="keep", clip_type="video", timeline_start=1.0, duration=2.0))
        data = json.loads(p.to_json_string())
        # A future build added fields at every level: project, track, clip, and nested settings.
        data["future_flag"] = {"anything": [1, 2, 3]}
        data["tracks"][0]["colour_tag"] = "blue"
        data["tracks"][0]["clips"][0]["future_clip_field"] = 42
        data["tracks"][0]["clips"][0]["color"]["future_grade"] = 1.5
        data["tracks"][0]["clips"][0]["text_style"]["future_font_option"] = True
        data[SCHEMA_VERSION_KEY] = PROJECT_SCHEMA_VERSION + 7
        loaded = VideoStudioProject()
        loaded.load_from_json_string(json.dumps(data))
        self.assertEqual(len(loaded.tracks[0].clips), 1)
        self.assertEqual(loaded.tracks[0].clips[0].name, "keep")
        self.assertEqual(loaded.tracks[0].clips[0].timeline_start, 1.0)
        self.assertEqual(loaded.schema_version, PROJECT_SCHEMA_VERSION + 7)

    def test_old_project_without_schema_version_loads(self):
        p = VideoStudioProject()
        p.tracks[0].clips.append(TimelineClip(name="old", clip_type="video", duration=1.0))
        data = json.loads(p.to_json_string())
        data.pop(SCHEMA_VERSION_KEY)
        loaded = VideoStudioProject()
        loaded.load_from_json_string(json.dumps(data))
        self.assertEqual(loaded.schema_version, 1)
        self.assertEqual(loaded.tracks[0].clips[0].name, "old")

    def test_load_does_not_mutate_the_caller_payload(self):
        p = VideoStudioProject()
        p.tracks[0].clips.append(TimelineClip(name="x", clip_type="video", duration=1.0))
        data = json.loads(p.to_json_string())
        snapshot = json.dumps(data, sort_keys=True)
        VideoStudioProject().load_from_json_string(json.dumps(data))
        self.assertEqual(json.dumps(data, sort_keys=True), snapshot, "loading must not pop keys out of the caller's dict")

    def test_non_object_json_is_rejected_clearly(self):
        with self.assertRaises(ValueError):
            VideoStudioProject().load_from_json_string("[1, 2, 3]")


class ExportBoundaryTests(unittest.TestCase):
    def test_empty_timeline_is_refused_instead_of_rendering_black(self):
        p = VideoStudioProject()
        for trk in p.tracks:
            trk.clips.clear()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            out = Path(tmp) / "empty.mp4"
            self.assertFalse(p.export_project(str(out), "540p (Proxy)", 30, ffmpeg_path=FFMPEG))
            self.assertEqual(p.last_export_info["error"], "empty_timeline")
            self.assertFalse(out.exists(), "no file may be produced for an empty timeline")

    def test_single_frame_timeline_still_exports(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            src = _video(tmp / "one.mp4", 1.0)
            p = VideoStudioProject()
            p.tracks[0].clips.append(TimelineClip(clip_type="video", source_path=src, timeline_start=0.0,
                                                  duration=1 / 30.0, source_out=1 / 30.0))
            out = tmp / "one_out.mp4"
            self.assertTrue(p.export_project(str(out), "540p (Proxy)", 30, ffmpeg_path=FFMPEG))
            self.assertGreater(out.stat().st_size, 0)

    def test_missing_media_renders_a_placeholder_and_does_not_crash(self):
        p = VideoStudioProject()
        p.tracks[0].clips.append(TimelineClip(name="gone", clip_type="video",
                                              source_path="/nonexistent/moved file.mp4",
                                              timeline_start=0.0, duration=0.5, source_out=0.5))
        frame = p.render_composite_frame(0.1, preview_scale=0.2)
        self.assertEqual(frame.shape[0], int(p.canvas_size[1] * 0.2))
        self.assertGreater(int(frame.max()), 0, "the placeholder must be visible, not black")

    def test_stuck_ffmpeg_times_out_instead_of_hanging(self):
        """A fake 'ffmpeg' that never returns must fail the audio-only export in bounded time."""
        import video_studio_core as core

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            if os.name == "nt":
                # Windows cannot execute a shebang script; use a batch shim instead.
                slow = tmp / "slow_ffmpeg.bat"
                slow.write_text(
                    "@echo off\r\n"
                    'if not "%~1"=="-version" goto slow\r\n'
                    "echo ffmpeg version 6.0\r\n"
                    "exit /b 0\r\n"
                    ":slow\r\n"
                    "ping -n 120 127.0.0.1 >nul\r\n",
                    encoding="utf-8")
            else:
                slow = tmp / "slow_ffmpeg"
                slow.write_text(
                    "#!/bin/sh\n"
                    'case "$1" in\n'
                    '  -version) echo "ffmpeg version 6.0"; exit 0;;\n'
                    "esac\n"
                    "exec sleep 120\n",
                    encoding="utf-8")
                slow.chmod(0o755)
            wav = tmp / "tone.wav"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                            "-i", "sine=frequency=440:duration=1", "-c:a", "pcm_s16le", str(wav)], check=True)
            p = VideoStudioProject()
            p.tracks[2].clips.append(TimelineClip(clip_type="audio", source_path=str(wav), timeline_start=0.0,
                                                  duration=1.0, source_out=1.0))
            previous = core.AUDIO_EXPORT_TIMEOUT_MIN
            core.AUDIO_EXPORT_TIMEOUT_MIN = 2.0
            try:
                started = time.monotonic()
                # Called directly: export_project also probes each video clip's audio stream, which is
                # unrelated to the timeout under test and would make the test slow.
                ok = p._export_audio_only(tmp / "out.wav", 1.0, None, None, str(slow))
                elapsed = time.monotonic() - started
            finally:
                core.AUDIO_EXPORT_TIMEOUT_MIN = previous
            self.assertFalse(ok)
            self.assertEqual(p.last_export_info["error"], "audio_mix_timeout")
            self.assertLess(elapsed, 20.0, "the export must not block on a stuck FFmpeg")

    def test_cancelled_export_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            src = _video(tmp / "c.mp4", 1.0)
            p = VideoStudioProject()
            p.tracks[0].clips.append(TimelineClip(clip_type="video", source_path=src, timeline_start=0.0,
                                                  duration=1.0, source_out=1.0))
            out = tmp / "cancelled.mp4"
            calls = {"n": 0}

            def cancel():
                calls["n"] += 1
                return calls["n"] > 2

            self.assertFalse(p.export_project(str(out), "540p (Proxy)", 30, ffmpeg_path=FFMPEG, cancel_check=cancel))
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
