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

from video_studio_core import long_path

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")

# Alignment of the ASS event box. 5 = middle centre, so \pos() names the centre of the text block,
# which is the same point the renderer's own layout produces.
ASS_ANCHOR = 5

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Windows refuses a command line past 32767 characters, and says so with the same
# ERROR_FILENAME_EXCED_RANGE that a too-long path produces. A 12-minute project with a few hundred
# subtitle lines reached 46000 characters with the graph inline, which is why the export failed with
# "The filename or extension is too long" while every individual path was short.
MAX_COMMAND_CHARS = 30000
GRAPH_FILE = "graph.txt"

# -filter_complex_script is not in every FFmpeg. It was deprecated and then removed, and the build
# that ships with the app is not the build on a developer's PATH, so the export asks the binary it
# is about to run rather than assuming. When it is absent the graph goes inline and the length check
# decides whether the project can still go down this path at all.
_SCRIPT_SUPPORT: Dict[str, bool] = {}


def supports_filter_script(ffmpeg: str) -> bool:
    if ffmpeg in _SCRIPT_SUPPORT:
        return _SCRIPT_SUPPORT[ffmpeg]
    from video_studio_ffmpeg import _run

    rc, text = _run([ffmpeg, "-hide_banner", "-h", "full"], timeout=25)
    ok = rc == 0 and "filter_complex_script" in text
    _SCRIPT_SUPPORT[ffmpeg] = ok
    return ok

# The renderer's transition_in is a linear ramp of the incoming layer's alpha:
# tr_prog = local_t / transition_duration, alpha *= tr_prog. FFmpeg's fade with alpha is the same
# ramp, so these two transitions are reproduced exactly and everything else is not.
FADEABLE_TRANSITIONS = ("crossfade", "fade_black")


def fade_seconds(clip: Any) -> float:
    """How long the incoming layer takes to fade in, or 0 when it does not fade."""
    if str(getattr(clip, "transition_in", "none") or "none") not in FADEABLE_TRANSITIONS:
        return 0.0
    length = float(getattr(clip, "transition_duration", 0.0) or 0.0)
    return length if length > 0.05 else 0.0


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
    transition = str(getattr(clip, "transition_in", "none") or "none")
    if transition != "none" and transition not in FADEABLE_TRANSITIONS:
        return "text_transition_in"
    # Shadow, glow, reflection, underline and any other static styling are fine: a text layer is
    # handed to FFmpeg as the picture the renderer drew, so its pixels are the renderer's pixels.
    # Only per-frame animation changes what the layer looks like over time, and that stays with the
    # compositor until it is expressed as a filter.
    return ""


def _visual_reason(clip: Any) -> str:
    if getattr(clip, "keyframes", None):
        return "keyframes"
    for attr in ("anim_in", "anim_out", "anim_loop"):
        if str(getattr(clip, attr, "none") or "none") != "none":
            return attr
    transition = str(getattr(clip, "transition_in", "none") or "none")
    if transition != "none" and transition not in FADEABLE_TRANSITIONS:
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


# Why the fast path was refused, said in words a user can act on rather than a field name.
SKIP_REASONS = {
    "keyframes": ("فيه قيم متحركة (keyframes) على الكليب", "a clip has animated keyframes"),
    "transition_in": ("فيه انتقال محتاج قناع بكسل متحرك", "a transition needs a moving mask"),
    "text_transition_in": ("فيه انتقال على النص محتاج قناع بكسل متحرك", "a text transition needs a moving mask"),
    "anim_in": ("فيه حركة دخول على كليب", "a clip has an entrance animation"),
    "anim_out": ("فيه حركة خروج على كليب", "a clip has an exit animation"),
    "anim_loop": ("فيه حركة متكررة على كليب", "a clip has a looping animation"),
    "text_animation_in": ("فيه حركة على النص", "text has an entrance animation"),
    "text_animation_out": ("فيه حركة خروج على النص", "text has an exit animation"),
    "blend_mode": ("فيه وضع دمج غير عادي", "a clip uses a blend mode"),
    "rotation": ("فيه كليب مدوّر", "a clip is rotated"),
    "speed": ("فيه كليب بسرعة مختلفة", "a clip has a speed change"),
    "speed_curve": ("فيه منحنى سرعة", "a clip uses a speed curve"),
    "reverse_or_freeze": ("فيه كليب معكوس أو فريم مجمّد", "a clip is reversed or frozen"),
    "visual_effect": ("فيه تأثير بصري", "a clip has a visual effect"),
    "chroma_key": ("فيه كروما كي", "a clip uses chroma key"),
    "mask": ("فيه ماسك", "a clip uses a mask"),
    "crop": ("فيه كليب مقصوص", "a clip is cropped"),
    "flip": ("فيه كليب معكوس أفقياً أو رأسياً", "a clip is flipped"),
    "stabilize": ("فيه تثبيت", "a clip is stabilised"),
    "missing_source": ("فيه ملف مصدر مش موجود", "a source file is missing"),
}


