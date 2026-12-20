# -*- coding: utf-8 -*-
"""
HMZ Video Studio Pro — Headless rich-text rendering engine.

Renders a TextStyleSettings-like object into a BGR image + alpha mask with:
font family / bold / italic-aware file lookup, size, alignment, letter & line spacing,
underline, fill opacity, outline (stroke), drop shadow (offset/blur/opacity), glow,
background box (padding/radius/opacity), mirror reflection, and in/out animations
(fade, slide, zoom, typewriter). No Qt dependency, so it is fully unit-testable.
"""

import os
import sys
from collections import OrderedDict
from dataclasses import asdict, is_dataclass
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

ANIMATIONS_IN = ("none", "fade", "slide_up", "slide_down", "zoom", "typewriter")
ANIMATIONS_OUT = ("none", "fade", "slide_up", "slide_down", "zoom")
ALIGNMENTS = ("left", "center", "right")

_FALLBACK_FAMILIES = ("Segoe UI", "Tahoma", "Arial", "Noto Sans Arabic", "DejaVu Sans", "Liberation Sans", "FreeSans")
_HAS_RAQM = bool(features.check("raqm"))
# `features.check("raqm")` says the library is there. It does not say the library applies the
# bidirectional algorithm, and a raqm without a working bidi pass shapes the letters correctly and
# then leaves them in logical order: Arabic comes out backwards while everything looks fine. The
# probe below settles it once, at import, with a string whose answer is known.
_RAQM_BIDI_VERIFIED: Optional[bool] = None

try:                                   # the fallback shaper: reshaping plus a bidi pass in Python
    import arabic_reshaper as _arabic_reshaper_check  # type: ignore  # noqa: F401
    from bidi.algorithm import get_display as _get_display_check  # type: ignore  # noqa: F401

    _RESHAPER_OK = True
except Exception:                      # pragma: no cover - depends on what is installed
    _RESHAPER_OK = False

_font_index: Optional[Dict[str, Dict[str, str]]] = None


