# -*- coding: utf-8 -*-
"""Thumbnails for the media panel, so the library can be read at a glance instead of by file name.

Two rules shape this module:

* Extraction happens off the UI thread. A dozen imported files must not freeze the window while
  ffmpeg opens each one, so the panel asks a worker and fills the icons in as they arrive.
* A thumbnail is cached on disk, keyed by the file's path, size and modified time, so reopening a
  project costs one directory listing and no decoding at all. The key includes the modified time
  because the same path can be a different video after an edit or a re-export.

A thumbnail that cannot be made returns None and the panel keeps the plain item. A missing preview
is a small disappointment; a panel that hangs on an unreadable file is a defect.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Optional

THUMB_SIZE = 128

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg")


def cache_key(path: str, size: int = THUMB_SIZE) -> str:
    """A stable name for one file's thumbnail, tied to its current content on disk."""
    p = Path(path)
    try:
        stat = p.stat()
        stamp = f"{p.resolve()}|{stat.st_size}|{int(stat.st_mtime)}|{size}"
    except OSError:
        stamp = f"{p}|missing|{size}"
    return hashlib.sha1(stamp.encode("utf-8", "replace")).hexdigest()[:20]


def cached_thumbnail(path: str, cache_dir: Path, size: int = THUMB_SIZE) -> Optional[Path]:
    """The cached thumbnail for this file, if one was made from this exact version of it."""
    candidate = Path(cache_dir) / f"{cache_key(path, size)}.png"
    return candidate if candidate.is_file() else None


def _from_image(path: Path, out: Path, size: int) -> bool:
    try:
        from PIL import Image

        with Image.open(path) as im:
            im.draft("RGB", (size * 2, size * 2))  # let JPEG decode smaller when it can
            im = im.convert("RGB")
            im.thumbnail((size, size))
            canvas = Image.new("RGB", (size, size), (16, 18, 22))
            canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
            canvas.save(out, "PNG")
        return True
    except Exception:
        return False


def _from_video(path: Path, out: Path, size: int, ffmpeg: Optional[str]) -> bool:
    if not ffmpeg:
        return False
    tmp = out.with_suffix(".raw.png")
    try:
        # One frame a second in: the first frame of many clips is black, and a black square reads
        # as a broken thumbnail rather than as the opening shot.
        result = subprocess.run(
            [ffmpeg, "-v", "error", "-y", "-ss", "1", "-i", str(path), "-frames:v", "1",
             "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease,"
                    f"pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=0x101216",
             str(tmp)],
            capture_output=True, timeout=20,
        )
        if result.returncode != 0 or not tmp.is_file():
            return False
        os.replace(tmp, out)
        return True
    except Exception:
        return False
    finally:
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass


def make_thumbnail(path: str, cache_dir: Path, size: int = THUMB_SIZE,
                   ffmpeg: Optional[str] = None) -> Optional[Path]:
    """Return a thumbnail for this file, making and caching it when needed.

    None means no thumbnail could be made, which the caller must treat as "show the plain item".
    """
    p = Path(path)
    if not p.is_file():
        return None
    cache_dir = Path(cache_dir)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    hit = cached_thumbnail(path, cache_dir, size)
    if hit is not None:
        return hit
    out = cache_dir / f"{cache_key(path, size)}.png"
    ext = p.suffix.lower()
    ok = False
    if ext in IMAGE_EXTS:
        ok = _from_image(p, out, size)
    elif ext in VIDEO_EXTS:
        ok = _from_video(p, out, size, ffmpeg)
    if ok and out.is_file():
        return out
    try:
        if out.is_file():
            out.unlink()
    except OSError:
        pass
    return None
