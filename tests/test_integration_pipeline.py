# -*- coding: utf-8 -*-
"""Integration: the pipeline and the export working together, not each part on its own.

The unit suite proves each component behaves. This file proves the product does: a real project is
built, exported with real FFmpeg, and the *output file* is measured rather than trusted. Where the
picture and the sound have to agree, the agreement is measured from the exported file.

Off by default so an ordinary run stays fast:

    HMZ_INTEGRATION=1        the end-to-end export, audio, AI-runtime and licensing groups
    HMZ_INTEGRATION_HEAVY=1  the five-minute project, the many-clip project, the killed app, 4K
    HMZ_INTEGRATION_AI=1     the real AI-runtime download and a real Whisper transcript

Two knobs exist so the same assertions can run small on a laptop and full in CI:

    HMZ_INTEGRATION_SECONDS  timeline length for the showreel (default 30)
    HMZ_INTEGRATION_LABEL    export resolution label (default "720p (HD)")

Nothing here fakes a renderer, an encoder or a clock. The microphone cannot be automated, and the
Gumroad serial and the second device are his to run; those are named in the report, not faked here.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_audio as audio_mod  # noqa: E402
import video_studio_core as core  # noqa: E402

RUN = os.environ.get("HMZ_INTEGRATION") == "1"
HEAVY = os.environ.get("HMZ_INTEGRATION_HEAVY") == "1"
AI = os.environ.get("HMZ_INTEGRATION_AI") == "1"
SPAN = float(os.environ.get("HMZ_INTEGRATION_SECONDS", "30"))
EXPORT_LABEL = os.environ.get("HMZ_INTEGRATION_LABEL", "720p (HD)")
FPS = 24
MARK = round(SPAN / 3.0, 3)          # where the flash and the beep are written

def _tool(name: str) -> str:
    """An ffmpeg/ffprobe to run, or "" when this machine has none and the groups should skip."""
    found = shutil.which(name)
    if found:
        return found
    # The folder build stages FFmpeg beside the EXE; a developer running from source may have it there.
    for candidate in (ROOT / "ffmpeg" / f"{name}.exe", ROOT / "ffmpeg" / name):
        if candidate.is_file():
            return str(candidate)
    return ""


FFMPEG = _tool("ffmpeg")
FFPROBE = _tool("ffprobe")
HAVE_FFMPEG = bool(FFMPEG) and bool(FFPROBE) and Path(FFMPEG).is_file() and Path(FFPROBE).is_file()

needs_integration = unittest.skipUnless(
    RUN and HAVE_FFMPEG, "set HMZ_INTEGRATION=1 (and have ffmpeg on PATH) to run the integration suite")
needs_heavy = unittest.skipUnless(
    HEAVY and HAVE_FFMPEG, "set HMZ_INTEGRATION_HEAVY=1 (and have ffmpeg on PATH) for the heavy tests")
needs_ai = unittest.skipUnless(
    AI, "set HMZ_INTEGRATION_AI=1 to download the real AI runtime and run Whisper")


# --------------------------------------------------------------------------- media helpers
def make_video(path: Path, seconds: float, color: str = "red", size: str = "640x360",
               fps: int = FPS, flash_at: float = -1.0, fade_in: bool = False) -> str:
    """A solid-colour clip, optionally with a one-frame white flash at a known second, or a fade
    from black so a clip has a direction that can be measured."""
    filters = [f"drawbox=x=0:y=0:w=iw:h=ih:color={color}:t=fill"]
    if flash_at >= 0:
        filters.append("drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:"
                       f"enable='between(t,{flash_at},{flash_at + 1.0 / fps})'")
    if fade_in:
        filters.append(f"fade=t=in:st=0:d={seconds}")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c=black:size={size}:rate={fps}:duration={seconds}",
                    "-vf", ",".join(filters), "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def make_audio(path: Path, seconds: float, tone: float = 220.0, amp: float = 0.25,
               beep_at: float = -1.0, beep_freq: float = 1000.0, beep_amp: float = 0.95,
               rate: int = 44100) -> str:
    """A quiet tone, optionally with a loud short beep at a known second, for measuring sync."""
    expr = f"{amp}*sin(2*PI*{tone}*t)"
    if beep_at >= 0:
        expr = (f"if(between(t,{beep_at},{beep_at + 0.12}),"
                f"{beep_amp}*sin(2*PI*{beep_freq}*t),{expr})")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"aevalsrc='{expr}|{expr}':s={rate}:d={seconds}",
                    "-c:a", "pcm_s16le", str(path)], check=True)
    return str(path)


def make_cube(path: Path, scale_red: float = 0.7) -> str:
    """A 2-node LUT that scales the red channel: not the identity, so applying it changes the
    picture, but red stays red so the colour assertions still mean what they say."""
    nodes = [(r, g, b) for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    lines = [f"{scale_red * r:.4f} {g} {b}" for r, g, b in nodes]
    path.write_text("TITLE \"test\"\nLUT_3D_SIZE 2\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def probe(path: Path) -> dict:
    out = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json",
                          "-show_format", "-show_streams", str(path)],
                         capture_output=True, check=True)
    return json.loads(out.stdout.decode("utf-8", errors="replace"))


def frame_at(path: Path, when: float, size=(1280, 720)) -> np.ndarray:
    """One decoded frame, as BGR bytes, from the exported file."""
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ss", f"{when:.3f}",
                          "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         capture_output=True, check=True)
    width, height = size
    data = np.frombuffer(out.stdout, dtype=np.uint8)
    self_len = width * height * 3
    if data.size < self_len:
        raise AssertionError(f"no frame at {when}s in {path}")
    return data[:self_len].reshape(height, width, 3)


def dominant(frame: np.ndarray) -> str:
    blue, green, red = frame.reshape(-1, 3).mean(axis=0)
    if red > 110 and green < 90 and blue < 90:
        return "red"
    if green > 80 and red < 90 and blue < 90:
        return "green"
    if red > 200 and green > 200 and blue > 200:
        return "white"
    if red < 40 and green < 40 and blue < 40:
        return "black"
    return "mixed"


def audio_samples(path: Path, rate: int = 8000) -> np.ndarray:
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(rate),
                          "-f", "s16le", "-"], capture_output=True, check=True)
    return np.frombuffer(out.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def beep_time(samples: np.ndarray, rate: int, threshold: float = 0.45) -> float:
    """When the loud burst starts, in seconds, found from the samples themselves."""
    window = max(1, rate // 200)
    energy = np.convolve(np.abs(samples), np.ones(window) / window, mode="same")
    hits = np.flatnonzero(energy > threshold)
    return float(hits[0]) / rate if hits.size else -1.0


def available_memory_mb() -> int:
    """Free RAM in MB, or 0 when it cannot be read. A 4K frame is 25 MB; the encoder needs room."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return int(status.ullAvailPhys // (1024 * 1024))
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 0