def _font_dirs() -> List[Path]:
    dirs: List[Path] = []
    if sys.platform.startswith("win"):
        dirs.append(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    else:
        dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts", Path.home() / ".local/share/fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts")]
    return dirs


def _scan_fonts() -> Dict[str, Dict[str, str]]:
    """Map lower-case family -> {regular,bold,italic,bolditalic: path}. Built once, lazily."""
    index: Dict[str, Dict[str, str]] = {}
    for base in _font_dirs():
        if not base.exists():
            continue
        for root, _dirs, files in os.walk(base):
            for fn in files:
                if not fn.lower().endswith((".ttf", ".otf")):
                    continue
                path = os.path.join(root, fn)
                try:
                    fam, style = ImageFont.truetype(path, 12).getname()
                except Exception:
                    continue
                st = (style or "").lower()
                bold = "bold" in st or "black" in st or "heavy" in st
                ital = "italic" in st or "oblique" in st
                key = ("bold" if bold else "") + ("italic" if ital else "") or "regular"
                if not bold and not ital and st not in ("regular", "normal", "book", ""):
                    # Light/Medium/Condensed variants: keep only if no plain regular exists yet.
                    index.setdefault(fam.lower(), {}).setdefault("regular", path)
                    continue
                index.setdefault(fam.lower(), {})[key] = path
    return index


def font_index() -> Dict[str, Dict[str, str]]:
    global _font_index
    if _font_index is None:
        _font_index = _scan_fonts()
    return _font_index


def available_font_families() -> List[str]:
    return sorted({k.title() if k.islower() else k for k in font_index()})


@lru_cache(maxsize=256)
def resolve_font(family: str, bold: bool, italic: bool, size: int, basic: bool = False) -> Any:
    idx = font_index()
    wanted = [family] + list(_FALLBACK_FAMILIES)
    variant = ("bold" if bold else "") + ("italic" if italic else "") or "regular"
    for fam in wanted:
        entry = idx.get((fam or "").lower())
        if not entry:
            continue
        for key in (variant, "bold" if bold else "regular", "regular", next(iter(entry))):
            path = entry.get(key)
            if path:
                try:
                    return _load(path, size, basic)
                except Exception:
                    continue
    return ImageFont.load_default()


def raqm_applies_bidi() -> bool:
    """True only when this Pillow and libraqm actually reorder right-to-left text.

    The probe is a right-to-left override around "AB". With a working bidi pass the picture is
    "BA", which is exactly what a plain left-to-right draw of "BA" produces, so the two images can
    be compared pixel for pixel. If they differ, the library is not reordering, and every caller
    falls back to the reshaper and python-bidi, which is the path this project has proved.
    """
    global _RAQM_BIDI_VERIFIED
    if _RAQM_BIDI_VERIFIED is not None:
        return _RAQM_BIDI_VERIFIED
    verified = True
    if _HAS_RAQM:
        try:
            path = ""
            for entry in font_index().values():
                for candidate in entry.values():
                    path = candidate
                    break
                if path:
                    break
            if path:
                raqm_font = ImageFont.truetype(path, 24, layout_engine=ImageFont.Layout.RAQM)
                plain_font = ImageFont.truetype(path, 24)

                def draw(font: Any, text: str) -> np.ndarray:
                    canvas = Image.new("L", (96, 48), 0)
                    ImageDraw.Draw(canvas).text((4, 4), text, font=font, fill=255)
                    return np.array(canvas)

                verified = bool(np.array_equal(draw(raqm_font, "\u202eAB\u202c"), draw(plain_font, "BA")))
        except Exception:
            verified = True          # a probe that cannot run must not disable a working library
    _RAQM_BIDI_VERIFIED = verified
    return verified


def usable_raqm() -> bool:
    """Raqm, but only if it reorders. Everything that shapes text asks this, not the flag."""
    return _HAS_RAQM and raqm_applies_bidi()


def text_shaping_state() -> Dict[str, Any]:
    """What this machine can do with Arabic, for the self-test log and for a support case.

    Three states matter. A working raqm shapes and reorders in one pass. A raqm that is present but
    does not reorder is worse than none, because it looks like it worked; it is detected and
    bypassed. With neither, Arabic is drawn in logical order and reads backwards, which is why the
    self-test fails instead of shipping it.
    """
    return {"raqm": bool(_HAS_RAQM), "raqm_reorders": bool(raqm_applies_bidi()),
            "reshaper": bool(_RESHAPER_OK), "shapes_arabic": bool(usable_raqm() or _RESHAPER_OK)}


def _load(path: str, size: int, basic: bool = False) -> Any:
    """A font at `size`. `basic=True` asks for the plain layout engine even when raqm exists.

    That matters when the string has already been put into visual order by the reshaper: handing
    visual-order text to a raqm font makes libraqm apply the bidirectional algorithm a second time
    and the line comes out reversed.
    """
    if usable_raqm() and not basic:
        return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
    # Explicit BASIC, not the default. Pillow's default layout engine is raqm *when it is
    # installed*, so asking for a plain font without naming the engine still gives a raqm font, and
    # raqm applies the bidirectional algorithm to text the reshaper has already put into visual
    # order. That is what reversed the Arabic: not the reshaper, and not the export path.
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)


def _shape(text: str) -> str:
    """Join/reorder Arabic only when Pillow lacks raqm (optional arabic_reshaper + python-bidi)."""
    if usable_raqm() or not any("\u0600" <= ch <= "\u06ff" for ch in text):
        return text
    try:
        import arabic_reshaper  # type: ignore
        from bidi.algorithm import get_display  # type: ignore

        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text


def _hex_rgb(hex_str: str, default: Tuple[int, int, int] = (255, 255, 255)) -> Tuple[int, int, int]:
    h = (hex_str or "").lstrip("#")
    if len(h) != 6:
        return default
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return default


def _g(ts: Any, name: str, default: Any) -> Any:
    return getattr(ts, name, default)


def _anim_state(ts: Any, local_t: Optional[float], duration: Optional[float]) -> Tuple[float, float, str, str]:
    """Return (progress_in, progress_out, anim_in, anim_out); progress 1.0 means fully shown."""
    if local_t is None or duration is None:
        return 1.0, 1.0, "none", "none"
    dur = max(0.05, float(_g(ts, "animation_duration", 0.5)))
    p_in = max(0.0, min(1.0, local_t / dur))
    p_out = max(0.0, min(1.0, (duration - local_t) / dur))
    return p_in, p_out, str(_g(ts, "animation_in", "none")), str(_g(ts, "animation_out", "none"))


