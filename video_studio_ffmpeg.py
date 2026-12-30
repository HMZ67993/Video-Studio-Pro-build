# -*- coding: utf-8 -*-
"""
HMZ Video Studio Pro — FFmpeg integration (headless, no Qt):
  * locate ffmpeg (settings choice, bundled beside the EXE, app data folder, PATH) and log which
  * optional download of the official Windows "essentials" build with SHA-256 verification
  * probing (audio stream present? version, hardware encoders)
  * audio mixdown filter graph built from the project timeline (volume, fades, speed, reverse, pitch, EQ, delay)
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

FFMPEG_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_ZIP_SHA256_URL = FFMPEG_ZIP_URL + ".sha256"
FFMPEG_DOWNLOAD_PAGE = "https://www.gyan.dev/ffmpeg/builds/"
SAMPLE_RATE = 44100

_CREATE_NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0


def _run(cmd: List[str], timeout: float = 30.0) -> Tuple[int, str]:
    """Run a command, return (returncode, stderr+stdout text). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=_CREATE_NO_WINDOW)
        return p.returncode, (p.stderr + p.stdout).decode("utf-8", errors="replace")
    except Exception as exc:  # missing binary, timeout, permission
        return -1, str(exc)


# ---------------------------------------------------------------------------
# Locate / install
# ---------------------------------------------------------------------------
def app_ffmpeg_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "ffmpeg"


FFMPEG_RESOLUTION_LOG = "ffmpeg.log"
# Which binary the application is actually running, and why. Read by the About/diagnostics path and
# by anyone answering a support report, so "no audio" can start with a fact instead of a guess.
LAST_RESOLUTION: Dict[str, str] = {"path": "", "source": "unresolved"}
_logged_resolution: Optional[str] = None


def _record_resolution(data_dir: Path, path: Optional[str], source: str) -> None:
    """Remember which ffmpeg was chosen and append a line to the app's ffmpeg.log when it changes.

    One line per change, trimmed to the last ~200 lines: a support case needs the current answer,
    not a history of every lookup. Failing to write the log must never break the lookup itself.
    """
    global _logged_resolution
    LAST_RESOLUTION["path"] = path or ""
    LAST_RESOLUTION["source"] = source
    marker = source + "|" + (path or "")
    if marker == _logged_resolution:
        return
    _logged_resolution = marker
    try:
        log = Path(data_dir) / FFMPEG_RESOLUTION_LOG
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"{stamp} ffmpeg: {path or '(none)'} [{source}]\n")
        if log.stat().st_size > 32 * 1024:
            keep = log.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            log.write_text("\n".join(keep) + "\n", encoding="utf-8")
    except OSError:
        pass


AUDIO_ONLY_SUFFIXES = (".wav", ".mp3")
SILENT_FREE_SUFFIXES = (".gif",)      # these carry no audio track, so FFmpeg is not needed for sound


def export_audio_plan(ffmpeg: Optional[str], suffix: str, has_audio: bool) -> str:
    """What an export must do about audio, decided without a dialog so it can be tested.

    "ok"          - nothing to ask: either FFmpeg is there, or this export has no sound to lose.
    "need_ffmpeg" - the project has sound and there is no runtime: ask, and let the user choose to
                    export silently (they must be told before the file is written, not after).
    "refuse"      - an audio-only export with no runtime cannot produce a file at all.

    The case that matters is "no runtime anywhere": before this, a project with sound and no FFmpeg
    fell through to a silent export, and the first the user heard of it was a video with no sound.
    """
    suffix = (suffix or "").lower()
    if ffmpeg:
        return "ok"
    if suffix in AUDIO_ONLY_SUFFIXES:
        return "refuse"
    if suffix in SILENT_FREE_SUFFIXES or not has_audio:
        return "ok"
    return "need_ffmpeg"


def application_dir() -> Optional[Path]:
    """The folder the application was started from, or None.

    One function, because two copies of `Path(os.path.abspath(sys.argv[0])).parent` is how the
    bundled-runtime lookup and the resolution order drift apart. `argv[0]` is the launcher path for
    the single-file build too, which is what makes "no ffmpeg folder" mean "this build ships none".
    """
    try:
        return Path(os.path.abspath(sys.argv[0])).parent
    except Exception:
        return None


def bundled_ffmpeg_dir(exe_dir: Optional[Path] = None) -> Optional[Path]:
    """The `ffmpeg` folder that ships beside the EXE, or None when this build has none."""
    base = Path(exe_dir) if exe_dir is not None else application_dir()
    if base is None:
        return None
    candidate = base / "ffmpeg"
    try:
        return candidate if candidate.is_dir() else None
    except OSError:
        return None