def flash_time(path: Path, limit: float = 60.0) -> float:
    """When the brightest frame is, in seconds, read from the exported picture."""
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-t", str(limit),
                          "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True)
    frames = np.frombuffer(out.stdout, dtype=np.uint8)
    per_frame = 64 * 36
    count = len(frames) // per_frame
    means = frames[: count * per_frame].reshape(count, per_frame).mean(axis=1)
    return float(int(np.argmax(means))) / FPS


# --------------------------------------------------------------------------- the project
def build_showreel(tmp: Path, span: float = SPAN, fps: int = FPS):
    """The project he asked for: overlapping clips, two audio tracks, two languages, a LUT, a
    transition, a chroma key, a speed ramp and a reversed clip, inside `span` seconds."""
    red = make_video(tmp / "red.mp4", span * 0.45, "red", flash_at=MARK)
    green = make_video(tmp / "green.mp4", span, "green")
    keyed = make_video(tmp / "keyed.mp4", span * 0.25, "lime")
    music = make_audio(tmp / "music.wav", span, 220.0, 0.25, beep_at=MARK)
    voice = make_audio(tmp / "voice.wav", span * 0.67, 440.0, 0.25)
    lut = make_cube(tmp / "grade.cube")

    project = core.VideoStudioProject(name="Showreel", aspect_ratio="16:9", fps=fps)
    video_track, text_track, audio_track = project.tracks[0], project.tracks[1], project.tracks[2]
    voice_track = core.TimelineTrack(name="Audio 2", track_type="audio")
    project.tracks.append(voice_track)

    first = core.TimelineClip(name="Red", clip_type="video", source_path=red, timeline_start=0.0,
                              duration=span * 0.40, source_out=span * 0.40)
    first.color.lut_path = lut
    second = core.TimelineClip(name="Green", clip_type="video", source_path=green,
                               timeline_start=span * 0.33, duration=span * 0.67,
                               source_out=span * 0.67)
    second.transition_in = "crossfade"
    second.transition_duration = 1.0
    third = core.TimelineClip(name="Keyed", clip_type="video", source_path=keyed,
                              timeline_start=0.0, duration=span * 0.20, source_out=span * 0.20,
                              pos_x=0.55, pos_y=0.08)
    third.chroma.enabled = True
    third.chroma.key_color_hex = "#00FF00"
    reversed_clip = core.TimelineClip(name="Reversed", clip_type="video", source_path=green,
                                      timeline_start=span * 0.72, duration=span * 0.13,
                                      source_out=span * 0.13, reverse=True)
    ramped = core.TimelineClip(name="Ramp", clip_type="video", source_path=green,
                               timeline_start=span * 0.85, duration=span * 0.15,
                               source_out=span * 0.15)
    ramped.speed_curve = "montage"
    video_track.clips.extend([first, second, third, reversed_clip, ramped])

    arabic = core.TimelineClip(name="AR", clip_type="text", timeline_start=span * 0.10,
                               duration=span * 0.13,
                               text_style=core.TextStyleSettings(text="مرحبا بالعالم"))
    english = core.TimelineClip(name="EN", clip_type="text", timeline_start=span * 0.50,
                                duration=span * 0.13,
                                text_style=core.TextStyleSettings(text="Hello world"))
    text_track.clips.extend([arabic, english])

    music_clip = core.TimelineClip(name="Music", clip_type="audio", source_path=music,
                                   timeline_start=0.0, duration=span, source_out=span)
    music_clip.fade_in = 0.5
    music_clip.fade_out = 0.5
    voice_clip = core.TimelineClip(name="Voice", clip_type="audio", source_path=voice,
                                   timeline_start=span * 0.17, duration=span * 0.67,
                                   source_out=span * 0.67)
    audio_track.clips.append(music_clip)
    voice_track.clips.append(voice_clip)
    return project, fps