def _blur_alpha(mask: Image.Image, radius: float) -> Image.Image:
    return mask.filter(ImageFilter.GaussianBlur(max(0.1, radius))) if radius > 0 else mask


def _tint(mask: Image.Image, rgb: Tuple[int, int, int], opacity: float) -> Image.Image:
    layer = Image.new("RGBA", mask.size, rgb + (0,))
    arr = np.asarray(mask, dtype=np.float32) * max(0.0, min(1.0, opacity))
    layer.putalpha(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)))
    return layer


_CACHE: "OrderedDict[Tuple[Any, ...], Tuple[np.ndarray, np.ndarray]]" = OrderedDict()
_CACHE_MAX = 24
_CACHE_LOCK = threading.Lock()  # preview thread, UI thread and export thread all render text



# ---------------------------------------------------------------------------------------------
# Per-glyph font fallback
#
# A text layer resolves one font per style. When that font lacks a glyph - a Latin word in an
# Arabic-only display font, a currency sign, an emoji - Pillow draws the .notdef box and the line
# comes out as tofu. The fix is to draw the line in runs: every character the primary font covers
# stays on the primary font, and only the characters it lacks are drawn with a fallback font, at the
# same size, on the same baseline, in the same order.
#
# Coverage is read from the font file's own cmap table, because that is the only answer that is
# true: measuring a glyph's width cannot tell a real glyph from a notdef box. The parser handles the
# two formats that cover essentially every font in use (4 and 12), and a font whose table cannot be
# read is treated as covering everything, which keeps today's behaviour rather than guessing.
# ---------------------------------------------------------------------------------------------

_COVERAGE_LOCK = threading.Lock()
_COVERAGE_CACHE: Dict[str, Any] = {}
_FALLBACK_FONT_CACHE: Dict[Tuple[int, bool, bool, int, bool], Any] = {}


class _FontCoverage:
    """Which code points a font file actually has glyphs for."""

    def __init__(self, path: str, ranges: Optional[List[Tuple[int, int]]] = None):
        self.path = path
        self.ranges = ranges          # None means "unknown: assume it covers everything"

    def covers(self, ch: str) -> bool:
        if self.ranges is None:
            return True
        cp = ord(ch)
        for lo, hi in self.ranges:
            if lo <= cp <= hi:
                return True
        return False