def ffmpeg_buildconf(path: str) -> str:
    """The configure line the binary reports, one line, or "" if it will not answer.

    This is the direct evidence for "which build is this": the version string says n9.1, but the
    configuration says whether GPL parts were compiled in. The build log keeps it next to the notice.
    """
    code, text = _run([path, "-hide_banner", "-buildconf"], timeout=20)
    if code != 0:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("configuration:"):
            return line
    return ""


def selftest_bundled_ffmpeg(exe_dir: Optional[Path] = None) -> Tuple[str, str]:
    """(level, message) for the build self-test: is the FFmpeg beside the EXE usable?

    Level is "PASS", "WARN" or "FAIL". A folder artefact ships FFmpeg, so a bundled runtime that is
    missing or does not run is a packaging fault. The single-file build ships none on purpose, so
    there the same finding is only a warning. "Does not run" is the case worth testing: a shared
    build whose DLLs were left behind keeps ffmpeg.exe on disk and cannot open a single file.
    """
    bundle = bundled_ffmpeg_dir(exe_dir)
    if bundle is None:
        return ("WARN", "no bundled ffmpeg: this build ships none, so audio export needs a downloaded one")
    exe = bundle / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
    try:
        present = exe.is_file()
    except OSError:
        present = False
    if not present:
        return ("FAIL", f"bundled ffmpeg folder {bundle} has no {exe.name}")
    version = ffmpeg_version(str(exe))
    if version is None:
        return ("FAIL", f"bundled ffmpeg does not run: {exe} (missing DLL beside it?)")
    shown = "unknown build" if version == (0,) else ".".join(str(part) for part in version)
    return ("PASS", f"bundled ffmpeg runs: {exe.name} {shown}")


def find_ffmpeg(data_dir: Path, configured: str = "") -> Optional[str]:
    """Return a usable ffmpeg executable path, or None.

    The order is deliberate, and it is the fix for a real upgrade bug:

      1. the path chosen in Settings - an explicit instruction outranks everything;
      2. the runtime bundled beside the EXE in `ffmpeg/` - the build this product ships and the one
         its licence notice describes, so it is what a normal buyer runs;
      3. the copy the application downloaded into its own data folder - a leftover from a build with
         no bundle, kept only so an upgrade does not throw away a working install;
      4. an executable sitting loose beside the EXE, from manual setups before the bundle;
      5. PATH.

    A directory the application created itself must never outrank the runtime we ship. When it did,
    an upgrade kept running last year's FFmpeg and every bug report stopped matching the product.
    """
    exe = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
    here: Optional[Path] = application_dir()
    candidates: List[Tuple[str, Path]] = []
    if configured:
        candidates.append(("chosen in settings", Path(configured)))
    if here is not None:
        candidates.append(("bundled beside the EXE", here / "ffmpeg" / exe))
    candidates.append(("downloaded earlier into app data", app_ffmpeg_dir(data_dir) / exe))
    if here is not None:
        candidates.append(("loose beside the EXE", here / exe))
    for source, candidate in candidates:
        try:
            if candidate.is_file():
                _record_resolution(data_dir, str(candidate), source)
                return str(candidate)
        except OSError:
            continue
    found = shutil.which("ffmpeg")
    _record_resolution(data_dir, found, "PATH" if found else "not found")
    return found


def ffmpeg_version(path: str) -> Optional[Tuple[int, ...]]:
    """Parse `ffmpeg -version` -> e.g. (7, 0, 1). Returns None if the binary does not run."""
    rc, text = _run([path, "-version"], timeout=15)
    if rc != 0:
        return None
    m = re.search(r"ffmpeg version\D*(\d+)(?:\.(\d+))?(?:\.(\d+))?", text)
    if not m:
        return (0,)  # git builds ("N-12345-g...") are recent enough; treated as unknown/new
    return tuple(int(x) for x in m.groups() if x is not None)


def validate_ffmpeg(path: str) -> bool:
    return ffmpeg_version(path) is not None


def has_audio_stream(ffmpeg: str, media_path: str, _cache: Dict[str, bool] = {}) -> bool:  # noqa: B006 (intentional cache)
    key = f"{media_path}|{os.path.getmtime(media_path) if os.path.exists(media_path) else 0}"
    if key in _cache:
        return _cache[key]
    _rc, text = _run([ffmpeg, "-hide_banner", "-i", media_path], timeout=30)
    res = bool(re.search(r"Stream #\d+:\d+.*Audio:", text))
    _cache[key] = res
    return res


_NVENC_CACHE: Dict[str, bool] = {}