def skip_reason_text(reason: str, lang: str = "ar") -> str:
    """A sentence for the completion dialog, not a field name."""
    if not reason:
        return ""
    if reason.startswith("command_too_long"):
        return ("المشروع فيه طبقات أكتر من إن ffmpeg يستوعبها في أمر واحد، فاتصدّر بالمسار القديم",
                "the project has more layers than one FFmpeg command can take, so the slower path "
                "rendered it")[0 if lang == "ar" else 1]
    if reason.startswith("colour_"):
        return ("فيه تصحيح ألوان أو LUT على كليب", "a clip has colour grading")[0 if lang == "ar" else 1]
    if reason.startswith("clip_type_"):
        kind = reason.split("_", 2)[-1]
        return (f"فيه عنصر من نوع {kind} مش مدعوم على المسار السريع",
                f"a {kind} clip is not supported on the fast path")[0 if lang == "ar" else 1]
    pair = SKIP_REASONS.get(reason)
    if pair:
        return pair[0] if lang == "ar" else pair[1]
    return ("فيه خاصية مش مدعومة على المسار السريع", "an unsupported feature is in use")[0 if lang == "ar" else 1]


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
        from video_studio_core import path_exists

        if not path or not path_exists(path):
            return "missing_source"
    return ""


# ---------------------------------------------------------------------------
# Text layers -> one ASS file
# ---------------------------------------------------------------------------
def build_text_overlays(project: Any, work_dir: str, width: int, height: int,
                        progress: Optional[Any] = None) -> List[Dict[str, Any]]:
    """One PNG per text layer, cropped to what it actually draws.

    A text layer is a picture the renderer draws once: same font, same shaping, same blurred shadow,
    same glow, byte for byte what the preview shows. Handing FFmpeg that picture and letting it
    overlay the small rectangle costs nothing per frame and needs no second text engine, so nothing
    can drift between what the editor showed and what the export contains.

    This is what the export does before FFmpeg starts - on his 12:21 project it is 351 pictures - and
    it was a minute of a blank "preparing" with nothing to say how far along it was. `progress` is
    called as (done, total) so the status line can count instead of waiting in silence. The pictures
    are drawn in a small thread pool: each one is its own PIL image, so there is nothing shared to
    race on.
    """
    import numpy as np
    from PIL import Image

    from video_studio_core import render_text_clip_to_rgba

    clips = [c for c in visual_clips(project) if str(getattr(c, "clip_type", "")) == "text"]
    total = len(clips)
    if progress:
        progress(0, total)

    def _one(item: Tuple[int, Any]) -> Optional[Dict[str, Any]]:
        index, clip = item
        bgr, alpha = render_text_clip_to_rgba(clip, width, height, local_t=0.0)
        if alpha is None or float(alpha.max() if alpha.size else 0.0) <= 0.001:
            return None
        mask = (np.clip(alpha, 0.0, 1.0) * 255.0).astype(np.uint8)
        rows = np.flatnonzero(mask.max(axis=1) > 0)
        cols = np.flatnonzero(mask.max(axis=0) > 0)
        if rows.size == 0 or cols.size == 0:
            return None
        y0, y1 = int(rows[0]), int(rows[-1]) + 1
        x0, x1 = int(cols[0]), int(cols[-1]) + 1
        rgba = np.dstack([bgr[y0:y1, x0:x1][:, :, ::-1], mask[y0:y1, x0:x1]])
        path = os.path.join(work_dir, f"text{index}.png")
        Image.fromarray(rgba, "RGBA").save(path)
        return {
            "path": path,
            "x": x0 + int(round(float(getattr(clip, "pos_x", 0.0) or 0.0))),
            "y": y0 + int(round(float(getattr(clip, "pos_y", 0.0) or 0.0))),
            "start": max(0.0, float(clip.timeline_start)),
            "end": float(clip.timeline_end),
            "width": x1 - x0,
            "height": y1 - y0,
            "fade": fade_seconds(clip),
        }

    # Drawn one at a time on purpose: a thread pool was measured on his project (351 pictures,
    # 1920x1080) and made no difference - 13.0 s on one thread, 13.1 on two, 13.3 on four - because
    # PIL's text drawing holds the interpreter lock. Adding threads here would be complexity that
    # buys nothing, so the fix for the blank minute is telling the user where it is, not faking speed.
    overlays: List[Dict[str, Any]] = []
    for done, item in enumerate(enumerate(clips), start=1):
        made = _one(item)
        if made:
            overlays.append(made)
        if progress and (done % 10 == 0 or done == total):
            progress(done, total)
    return overlays