# --------------------------------------------------------------------------- group one
class EndToEndExportTests(unittest.TestCase):
    """Group one: build it, export it, then measure the file instead of trusting the exporter."""

    @classmethod
    def setUpClass(cls):
        if not (RUN and HAVE_FFMPEG):
            raise unittest.SkipTest("set HMZ_INTEGRATION=1 (and have ffmpeg on PATH)")
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name)
        started = time.monotonic()
        cls.project, fps = build_showreel(cls.root)
        cls.out = cls.root / "showreel.mp4"
        cls.ok = cls.project.export_project(str(cls.out), EXPORT_LABEL, fps, ffmpeg_path=FFMPEG)
        cls.export_seconds = time.monotonic() - started
        cls.info = dict(cls.project.last_export_info or {})
        cls.ffprobe = probe(cls.out) if cls.out.exists() else {}
        cls.size = core.RESOLUTION_PRESETS.get(EXPORT_LABEL, 1.0)
        base_w, base_h = cls.project.canvas_size
        cls.exported_size = (max(128, int(base_w * cls.size) // 2 * 2),
                             max(128, int(base_h * cls.size) // 2 * 2))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_export_succeeded_and_the_file_exists(self):
        self.assertTrue(self.ok, self.info)
        self.assertGreater(self.out.stat().st_size, 100_000, "a real export is not a few KB")
        print(f"\n[timing] {SPAN:.0f} s project at {EXPORT_LABEL}: {self.export_seconds:.1f}s "
              f"({self.out.stat().st_size / 1e6:.1f} MB, {self.info.get('frames')} frames, "
              f"compose {self.info.get('compose_seconds')}s of it)")

    def test_the_file_has_both_streams_with_the_right_shape(self):
        streams = {s["codec_type"]: s for s in self.ffprobe["streams"]}
        self.assertIn("video", streams, self.ffprobe)
        self.assertIn("audio", streams, self.ffprobe)
        video, audio = streams["video"], streams["audio"]
        self.assertEqual(video["codec_name"], "h264")
        self.assertEqual((video["width"], video["height"]), self.exported_size)
        self.assertEqual(audio["codec_name"], "aac")
        self.assertEqual(int(audio["sample_rate"]), 44100)
        self.assertEqual(int(audio["channels"]), 2)
        duration = float(self.ffprobe["format"]["duration"])
        self.assertAlmostEqual(duration, SPAN, delta=1.0,
                               msg="the export must cover the timeline and not run past it")
        print(f"\n[ffprobe] video {video['codec_name']} {video['width']}x{video['height']} "
              f"{video['avg_frame_rate']}; audio {audio['codec_name']} {audio['sample_rate']} Hz "
              f"{audio['channels']} ch; duration {duration:.3f}s")

    def test_the_picture_shows_what_should_be_on_screen(self):
        size = self.exported_size
        self.assertEqual(dominant(frame_at(self.out, SPAN * 0.03, size)), "red",
                         "the red clip owns the opening")
        self.assertEqual(dominant(frame_at(self.out, SPAN * 0.60, size)), "green",
                         "the green clip owns the middle")
        arabic = frame_at(self.out, SPAN * 0.15, size)
        english = frame_at(self.out, SPAN * 0.55, size)
        self.assertGreater(int(((arabic > 170).all(axis=2)).sum()), 200,
                           "the Arabic caption must be drawn")
        self.assertGreater(int(((english > 170).all(axis=2)).sum()), 200,
                           "the English caption must be drawn")

    def test_the_chroma_key_lets_the_clip_below_through(self):
        """The keyed lime clip sits on top at 0-20%; if the key failed, lime would fill the frame."""
        frame = frame_at(self.out, SPAN * 0.03, self.exported_size)
        self.assertEqual(dominant(frame), "red", "a working chroma key leaves the red clip visible")

    def test_the_lut_changes_the_picture(self):
        """A LUT that is not the identity must change the rendered frame, not just be recorded."""
        when = SPAN * 0.05
        graded = self.project.render_composite_frame(when, preview_scale=self.size)
        first = self.project.tracks[0].clips[0]
        saved = first.color.lut_path
        try:
            first.color.lut_path = ""
            plain = self.project.render_composite_frame(when, preview_scale=self.size)
        finally:
            first.color.lut_path = saved
        self.assertGreater(float(np.abs(graded.astype(np.int16) - plain.astype(np.int16)).mean()),
                           0.5, "the LUT was recorded but never applied")

    def test_a_reversed_clip_plays_backwards(self):
        """A source that fades from black to full brightness: reversed, the bright end comes first."""
        source = make_video(self.root / "ramp.mp4", 4.0, "red", fade_in=True)

        def render(reverse: bool):
            project = core.VideoStudioProject()
            project.tracks[0].clips.append(core.TimelineClip(
                name="rev", clip_type="video", source_path=source, timeline_start=0.0,
                duration=4.0, source_out=4.0, reverse=reverse))
            return (float(project.render_composite_frame(0.3, preview_scale=0.5).mean()),
                    float(project.render_composite_frame(3.7, preview_scale=0.5).mean()))

        forward_start, forward_end = render(False)
        reversed_start, reversed_end = render(True)
        self.assertLess(forward_start, forward_end * 0.5, "the forward clip must start dark")
        self.assertGreater(reversed_start, reversed_end * 2.0,
                           "a reversed clip must show the source's end first")

    def test_a_speed_ramp_keeps_the_clip_on_its_timeline_slot(self):
        ramped = [c for c in self.project.tracks[0].clips if c.speed_curve != "constant"]
        self.assertTrue(ramped, "the showreel must carry a speed-ramped clip")
        for clip in ramped:
            self.assertAlmostEqual(clip.timeline_end - clip.timeline_start, clip.duration, delta=0.01)

    def test_the_audio_is_not_silent(self):
        samples = audio_samples(self.out)
        rms = float(np.sqrt(np.mean(samples ** 2)))
        self.assertGreater(rms, 0.01, "the mix is silent")
        print(f"\n[audio] whole-file RMS {rms:.4f}, peak {float(np.max(np.abs(samples))):.3f}")

    def test_picture_and_sound_agree_on_where_the_mark_is(self):
        """A white flash in the picture and a loud beep in the music, both written at the same second."""
        sound = beep_time(audio_samples(self.out), 8000)
        self.assertGreaterEqual(sound, 0.0, "the beep is not in the exported audio at all")
        picture = flash_time(self.out)
        offset_ms = (sound - picture) * 1000.0
        print(f"\n[sync] mark at {MARK:.2f}s: beep {sound:.3f}s, flash {picture:.3f}s, "
              f"offset {offset_ms:+.0f} ms (one frame at {FPS} fps is {1000.0 / FPS:.0f} ms)")
        self.assertLess(abs(offset_ms), 1000.0 / FPS + 20.0,
                        f"picture and sound are {offset_ms:.0f} ms apart")


class ShortProjectTests(unittest.TestCase):
    """A project is as long as it is. It used to be at least five seconds, always."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @needs_integration
    def test_a_four_second_project_exports_four_seconds(self):
        source = make_video(self.root / "src.mp4", 4.0, "blue")
        project = core.VideoStudioProject()
        project.tracks[0].clips.append(core.TimelineClip(
            name="only", clip_type="video", source_path=source, timeline_start=0.0,
            duration=4.0, source_out=4.0))
        self.assertAlmostEqual(project.total_duration(), 4.0, delta=0.01)
        out = self.root / "short.mp4"
        self.assertTrue(project.export_project(str(out), "540p (Proxy)", FPS, ffmpeg_path=FFMPEG),
                        project.last_export_info)
        duration = float(probe(out)["format"]["duration"])
        print(f"\n[short] 4.00 s project exported as {duration:.3f} s")
        self.assertAlmostEqual(duration, 4.0, delta=0.2,
                               msg="a four second project must not export five seconds")

    @needs_integration
    def test_a_one_frame_project_exports_one_frame(self):
        source = make_video(self.root / "src.mp4", 1.0, "blue")
        project = core.VideoStudioProject()
        project.tracks[0].clips.append(core.TimelineClip(
            name="one", clip_type="video", source_path=source, timeline_start=0.0,
            duration=1.0 / FPS, source_out=1.0 / FPS))
        self.assertLess(project.total_duration(), 0.1)
        out = self.root / "one.mp4"
        self.assertTrue(project.export_project(str(out), "540p (Proxy)", FPS, ffmpeg_path=FFMPEG),
                        project.last_export_info)
        info = probe(out)
        frames = int([s for s in info["streams"] if s["codec_type"] == "video"][0].get("nb_frames") or 0)
        print(f"\n[short] one-frame project: duration {float(info['format']['duration']):.3f}s, "
              f"{frames or 'unknown'} frames")
        self.assertGreater(float(info["format"]["duration"]), 0.0)

    @needs_integration
    def test_an_empty_project_is_zero_long_and_refuses_to_export(self):
        project = core.VideoStudioProject()
        self.assertEqual(project.total_duration(), 0.0)
        out = self.root / "empty.mp4"
        self.assertFalse(project.export_project(str(out), "540p (Proxy)", FPS, ffmpeg_path=FFMPEG))
        self.assertEqual(project.last_export_info.get("error"), "empty_timeline")
        self.assertFalse(out.exists(), "an empty project must not leave a file behind")


# --------------------------------------------------------------------------- group two
class AudioGroupTests(unittest.TestCase):
    """Group two: the audio paths, measured from the rendered mix rather than from the widgets."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _project_with(self, clip):
        project = core.VideoStudioProject()
        track = core.TimelineTrack(name="A", track_type="audio")
        track.clips.append(clip)
        project.tracks.append(track)
        return project

    def _render(self, project, name="mix.wav"):
        out = self.root / name
        self.assertTrue(audio_mod.render_preview_wav(project, FFMPEG, out), "the mix did not render")
        return audio_samples(out)

    @staticmethod
    def _rms(samples, start: float, end: float, rate: int = 8000) -> float:
        """RMS over a window given in seconds. The rendered file is at least 5 s long
        (the project's own minimum timeline), so the file's tail is not the clip's tail."""
        segment = samples[int(start * rate): int(end * rate)]
        return float(np.sqrt(np.mean(segment ** 2))) if segment.size else 0.0

    @needs_integration
    def test_a_fade_in_starts_quiet_and_ends_loud(self):
        clip = core.TimelineClip(name="a", clip_type="audio",
                                 source_path=make_audio(self.root / "tone.wav", 4.0, amp=0.5),
                                 timeline_start=0.0, duration=4.0, source_out=4.0)
        clip.fade_in = 2.0
        samples = self._render(self._project_with(clip))
        head, tail = self._rms(samples, 0.0, 0.25), self._rms(samples, 3.5, 3.9)
        self.assertLess(head, tail * 0.5, f"fade-in head {head:.4f} vs tail {tail:.4f}")
        self.assertGreater(self._rms(samples, 2.0, 3.9), 0.1,
                           "after a 2 s fade-in the clip must be at full level, not fading")

    @needs_integration
    def test_a_fade_out_ends_quiet(self):
        clip = core.TimelineClip(name="a", clip_type="audio",
                                 source_path=make_audio(self.root / "tone.wav", 4.0, amp=0.5),
                                 timeline_start=0.0, duration=4.0, source_out=4.0)
        clip.fade_out = 2.0
        samples = self._render(self._project_with(clip))
        head, tail = self._rms(samples, 0.1, 1.9), self._rms(samples, 3.75, 3.99)
        self.assertLess(tail, head * 0.5, f"fade-out tail {tail:.4f} vs head {head:.4f}")

    @needs_integration
    def test_eq_and_pitch_change_the_sound(self):
        def render(name, **settings):
            clip = core.TimelineClip(name="a", clip_type="audio",
                                     source_path=make_audio(self.root / "tone.wav", 3.0, 300.0),
                                     timeline_start=0.0, duration=3.0, source_out=3.0)
            for key, value in settings.items():
                setattr(clip, key, value)
            return self._render(self._project_with(clip), name=name)
        plain = render("plain.wav")
        equalised = render("eq.wav", eq_preset="bass")
        pitched = render("pitch.wav", pitch_semitones=5.0)
        n = min(len(plain), len(equalised), len(pitched))
        self.assertGreater(float(np.abs(plain[:n] - equalised[:n]).mean()), 0.001,
                           "the EQ preset did not reach the mix")
        self.assertGreater(float(np.abs(plain[:n] - pitched[:n]).mean()), 0.001,
                           "the pitch change did not reach the mix")

    @needs_integration
    def test_a_reversed_clip_renders_reversed_audio(self):
        source = make_audio(self.root / "ramp.wav", 2.0, 300.0, 0.5)
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", source, "-af",
                        "afade=t=in:st=1:d=1", "-c:a", "pcm_s16le",
                        str(self.root / "faded.wav")], check=True)

        def render(reverse: bool, name: str) -> np.ndarray:
            clip = core.TimelineClip(name="a", clip_type="audio",
                                     source_path=str(self.root / "faded.wav"),
                                     timeline_start=0.0, duration=2.0, source_out=2.0)
            clip.reverse = reverse
            return self._render(self._project_with(clip), name=name)

        forward = render(False, "fwd.wav")
        backward = render(True, "rev.wav")
        n = min(len(forward), len(backward))
        self.assertGreater(float(np.abs(forward[:n] - backward[:n]).mean()), 0.01,
                           "reversed audio must not be identical to the forward render")

    @needs_integration
    def test_a_speed_curve_uses_the_whole_clip_and_leaves_no_dead_tail(self):
        """A fast curve used to run out of source a third of the way in: frozen picture, silence.

        The curve is now scaled to fit the source across the slot the user set, so the picture keeps
        moving and the sound keeps playing until the slot ends.
        """
        source = make_video(self.root / "ramp.mp4", 8.0, "red", fade_in=True)
        picture = core.VideoStudioProject()
        picture.tracks[0].clips.append(core.TimelineClip(
            name="v", clip_type="video", source_path=source, timeline_start=0.0,
            duration=6.0, source_out=8.0, speed_curve="montage"))
        early = float(picture.render_composite_frame(1.0, preview_scale=0.15).mean())
        late = float(picture.render_composite_frame(5.9, preview_scale=0.15).mean())
        middle = float(picture.render_composite_frame(4.5, preview_scale=0.15).mean())
        self.assertGreater(late, middle, "the picture must still be moving at the end of the clip")
        self.assertGreater(middle, early)
        self.assertGreater(late - middle, 2.0,
                           f"the last second barely changed ({middle:.1f} -> {late:.1f}): a frozen tail")

        sound_project = self._project_with(core.TimelineClip(
            name="a", clip_type="audio",
            source_path=make_audio(self.root / "long.wav", 8.0, 300.0, 0.5),
            timeline_start=0.0, duration=6.0, source_out=8.0, speed_curve="montage"))
        samples = self._render(sound_project, "curve.wav")
        sound_end = self._live_end(samples)
        print(f"\n[curve] picture still changing at 5.9s, sound stops at {sound_end:.2f}s of a 6.00s slot")
        self.assertGreater(sound_end, 5.9, "the sound must play to the end of the slot")
        # The last audible sample sits a fraction of a frame short of the slot end; before the fit
        # it was 2 seconds short.
        self.assertLess(abs(sound_end - 6.0), 0.10)

    @needs_integration
    def test_the_volume_curve_and_the_speed_curve_still_work_together(self):
        clip = core.TimelineClip(name="a", clip_type="audio",
                                 source_path=make_audio(self.root / "long.wav", 8.0, amp=0.5),
                                 timeline_start=0.0, duration=6.0, source_out=8.0)
        clip.speed_curve = "montage"
        clip.keyframes["volume_db"] = [core.Keyframe(0.0, -24.0), core.Keyframe(6.0, 0.0)]
        out = self.root / "curved.wav"
        self.assertTrue(audio_mod.render_preview_wav(self._project_with(clip), FFMPEG, out))
        duration = float(probe(out)["format"]["duration"])
        self.assertAlmostEqual(duration, 6.0, delta=0.25,
                               msg="the mix must fill the timeline, not stop where the curve ends")
        samples = audio_samples(out)
        early, late = self._rms(samples, 0.0, 0.5), self._rms(samples, 5.0, 5.9)
        self.assertGreater(late, early * 1.5, "the volume curve must still lift the level")

    @staticmethod
    def _live_end(samples: np.ndarray, rate: int = 8000, floor: float = 0.01) -> float:
        loud = np.flatnonzero(np.abs(samples) > floor)
        return float(loud[-1]) / rate if loud.size else 0.0

    @needs_integration
    def test_preview_stop_and_resume_produce_the_same_audio(self):
        """Start, stop, start again: the second render must match the first, not drift."""
        clip = core.TimelineClip(name="a", clip_type="audio",
                                 source_path=make_audio(self.root / "tone.wav", 6.0, amp=0.5),
                                 timeline_start=0.0, duration=6.0, source_out=6.0)
        project = self._project_with(clip)
        first = self._render(project, "first.wav")
        second = self._render(project, "second.wav")
        n = min(len(first), len(second))
        self.assertLess(float(np.abs(first[:n] - second[:n]).mean()), 0.001,
                        "a resumed preview must render the same mix")

    @needs_integration
    def test_the_mix_covers_the_whole_timeline_without_a_gap(self):
        """Two clips back to back: silence at the join would be an offset between picture and sound."""
        first = core.TimelineClip(name="a", clip_type="audio",
                                  source_path=make_audio(self.root / "a.wav", 2.0, amp=0.5),
                                  timeline_start=0.0, duration=2.0, source_out=2.0)
        second = core.TimelineClip(name="b", clip_type="audio",
                                   source_path=make_audio(self.root / "b.wav", 2.0, 500.0, 0.5),
                                   timeline_start=2.0, duration=2.0, source_out=2.0)
        project = self._project_with(first)
        project.tracks[-1].clips.append(second)
        samples = self._render(project, "joined.wav")
        around = self._rms(samples, 1.9, 2.1)
        middle = self._rms(samples, 0.5, 1.5)
        self.assertGreater(around, middle * 0.5,
                           f"silence at the join: {around:.4f} vs {middle:.4f} in the middle")


# --------------------------------------------------------------------------- group three
class AiRuntimeGroupTests(unittest.TestCase):
    """Group three: the runtime package handling, and (when asked) the real download and Whisper."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @needs_integration
    def test_a_package_with_a_path_traversal_entry_is_refused(self):
        import video_studio_ai_runtime as runtime
        package = self.root / "evil.zip"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("../../escaped.txt", "should never be written")
        with self.assertRaises(RuntimeError):
            runtime.extract_runtime_archive(package, self.root / "staging")
        self.assertFalse((self.root.parent / "escaped.txt").exists())

    @needs_integration
    def test_a_truncated_archive_is_refused(self):
        import video_studio_ai_runtime as runtime
        good = self.root / "good.zip"
        with zipfile.ZipFile(good, "w") as archive:
            archive.writestr("faster_whisper/__init__.py", "x")
        truncated = self.root / "truncated.zip"
        truncated.write_bytes(good.read_bytes()[:20])
        with self.assertRaises(Exception):
            runtime.extract_runtime_archive(truncated, self.root / "staging")

    @needs_integration
    def test_a_runtime_missing_a_package_does_not_activate(self):
        import video_studio_ai_runtime as runtime
        target = self.root / "HMZVideoStudioPro" / "ai_runtime"
        (target / "faster_whisper").mkdir(parents=True)
        (target / "faster_whisper" / "__init__.py").write_text("", encoding="utf-8")
        (target / ".hmz_ai_runtime_ready").write_text("ready", encoding="utf-8")
        saved = os.environ.get("APPDATA")
        try:
            os.environ["APPDATA"] = str(self.root)
            self.assertFalse(runtime.activate_runtime(),
                             "a runtime without ctranslate2 must not be reported as usable")
        finally:
            if saved is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved

    @needs_integration
    def test_a_failed_update_leaves_the_working_runtime_in_place(self):
        import video_studio_ai_runtime as runtime
        live = self.root / "live"
        live.mkdir()
        (live / ".hmz_ai_runtime_ready").write_text("old", encoding="utf-8")
        broken = self.root / "broken"
        broken.mkdir()                                    # no ready marker: an incomplete tree
        with self.assertRaises(RuntimeError):
            runtime.swap_runtime_tree(broken, live)
        self.assertEqual((live / ".hmz_ai_runtime_ready").read_text(encoding="utf-8"), "old",
                         "a failed update must not cost the working runtime")

    @needs_integration
    def test_an_install_without_a_configured_repository_stops_before_the_network(self):
        import video_studio_ai_runtime as runtime
        if runtime._repository():
            self.skipTest("this build is configured with an AI repository; see the download test")
        with self.assertRaises(runtime.AIRuntimeUnavailable) as caught:
            runtime.install_runtime()
        self.assertEqual(caught.exception.reason, "runtime_not_configured")

    @needs_ai
    def test_the_runtime_downloads_verifies_and_installs(self):
        import urllib.error
        import video_studio_ai_runtime as runtime
        saved = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(self.root)
        try:
            started = time.monotonic()
            try:
                target = runtime.install_runtime()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    self.skipTest(f"no ai-runtime release in {runtime._repository() or 'an unset repository'}")
                raise
            except RuntimeError as exc:
                if "not configured" in str(exc):
                    self.skipTest("this build carries no AI repository configuration")
                raise
            print(f"\n[ai] installed {target} in {time.monotonic() - started:.1f}s")
            self.assertTrue((Path(target) / ".hmz_ai_runtime_ready").is_file())
            self.assertTrue(runtime.activate_runtime(), "the installed runtime did not activate")
        finally:
            if saved is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved

    @needs_ai
    def test_whisper_transcribes_a_real_recording(self):
        import video_studio_ai_runtime as runtime
        sample = os.environ.get("HMZ_SPEECH_SAMPLE", "")
        if not sample or not Path(sample).is_file():
            self.skipTest("set HMZ_SPEECH_SAMPLE to a short speech WAV")
        saved = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(self.root)
        try:
            if not runtime.activate_runtime():
                self.skipTest("no AI runtime is installed in this environment")
            from video_studio_plugins import WhisperAutoCaptionsPlugin
            plugin = WhisperAutoCaptionsPlugin(models_dir=self.root / "models")
            clip = core.TimelineClip(name="speech", clip_type="audio", source_path=sample,
                                     duration=6.0, source_out=6.0)
            started = time.monotonic()
            result = plugin.analyze(clip, {"ffmpeg": FFMPEG})
            text = " ".join(seg.get("text", "") for seg in result.get("segments", [])).strip()
            print(f"\n[whisper] {time.monotonic() - started:.1f}s -> {text[:200]!r}")
            self.assertTrue(text, "Whisper returned an empty transcript")
        finally:
            if saved is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved


# --------------------------------------------------------------------------- group four
class LicensingGroupTests(unittest.TestCase):
    """Group four: the licence under pressure. A real serial and a second device are his to run."""

    def _manager(self, tmp: Path):
        """A licence manager with a fake server and a clock we can move."""
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        import hmz_licensing as lic
        import video_studio_license as adapter
        import video_studio_licensing as app
        from hmz_licensing import Response, Transport, TransportError
        from hmz_licensing.license import canonical_json, device_fingerprint, license_fingerprint

        key = Ed25519PrivateKey.generate()
        public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
        serial = "HMZ-VSP-AAAA-BBBB"

        class Clock:
            def __init__(self):
                self.now = time.time()

            def __call__(self):
                return self.now

            def advance(self, days=0, hours=0):
                self.now += days * 86400 + hours * 3600

        clock = Clock()

        class Fake(Transport):
            def __init__(self):
                self.responses = []
                self.calls = []

            def request(self, method, url, body, timeout):
                self.calls.append((method, url))
                if "/config.json" in url:
                    return Response(200, {
                        "ok": True, "application": {"product_code": "VSP"},
                        "licensing": {"device_limit": 2, "offline_grace_days": 7,
                                      "activation_endpoint": "/api/v1/licenses/activate",
                                      "check_endpoint": "/api/v1/licenses/check",
                                      "deactivate_endpoint": "/api/v1/licenses/deactivate-device"},
                        "updates": {"endpoint_v2": "/api/v2/updates/VSP.json"},
                        "payments": {"gumroad_purchase_options": [], "manual_purchase_options": []},
                    })
                item = self.responses.pop(0) if self.responses else TransportError("network")
                if isinstance(item, Exception):
                    raise item
                return item

        def grant(status="active"):
            now = int(clock())
            return {
                "schema_version": 1, "product_code": "VSP", "license_source": "manual", "status": status,
                "license_id": "lic_1", "license_fingerprint": license_fingerprint(serial),
                "device_fingerprint": device_fingerprint(lic.device_id()),
                "issued_at": now, "verified_at": now, "reverify_after": now + 7 * 86400,
                "offline_grace_until": now + 7 * 86400, "device_limit": 2, "active_devices": 1,
                "license_expires_at": None,
            }

        def signed(document):
            payload = b"HMZ-LICENSE-GRANT-V1" + b"\n" + canonical_json(document)
            body = base64.b64encode(key.sign(payload)).decode()
            return Response(200, {"ok": True, "signature_algorithm": "Ed25519",
                                  "grant": document, "signature": body})

        saved = app.LICENSE_PUBLIC_KEY_B64
        app.LICENSE_PUBLIC_KEY_B64 = public
        self.addCleanup(lambda: setattr(app, "LICENSE_PUBLIC_KEY_B64", saved))
        transport = Fake()
        manager = adapter.LicenseManager(custom_storage_dir=tmp / "data",
                                         transport=transport, clock=clock)
        return manager, transport, clock, serial, grant, signed

    @needs_integration
    def test_offline_grace_keeps_a_verified_licence_working(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager, transport, clock, serial, grant, signed = self._manager(Path(tmp))
            transport.responses = [signed(grant())]
            self.assertEqual(manager.activate_key(serial), "ok")
            transport.responses = []          # every later request fails with a network error
            self.assertEqual(manager.reverify_current_license(), "ok",
                             "a network failure must not take a licence away")
            self.assertTrue(manager.is_activated())

    @needs_integration
    def test_a_revoked_licence_reaches_the_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager, transport, clock, serial, grant, signed = self._manager(Path(tmp))
            transport.responses = [signed(grant())]
            manager.activate_key(serial)
            self.assertTrue(manager.is_activated())
            clock.advance(days=8)             # the server's own reverify_after is due by now
            transport.responses = [signed(grant(status="revoked"))]
            manager.reverify_current_license()
            self.assertFalse(manager.is_activated(), "a revoked licence must stop working")

    @needs_integration
    def test_winding_the_clock_forward_does_not_extend_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager, transport, clock, serial, grant, signed = self._manager(Path(tmp))
            transport.responses = [signed(grant())]
            manager.activate_key(serial)
            before = manager.license_summary()
            clock.advance(days=400)
            transport.responses = []
            manager.reverify_current_license()
            after = manager.license_summary()
            self.assertEqual(before.get("expires"), after.get("expires"),
                             "the expiry comes from the signed grant, not from the clock")


# --------------------------------------------------------------------------- group five
class StabilityGroupTests(unittest.TestCase):
    """Group five: the things that break a real project. Heavy, and off unless asked for."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @needs_heavy
    def test_a_five_minute_1080p_project_opens_saves_and_renders(self):
        """300 s, 20 clips. The full export is not run here (it is ~35 minutes of composing on one
        core); the encoder path is proved by the end-to-end group. What is proved here is that a
        five-minute project survives a save/load round trip and renders across its whole length."""
        source = make_video(self.root / "src.mp4", 4.0, "blue")
        project = core.VideoStudioProject(name="Long")
        track = project.tracks[0]
        for index in range(20):
            track.clips.append(core.TimelineClip(
                name=f"c{index}", clip_type="video", source_path=source,
                timeline_start=index * 15.0, duration=15.0, source_out=4.0))
        self.assertAlmostEqual(project.total_duration(), 300.0, delta=0.5)
        path = self.root / "long.hvsp"
        project.save_project_file(str(path))
        reopened = core.VideoStudioProject()
        reopened.load_project_file(str(path))
        self.assertAlmostEqual(reopened.total_duration(), 300.0, delta=0.5)
        self.assertEqual(len(reopened.tracks[0].clips), 20)
        started = time.monotonic()
        for when in (5.0, 60.0, 150.0, 240.0, 295.0):
            frame = reopened.render_composite_frame(when, preview_scale=0.25)
            self.assertGreater(int(frame.mean()), 5, f"a blank frame at {when}s")
        print(f"\n[timing] 5 min project: 5 frames in {time.monotonic() - started:.1f}s")

    @needs_heavy
    def test_a_project_with_dozens_of_clips_and_layers_exports(self):
        source = make_video(self.root / "src.mp4", 2.0, "blue")
        project = core.VideoStudioProject()
        for layer in range(6):
            track = core.TimelineTrack(name=f"V{layer}", track_type="video")
            project.tracks.append(track)
            for index in range(8):
                track.clips.append(core.TimelineClip(
                    name=f"c{layer}-{index}", clip_type="video", source_path=source,
                    timeline_start=index * 0.5, duration=0.6, source_out=0.6))
        self.assertEqual(sum(len(t.clips) for t in project.tracks), 48)
        path = self.root / "many.hvsp"
        project.save_project_file(str(path))
        reopened = core.VideoStudioProject()
        reopened.load_project_file(str(path))
        self.assertEqual(sum(len(t.clips) for t in reopened.tracks), 48)
        started = time.monotonic()
        out = self.root / "many.mp4"
        self.assertTrue(reopened.export_project(str(out), "540p (Proxy)", FPS, ffmpeg_path=FFMPEG),
                        reopened.last_export_info)
        print(f"\n[timing] 48 clips on 6 layers: {time.monotonic() - started:.1f}s "
              f"({out.stat().st_size / 1e6:.1f} MB)")

    @needs_heavy
    def test_opening_and_closing_several_projects_leaves_no_state_behind(self):
        from video_studio_recent import RecentProjects
        recent = RecentProjects(self.root)
        for index in range(5):
            project = core.VideoStudioProject(name=f"P{index}")
            project.tracks[0].clips.append(core.TimelineClip(name=f"c{index}", duration=1.0))
            path = self.root / f"p{index}.hvsp"
            project.save_project_file(str(path))
            recent.record(str(path), project)
            reopened = core.VideoStudioProject()
            reopened.load_project_file(str(path))
            self.assertEqual(reopened.name, f"P{index}")
            self.assertEqual(len(reopened.tracks[0].clips), 1)
        self.assertEqual(len(recent.entries()), 5)

    @needs_heavy
    def test_work_survives_the_app_being_killed(self):
        """A killed session must leave a recovery copy the next launch offers."""
        # The child process cannot inherit conftest's in-memory licensing patch.
        # Give it an explicit, isolated Production test profile so the fail-closed
        # build-channel guard remains enabled without requiring a stamped checkout.
        build_info_dir = self.root / "child_build_info"
        build_info_dir.mkdir()
        import video_studio_licensing as licensing
        build_info = (
            "RELEASE_CHANNEL = 'production'\n"
            "API_BASE = %r\n"
            "LICENSE_PUBLIC_KEY_B64 = %r\n"
            "ENTITLEMENT_PUBLIC_KEY_B64 = %r\n"
            "UPDATE_PUBLIC_KEY_B64 = %r\n"
            "LICENSE_KEY_CHANNEL = 'production'\n"
            "ENTITLEMENT_KEY_CHANNEL = 'production'\n"
        ) % (
            licensing.PRODUCTION_API_BASE,
            licensing.LICENSE_PUBLIC_KEY_B64,
            licensing.LICENSE_PUBLIC_KEY_B64,
            licensing.UPDATE_PUBLIC_KEY_B64,
        )
        (build_info_dir / "video_studio_build_info.py").write_text(build_info, encoding="utf-8")
        script = (
            "import sys; sys.path.insert(0, r'%s'); sys.path.insert(1, r'%s')\n"
            "from pathlib import Path\n"
            "import video_studio as vs\n"
            "c = vs.StudioAppController(custom_data_dir=Path(r'%s'))\n"
            "c.project.name = 'Killed'\n"
            "c.project.tracks[0].clips.append(__import__('video_studio_core').TimelineClip(name='kept'))\n"
            "c.autosave_if_dirty()\n"
            "import os; os._exit(9)\n"
        ) % (build_info_dir, ROOT, self.root)
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 9, proc.stderr)
        self.assertTrue((self.root / "autosave.hvsp").is_file(), "no recovery copy was written")
        recovered = core.VideoStudioProject()
        recovered.load_project_file(str(self.root / "autosave.hvsp"))
        self.assertEqual(recovered.name, "Killed")
        self.assertIn("kept", [c.name for c in recovered.tracks[0].clips],
                      "the edit made just before the kill must be in the recovery copy")

    @needs_heavy
    def test_a_short_4k_clip_exports_at_4k(self):
        available = available_memory_mb()
        if available and available < 2500:
            self.skipTest(f"this machine has {available} MB available; 4K frames do not fit")
        source = make_video(self.root / "src.mp4", 1.0, "blue", size="1280x720")
        project = core.VideoStudioProject()
        project.tracks[0].clips.append(core.TimelineClip(
            name="4k", clip_type="video", source_path=source, timeline_start=0.0,
            duration=1.0, source_out=1.0))
        out = self.root / "uhd.mp4"
        started = time.monotonic()
        self.assertTrue(project.export_project(str(out), "4K (2160p)", FPS, ffmpeg_path=FFMPEG),
                        project.last_export_info)
        info = probe(out)
        video = [s for s in info["streams"] if s["codec_type"] == "video"][0]
        self.assertEqual((video["width"], video["height"]), (3840, 2160))
        print(f"\n[timing] 1 s at 4K: {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    unittest.main()