def detect_nvenc(ffmpeg: str, use_cache: bool = True) -> bool:
    """True only if h264_nvenc really encodes a frame on this machine (the encoder can be listed without a GPU).

    The probe runs two FFmpeg processes, so its answer is remembered per binary: the export dialog
    asks on every open and the export asks again.
    """
    if use_cache and ffmpeg in _NVENC_CACHE:
        return _NVENC_CACHE[ffmpeg]
    answer = _probe_nvenc(ffmpeg)
    _NVENC_CACHE[ffmpeg] = answer
    return answer


def _probe_nvenc(ffmpeg: str) -> bool:
    rc, text = _run([ffmpeg, "-hide_banner", "-encoders"], timeout=20)
    if rc != 0 or "h264_nvenc" not in text:
        return False
    rc, _ = _run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1", "-frames:v", "1",
                  "-c:v", "h264_nvenc", "-f", "null", "-"], timeout=30)
    return rc == 0


def download_ffmpeg(
    data_dir: Path,
    progress: Optional[Callable[[int], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
    zip_url: str = FFMPEG_ZIP_URL,
    sha_url: str = FFMPEG_ZIP_SHA256_URL,
) -> Tuple[bool, str]:
    """Download + verify (SHA-256 from the publisher) + extract only ffmpeg.exe into the app data folder.
    Returns (ok, path_or_error). Only https URLs are accepted."""
    if not zip_url.lower().startswith("https://") or not sha_url.lower().startswith("https://"):
        return False, "insecure url"
    dest_dir = app_ffmpeg_dir(data_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="hmz_ffmpeg_"))
    try:
        expected = ""
        try:
            with urllib.request.urlopen(urllib.request.Request(sha_url, headers={"User-Agent": "HMZ-VideoStudio"}), timeout=20) as r:
                m = re.search(r"\b([0-9a-fA-F]{64})\b", r.read(4096).decode("ascii", errors="ignore"))
                expected = m.group(1).lower() if m else ""
        except Exception as exc:
            return False, f"checksum download failed: {exc}"
        if not expected:
            return False, "checksum missing"
        zpath = tmp / "ffmpeg.zip"
        h = hashlib.sha256()
        req = urllib.request.Request(zip_url, headers={"User-Agent": "HMZ-VideoStudio"})
        with urllib.request.urlopen(req, timeout=30) as r, open(zpath, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel and cancel():
                    return False, "cancelled"
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(95, int(done * 95 / total)))
        if h.hexdigest() != expected:
            return False, "checksum mismatch"
        return extract_ffmpeg_from_zip(zpath, dest_dir, progress)
    except Exception as exc:
        return False, str(exc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extract_ffmpeg_from_zip(zpath: Path, dest_dir: Path, progress: Optional[Callable[[int], None]] = None) -> Tuple[bool, str]:
    exe = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
    with zipfile.ZipFile(zpath) as z:
        member = next((n for n in z.namelist() if n.replace("\\", "/").endswith("/bin/" + exe) or n == exe), None)
        if member is None:
            return False, "ffmpeg not found in archive"
        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        target = Path(dest_dir) / exe
        tmp_target = target.with_suffix(target.suffix + ".part")
        with z.open(member) as src, open(tmp_target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        os.replace(tmp_target, target)
        try:
            target.chmod(target.stat().st_mode | 0o111)  # no-op on Windows, needed on POSIX
        except OSError:
            pass
    if progress:
        progress(100)
    if not validate_ffmpeg(str(target)):
        return False, "downloaded ffmpeg does not run"
    return True, str(target)


# ---------------------------------------------------------------------------
# Audio mixdown
# ---------------------------------------------------------------------------
def _atempo_chain(speed: float) -> List[str]:
    """atempo only accepts 0.5..2.0 per instance; chain for other values."""
    speed = max(0.1, min(100.0, speed))
    parts: List[str] = []
    while speed > 2.0:
        parts.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={speed:.5f}")
    return parts


SPEED_CURVE_SEGMENTS = 16


def _speed_curve_audio_graph(clip: Any, input_index: int, label: str, seeked: bool) -> str:
    """Audio that follows the picture's speed curve, as a labelled subgraph.

    The picture reads each frame from `source_in + offset(t)`, where `offset` is the *integral* of the
    speed curve, so the audio has to be warped the same way. FFmpeg's atempo is constant per instance,
    so the clip is cut into slices whose tempo matches the curve over that slice and the slices are
    concatenated back together.

    Everything the constant-speed path does to a clip also happens here, in the same order: reverse
    before the warp, then pitch, volume automation, fades, the equaliser preset and finally the delay
    that places the clip in the mix. Leaving any of those out is how a curve clip used to start at
    zero of the mix, lose its EQ and play a reversed clip forwards.
    """
    from video_studio_core import evaluate_speed_curve, speed_source_offset

    src_in = max(0.0, float(clip.source_in))
    dur = max(0.05, float(clip.duration))
    base = float(getattr(clip, "speed", 1.0) or 1.0)
    curve = str(getattr(clip, "speed_curve", "constant") or "constant")
    n = max(2, int(SPEED_CURVE_SEGMENTS))
    head: List[str] = []
    labels: List[str] = []
    reverse = bool(getattr(clip, "reverse", False))

    if reverse:
        # The whole clip is reversed once, then sliced. Reversing each slice separately would
        # reverse the slices' order as well as their content, which is not what a reversed clip is.
        trim = (f"atrim=end={max(0.05, float(clip.source_out) - src_in):.4f}" if seeked
                else f"atrim=start={src_in:.4f}:end={max(src_in + 0.05, float(clip.source_out)):.4f}")
        head.append(f"[{input_index}:a]aformat=sample_rates={SAMPLE_RATE}:channel_layouts=stereo,"
                    f"{trim},asetpts=PTS-STARTPTS,areverse,asplit={n}" + "".join(f"[r{i}]" for i in range(n)))
        source_prefix = lambda i: f"[r{i}]"      # noqa: E731 - the reversed stream is already trimmed
    else:
        source_prefix = lambda i: f"[{input_index}:a]"   # noqa: E731

    pieces: List[str] = []
    for i in range(n):
        t0 = dur * i / n
        t1 = dur * (i + 1) / n
        s0 = speed_source_offset(clip, t0)
        s1 = speed_source_offset(clip, t1)
        span = max(1e-3, s1 - s0)
        out_len = max(1e-3, t1 - t0)
        if reverse:
            # In the reversed stream, a window [s0, s1] of the original sits at
            # [total - s1, total - s0].
            total = max(0.05, float(clip.source_out) - src_in)
            start = max(0.0, total - s1)
            end = max(start + 1e-3, total - s0)
            seg = f"{source_prefix(i)}atrim=start={start:.4f}:end={end:.4f},asetpts=PTS-STARTPTS,"
        else:
            start = s0 if seeked else src_in + s0
            end = s1 if seeked else src_in + s1
            seg = (f"{source_prefix(i)}aformat=sample_rates={SAMPLE_RATE}:channel_layouts=stereo,"
                   f"atrim=start={start:.4f}:end={end:.4f},asetpts=PTS-STARTPTS,")
        seg += ",".join(_atempo_chain(span / out_len))
        seg += f",atrim=end={out_len:.4f},asetpts=PTS-STARTPTS[s{i}]"
        pieces.append(seg)
        labels.append(f"[s{i}]")

    tail = _post_speed_chain(clip, dur)
    pieces.append("".join(labels) + f"concat=n={n}:v=0:a=1" + tail + f"[{label}]")
    return ";".join(head + pieces)


def _post_speed_chain(clip: Any, dur: float) -> str:
    """Pitch, volume automation and fades - everything that applies after the time warp."""
    f: List[str] = []
    semis = float(getattr(clip, "pitch_semitones", 0.0) or 0.0)
    if abs(semis) > 0.1:
        factor = 2.0 ** (semis / 12.0)
        f += [f"asetrate={SAMPLE_RATE * factor:.2f}", f"aresample={SAMPLE_RATE}", *_atempo_chain(1.0 / factor)]
    volume_kfs = getattr(clip, "keyframes", {}).get("volume_db", [])
    if volume_kfs:
        ordered = sorted(volume_kfs, key=lambda k: k.time_offset)
        expr = f"{float(ordered[-1].value):.4f}"
        for left, right in reversed(list(zip(ordered[:-1], ordered[1:]))):
            span = max(1e-6, float(right.time_offset) - float(left.time_offset))
            interp = (f"({float(left.value):.4f}+({float(right.value)-float(left.value):.4f})"
                      f"*(t-{float(left.time_offset):.4f})/{span:.4f})")
            expr = f"if(lt(t,{float(right.time_offset):.4f}),{interp},{expr})"
        if float(ordered[0].time_offset) > 0:
            expr = f"if(lt(t,{float(ordered[0].time_offset):.4f}),{float(ordered[0].value):.4f},{expr})"
        f.append(f"volume='pow(10,({expr})/20)':eval=frame")
    elif abs(float(getattr(clip, "volume_db", 0.0))) > 0.05:
        f.append(f"volume={float(clip.volume_db):.2f}dB")
    if float(getattr(clip, "fade_in", 0.0)) > 0.02:
        f.append(f"afade=t=in:st=0:d={min(float(clip.fade_in), dur):.3f}")
    if float(getattr(clip, "fade_out", 0.0)) > 0.02:
        d = min(float(clip.fade_out), dur)
        f.append(f"afade=t=out:st={max(0.0, dur - d):.3f}:d={d:.3f}")
    eq = getattr(clip, "eq_preset", "flat")
    from video_studio_core import EQUALIZER_PRESETS  # local import: avoids a cycle at module import time

    if eq in EQUALIZER_PRESETS and eq != "flat":
        for freq, gain in EQUALIZER_PRESETS[eq]:
            if gain:
                f.append(f"equalizer=f={freq}:width_type=o:width=2:g={gain}")
    # Where this clip sits in the mix. Without it a curve clip's audio started at zero.
    delay_ms = int(round(max(0.0, float(getattr(clip, "timeline_start", 0.0) or 0.0)) * 1000))
    f.append(f"adelay={delay_ms}|{delay_ms}")
    return ("," + ",".join(f)) if f else ""


def uses_speed_curve(clip: Any) -> bool:
    """True when this clip's audio has to follow a speed curve rather than a constant speed."""
    curve = str(getattr(clip, "speed_curve", "constant") or "constant")
    if curve in ("", "constant"):
        return False
    try:
        from video_studio_core import SPEED_CURVE_PRESETS

        return curve in SPEED_CURVE_PRESETS
    except Exception:
        return False


def clip_audio_chain(clip: Any, seeked: bool = False) -> str:
    """Filter chain (without input/output labels) that turns a clip's source audio into its timeline audio,
    starting at t=0 of the clip. Everything is expressed in the clip's own timeline duration.

    `seeked=True` is used when the input was opened with `-ss source_in`, so the stream already starts at the
    clip's in-point and only the length has to be trimmed. Decoding a long source from zero just to reach a
    clip that starts deep inside it was the main cost of building the preview mix.
    """
    src_in = max(0.0, float(clip.source_in))
    src_out = max(src_in + 0.05, float(clip.source_out))
    f = [
        f"aformat=sample_rates={SAMPLE_RATE}:channel_layouts=stereo",
        (f"atrim=end={src_out - src_in:.4f}" if seeked else f"atrim=start={src_in:.4f}:end={src_out:.4f}"),
        "asetpts=PTS-STARTPTS",
    ]
    if getattr(clip, "reverse", False):
        f.append("areverse")
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    if abs(speed - 1.0) > 0.01:
        f += _atempo_chain(speed)
    semis = float(getattr(clip, "pitch_semitones", 0.0) or 0.0)
    if abs(semis) > 0.1:
        factor = 2.0 ** (semis / 12.0)
        f += [f"asetrate={SAMPLE_RATE * factor:.2f}", f"aresample={SAMPLE_RATE}", *_atempo_chain(1.0 / factor)]
    dur = max(0.05, float(clip.duration))
    f.append(f"atrim=end={dur:.4f}")
    f.append("asetpts=PTS-STARTPTS")
    volume_kfs = getattr(clip, "keyframes", {}).get("volume_db", [])
    if volume_kfs:
        # Piecewise-linear dB automation evaluated on clip-local audio time.
        ordered = sorted(volume_kfs, key=lambda k: k.time_offset)
        expr = f"{float(ordered[-1].value):.4f}"
        for left, right in reversed(list(zip(ordered[:-1], ordered[1:]))):
            span = max(1e-6, float(right.time_offset) - float(left.time_offset))
            interp = f"({float(left.value):.4f}+({float(right.value)-float(left.value):.4f})*(t-{float(left.time_offset):.4f})/{span:.4f})"
            expr = f"if(lt(t,{float(right.time_offset):.4f}),{interp},{expr})"
        if float(ordered[0].time_offset) > 0:
            expr = f"if(lt(t,{float(ordered[0].time_offset):.4f}),{float(ordered[0].value):.4f},{expr})"
        f.append(f"volume='pow(10,({expr})/20)':eval=frame")
    elif abs(clip.volume_db) > 0.05:
        f.append(f"volume={clip.volume_db:.2f}dB")
    if clip.fade_in > 0.02:
        f.append(f"afade=t=in:st=0:d={min(clip.fade_in, dur):.3f}")
    if clip.fade_out > 0.02:
        d = min(clip.fade_out, dur)
        f.append(f"afade=t=out:st={max(0.0, dur - d):.3f}:d={d:.3f}")
    eq = getattr(clip, "eq_preset", "flat")
    from video_studio_core import EQUALIZER_PRESETS  # local import: avoids a cycle at module import time

    if eq in EQUALIZER_PRESETS and eq != "flat":
        for freq, gain in EQUALIZER_PRESETS[eq]:
            if gain:
                f.append(f"equalizer=f={freq}:width_type=o:width=2:g={gain}")
    delay_ms = int(round(max(0.0, clip.timeline_start) * 1000))
    f.append(f"adelay={delay_ms}|{delay_ms}")
    return ",".join(f)


def _long(path: Any) -> str:
    """The form FFmpeg should be given for a path that may be past MAX_PATH on Windows."""
    from video_studio_core import long_path

    # Absolute for the same reason: the native export runs FFmpeg inside its own work directory.
    return long_path(os.path.abspath(str(path)))


def path_exists(path: Any) -> bool:
    """exists() that still answers True for a path past MAX_PATH on Windows."""
    from video_studio_core import path_exists as _core_exists

    return _core_exists(path)


def audible_clips(project: Any) -> List[Any]:
    """Clips that contribute sound: audio-track clips and video clips with their own audio, not muted."""
    out: List[Any] = []
    for trk in project.tracks:
        if trk.muted or trk.track_type == "text":
            continue
        for c in trk.clips:
            if c.muted or not c.source_path or c.is_freeze_frame:
                continue
            if c.clip_type == "audio" or (c.clip_type == "video" and trk.track_type == "video"):
                if c.clip_type == "video" and c.volume_db <= -59.0:
                    continue
                out.append(c)
    return out


def project_has_audio(project: Any, ffmpeg: Optional[str] = None) -> bool:
    """True if the timeline would produce sound. Without ffmpeg we cannot probe, so any candidate counts
    (video files usually carry audio) — used only to decide whether to ask the user to install FFmpeg."""
    for c in audible_clips(project):
        if not path_exists(c.source_path):
            continue
        if c.clip_type == "audio":
            return True
        if ffmpeg is None or has_audio_stream(ffmpeg, c.source_path):
            return True
    return False


def build_audio_mix(project: Any, ffmpeg: str, duration: float, first_input_index: int,
                    seek: bool = True) -> Optional[Dict[str, Any]]:
    """Build a timeline mix. Optional auto-ducking uses video/dialogue audio as sidechain key.

    `seek=True` opens every input at its in-point (`-ss`/`-t`), which is what makes the preview mix fast:
    a 120 s timeline whose clips start deep inside their sources went from 9.6 s to 0.7 s.
    It is disabled for the inline export command (`seek=False`): measured there, seeking an audio input
    inside the same FFmpeg process that is also being fed raw video from a pipe slowed the whole export
    from 46 s to 81 s on the same timeline.
    """
    ver = ffmpeg_version(ffmpeg) or (0,)
    new_amix = ver[0] == 0 or ver[0] >= 5
    inputs: List[str] = []
    chains: List[str] = []
    labels: List[str] = []
    voice_labels: List[str] = []
    music_labels: List[str] = []
    # Keep track metadata so only music beds are ducked; dialogue remains untouched.
    track_kind: Dict[str, str] = {}
    label_by_clip: Dict[str, str] = {}
    for trk in project.tracks:
        for clip in trk.clips:
            track_kind[clip.id] = "voice" if clip.clip_type == "video" or any(x in trk.name.lower() for x in ("voice", "dialog", "speech", "حوار", "كلام")) else "music"
    idx = first_input_index
    for c in audible_clips(project):
        if not path_exists(c.source_path):
            continue
        if c.clip_type == "video" and not has_audio_stream(ffmpeg, c.source_path):
            continue
        label = f"a{idx}"
        if seek:
            clip_in = max(0.0, float(c.source_in))
            clip_len = max(0.05, float(c.source_out) - clip_in)
            inputs += ["-ss", f"{clip_in:.4f}", "-t", f"{clip_len:.4f}", "-i", _long(c.source_path)]
            if uses_speed_curve(c):
                chains.append(_speed_curve_audio_graph(c, idx, label, seeked=True))
            else:
                chains.append(f"[{idx}:a]{clip_audio_chain(c, seeked=True)}[{label}]")
        else:
            inputs += ["-i", _long(c.source_path)]
            if uses_speed_curve(c):
                chains.append(_speed_curve_audio_graph(c, idx, label, seeked=False))
            else:
                chains.append(f"[{idx}:a]{clip_audio_chain(c)}[{label}]")
        labels.append(f"[{label}]")
        label_by_clip[c.id] = f"[{label}]"
        (voice_labels if track_kind.get(c.id) == "voice" else music_labels).append(f"[{label}]")
        idx += 1
    if not labels:
        return None

    # Audio transitions between clips on the same track. A clip that crossfades in over its
    # predecessor is joined to it with acrossfade instead of being summed by amix: summing two
    # overlapping clips makes the overlap louder, which is the opposite of a crossfade. The
    # duration is the real overlap, capped by the clip's own transition length, so the fade is
    # audible in the graph rather than assumed from a setting.
    folded = 0
    for trk in project.tracks:
        ordered = [c for c in sorted(trk.clips, key=lambda c: c.timeline_start) if c.id in label_by_clip]
        for previous, current in zip(ordered, ordered[1:]):
            if str(getattr(current, "transition_in", "none")) != "crossfade":
                continue
            overlap = float(previous.timeline_end) - float(current.timeline_start)
            if overlap <= 0.05:
                continue
            fade = min(overlap, max(0.05, float(getattr(current, "transition_duration", 0.5))))
            if fade <= 0.05:
                continue
            left = label_by_clip[previous.id]
            right = label_by_clip[current.id]
            out = f"[hmzxf{folded}]"
            chains.append(f"{left}{right}acrossfade=d={fade:.3f}:c1=tri:c2=tri{out}")
            kind = track_kind.get(previous.id, "music")
            bucket = voice_labels if kind == "voice" else music_labels
            for coll in (labels, bucket):
                while left in coll:
                    coll.remove(left)
                while right in coll:
                    coll.remove(right)
            labels.append(out)
            bucket.append(out)
            label_by_clip[current.id] = out
            folded += 1
    if getattr(project, "auto_ducking", False) and voice_labels and music_labels:
        voice_key = "[hmzvoice]"
        if len(voice_labels) == 1:
            chains.append(f"{voice_labels[0]}anull{voice_key}")
        else:
            chains.append(f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:duration=longest:normalize=0{voice_key}")
        ducked = []
        threshold = 0.03
        ratio = max(2.0, min(20.0, float(getattr(project, "ducking_amount_db", 12.0)) / 2.0))
        for n, label in enumerate(music_labels):
            out = f"hmzduck{n}"
            chains.append(f"{label}{voice_key}sidechaincompress=threshold={threshold}:ratio={ratio:.2f}:attack=18:release=420[{out}]")
            ducked.append(f"[{out}]")
        mix_labels = ducked + voice_labels
    else:
        mix_labels = labels
    n = len(mix_labels)
    if n == 1:
        mix = f"{mix_labels[0]}apad=whole_dur={duration:.3f},atrim=end={duration:.3f},alimiter=limit=0.97[aout]"
    else:
        amix = f"amix=inputs={n}:duration=longest:dropout_transition=0:normalize=0" if new_amix else f"amix=inputs={n}:duration=longest:dropout_transition=0,volume={n}"
        mix = f"{''.join(mix_labels)}{amix},apad=whole_dur={duration:.3f},atrim=end={duration:.3f},alimiter=limit=0.97[aout]"
    return {"inputs": inputs, "filter": ";".join(chains + [mix]), "label": "[aout]"}


def decode_pcm_mono(ffmpeg: str, media_path: str, rate: int = 22050, max_seconds: float = 3600.0, start: float = 0.0, duration: Optional[float] = None) -> Optional["Any"]:
    """Decode any media's audio to float32 mono numpy array at `rate` Hz (used by beat detection / denoise / whisper)."""
    import numpy as np

    length = max_seconds if duration is None else min(max_seconds, duration)
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", media_path, "-t", f"{length:.3f}", "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=900, creationflags=_CREATE_NO_WINDOW)
    except Exception:
        return None
    if p.returncode != 0 or not p.stdout:
        return None
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


# ---------------------------------------------------------------------------
# Encoder arguments
# ---------------------------------------------------------------------------
QUALITY_CRF = {"high": 18, "balanced": 23, "compact": 28}
# Quality still picks the bitrate (CRF); the preset only decides how hard the encoder works for it.
X264_PRESET = {"high": "medium", "balanced": "veryfast", "compact": "superfast"}


# Bitrate for the encoders that cannot take a constant-quality value. Sized for 1080p and scaled by
# the frame the caller asks for, because OpenH264 and Media Foundation only understand a bitrate.
QUALITY_BITRATE = {"high": 12_000_000, "balanced": 8_000_000, "compact": 4_000_000}

# Preference order for H.264. The shipped folder build is the LGPL FFmpeg, which is configured with
# --disable-libx264, so on Windows the real answer is usually h264_mf (Media Foundation) or
# libopenh264. Hardcoding libx264 meant the shipped build could not encode at all: FFmpeg exits with
# "Unknown encoder 'libx264'" and the export fails with a message nobody can act on.
H264_PREFERENCE = ("libx264", "h264_nvenc", "h264_mf", "libopenh264")

_ENCODER_CACHE: Dict[str, str] = {}

# Hardware H.264 encoders, in the order they are worth trying: NVIDIA, Intel, AMD. The owner does
# not know these names and should not have to; they exist here so the export can ask the machine a
# yes/no question and then say "by the graphics card" in words.
HARDWARE_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf")

_HARDWARE_CACHE: Dict[str, str] = {}


def detect_hardware_encoder(ffmpeg: str, use_cache: bool = True) -> str:
    """The hardware H.264 encoder this machine really runs, or "" when there is none.

    A probe, not a reading of the FFmpeg build flags: an FFmpeg can list h264_nvenc and still fail
    on a machine with no NVIDIA card, an old driver, or a card that cannot do the profile. The
    answer is remembered per binary because each probe runs FFmpeg processes.
    """
    if use_cache and ffmpeg in _HARDWARE_CACHE:
        return _HARDWARE_CACHE[ffmpeg]
    answer = ""
    for name in HARDWARE_ENCODERS:
        if _probe_encoder(ffmpeg, name):
            answer = name
            break
    _HARDWARE_CACHE[ffmpeg] = answer
    return answer


def hardware_vendor(encoder: str) -> str:
    """'nvidia', 'intel', 'amd' or '' - for telling the two encoders apart, never shown as an acronym."""
    return {"h264_nvenc": "nvidia", "h264_qsv": "intel", "h264_amf": "amd"}.get(str(encoder), "")


def _probe_encoder(ffmpeg: str, name: str) -> bool:
    """True only if this encoder really encodes a frame here. Listing is not proof."""
    rc, text = _run([ffmpeg, "-hide_banner", "-encoders"], timeout=20)
    if rc != 0 or name not in text:
        return False
    rc, _ = _run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
                  "-frames:v", "1", "-c:v", name, "-f", "null", "-"], timeout=40)
    return rc == 0


def pick_h264_encoder(ffmpeg: str, use_gpu: bool = False, use_cache: bool = True) -> str:
    """Name of the H.264 encoder to use, or "" when this FFmpeg has none that works.

    `use_gpu` only reorders the list: NVENC first when it works, otherwise the same order. The
    answer is remembered per binary because probing runs two FFmpeg processes and the export asks
    once per export.
    """
    cache_key = f"{ffmpeg}|{'gpu' if use_gpu else 'cpu'}"
    if use_cache and cache_key in _ENCODER_CACHE:
        return _ENCODER_CACHE[cache_key]
    order = H264_PREFERENCE
    if use_gpu:
        hardware = detect_hardware_encoder(ffmpeg)
        if hardware:
            chosen = hardware
            _ENCODER_CACHE[cache_key] = chosen
            return chosen
        order = H264_PREFERENCE
    chosen = ""
    for name in order:
        if _probe_encoder(ffmpeg, name):
            chosen = name
            break
    _ENCODER_CACHE[cache_key] = chosen
    return chosen


def encoder_args(quality: str, encoder: str, width: int = 1920, height: int = 1080) -> List[str]:
    """Encoder flags for one named encoder. Every branch is a flag set that encoder accepts."""
    crf = QUALITY_CRF.get(quality, 23)
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(crf + 2),
                "-b:v", "0", "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        # QSV works in nv12 and takes a quality value instead of a CRF; -look_ahead lets it spend a
        # little more work on the frames that need it.
        return ["-c:v", "h264_qsv", "-preset", X264_PRESET.get(quality, "veryfast"),
                "-global_quality", str(crf), "-look_ahead", "1", "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        # AMF's constant-quality mode is CQP; the same number as the CRF keeps the three encoders
        # comparable instead of quietly changing what "balanced" means.
        return ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp",
                "-qp_i", str(crf), "-qp_p", str(crf), "-pix_fmt", "yuv420p"]
    if encoder == "libx264":
        # The preset is the speed dial. At the same CRF, veryfast costs a few percent more bytes than
        # medium and encodes roughly 1.5-2x faster; medium was the default for every export and was
        # the second largest cost after compositing on a mid-range CPU.
        return ["-c:v", "libx264", "-preset", X264_PRESET.get(quality, "veryfast"),
                "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if not encoder:
        return ["-c:v", "libx264", "-preset", X264_PRESET.get(quality, "veryfast"),
                "-crf", str(crf), "-pix_fmt", "yuv420p"]
    base = QUALITY_BITRATE.get(quality, 8_000_000)
    pixels = max(1, int(width) * int(height))
    bitrate = max(600_000, int(base * pixels / (1920 * 1080)))
    common = ["-c:v", encoder, "-b:v", str(bitrate), "-pix_fmt", "yuv420p", "-g", "60"]
    if encoder == "libopenh264":
        # OpenH264 drops frames by default to hold the bitrate, which turns a slow export into a
        # short one that is missing frames. It is not allowed to do that here.
        common += ["-allow_skip_frames", "0"]
    return common


def video_encoder_args(quality: str = "balanced", use_gpu: bool = False, nvenc_ok: bool = False,
                       encoder: str = "", width: int = 1920, height: int = 1080) -> List[str]:
    """Backwards-compatible entry point: resolve an encoder name, then hand out its flags."""
    if not encoder:
        encoder = "h264_nvenc" if (use_gpu and nvenc_ok) else "libx264"
    return encoder_args(quality, encoder, width, height)