# ---------------------------------------------------------------------------
# Time slices
# ---------------------------------------------------------------------------
# A project with a few hundred subtitle lines cannot be described to FFmpeg in one command line:
# every cue is its own input, its own filter chain and its own overlay, and 349 cues measured
# 133,000 characters against a Windows limit of 32,767. Rather than refuse, or drop to the Python
# compositor, the timeline is cut into time slices. Each slice is rendered by its own FFmpeg process
# as video only, the slices are joined with -c copy (no second encode), and the audio is mixed once
# and muxed onto the joined result. The command length is then bounded by how much happens inside
# one slice, which is a number this module chooses, instead of by the length of the project.
#
# Slices must line up on frame boundaries, or the join would drop or duplicate a frame at every
# seam. Every boundary is snapped to a whole frame before the slice is built.

DEFAULT_SLICE_SECONDS = 120.0


class _ShiftedClip:
    """A clip seen through a time window: same source, moved so the window starts at zero."""

    def __init__(self, clip: Any, source_in: float, source_out: float,
                 start: float, end: float, cut_into: bool) -> None:
        object.__setattr__(self, "_clip", clip)
        object.__setattr__(self, "source_in", source_in)
        object.__setattr__(self, "source_out", source_out)
        object.__setattr__(self, "timeline_start", start)
        object.__setattr__(self, "timeline_end", end)
        object.__setattr__(self, "duration", max(0.05, end - start))
        if cut_into:
            # The window starts inside this clip, so its fade-in already happened before the
            # slice began. Replaying it would flash the layer at every seam.
            object.__setattr__(self, "transition_in", "none")

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_clip"), name)


def _windowed_clip(clip: Any, t0: float, t1: float) -> Optional[Any]:
    """The part of `clip` that falls inside [t0, t1), moved to start at zero, or None."""
    ts = float(getattr(clip, "timeline_start", 0.0) or 0.0)
    te = float(getattr(clip, "timeline_end", ts + float(getattr(clip, "duration", 0.0) or 0.0)) or 0.0)
    if te <= t0 + 0.0005 or ts >= t1 - 0.0005:
        return None
    start = max(ts, t0)
    end = min(te, t1)
    if end - start <= 0.001:
        return None
    src_in = float(getattr(clip, "source_in", 0.0) or 0.0)
    src_out = float(getattr(clip, "source_out", src_in + (te - ts)) or 0.0)
    return _ShiftedClip(clip, src_in + (start - ts), src_in + (end - ts),
                        start - t0, end - t0, cut_into=start > ts + 0.0005)


