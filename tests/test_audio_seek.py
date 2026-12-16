# -*- coding: utf-8 -*-
"""The audio mix seeks into each source instead of decoding it from zero.

Measured on a 120 s timeline whose clips start 25 minutes into their sources: building the preview
mix went from 9.6 s to 0.7 s. This test proves the seek does not move the audio: a tone that lives
at 2.0-3.0 s in the source, used as a clip starting at source_in=2.0 and placed at 0.5 s on the
timeline, must come out at 0.5-1.5 s in the mix and nowhere else.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from video_studio_core import TimelineClip, VideoStudioProject  # noqa: E402
from video_studio_ffmpeg import build_audio_mix, clip_audio_chain  # noqa: E402

FFMPEG = shutil.which("ffmpeg") or "/opt/instinct/media/bin/ffmpeg"


def _tone_source(path: Path) -> None:
    subprocess.run([FFMPEG, "-v", "error", "-y",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=6",
                    "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
                    "-filter_complex", "[1:a]adelay=2000|2000[t];[0:a][t]amix=inputs=2:duration=first:normalize=0[a]",
                    "-map", "[a]", "-c:a", "pcm_s16le", str(path)], check=True)


def _rms(path: Path, start: float, end: float) -> float:
    with wave.open(str(path), "rb") as wf:
        rate, n = wf.getframerate(), wf.getnframes()
        wf.setpos(min(n, int(start * rate)))
        raw = wf.readframes(max(1, int((end - start) * rate)))
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(data ** 2))) if data.size else 0.0


@unittest.skipUnless(os.path.exists(FFMPEG), "ffmpeg not available")
class AudioSeekTests(unittest.TestCase):
    def test_seeked_mix_keeps_the_clip_at_its_timeline_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "tone.wav"
            _tone_source(src)
            proj = VideoStudioProject()
            proj.tracks = [type(proj.tracks[2])(name="A1", track_type="audio")]
            proj.tracks[0].clips.append(TimelineClip(
                clip_type="audio", source_path=str(src), timeline_start=0.5, duration=1.0,
                source_in=2.0, source_out=3.0))
            out = tmp / "mix.wav"
            mix = build_audio_mix(proj, FFMPEG, 2.0, first_input_index=0)
            self.assertIsNotNone(mix)
            self.assertIn("-ss", mix["inputs"], "the source must be opened at its in-point")
            cmd = [FFMPEG, "-v", "error", "-y", *mix["inputs"], "-filter_complex", mix["filter"],
                   "-map", mix["label"], "-c:a", "pcm_s16le", "-t", "2", str(out)]
            subprocess.run(cmd, check=True)
            loud = _rms(out, 0.6, 1.4)
            quiet_before = _rms(out, 0.0, 0.4)
            quiet_after = _rms(out, 1.6, 2.0)
            self.assertGreater(loud, 0.05, "the tone must be audible where the clip sits")
            self.assertLess(quiet_before, loud * 0.2, "nothing must play before the clip starts")
            self.assertLess(quiet_after, loud * 0.2, "nothing must play after the clip ends")

    def test_chain_without_seek_still_trims_by_absolute_position(self):
        clip = TimelineClip(clip_type="audio", duration=2.0, source_in=1.5, source_out=3.5)
        self.assertIn("atrim=start=1.5000:end=3.5000", clip_audio_chain(clip))
        self.assertIn("atrim=end=2.0000", clip_audio_chain(clip, seeked=True))


if __name__ == "__main__":
    unittest.main()
