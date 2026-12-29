# -*- coding: utf-8 -*-
"""Export a timeline through FFmpeg's own filter graph instead of compositing frames in Python.

Why this exists
---------------
The renderer in `video_studio_core` builds every frame as a numpy array and hands the raw bytes to
FFmpeg through a pipe. That is fine for a project with one clip and nothing on top of it, and it is
the wrong shape for anything else: the compositor blends a full 1920x1080 frame once per visible
layer, single-threaded, even when the layer is a line of subtitle text a few hundred pixels wide.
Measured on a 20-second 1080p project with twenty bilingual subtitle lines, 93% of the export wall
clock was that Python loop and 7% was encoding. No amount of per-line tuning changes that ratio,
because the cost is per full frame per layer, not per line of code.

So this module builds one FFmpeg command instead: every visual clip is trimmed, scaled and overlaid
by FFmpeg's own filters, every text and subtitle layer becomes one ASS file drawn by libass, and
decode, composite and encode all happen inside a single process. Python runs once, to write the
graph and the subtitle file, and then does nothing until FFmpeg exits.

What it covers, and what it does not
------------------------------------
`unsupported_reason()` answers the only question that matters: can this whole timeline be expressed
this way. It is deliberately strict. Anything whose pixels the Python renderer would produce
differently - keyframes, animations, transitions, blend modes, colour grading, chroma key, masks,
visual effects, stabilisation, speed changes, stickers, glow/shadow/reflection on text - returns a
reason, and the caller falls back to the existing compositor. A project is either fully native or
fully Python, never half of each, so no feature can silently change appearance.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")

# Alignment of the ASS event box. 5 = middle centre, so \pos() names the centre of the text block,
# which is the same point the renderer's own layout produces.
ASS_ANCHOR = 5

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def escape_filter_path(path: str) -> str:
    """A file name that survives FFmpeg's filter-graph parser.

    Inside a filter graph a colon separates an option from its value, so an absolute Windows path
    arrives as `C` plus a broken option: FFmpeg reported `Unable to parse "original_size" option
    value "UsersRUNNER~1AppDataLocalTemp..."`. Backslashes are eaten for the same reason. Callers
    pass a bare file name and run FFmpeg inside that directory; this only has to stop the parser
    from reading a path as syntax if one ever does arrive.
    """
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


# ---------------------------------------------------------------------------
# Can this timeline be rendered by FFmpeg alone?
# ---------------------------------------------------------------------------
def _text_reason(clip: Any) -> str:
    ts = getattr(clip, "text_style", None)
    if ts is None:
        return "text_without_style"
    if not str(getattr(ts, "text", "") or "").strip():
        return "empty_text"
    for attr in ("animation_in", "animation_out"):
        if str(getattr(ts, attr, "none") or "none") != "none":
            return f"text_{attr}"
    if getattr(ts, "glow_enabled", False):
        return "text_glow"
    if getattr(ts, "reflection_enabled", False):
        return "text_reflection"
    if getattr(ts, "shadow_enabled", False):
        # ASS has a hard offset shadow; the renderer blurs one. Different pixels, so no.
        return "text_shadow"
    if getattr(ts, "underline", False):
        return "text_underline"
    return ""


def _visual_reason(clip: Any) -> str:
    if getattr(clip, "keyframes", None):
        return "keyframes"
    for attr in ("anim_in", "anim_out", "anim_loop"):
        if str(getattr(clip, attr, "none") or "none") != "none":
            return attr
    if str(getattr(clip, "transition_in", "none") or "none") != "none":
        return "transition_in"
    if abs(float(getattr(clip, "rotation", 0.0) or 0.0)) > 0.01:
        return "rotation"
    if str(getattr(clip, "blend_mode", "normal") or "normal") not in ("normal", ""):
        return "blend_mode"
    if getattr(clip, "stabilize", False):
        return "stabilize"
    if abs(float(getattr(clip, "speed", 1.0) or 1.0) - 1.0) > 1e-6:
        return "speed"
    if str(getattr(clip, "speed_curve", "constant") or "constant") != "constant":
        return "speed_curve"
    if getattr(clip, "reverse", False) or getattr(clip, "is_freeze_frame", False):
        return "reverse_or_freeze"
    if str(getattr(clip, "visual_effect", "none") or "none") != "none":
        return "visual_effect"
    chroma = getattr(clip, "chroma", None)
    if chroma is not None and getattr(chroma, "enabled", False):
        return "chroma_key"
    mask = getattr(clip, "mask", None)
    if mask is not None and str(getattr(mask, "shape", "none") or "none") != "none":
        return "mask"
    if getattr(clip, "crop_left", 0.0) or getattr(clip, "crop_right", 0.0) \
            or getattr(clip, "crop_top", 0.0) or getattr(clip, "crop_bottom", 0.0):
        return "crop"
    if getattr(clip, "flip_h", False) or getattr(clip, "flip_v", False):
        return "flip"
    cg = getattr(clip, "color", None)
    if cg is not None:
        for attr in ("brightness", "contrast", "saturation", "sharpness", "temperature",
                     "tint", "highlights", "shadows"):
            if abs(float(getattr(cg, attr, 0.0) or 0.0)) > 0.1:
                return f"colour_{attr}"
        if getattr(cg, "lut_path", ""):
            return "colour_lut"
    meta = getattr(clip, "ai_metadata", None) or {}
    if meta.get("cutout") or meta.get("masks"):
        return "mask"
    return ""


def visual_clips(project: Any) -> List[Any]:
    """Every clip that draws, bottom track first, in timeline order within a track."""
    out: List[Any] = []
    for track in project.tracks:
        if getattr(track, "hidden", False) or getattr(track, "track_type", "") == "audio":
            continue
        for clip in sorted(track.clips, key=lambda c: (c.timeline_start, c.timeline_end)):
            out.append(clip)
    return out


def unsupported_reason(project: Any) -> str:
    """'' when FFmpeg alone can draw this timeline; otherwise the first thing that stops it."""
    for clip in visual_clips(project):
        kind = str(getattr(clip, "clip_type", "") or "")
        if kind == "text":
            reason = _text_reason(clip)
            if reason:
                return reason
            continue
        if kind not in ("video", "image"):
            return f"clip_type_{kind or 'unknown'}"
        reason = _visual_reason(clip)
        if reason:
            return reason
        path = str(getattr(clip, "source_path", "") or "")
        if not path or not os.path.exists(path):
            return "missing_source"
    return ""


# ---------------------------------------------------------------------------
# Text layers -> one ASS file
# ---------------------------------------------------------------------------
def _ass_colour(hex_colour: str, opacity_pct: float = 100.0) -> str:
    h = str(hex_colour or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        r = g = b = 255
    alpha = 255 - int(round(max(0.0, min(100.0, float(opacity_pct))) * 2.55))
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _ass_time(t: float) -> str:
    t = max(0.0, float(t))
    hours = int(t // 3600)
    minutes = int((t % 3600) // 60)
    seconds = t % 60
    return f"{hours:d}:{minutes:02d}:{seconds:05.2f}"


def _escape_ass_text(text: str) -> str:
    text = str(text or "").replace("\\", "\\\u200b").replace("{", "(").replace("}", ")")
    return text.replace("\n", "\\N")


def text_centre(clip: Any, width: int, height: int) -> Tuple[float, float]:
    """Where the renderer would put this text block's centre, before the clip's own offset.

    The renderer draws the block into a full frame and the compositor then translates it, so the
    honest way to find the point is to draw it once and measure the result. That is one render per
    text clip per export, not one per frame, and it keeps the ASS path on the same layout code as
    the preview instead of re-deriving the maths and drifting from it.
    """
    from video_studio_text import alpha_bounds, render_text_layer

    ts = clip.text_style
    try:
        _bgr, alpha = render_text_layer(ts, width, height)
        box = alpha_bounds(alpha)
    except Exception:
        box = None
    if not box:
        return width / 2.0, height / 2.0
    x0, y0, x1, y1 = box
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def build_ass(project: Any, path: str, width: int, height: int) -> int:
    """Write every text layer as one ASS file. Returns the number of events."""
    style_keys: Dict[Tuple[Any, ...], str] = {}
    style_lines: Dict[str, str] = {}
    events: List[str] = []

    for clip in visual_clips(project):
        if str(getattr(clip, "clip_type", "")) != "text":
            continue
        ts = clip.text_style
        key = (str(ts.font_family or ""), int(ts.font_size), bool(ts.bold), bool(ts.italic),
               str(ts.text_color_hex), float(ts.text_opacity), str(ts.stroke_color_hex),
               int(ts.stroke_width), bool(ts.bg_enabled), str(ts.bg_color_hex),
               round(float(ts.bg_opacity)), round(float(ts.bg_padding)),
               int(ts.letter_spacing))
        name = style_keys.get(key)
        if name is None:
            name = f"S{len(style_keys) + 1}"
            style_keys[key] = name
            style_lines[name] = (
                f"Style: {name},{ts.font_family or 'Segoe UI'},{max(1, int(ts.font_size))},"
                f"{_ass_colour(ts.text_color_hex, ts.text_opacity)},"
                f"{_ass_colour(ts.text_color_hex, ts.text_opacity)},"
                f"{_ass_colour(ts.stroke_color_hex)},"
                f"{_ass_colour(ts.bg_color_hex, ts.bg_opacity)},"
                f"{-1 if ts.bold else 0},{-1 if ts.italic else 0},0,0,"
                f"100,100,{max(0, int(ts.letter_spacing))},0,"
                f"{3 if ts.bg_enabled else 1},{max(0, int(ts.stroke_width))},"
                f"{max(0, int(round(ts.bg_padding))) if ts.bg_enabled else 0},2,"
                f"10,10,10,1")
        base_x, base_y = text_centre(clip, width, height)
        cx = base_x + float(clip.pos_x)
        cy = base_y + float(clip.pos_y)
        events.append(
            f"Dialogue: 0,{_ass_time(clip.timeline_start)},{_ass_time(clip.timeline_end)},"
            f"{name},,0,0,0,,{{\\an{ASS_ANCHOR}\\pos({cx:.1f},{cy:.1f})}}"
            f"{_escape_ass_text(ts.text)}")

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    body = ["", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(header + list(style_lines.values()) + body + events) + "\n")
    return len(events)


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------
def _clip_chain(clip: Any, index: int, width: int, height: int, fps: int,
                duration: float) -> Tuple[List[str], List[str], str]:
    """Inputs, filter lines and the label this clip contributes."""
    inputs: List[str] = []
    filters: List[str] = []
    path = str(clip.source_path)
    suffix = Path(path).suffix.lower()
    is_image = str(getattr(clip, "clip_type", "")) == "image" or suffix in IMAGE_SUFFIXES

    if is_image:
        inputs = ["-loop", "1", "-framerate", str(fps),
                  "-t", f"{max(0.05, float(clip.duration)):.3f}", "-i", path]
        pre = []
    else:
        inputs = ["-i", path]
        pre = [f"trim=start={max(0.0, float(clip.source_in)):.4f}:"
               f"end={max(float(clip.source_in) + 0.001, float(clip.source_out)):.4f}"]

    scale = max(1.0, float(getattr(clip, "scale", 100.0) or 100.0)) / 100.0
    out_w = max(2, int(round(width * scale)) // 2 * 2)
    out_h = max(2, int(round(height * scale)) // 2 * 2)
    chain = pre + [f"scale={out_w}:{out_h}:flags=bicubic", "setsar=1"]
    if abs(scale - 1.0) > 1e-6:
        # The renderer warps the whole frame, so the empty margin around a shrunk layer is black.
        pad_x = max(0, (width - out_w) // 2)
        pad_y = max(0, (height - out_h) // 2)
        chain.append(f"pad={width}:{height}:{pad_x}:{pad_y}:color=0x000000")
    chain.append(f"setpts=PTS-STARTPTS+{max(0.0, float(clip.timeline_start)):.4f}/TB")

    opacity = max(0.0, min(100.0, float(getattr(clip, "opacity", 100.0) or 100.0))) / 100.0
    has_alpha = opacity < 0.999
    if has_alpha:
        chain += ["format=rgba", f"colorchannelmixer=aa={opacity:.4f}"]
    else:
        # Stay in the encoder's own pixel format. An rgba overlay costs about 9 ms per 1080p frame
        # in conversion alone; measured on a 20-second project that was 5.5 s of the export for a
        # layer that is fully opaque and has nothing to blend.
        chain.append("format=yuv420p")
    label = f"c{index}"
    filters.append(f"[{index}:v]{','.join(chain)}[{label}]")
    return inputs, filters, label, has_alpha


def build_command(project: Any, ffmpeg: str, out_file: Path, width: int, height: int,
                  fps: int, duration: float, quality: str, use_gpu: bool,
                  ass_path: Optional[str]) -> Tuple[List[str], int]:
    """The full FFmpeg command line and how many video inputs it opens."""
    from video_studio_ffmpeg import build_audio_mix, pick_h264_encoder, video_encoder_args

    inputs: List[str] = []
    filters: List[str] = []
    labels: List[Tuple[str, bool]] = []
    index = 0
    drawable = [c for c in visual_clips(project)
                if str(getattr(c, "clip_type", "")) != "text"]
    for clip in drawable:
        clip_inputs, clip_filters, label, has_alpha = _clip_chain(
            clip, index, width, height, fps, duration)
        inputs += clip_inputs
        filters += clip_filters
        labels.append((label, has_alpha))
        index += 1

    # A first clip that already covers the frame from the first instant needs no canvas under it
    # and no overlay of its own: it is the picture. That is the most common export there is, and
    # generating a background and compositing over it cost about 0.9 s of a 20-second project.
    base = ""
    start_index = 0
    if drawable:
        first = drawable[0]
        if (not labels[0][1] and float(first.timeline_start) <= 0.001
                and abs(float(getattr(first, "scale", 100.0) or 100.0) - 100.0) < 1e-6
                and abs(float(getattr(first, "pos_x", 0.0) or 0.0)) < 0.5
                and abs(float(getattr(first, "pos_y", 0.0) or 0.0)) < 0.5
                and float(first.timeline_end) >= duration - 0.05):
            base = labels[0][0]
            start_index = 1
    if not base:
        filters.append(f"color=c=0x101216:s={width}x{height}:r={fps}:d={duration:.3f},"
                       f"format=yuv420p[bg]")
        base = "bg"
    for n, (label, has_alpha) in enumerate(labels):
        if n < start_index:
            continue
        out = f"o{n}"
        clip = drawable[n]
        ox = int(round(float(getattr(clip, "pos_x", 0.0) or 0.0)))
        oy = int(round(float(getattr(clip, "pos_y", 0.0) or 0.0)))
        fmt = "auto" if has_alpha else "yuv420"
        filters.append(f"[{base}][{label}]overlay=x={ox}:y={oy}:eof_action=pass:"
                       f"format={fmt}[{out}]")
        base = out
    if ass_path:
        filters.append(f"[{base}]ass={escape_filter_path(ass_path)}[v]")
        base = "v"
    else:
        filters.append(f"[{base}]null[v]")
        base = "v"

    mix = build_audio_mix(project, ffmpeg, duration, first_input_index=index, seek=False)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
    cmd += inputs
    if mix:
        cmd += mix["inputs"]
        cmd += ["-filter_complex", ";".join(filters) + ";" + mix["filter"],
                "-map", f"[{base}]", "-map", mix["label"],
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100"]
    else:
        cmd += ["-filter_complex", ";".join(filters), "-map", f"[{base}]", "-an"]
    cmd += video_encoder_args(quality, encoder=pick_h264_encoder(ffmpeg, use_gpu))
    if Path(out_file).suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += ["-progress", "pipe:1", "-nostats", "-t", f"{duration:.3f}", str(out_file)]
    return cmd, index


def run(cmd: List[str], total_frames: int,
        progress_callback: Optional[Any] = None,
        cancel_check: Optional[Any] = None,
        cwd: Optional[str] = None) -> Tuple[bool, str, int]:
    """Run the export command, reporting progress and honouring cancellation.

    Returns (ok, error_text, frames_written).
    """
    err_log = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=err_log, text=True, bufsize=1, cwd=cwd,
                            creationflags=_CREATE_NO_WINDOW)
    frames = 0
    cancelled = False
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel_check and cancel_check():
                cancelled = True
                break
            if line.startswith("frame="):
                try:
                    frames = int(line.split("=", 1)[1].strip())
                except ValueError:
                    continue
                if progress_callback and total_frames > 0:
                    progress_callback(min(99, int(frames * 100 / total_frames)))
        if cancelled:
            proc.kill()
    finally:
        try:
            proc.stdout.close() if proc.stdout else None
        except Exception:
            pass
        rc = proc.wait()
        err_log.seek(0)
        error_text = err_log.read().decode("utf-8", errors="replace").strip()
        err_log.close()
    if cancelled:
        return False, "cancelled", frames
    return rc == 0, error_text, frames