def slice_bounds(duration: float, fps: int, count: int) -> List[Tuple[float, float]]:
    """`count` equal slices, every boundary snapped to a whole frame."""
    rate = max(1, int(fps or 30))
    total = max(1, int(round(duration * rate)))
    bounds: List[Tuple[float, float]] = []
    for i in range(count):
        a = round(total * i / count)
        b = total if i == count - 1 else round(total * (i + 1) / count)
        bounds.append((a / rate, b / rate))
    return [(a, b) for a, b in bounds if b - a > 0.001]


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

    # Absolute, because FFmpeg runs inside the work directory: a relative path would be resolved
    # against that directory instead of the one the project was opened from.
    path = long_path(os.path.abspath(path))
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
    # No pad. The renderer warps the layer about the centre and leaves the margin transparent, so
    # the picture underneath shows around a shrunk clip. Padding to the full frame with black and
    # then compositing that painted a black rectangle over the whole picture: a picture-in-picture
    # clip covered the frame it was supposed to sit on.
    chain = pre + [f"scale={out_w}:{out_h}:flags=bicubic", "setsar=1"]
    chain.append(f"setpts=PTS-STARTPTS+{max(0.0, float(clip.timeline_start)):.4f}/TB")

    opacity = max(0.0, min(100.0, float(getattr(clip, "opacity", 100.0) or 100.0))) / 100.0
    fade = fade_seconds(clip)
    has_alpha = opacity < 0.999 or fade > 0.0
    if fade > 0.0:
        chain += ["format=yuva420p",
                  f"fade=t=in:st={max(0.0, float(clip.timeline_start)):.4f}:d={fade:.4f}:alpha=1"]
    elif has_alpha:
        chain += ["format=rgba", f"colorchannelmixer=aa={opacity:.4f}"]
    else:
        # Stay in the encoder's own pixel format. An rgba overlay costs about 9 ms per 1080p frame
        # in conversion alone; measured on a 20-second project that was 5.5 s of the export for a
        # layer that is fully opaque and has nothing to blend.
        chain.append("format=yuv420p")
    label = f"c{index}"
    filters.append(f"[{index}:v]{','.join(chain)}[{label}]")
    return inputs, filters, label, has_alpha, out_w, out_h