def _read_cmap_ranges(path: str) -> Optional[List[Tuple[int, int]]]:
    """Code point ranges from a TrueType/OpenType cmap, or None when it cannot be read."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    try:
        if len(data) < 12:
            return None
        num_tables = int.from_bytes(data[4:6], "big")
        cmap_offset = None
        for i in range(num_tables):
            base = 12 + i * 16
            tag = data[base:base + 4]
            if tag == b"cmap":
                cmap_offset = int.from_bytes(data[base + 8:base + 12], "big")
                break
        if cmap_offset is None or cmap_offset + 4 > len(data):
            return None
        n_subtables = int.from_bytes(data[cmap_offset + 2:cmap_offset + 4], "big")
        best = None
        for i in range(n_subtables):
            rec = cmap_offset + 4 + i * 8
            platform = int.from_bytes(data[rec:rec + 2], "big")
            encoding = int.from_bytes(data[rec + 2:rec + 4], "big")
            offset = int.from_bytes(data[rec + 4:rec + 8], "big")
            sub = cmap_offset + offset
            if sub + 2 > len(data):
                continue
            fmt = int.from_bytes(data[sub:sub + 2], "big")
            score = {(3, 10): 5, (0, 6): 4, (3, 1): 3, (0, 4): 3, (0, 3): 2, (0, 1): 2}.get(
                (platform, encoding), 1)
            if fmt in (4, 12) and (best is None or score > best[0]):
                best = (score, fmt, sub)
        if best is None:
            return None
        _score, fmt, sub = best
        ranges: List[Tuple[int, int]] = []
        if fmt == 4:
            seg_x2 = int.from_bytes(data[sub + 6:sub + 8], "big")
            seg = seg_x2 // 2
            ends = sub + 14
            starts = ends + seg_x2 + 2
            for i in range(seg):
                end = int.from_bytes(data[ends + i * 2:ends + i * 2 + 2], "big")
                start = int.from_bytes(data[starts + i * 2:starts + i * 2 + 2], "big")
                if start == 0xFFFF:
                    continue
                if end >= start:
                    ranges.append((start, end))
        else:
            n_groups = int.from_bytes(data[sub + 12:sub + 16], "big")
            for i in range(n_groups):
                rec = sub + 16 + i * 12
                start = int.from_bytes(data[rec:rec + 4], "big")
                end = int.from_bytes(data[rec + 4:rec + 8], "big")
                if end >= start:
                    ranges.append((start, end))
        ranges.sort()
        return ranges or None
    except Exception:
        return None


def font_coverage(font: Any) -> _FontCoverage:
    path = str(getattr(font, "path", "") or "")
    if not path:
        return _FontCoverage("", None)
    with _COVERAGE_LOCK:
        hit = _COVERAGE_CACHE.get(path)
        if hit is not None:
            return hit
    coverage = _FontCoverage(path, _read_cmap_ranges(path))
    with _COVERAGE_LOCK:
        _COVERAGE_CACHE[path] = coverage
    return coverage


def _fallback_font_for(ch: str, size: int, bold: bool, italic: bool, primary: Any,
                       basic: bool = False) -> Any:
    """A font that actually has a glyph for `ch`, cached per character, size and style."""
    key = (ord(ch), bool(bold), bool(italic), int(size), bool(basic))
    with _COVERAGE_LOCK:
        hit = _FALLBACK_FONT_CACHE.get(key)
        if hit is not None:
            return hit
    chosen = primary
    for family in _FALLBACK_FAMILIES:
        try:
            candidate = resolve_font(family, bold, italic, size, basic)
        except Exception:
            continue
        if font_coverage(candidate).covers(ch):
            chosen = candidate
            break
    with _COVERAGE_LOCK:
        if len(_FALLBACK_FONT_CACHE) > 512:
            _FALLBACK_FONT_CACHE.clear()
        _FALLBACK_FONT_CACHE[key] = chosen
    return chosen


def _text_runs(line: str, font: Any, size: int, bold: bool, italic: bool) -> Tuple[str, List[Tuple[str, Any]]]:
    """Split a line into runs of characters sharing a font, and say what text to draw.

    A line the primary font fully covers comes back as exactly one run with the line unchanged, so
    the caller's drawing path is byte-for-byte what it was before fallback existed.

    A mixed line has to be drawn left to right in VISUAL order, because each run is drawn separately
    and each draw call only sees one string. The runs are then drawn with the *plain* layout engine:
    the text is already in visual order, and handing it to libraqm makes raqm apply the
    bidirectional algorithm again, which reverses the Arabic. That double pass is what put
    "استوديو المونتاج الاحترافي" on screen as "يفارتحلا جاتنوملا ويدوتسلا".
    """
    coverage = font_coverage(font)
    if all(coverage.covers(ch) for ch in line):
        return line, [(line, font)]
    visual = False
    if usable_raqm() and any("\u0600" <= ch <= "\u06ff" for ch in line):
        try:
            import arabic_reshaper  # type: ignore
            from bidi.algorithm import get_display  # type: ignore

            line = get_display(arabic_reshaper.reshape(line))
            visual = True
        except Exception:
            pass
        coverage = font_coverage(font)
    runs: List[Tuple[str, Any]] = []
    for ch in line:
        if coverage.covers(ch):
            ch_font = font
        else:
            ch_font = _fallback_font_for(ch, size, bold, italic, font, basic=visual)
        if runs and runs[-1][1] is ch_font:
            runs[-1] = (runs[-1][0] + ch, ch_font)
        else:
            runs.append((ch, ch_font))
    if visual:
        # Every run for this line must use the plain layout engine, the primary font included, or
        # the characters it covers get reordered by raqm while the fallback ones do not.
        primary_plain = font
        path = str(getattr(font, "path", "") or "")
        if path:
            try:
                primary_plain = _load(path, size, True)
            except Exception:
                primary_plain = font
        runs = [(text, primary_plain if run_font is font else run_font) for text, run_font in runs]
    return line, runs


def render_text_layer(
    ts: Any,
    width: int,
    height: int,
    anchor_y: float = 0.78,
    local_t: Optional[float] = None,
    duration: Optional[float] = None,
    flip_h: bool = False,
    flip_v: bool = False,
) -> Tuple[np.ndarray, np.ndarray]:
    """Render styled text to (bgr uint8 HxWx3, alpha float32 HxW in 0..1). Position offsets are applied by the compositor."""
    p_in, p_out, a_in, a_out = _anim_state(ts, local_t, duration)
    d = asdict(ts) if is_dataclass(ts) else dict(vars(ts))
    key = (width, height, anchor_y, round(p_in, 2), round(p_out, 2), a_in, a_out, flip_h, flip_v, tuple(sorted((k, str(v)) for k, v in d.items())))
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit[0], hit[1]

    scale_h = height / 1080.0
    text = str(_g(ts, "text", "")) or " "
    if a_in == "typewriter" and p_in < 1.0:
        text = text[: max(1, int(len(text) * p_in))]
    size_mult = 1.0
    if a_in == "zoom" and p_in < 1.0:
        size_mult = 0.55 + 0.45 * p_in
    if a_out == "zoom" and p_out < 1.0:
        size_mult = min(size_mult, 0.55 + 0.45 * p_out)
    font_px = max(10, int(float(_g(ts, "font_size", 48)) * scale_h * size_mult))
    font = resolve_font(str(_g(ts, "font_family", "Segoe UI")), bool(_g(ts, "bold", True)), bool(_g(ts, "italic", False)), font_px)

    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    lines = [_shape(ln) for ln in text.split("\n")] or [" "]
    spacing = float(_g(ts, "letter_spacing", 0.0)) * scale_h
    has_arabic = any("\u0600" <= ch <= "\u06ff" for ch in text)
    use_spacing = abs(spacing) > 0.01 and not has_arabic  # per-character drawing would break Arabic joining
    widths: List[float] = []
    line_runs: List[List[Tuple[str, Any]]] = []
    line_texts: List[str] = []
    for ln in lines:
        drawn, runs = _text_runs(ln, font, font_px, bool(_g(ts, "bold", True)), bool(_g(ts, "italic", False)))
        line_texts.append(drawn)
        line_runs.append(runs)
        if len(runs) == 1:
            w_ln = probe.textlength(drawn, font=runs[0][1])
        else:
            w_ln = sum(probe.textlength(run_text, font=run_font) for run_text, run_font in runs)
        if use_spacing:
            w_ln += spacing * max(0, len(drawn) - 1)
        widths.append(w_ln)
    try:
        ascent, descent = font.getmetrics()
    except Exception:
        ascent, descent = font_px, int(font_px * 0.25)
    line_h = (ascent + descent) * max(0.5, float(_g(ts, "line_spacing", 1.0)))
    block_w = max(widths) if widths else 1.0
    block_h = line_h * len(lines)

    cx = width / 2.0
    top = anchor_y * height - block_h / 2.0
    if a_in == "slide_up" and p_in < 1.0:
        top += (1.0 - p_in) * height * 0.08
    if a_in == "slide_down" and p_in < 1.0:
        top -= (1.0 - p_in) * height * 0.08
    if a_out == "slide_up" and p_out < 1.0:
        top -= (1.0 - p_out) * height * 0.08
    if a_out == "slide_down" and p_out < 1.0:
        top += (1.0 - p_out) * height * 0.08
    align = str(_g(ts, "align", "center"))

    stroke_w = max(0, int(round(float(_g(ts, "stroke_width", 0)) * scale_h)))
    fill_rgb = _hex_rgb(str(_g(ts, "text_color_hex", "#FFFFFF")))
    stroke_rgb = _hex_rgb(str(_g(ts, "stroke_color_hex", "#000000")), (0, 0, 0))
    fill_a = int(255 * max(0, min(100, float(_g(ts, "text_opacity", 100)))) / 100.0)

    text_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    td = ImageDraw.Draw(text_layer)
    for i, ln in enumerate(lines):
        lw = widths[i]
        x0 = cx - block_w / 2.0 if align == "left" else (cx + block_w / 2.0 - lw if align == "right" else cx - lw / 2.0)
        y0 = top + i * line_h
        if use_spacing:
            x = x0
            for ch in ln:
                td.text((x, y0), ch, font=font, fill=fill_rgb + (fill_a,), stroke_width=stroke_w, stroke_fill=stroke_rgb + (255,))
                x += probe.textlength(ch, font=font) + spacing
        elif len(line_runs[i]) == 1:
            td.text((x0, y0), line_texts[i], font=line_runs[i][0][1], fill=fill_rgb + (fill_a,),
                    stroke_width=stroke_w, stroke_fill=stroke_rgb + (255,))
        else:
            # Mixed fonts in one line: advance by each run's own measured width, same baseline.
            x = x0
            for run_text, run_font in line_runs[i]:
                td.text((x, y0), run_text, font=run_font, fill=fill_rgb + (fill_a,),
                        stroke_width=stroke_w, stroke_fill=stroke_rgb + (255,))
                x += probe.textlength(run_text, font=run_font)
        if bool(_g(ts, "underline", False)):
            uy = y0 + ascent + max(2, font_px // 12)
            td.line([(x0, uy), (x0 + lw, uy)], fill=fill_rgb + (fill_a,), width=max(1, font_px // 14))

    layers: List[Image.Image] = []
    if bool(_g(ts, "bg_enabled", False)):
        pad = float(_g(ts, "bg_padding", 14)) * scale_h
        bg = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ImageDraw.Draw(bg).rounded_rectangle(
            [cx - block_w / 2 - pad, top - pad * 0.6, cx + block_w / 2 + pad, top + block_h + pad * 0.6],
            radius=float(_g(ts, "bg_radius", 10)) * scale_h,
            fill=_hex_rgb(str(_g(ts, "bg_color_hex", "#000000")), (0, 0, 0)) + (int(255 * float(_g(ts, "bg_opacity", 75)) / 100.0),),
        )
        layers.append(bg)
    alpha_mask = text_layer.split()[3]
    if bool(_g(ts, "glow_enabled", False)):
        r = float(_g(ts, "glow_radius", 12)) * scale_h
        glow_mask = _blur_alpha(alpha_mask, r).point(lambda v: min(255, int(v * 2.2)))
        layers.append(_tint(glow_mask, _hex_rgb(str(_g(ts, "glow_color_hex", "#00D2E6")), (0, 210, 230)), 1.0))
    if bool(_g(ts, "shadow_enabled", False)):
        sh = Image.new("L", (width, height), 0)
        sh.paste(alpha_mask, (int(float(_g(ts, "shadow_dx", 4)) * scale_h), int(float(_g(ts, "shadow_dy", 4)) * scale_h)))
        sh = _blur_alpha(sh, float(_g(ts, "shadow_blur", 6)) * scale_h)
        layers.append(_tint(sh, _hex_rgb(str(_g(ts, "shadow_color_hex", "#000000")), (0, 0, 0)), float(_g(ts, "shadow_opacity", 70)) / 100.0))
    if bool(_g(ts, "reflection_enabled", False)):
        y_a = max(0, int(top - stroke_w - 2))
        y_b = min(height, int(top + block_h + stroke_w + 2))
        if y_b > y_a:
            region = text_layer.crop((0, y_a, width, y_b)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            arr = np.asarray(region, dtype=np.float32).copy()
            fade = np.linspace(1.0, 0.0, arr.shape[0], dtype=np.float32)[:, None]
            arr[..., 3] *= fade * (float(_g(ts, "reflection_opacity", 40)) / 100.0)
            refl = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            refl.paste(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)), (0, y_b + int(float(_g(ts, "reflection_gap", 4)) * scale_h)))
            layers.append(refl)
    layers.append(text_layer)

    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for layer in layers:
        out = Image.alpha_composite(out, layer)
    rgba = np.asarray(out, dtype=np.uint8)
    bgr = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2BGR)
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    if a_in == "fade":
        alpha *= p_in
    if a_out == "fade":
        alpha *= p_out
    if flip_h:
        bgr, alpha = cv2.flip(bgr, 1), cv2.flip(alpha, 1)
    if flip_v:
        bgr, alpha = cv2.flip(bgr, 0), cv2.flip(alpha, 0)

    with _CACHE_LOCK:
        _CACHE[key] = (bgr, alpha)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return bgr, alpha


def alpha_bounds(alpha: np.ndarray, thresh: float = 0.02) -> Optional[Tuple[int, int, int, int]]:
    """Bounding box (x0, y0, x1, y1) of visible pixels, or None if empty."""
    ys, xs = np.where(alpha > thresh)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def diagnose_text(text: str, family: str = "Segoe UI", size: int = 64,
                  out_dir: Optional[Path] = None, bold: bool = False) -> Dict[str, Any]:
    """What the text engine actually does with one string on this machine.

    Read-only: it renders into its own image and changes nothing about the application. It exists
    because a reversal that cannot be reproduced on the machine doing the fixing has to be answered
    by the machine that shows it, and the answer needs to be one command and one file rather than a
    conversation.
    """
    import os

    report: Dict[str, Any] = {"text": text, "family": family, "size": size}
    report.update({f"shaping_{k}": v for k, v in text_shaping_state().items()})
    font = resolve_font(family, bold, False, size)
    report["resolved_font_path"] = str(getattr(font, "path", "") or "")
    report["resolved_layout_engine"] = str(getattr(font, "layout_engine", "unknown"))
    drawn, runs = _text_runs(text, font, size, bold, False)
    report["drawn_text"] = drawn
    report["runs"] = [
        {"text": run_text, "font_path": str(getattr(run_font, "path", "") or ""),
         "layout_engine": str(getattr(run_font, "layout_engine", "unknown"))}
        for run_text, run_font in runs
    ]
    primary_path = str(getattr(font, "path", "") or "")
    # "The fallback branch fired" is three signals, because on a machine where the fallback family
    # happens to be the same file as the primary one the runs merge and the font comparison alone
    # would say no. A reordered drawn string is the definitive one: the engine put the text into
    # visual order itself, which is what this branch does and what the raqm path does not.
    report["fallback_branch_fired"] = bool(
        drawn != text
        or len(runs) > 1
        or any(run["font_path"] and run["font_path"] != primary_path for run in report["runs"])
    )
    report["arabic_run_font_path"] = next(
        (run["font_path"] for run in report["runs"] if any("\u0600" <= ch <= "\u06ff" for ch in run["text"])),
        "",
    )
    report["reordered"] = drawn != text

    written: List[str] = []
    try:
        from PIL import Image as _Image

        from video_studio_core import TextStyleSettings  # local: core imports this module

        style = TextStyleSettings(text=text, font_family=family, font_size=size,
                                  bold=bold, stroke_width=0, shadow_enabled=False)
        width, height = 1600, 1080
        bgr, alpha = render_text_layer(style, width, height)
        if out_dir is not None:
            out_dir = Path(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            canvas = np.zeros((height, width, 3), dtype=np.uint8)
            canvas[:] = (16, 18, 22)
            a = np.clip(alpha, 0.0, 1.0)[..., None]
            composed = (bgr.astype(np.float32) * a + canvas.astype(np.float32) * (1.0 - a)).astype(np.uint8)
            layer_path = out_dir / "diagnose-text-layer.png"
            # ascontiguousarray: the BGR->RGB view has a negative stride, and PIL's fromarray
            # does not accept a strided array on every platform (it failed on Windows).
            _Image.fromarray(np.ascontiguousarray(composed[:, :, ::-1])).save(layer_path)
            written.append(str(layer_path))
            mask = (np.clip(alpha, 0.0, 1.0) * 255).astype(np.uint8)
            alpha_path = out_dir / "diagnose-text-alpha.png"
            _Image.fromarray(mask).save(alpha_path)
            written.append(str(alpha_path))
    except Exception as exc:
        report["render_error"] = f"{type(exc).__name__}: {exc}"
    report["files"] = written
    report["python"] = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    try:
        import PIL

        report["pillow"] = getattr(PIL, "__version__", "")
    except Exception:
        report["pillow"] = ""
    report["platform"] = f"{os.name} {getattr(sys, 'platform', '')}"
    return report