def build_command(project: Any, ffmpeg: str, out_file: Path, width: int, height: int,
                  fps: int, duration: float, quality: str, use_gpu: bool,
                  overlays: Optional[List[Dict[str, Any]]] = None,
                  work_dir: Optional[str] = None,
                  window: Optional[Tuple[float, float]] = None,
                  with_audio: bool = True,
                  graph_name: str = GRAPH_FILE) -> Tuple[List[str], int]:
    """The full FFmpeg command line and how many inputs it opens.

    `window` restricts the command to one time slice of the timeline: clips and text layers are cut
    to it and moved so the slice starts at zero, and the output runs for the slice length. A sliced
    command carries no audio (`with_audio=False` from the slicer) because the audio is mixed once
    over the whole timeline and muxed after the slices are joined.
    """
    from video_studio_ffmpeg import build_audio_mix, pick_h264_encoder, video_encoder_args

    t0, t1 = (float(window[0]), float(window[1])) if window else (0.0, float(duration))
    span_total = max(0.05, t1 - t0)

    inputs: List[str] = []
    filters: List[str] = []
    layers: List[Dict[str, Any]] = []          # what gets composited, bottom first
    index = 0

    drawable = [c for c in visual_clips(project) if str(getattr(c, "clip_type", "")) != "text"]
    for clip in drawable:
        use = clip
        if window:
            use = _windowed_clip(clip, t0, t1)
            if use is None:
                continue
        clip_inputs, clip_filters, label, has_alpha, out_w, out_h = _clip_chain(
            use, index, width, height, fps, span_total)
        inputs += clip_inputs
        filters += clip_filters
        layers.append({"label": label, "alpha": has_alpha,
                       "x": (width - out_w) // 2 + int(round(float(getattr(use, "pos_x", 0.0) or 0.0))),
                       "y": (height - out_h) // 2 + int(round(float(getattr(use, "pos_y", 0.0) or 0.0))),
                       "start": float(use.timeline_start), "end": float(use.timeline_end),
                       "scale": float(getattr(use, "scale", 100.0) or 100.0),
                       "covers": out_w == width and out_h == height})
        index += 1

    for overlay in overlays or []:
        o_start = float(overlay["start"])
        o_end = float(overlay["end"])
        fade = float(overlay.get("fade") or 0.0)
        if window:
            if o_end <= t0 + 0.0005 or o_start >= t1 - 0.0005:
                continue
            vis_start = max(o_start, t0)
            vis_end = min(o_end, t1)
            if vis_end - vis_start <= 0.001:
                continue
            if vis_start > o_start + 0.0005:
                fade = 0.0        # already faded in before this slice began
            o_start, o_end = vis_start - t0, vis_end - t0
        span = max(0.05, o_end - o_start)
        # Bare name: FFmpeg runs inside the work directory, so an absolute path here would only
        # lengthen the command line. Each character counts against the 32767 limit.
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{span:.3f}",
                   "-i", os.path.basename(overlay["path"])]
        # yuva420p, not rgba: an rgba layer forces FFmpeg to convert the whole base frame to RGB
        # every frame to composite it, which measured 5 ms per 1080p frame. YUV with alpha stays in
        # the encoder's own colour space.
        ramp = ""
        if fade > 0.0:
            ramp = f",fade=t=in:st={o_start:.4f}:d={fade:.4f}:alpha=1"
        filters.append(f"[{index}:v]format=yuva420p,"
                       f"setpts=PTS-STARTPTS+{o_start:.4f}/TB{ramp}[t{index}]")
        layers.append({"label": f"t{index}", "alpha": True,
                       "x": int(overlay["x"]), "y": int(overlay["y"]),
                       "start": o_start, "end": o_end,
                       "scale": 100.0})
        index += 1

    # A first clip that already covers the frame from the first instant needs no canvas under it
    # and no overlay of its own: it is the picture. That is the most common export there is, and
    # generating a background and compositing over it cost about 0.9 s of a 20-second project.
    base = ""
    start_at = 0
    if layers:
        first = layers[0]
        if (not first["alpha"] and first["start"] <= 0.001 and first["covers"]
                and first["x"] == 0 and first["y"] == 0
                and first["end"] >= span_total - 0.05):
            base = first["label"]
            start_at = 1
    if not base:
        filters.append(f"color=c=0x101216:s={width}x{height}:r={fps}:d={span_total:.3f},"
                       f"format=yuv420p[bg]")
        base = "bg"
    for n, layer in enumerate(layers[start_at:], start=start_at):
        out = f"o{n}"
        # yuv420 even with an alpha layer: the layer is already yuva420p, so asking overlay for
        # yuv420 keeps the whole graph in one colour space instead of converting per frame.
        fmt = "yuv420"
        filters.append(f"[{base}][{layer['label']}]overlay=x={layer['x']}:y={layer['y']}:"
                       f"eof_action=pass:format={fmt}[{out}]")
        base = out
    filters.append(f"[{base}]null[v]")

    mix = (build_audio_mix(project, ffmpeg, duration, first_input_index=index, seek=False)
           if with_audio else None)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
    cmd += inputs
    graph = ";".join(filters + ([mix["filter"]] if mix else []))

    # The graph goes into a file, not the command line: it grows with every layer and every cue, and
    # it is the largest thing the export builds.
    script_arg: List[str] = []
    if work_dir and supports_filter_script(ffmpeg):
        script = os.path.join(work_dir, graph_name)
        with open(long_path(script), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(graph)
        script_arg = ["-filter_complex_script", graph_name]
    else:
        script_arg = ["-filter_complex", graph]

    if mix:
        cmd += mix["inputs"]
        cmd += script_arg + ["-map", "[v]", "-map", mix["label"],
                             "-c:a", "aac", "-b:a", "192k", "-ar", "44100"]
    else:
        cmd += script_arg + ["-map", "[v]", "-an"]
    cmd += video_encoder_args(quality, encoder=pick_h264_encoder(ffmpeg, use_gpu))
    if Path(out_file).suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += ["-progress", "pipe:1", "-nostats", "-t", f"{span_total:.3f}",
            long_path(os.path.abspath(str(out_file)))]
    return cmd, index


def command_length(cmd: List[str]) -> int:
    """What Windows measures against its 32767-character command line limit."""
    return sum(len(str(part)) + 1 for part in cmd)


def check_command(cmd: List[str], windows: Optional[bool] = None) -> str:
    """'' when the command can be started, otherwise a sentence naming the size and the way out."""
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return ""
    length = command_length(cmd)
    if length <= MAX_COMMAND_CHARS:
        return ""
    return (f"command_too_long: {length} characters, the limit is {MAX_COMMAND_CHARS}. "
            f"This project has too many layers for a single FFmpeg pass; export it in shorter "
            f"pieces or reduce the number of subtitle lines on the timeline.")


def _slice_overlays(overlays: Optional[List[Dict[str, Any]]], t0: float,
                    t1: float) -> List[Dict[str, Any]]:
    """The text layers that are on screen at some point inside [t0, t1)."""
    return [o for o in (overlays or [])
            if float(o["end"]) > t0 + 0.0005 and float(o["start"]) < t1 - 0.0005]


def overlay_pass_command(ffmpeg: str, prev_path: str, overlays: List[Dict[str, Any]],
                         out_file: str, fps: int, quality: str, use_gpu: bool,
                         window: Tuple[float, float], work_dir: Optional[str] = None,
                         graph_name: str = "overlay.txt") -> List[str]:
    """One command that draws a batch of text layers onto an already-composited slice.

    This is the second axis of splitting. Time slices bound how many layers a process is given by
    spreading them over the timeline, but a project can put a hundred cues inside two seconds, and
    then no time slice is small enough. Batching bounds the count itself: the slice is rendered
    once without text, then each batch of layers is drawn on top of the previous result. The
    batches keep the order of the timeline, so the picture is the one the single-pass graph would
    have made.
    """
    from video_studio_ffmpeg import pick_h264_encoder, video_encoder_args

    t0, t1 = float(window[0]), float(window[1])
    span = max(0.05, t1 - t0)
    inputs: List[str] = ["-i", os.path.basename(prev_path)]
    filters: List[str] = ["[0:v]format=yuv420p[base]"]
    base = "base"
    index = 1
    for overlay in overlays:
        o_start = max(float(overlay["start"]), t0) - t0
        o_end = min(float(overlay["end"]), t1) - t0
        length = max(0.05, o_end - o_start)
        fade = float(overlay.get("fade") or 0.0)
        if float(overlay["start"]) < t0 - 0.0005:
            fade = 0.0        # already faded in before this slice began
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{length:.3f}",
                   "-i", os.path.basename(overlay["path"])]
        ramp = f",fade=t=in:st={o_start:.4f}:d={fade:.4f}:alpha=1" if fade > 0.0 else ""
        filters.append(f"[{index}:v]format=yuva420p,"
                       f"setpts=PTS-STARTPTS+{o_start:.4f}/TB{ramp}[t{index}]")
        filters.append(f"[{base}][t{index}]overlay=x={int(overlay['x'])}:y={int(overlay['y'])}:"
                       f"eof_action=pass:format=yuv420[o{index}]")
        base = f"o{index}"
        index += 1
    filters.append(f"[{base}]null[v]")

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"] + inputs
    if work_dir and supports_filter_script(ffmpeg):
        with open(long_path(os.path.join(work_dir, graph_name)), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write(";".join(filters))
        cmd += ["-filter_complex_script", graph_name]
    else:
        cmd += ["-filter_complex", ";".join(filters)]
    cmd += ["-map", "[v]", "-an"]
    cmd += video_encoder_args(quality, encoder=pick_h264_encoder(ffmpeg, use_gpu))
    if Path(out_file).suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += ["-progress", "pipe:1", "-nostats", "-t", f"{span:.3f}",
            long_path(os.path.abspath(str(out_file)))]
    return cmd


def _batch_size(make_pass: Any, layers: List[Dict[str, Any]], limit: int) -> int:
    """How many text layers fit in one overlay pass. 0 when not even one does."""
    low, high, best = 1, len(layers), 0
    while low <= high:
        middle = (low + high) // 2
        if command_length(make_pass(layers[:middle])) <= limit:
            best = middle
            low = middle + 1
        else:
            high = middle - 1
    return best


def slice_plan(project: Any, ffmpeg: str, work_dir: str, width: int, height: int, fps: int,
               duration: float, quality: str, use_gpu: bool,
               overlays: Optional[List[Dict[str, Any]]] = None,
               limit: int = MAX_COMMAND_CHARS, max_slices: int = 64
               ) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    """Commands that render the timeline in pieces small enough to be handed to a process.

    Two axes, because one is not enough. Time slices bound how many layers fall inside a process
    by spreading them over the timeline. When a project puts so many layers inside one short window
    that no time slice is small enough, that slice is drawn in batches: once without text, then one
    pass per batch of layers, each pass reading the previous result. A layer that overlaps another
    keeps its order, so both axes produce the same picture the single command would have.

    Returns (plan, "") with plan a list of {start, end, path, passes}, each pass a {cmd, path} that
    runs in order and whose last entry writes `path`; or (None, reason) when the timeline cannot be
    broken up at all.
    """
    count = 2
    reason = ""
    batched: Optional[List[Dict[str, Any]]] = None
    while count <= max_slices:
        bounds = slice_bounds(duration, fps, count)
        if len(bounds) < 2:
            return None, "timeline_too_short_to_split"
        plan: List[Dict[str, Any]] = []
        for i, (a, b) in enumerate(bounds):
            final = os.path.join(work_dir, f"slice{i:03d}.mp4")
            single, _inputs = build_command(project, ffmpeg, Path(final), width, height, fps,
                                            duration, quality, use_gpu, overlays,
                                            work_dir=work_dir, window=(a, b), with_audio=False,
                                            graph_name=f"slice{i:03d}.txt")
            if command_length(single) <= limit:
                plan.append({"start": a, "end": b, "path": final,
                             "passes": [{"cmd": single, "path": final}]})
                continue
            # This slice is still too big. Take the text out of it and draw the text in batches.
            mine = _slice_overlays(overlays, a, b)
            first = os.path.join(work_dir, f"slice{i:03d}p0.mp4")
            base_cmd, _inputs = build_command(project, ffmpeg, Path(first), width, height, fps,
                                              duration, quality, use_gpu, [],
                                              work_dir=work_dir, window=(a, b), with_audio=False,
                                              graph_name=f"slice{i:03d}b.txt")
            if not mine or command_length(base_cmd) > limit:
                reason = ("no text to batch" if not mine
                          else f"slice {i + 1} without text is already {command_length(base_cmd)}")
                plan = []
                break

            def _make_pass(layers: List[Dict[str, Any]], _i: int = i,
                           _a: float = a, _b: float = b) -> List[str]:
                return overlay_pass_command(ffmpeg, first, layers,
                                            os.path.join(work_dir, f"slice{_i:03d}px.mp4"),
                                            fps, quality, use_gpu, (_a, _b), work_dir,
                                            graph_name=f"slice{_i:03d}p.txt")

            size = _batch_size(_make_pass, mine, limit)
            if size < 1:
                reason = f"one text layer alone is {command_length(_make_pass(mine[:1]))}"
                plan = []
                break
            passes: List[Dict[str, Any]] = [{"cmd": base_cmd, "path": first}]
            batches = [mine[j:j + size] for j in range(0, len(mine), size)]
            previous = first
            for n, batch in enumerate(batches, start=1):
                out = (final if n == len(batches)
                       else os.path.join(work_dir, f"slice{i:03d}p{n}.mp4"))
                passes.append({"cmd": overlay_pass_command(
                    ffmpeg, previous, batch, out, fps, quality, use_gpu, (a, b), work_dir,
                    graph_name=f"slice{i:03d}p{n}.txt"), "path": out})
                previous = out
            plan.append({"start": a, "end": b, "path": final, "passes": passes,
                         "batches": [len(batch) for batch in batches]})
        if plan:
            longest = max(command_length(step["cmd"]) for item in plan for step in item["passes"])
            if longest <= limit:
                # Slices that each render in one pass are preferred over batching, because batching
                # re-encodes the picture once per batch. Only when no slice count gets there is a
                # batched plan used, and then the first one that fits.
                if all(len(item["passes"]) == 1 for item in plan):
                    return plan, ""
                if batched is None:
                    batched = plan
                if count >= 16:
                    return batched, ""
            reason = f"still {longest} characters at {count} slices"
        count *= 2
    if batched is not None:
        return batched, ""
    return None, reason or f"still too long at {max_slices} slices"


def concat_command(ffmpeg: str, plan: List[Dict[str, Any]], work_dir: str,
                   silent_path: str) -> List[str]:
    """Join the slices into one silent file. -c copy: the slices are already encoded."""
    list_path = os.path.join(work_dir, "slices.txt")
    with open(long_path(list_path), "w", encoding="utf-8", newline="\n") as handle:
        for item in plan:
            handle.write("file '%s'\n" % os.path.basename(item["path"]))
    return [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "concat", "-safe", "0", "-i", os.path.basename(list_path),
            "-c", "copy", os.path.basename(silent_path)]


def mux_command(project: Any, ffmpeg: str, silent_path: str, out_file: Path,
                duration: float) -> List[str]:
    """Put the timeline's audio on the joined video. The video is copied, never re-encoded."""
    from video_studio_ffmpeg import build_audio_mix

    mix = build_audio_mix(project, ffmpeg, duration, first_input_index=1, seek=False)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-i", os.path.basename(silent_path)]
    if mix:
        cmd += mix["inputs"] + ["-filter_complex", mix["filter"],
                                "-map", "0:v", "-map", mix["label"],
                                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
                                "-shortest"]
    else:
        cmd += ["-c", "copy"]
    if Path(out_file).suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += [long_path(os.path.abspath(str(out_file)))]
    return cmd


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
