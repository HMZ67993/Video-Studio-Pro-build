#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HMZ Video Studio Pro — Main Desktop Application Entry Point (`video_studio.py`)
Implements the 5-Zone CapCut Pro Desktop Interface + Full HMZ-Bytes-App Standard:
  - Immediate Arabic (RTL) / English (LTR) switching while keeping timecodes, paths, numbers, and timeline LTR
  - Dark (Cinema Default) / Light / System themes + 5 Accent Colors
  - Multi-track interactive timeline (QPainter) with waveforms, keyframes, transitions, and magnetic snapping
  - Live interactive preview canvas with mouse transform gizmos
  - 5-tab Inspector (Video/Blend/Masks/Chroma, Color Grading/LUT, Speed Ramping, Audio/EQ, Keyframes/Text)
  - 7-section Browser (Media Bin, Audio, Text/SRT, Effects, Transitions, Local AI Hub, Stickers)
  - Dual Licensing Dialogs (Gumroad + Ed25519 Manual Serial + Signed Manual Payment with WhatsApp)
  - Built-in F1 Interactive Guide, "More of Our Apps" Store, About Dialog, Background Update Check
  - Rotating crash.log (~200KB max) via sys.excepthook & threading.excepthook + settings.json in %APPDATA%
"""

import datetime
import asyncio
import hashlib
import json
import platform
import re
import uuid
import os
import sys
import threading
import time
import traceback
import weakref
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from video_studio_core import (
    probe_media_duration,
    ASPECT_RATIOS,
    EQUALIZER_PRESETS,
    RESOLUTION_PRESETS,
    SPEED_CURVE_PRESETS,
    TextStyleSettings,
    TimelineClip,
    TimelineMarker,
    VideoStudioProject,
    track_accepts,
    export_clips_to_srt,
    parse_srt_content,
)
import video_studio_entitlements as entitlements
import video_studio_locks as locks
from video_studio_guide import get_guide_sections
from video_studio_i18n import APP_VERSION, tr
from video_studio_license import (
    LicenseManager,
)
from video_studio_ffmpeg import (FFMPEG_DOWNLOAD_PAGE, HARDWARE_ENCODERS, bundled_ffmpeg_dir,
                                 detect_hardware_encoder, detect_nvenc, download_ffmpeg,
                                 export_audio_plan, ffmpeg_buildconf, find_ffmpeg,
                                 project_has_audio, selftest_bundled_ffmpeg, validate_ffmpeg)
import video_studio_qtinfo as qtinfo
from video_studio_integrity import check_integrity, is_compiled, launcher_path
from video_studio_update import is_newer_version
from video_studio_plugins import AIPluginRegistry
from video_studio_recent import RecentProjects
from video_studio_store import (
    DEFAULT_PRODUCTS_JSON_URL, get_catalog_status, load_cached_products_catalog, load_products_catalog,
)
from video_studio_theme import ACCENT_COLORS, apply_theme_to_app, get_effective_palette

# Activate a previously installed per-user AI runtime before optional plugins
# attempt lazy imports. Missing/incomplete runtimes are intentionally ignored.
try:
    from video_studio_ai_runtime import activate_runtime
    activate_runtime()
except Exception:
    pass


MAX_CRASH_LOG_BYTES = 200 * 1024  # ~200 KB

try:
    from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, Qt, QThread, QTimer, Signal, qVersion
    from PySide6.QtGui import (
        QColor,
        QGuiApplication,
        QIcon,
        QAction,
        QActionGroup,
        QImage,
        QKeySequence,
        QPainter,
        QPainterPath,
        QPen,
        QPixmap,
        QShortcut,
        QTextOption,
    )
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QSlider,
        QSplashScreen,
        QSplitter,
        QStackedWidget,
        QTabWidget,
        QTextBrowser,
        QToolButton,
        QVBoxLayout,
        QWidget,
    )

    from video_studio_home import HomeScreen

    HAS_QT = True
except ImportError:
    HAS_QT = False

# Kept here as lightweight constants so Home-screen drag/drop validation does not
# need to import the entire editor panels/timeline stack during startup.
MEDIA_EXTS = (
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".m4a",
    ".aac", ".ogg", ".flac", ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".gif", ".srt", ".hvsp",
)
STICKER_MIME = "application/x-hmz-sticker"


def _make_notices_view(body: str, parent: Any = None) -> Any:
    """Read-only notices view that wraps long URLs and never needs horizontal scrolling."""
    view = QPlainTextEdit(parent)
    view.setReadOnly(True)
    view.setPlainText(body)
    view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    view.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return view


from video_studio_channel import STORE, install_channel, updates_managed_externally
import video_studio_audiocurve as audiocurve
from video_studio_audio_templates import (
    TEMPLATES as audio_templates,
    apply_template as audio_template_apply,
    describe as audio_template_describe,
)
from video_studio_textfix import (
    SOURCE_KEY as transcript_source_key,
    TRANSCRIBED as transcript_flag,
    apply_suggestions as apply_textfix,
    suggest_for_transcript,
)
from video_studio_subtitles import (
    POSITION_PRESETS,
    reposition_clips,
    CUE_KEY as subtitle_cue_key,
    STYLES as subtitle_styles,
    style_of as subtitle_style_of,
    cue_groups as subtitle_cue_groups,
    base_direction as subtitle_direction,
    subtitle_clips,
    wrap as wrap_subtitle,
)
from video_studio_templates import (
    Template,
    apply_template,
    by_category as templates_in_category,
    categories as template_categories,
    insert_template,
)
from video_studio_social import (
    aspect_mismatch as social_aspect_mismatch,
    human_size,
    preset as social_preset,
    presets as social_presets,
)


def get_app_data_dir(custom_dir: Optional[Path] = None) -> Path:
    if custom_dir is not None:
        base = Path(custom_dir)
    else:
        appdata = os.environ.get("APPDATA") or str(Path.home() / ".config")
        base = Path(appdata) / "HMZVideoStudioPro"
    base.mkdir(parents=True, exist_ok=True)
    return base


_REDACT_PATTERNS = [
    re.compile(r"VSP\d+-[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"),                 # manual serials
    re.compile(r"(?i)(license[_ ]?key|access[_ ]?token|token|secret|password|api[_-]?key)\s*[=:]\s*\S+"),
    re.compile(r"[A-Fa-f0-9]{8}-[A-Fa-f0-9]{8}-[A-Fa-f0-9]{8}-[A-Fa-f0-9]{8}"),  # Gumroad-style keys
    re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/])"),  # long base64 blobs (keys)
]


def redact_sensitive(text: str) -> str:
    """Remove serials, license keys, tokens and key-like blobs before anything is written to crash.log."""
    for pat in _REDACT_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def write_export_failure(info: Dict[str, Any], custom_dir: Optional[Path] = None) -> Path:
    """Record why an export failed, and return the log so the dialog can name it.

    The dialog only ever showed the last few hundred characters of the message, which for a Windows
    error is a sentence with no context: two rounds of a path-length bug were spent guessing because
    the app kept its own evidence to itself.
    """
    log_path = get_app_data_dir(custom_dir) / "crash.log"
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    entry = [f"\n=== [{ts}] Video Studio Pro v{APP_VERSION} Export failure ===",
             f"OS: {platform.platform()} | Python: {platform.python_version()} | compiled: {is_compiled()}"]
    for key in ("error", "mode", "native_skipped", "encoder", "audio", "compose_seconds",
                "encode_seconds", "total_seconds", "frames", "output", "work_dir", "command"):
        if key in info:
            entry.append(f"{key}: {info.get(key)}")
    try:
        existing = log_path.read_bytes() if log_path.exists() else b""
    except Exception:
        existing = b""
    combined = existing + ("\n".join(entry) + "\n").encode("utf-8", errors="replace")
    if len(combined) > MAX_CRASH_LOG_BYTES:
        combined = combined[-MAX_CRASH_LOG_BYTES:]
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_bytes(combined)
    except Exception:
        pass
    return log_path


def write_crash_log(exc_type: Any, exc_value: Any, exc_tb: Any, custom_dir: Optional[Path] = None) -> Path:
    """Append formatted traceback to crash.log and trim file to the last ~200KB."""
    log_path = get_app_data_dir(custom_dir) / "crash.log"
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    tb_text = redact_sensitive("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    ref_id = uuid.uuid4().hex[:8].upper()
    env = f"OS: {platform.platform()} | Python: {platform.python_version()} | compiled: {is_compiled()}"
    entry = f"\n=== [{ts}] Video Studio Pro v{APP_VERSION} Crash Report | ref {ref_id} ===\n{env}\n{tb_text}\n"
    write_crash_log.last_ref = ref_id  # type: ignore[attr-defined]
    existing = b""
    if log_path.exists():
        try:
            existing = log_path.read_bytes()
        except Exception:
            existing = b""
    combined = existing + entry.encode("utf-8", errors="replace")
    if len(combined) > MAX_CRASH_LOG_BYTES:
        combined = combined[-MAX_CRASH_LOG_BYTES:]
    try:
        log_path.write_bytes(combined)
    except Exception:
        pass
    return log_path


def install_exception_hooks(custom_dir: Optional[Path] = None) -> None:
    """Install sys.excepthook and threading.excepthook with friendly message instead of silent crash."""

    def _sys_hook(exc_type: Any, exc_value: Any, exc_tb: Any) -> None:
        log_file = write_crash_log(exc_type, exc_value, exc_tb, custom_dir)
        if HAS_QT and QApplication.instance() is not None:
            try:
                QMessageBox.critical(
                    None,
                    "Video Studio Pro — خطأ غير متوقع / Unexpected Error",
                    f"حدث خطأ غير متوقع وتم حفظ التفاصيل في سجل الأعطال:\n{log_file}\n"
                    f"رقم المرجع: {getattr(write_crash_log, 'last_ref', '-')}\n\n"
                    f"An unexpected error occurred and was logged to:\n{log_file}\n"
                    f"Reference ID: {getattr(write_crash_log, 'last_ref', '-')}",
                )
            except Exception:
                pass

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        write_crash_log(args.exc_type, args.exc_value, args.exc_traceback, custom_dir)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


_LICENSE_MSG_KEYS = {
    "ok": "lic_msg_ok", "invalid": "lic_msg_invalid", "product": "lic_msg_product", "device": "lic_msg_device",
    "expired": "lic_msg_expired", "disabled": "lic_msg_disabled", "network_error": "lic_msg_network",
    "network": "lic_msg_network", "rate_limited": "lic_msg_rate_limited",
    "maintenance": "lic_msg_maintenance", "removed": "lic_msg_removed",
    "not_yet_valid": "lic_msg_not_yet_valid",
    "not_configured": "lic_msg_not_configured", "integrity": "lic_msg_integrity",
}


def license_message_key(status: str) -> str:
    return _LICENSE_MSG_KEYS.get(status, "lic_msg_invalid")


def _resource_path(name: str) -> Path:
    """Locate a bundled resource (PyInstaller `_MEIPASS` or next to the script)."""
    base = Path(getattr(sys, "_MEIPASS", Path(os.path.abspath(__file__)).parent))
    return base / name


SINGLE_INSTANCE_KEY = "HMZVideoStudioPro_single_instance"


class SettingsManager:
    """Manage user settings in `%APPDATA%/HMZVideoStudioPro/settings.json`."""

    def __init__(self, custom_dir: Optional[Path] = None):
        self.path = get_app_data_dir(custom_dir) / "settings.json"
        self.data: Dict[str, Any] = {
            "lang": "ar",
            "theme": "dark",
            "accent": "cyan",
            "window_width": 1440,
            "window_height": 880,
            "products_url": DEFAULT_PRODUCTS_JSON_URL,
            "last_project_path": "",
            "update_check_hours": 6,
        }
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
                else:
                    raise ValueError("settings root is not an object")
            except Exception:
                # Corrupt file: keep a copy for diagnosis and continue with defaults.
                try:
                    os.replace(self.path, self.path.with_name(f"settings.corrupt-{int(datetime.datetime.now().timestamp())}.json"))
                except Exception:
                    pass
        return self.data

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)  # atomic: never leaves a half-written settings.json
        except Exception:
            pass


def format_timecode_ltr(seconds: float, fps: int = 30) -> str:
    """Format seconds into SMPTE timecode `HH:MM:SS:FF` (always LTR)."""
    sec = max(0.0, float(seconds))
    total_int = int(sec)
    hrs = total_int // 3600
    mins = (total_int % 3600) // 60
    secs = total_int % 60
    frames = int(round((sec - total_int) * fps)) % max(1, fps)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}:{frames:02d}"


def handle_remove_integrations(custom_dir: Optional[Path] = None) -> int:
    """Called by Inno Setup uninstaller (`--remove-integrations`) to clean temporary cache files."""
    app_dir = get_app_data_dir(custom_dir)
    # Remove only this build channel's catalog cache; a Production uninstall must not
    # delete the Preview cache (and vice versa).
    try:
        from video_studio_store import _get_cache_path
        _get_cache_path(app_dir).unlink(missing_ok=True)
    except Exception:
        pass
    try:
        (app_dir / "single_instance.lock").unlink(missing_ok=True)
    except Exception:
        pass
    return 0


def default_export_folder(settings_data: Dict[str, Any]) -> Path:
    """Where an export goes when the user has not picked a folder: their Videos folder.

    The default used to be the home folder itself, so the owner's first successful export landed at
    C:\\Users\\hamza.mansour\\hmz_exported_video.mp4 next to his Documents and Downloads. A remembered
    folder wins while it still exists; if it was deleted, or it was on a drive that is not connected,
    the Videos folder is used instead and the export says so rather than failing.
    """
    remembered = str(settings_data.get("export_dir") or "").strip()
    if remembered:
        try:
            if Path(remembered).is_dir():
                return Path(remembered)
        except OSError:
            pass
    videos = Path.home() / "Videos"
    if videos.is_dir():
        return videos
    return Path.home()


def default_export_path(settings_data: Dict[str, Any]) -> Path:
    """The full default output path: the folder above, with a name that says what it is."""
    return default_export_folder(settings_data) / "video_studio_export.mp4"


class StudioAppController:
    """Core UI state controller binding Project, Licensing, AI Plugins, Settings, Theme, and Localization."""

    def __init__(self, custom_data_dir: Optional[Path] = None):
        self.custom_data_dir = custom_data_dir
        self.settings = SettingsManager(custom_data_dir)
        self.recents = RecentProjects(get_app_data_dir(custom_data_dir))
        self.current_project_path = ""  # file the open project was loaded from / last saved to ("" = never saved)
        self.license_mgr = LicenseManager(custom_storage_dir=custom_data_dir)
        self.integrity_status = "skipped"  # set by the startup integrity worker (compiled builds only)
        self.ai_registry = AIPluginRegistry(models_dir=custom_data_dir)  # ffmpeg path is passed per run
        self.project = VideoStudioProject(name="HMZ Project 1", aspect_ratio="16:9", fps=30)
        self.project.stabilization_cache_dir = get_app_data_dir(custom_data_dir) / "stabilization"
        self.selected_clip_id: Optional[str] = None
        self.selected_ids: List[str] = []
        self.clipboard: List[TimelineClip] = []
        self.preview_quality_scale: float = 0.5
        self.media_bin: List[str] = []
        self._seed_demo_timeline()
        self._saved_digest = self.project_digest()

    def _seed_demo_timeline(self) -> None:
        v_track = next(t for t in self.project.tracks if t.track_type == "video")
        t_track = next(t for t in self.project.tracks if t.track_type == "text")
        intro_clip = TimelineClip(
            name="Intro Scene",
            clip_type="video",
            timeline_start=0.0,
            duration=5.0,
            transition_in="crossfade",
            transition_duration=0.6,
        )
        title_clip = TimelineClip(
            name="Welcome Title",
            clip_type="text",
            timeline_start=0.5,
            duration=4.0,
            text_style=TextStyleSettings(
                text="Video Studio Pro — استوديو المونتاج الاحترافي",
                font_size=46,
                text_color_hex="#FFFFFF",
                stroke_color_hex="#000000",
                stroke_width=3,
                bg_enabled=True,
                bg_color_hex="#0D3B42",
            ),
        )
        v_track.clips.append(intro_clip)
        t_track.clips.append(title_clip)
        self.select_clip(intro_clip.id)
        self.project._undo_stack.clear()

    @property
    def lang(self) -> str:
        return self.settings.data.get("lang", "ar")

    # ---- autosave / recovery ------------------------------------------------------
    def project_digest(self) -> str:
        d = self.project.to_dict()
        d.pop("playhead_sec", None)  # moving the playhead is not an edit
        return hashlib.sha1(json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def is_dirty(self) -> bool:
        return self.project_digest() != self._saved_digest

    def autosave_path(self) -> Path:
        return get_app_data_dir(self.custom_data_dir) / "autosave.hvsp"

    def autosave_if_dirty(self) -> bool:
        """Write the recovery copy atomically when there are unsaved edits. Never raises."""
        try:
            if not self.is_dirty():
                return False
            target = self.autosave_path()
            tmp = target.with_suffix(".hvsp.tmp")
            tmp.write_text(self.project.to_json_string(), encoding="utf-8")
            os.replace(tmp, target)
            return True
        except Exception:
            return False

    def mark_saved(self) -> None:
        """Call after an explicit save/open/new: the project now matches disk, so the recovery copy is obsolete."""
        self._saved_digest = self.project_digest()
        try:
            self.autosave_path().unlink(missing_ok=True)
        except Exception:
            pass

    def has_recovery(self) -> bool:
        p = self.autosave_path()
        try:
            if not p.exists():
                return False
            json.loads(p.read_text(encoding="utf-8"))
            return True
        except Exception:
            try:
                p.rename(p.with_suffix(".corrupt"))  # keep it for diagnosis, don't offer a broken file again
            except Exception:
                pass
            return False

    def recover_project(self) -> bool:
        try:
            self.project.load_project_file(str(self.autosave_path()))
            self.project.stabilization_cache_dir = get_app_data_dir(self.custom_data_dir) / "stabilization"
            self._saved_digest = ""  # recovered work is unsaved by definition
            return True
        except Exception:
            return False

    def ffmpeg_path(self) -> Optional[str]:
        """Usable ffmpeg executable (user-chosen, downloaded into app data, next to the EXE, or on PATH) or None."""
        return find_ffmpeg(get_app_data_dir(self.custom_data_dir), str(self.settings.data.get("ffmpeg_path", "")))

    def toggle_language(self) -> str:
        new_lang = "en" if self.lang == "ar" else "ar"
        self.settings.data["lang"] = new_lang
        self.settings.save()
        return new_lang

    def set_theme_and_accent(self, theme_mode: str, accent_key: str) -> Dict[str, str]:
        self.settings.data["theme"] = theme_mode
        self.settings.data["accent"] = accent_key
        self.settings.save()
        return get_effective_palette(theme_mode, accent_key)

    def select_clip(self, clip_id: Optional[str], additive: bool = False, toggle: bool = False) -> None:
        """Single / additive (Shift) / toggle (Ctrl) selection; `selected_clip_id` is the primary clip."""
        if clip_id is None:
            self.selected_ids, self.selected_clip_id = [], None
            return
        if toggle and clip_id in self.selected_ids:
            self.selected_ids.remove(clip_id)
            self.selected_clip_id = self.selected_ids[-1] if self.selected_ids else None
            return
        if additive or toggle:
            if clip_id not in self.selected_ids:
                self.selected_ids.append(clip_id)
        else:
            self.selected_ids = [clip_id]
        self.selected_clip_id = clip_id

    def selected_clips(self) -> List[TimelineClip]:
        out: List[TimelineClip] = []
        for cid in list(self.selected_ids):
            f = self.project.find_clip(cid)
            if f:
                out.append(f[1])
            else:
                self.selected_ids.remove(cid)
        return out

    def get_selected_clip(self) -> Optional[TimelineClip]:
        if not self.selected_clip_id:
            return None
        found = self.project.find_clip(self.selected_clip_id)
        return found[1] if found else None

    def open_cli_file(self, path_str: str) -> bool:
        path = Path(path_str)
        if not path.exists():
            return False
        if path.suffix.lower() == ".hvsp":
            self.open_project_file(str(path))
            return True
        if path.suffix.lower() == ".srt":
            clips = parse_srt_content(path.read_text(encoding="utf-8", errors="ignore"))
            t_track = next((t for t in self.project.tracks if t.track_type == "text"), self.project.tracks[0])
            for c in clips:
                self.project.add_clip_to_track(t_track.id, c)
            return True
        return self.add_media_to_timeline(str(path), at=None)

    def open_project_file(self, path_str: str) -> None:
        """Load a .hvsp into a fresh project object; the current project is replaced only if loading succeeds.
        Raises on a corrupt/unreadable file (callers show the message). Records it in the recent list."""
        fresh = VideoStudioProject(name="tmp")
        fresh.load_project_file(path_str)
        fresh.stabilization_cache_dir = get_app_data_dir(self.custom_data_dir) / "stabilization"
        self.project = fresh
        self.select_clip(None)
        self.current_project_path = str(Path(path_str).resolve())
        self.settings.data["last_project_path"] = self.current_project_path
        self.settings.save()
        self.recents.record(self.current_project_path, self.project)

    def add_media_to_timeline(self, path_str: str, at: Optional[float] = None) -> bool:
        """Register media in the bin and place it on the matching track (at playhead, or after the last clip)."""
        path = Path(path_str)
        ext = path.suffix.lower()
        if ext == ".gif":
            return self.add_sticker_to_timeline(str(path), at)
        ctype = "audio" if ext in (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac") else ("image" if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp") else "video")
        if str(path) not in self.media_bin:
            self.media_bin.append(str(path))
        target_track = next((t for t in self.project.tracks if t.track_type == ("audio" if ctype == "audio" else "video") and not t.locked), self.project.tracks[0])
        start = at if at is not None else max((c.timeline_end for c in target_track.clips), default=0.0)
        dur = round(probe_media_duration(str(path), self.ffmpeg_path()), 3) if ctype != "image" else 5.0
        new_clip = TimelineClip(name=path.stem, clip_type=ctype, source_path=str(path), timeline_start=round(start, 3), duration=dur, source_in=0.0, source_out=dur)
        ok = self.project.add_clip_to_track(target_track.id, new_clip)
        if ok:
            self.select_clip(new_clip.id)
        return ok

    def stickers_dir(self) -> Path:
        d = get_app_data_dir(self.custom_data_dir) / "stickers"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def my_stickers_dir(self) -> Path:
        d = get_app_data_dir(self.custom_data_dir) / "my_stickers"
        d.mkdir(parents=True, exist_ok=True)
        return d

    STICKER_EXTS = (".png", ".gif", ".webp")

    def add_sticker_to_timeline(self, path_str: str, at: Optional[float] = None, duration: Optional[float] = None,
                                track_id: Optional[str] = None, meta: Optional[Dict[str, Any]] = None) -> bool:
        """Place a PNG/WebP/GIF sticker on a sticker track that is free at that time (or a new sticker track).
        `meta` ({"sticker_id", "sticker_color"}) lets the timeline show the built-in sticker's name in the UI language."""
        path = Path(path_str)
        if not path.exists():
            return False
        # The gate lives here, not only in the button that adds a sticker: the same clip can arrive
        # by drag-and-drop onto the preview or the timeline, and a gate on one entry point is a hole
        # in the other. Every path to a sticker clip goes through this method.
        sticker_id = str((meta or {}).get("sticker_id") or "")
        if sticker_id:
            if not entitlements.sticker_allowed(sticker_id):
                return False
        elif not entitlements.own_sticker_allowed():
            return False
        if str(path) not in self.media_bin:
            self.media_bin.append(str(path))
        start = round(max(0.0, self.project.playhead_sec if at is None else at), 3)
        if duration is None:
            duration = 3.0
            if (meta or {}).get("sticker_id") is None and path.suffix.lower() in (".gif", ".webp"):
                real = probe_media_duration(str(path), None, default=3.0)
                if real >= 2.0:  # a user GIF keeps its own length; short loops play for 3 s
                    duration = round(min(30.0, real), 3)
        end = start + duration
        if (meta or {}).get("sticker_id"):
            name = path.stem.replace("_", " ").strip() or path.stem
        else:
            name = self.sticker_label(path.name, self.lang)
        clip = TimelineClip(name=name, clip_type="sticker", source_path=str(path), timeline_start=start, duration=duration, source_in=0.0, source_out=duration)
        if meta:
            clip.ai_metadata = dict(meta)
        with self.project.undo_group():  # one undo step even if a new sticker track has to be created
            track = self.project.find_track(track_id) if track_id else None
            if track is None or track.locked or not track_accepts(track.track_type, "sticker") or any(c.timeline_start < end and c.timeline_end > start for c in track.clips):
                track = self.project.find_sticker_track(start, end)
            ok = self.project.add_clip_to_track(track.id, clip)
        if ok:
            self.select_clip(clip.id)
        return ok

    def _sticker_names_path(self) -> Path:
        return self.my_stickers_dir() / "names.json"

    def sticker_names(self) -> Dict[str, Dict[str, str]]:
        try:
            data = json.loads(self._sticker_names_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def set_sticker_name(self, file_name: str, ar: str, en: str) -> None:
        """Persist separate Arabic and English names for a user-imported sticker."""
        data = self.sticker_names()
        ar, en = ar.strip(), en.strip()
        data[Path(file_name).name] = {"ar": ar or en or Path(file_name).stem,
                                      "en": en or ar or Path(file_name).stem}
        target = self._sticker_names_path()
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)

    def sticker_label(self, file_name: str, lang: str = "ar") -> str:
        names = self.sticker_names().get(Path(file_name).name, {})
        return (names.get(lang) or names.get("en" if lang == "ar" else "ar")
                or Path(file_name).stem.replace("_", " "))

    def import_stickers(self, paths: List[str]) -> List[str]:
        """Import PNG/GIF/WebP files and folders recursively; validates images and never overwrites different files.
        Returns absolute paths of the imported or already-existing identical files.
        """
        import shutil
        from PIL import Image

        sources: List[Path] = []
        for raw in paths:
            candidate = Path(raw).expanduser()
            if candidate.is_dir():
                try:
                    sources.extend(x for x in sorted(candidate.rglob("*"))
                                   if x.is_file() and x.suffix.lower() in self.STICKER_EXTS)
                except OSError:
                    continue
            elif candidate.is_file() and candidate.suffix.lower() in self.STICKER_EXTS:
                sources.append(candidate)

        out: List[str] = []
        folder = self.my_stickers_dir()
        seen = set()
        for src in sources:
            try:
                src = src.resolve()
                if src in seen:
                    continue
                seen.add(src)
                with Image.open(src) as image:
                    image.verify()
                # A file already in the destination folder is already imported.
                if src.parent == folder.resolve():
                    out.append(str(src))
                    continue
                dest = folder / src.name
                n = 1
                while dest.exists():
                    try:
                        same = dest.stat().st_size == src.stat().st_size and hashlib.sha256(dest.read_bytes()).digest() == hashlib.sha256(src.read_bytes()).digest()
                    except OSError:
                        same = False
                    if same:
                        break
                    dest = folder / f"{src.stem}_{n}{src.suffix.lower()}"
                    n += 1
                if not dest.exists():
                    shutil.copy2(src, dest)
                out.append(str(dest))
            except Exception:
                continue
        return out

    # Backward-compatible alias for projects/scripts built against the first implementation.
    def import_sticker_files(self, paths: List[str]) -> List[str]:
        return [Path(p).name for p in self.import_stickers(paths)]

if HAS_QT:
    _LIVE_QT_WORKERS: set[Any] = set()

    def _track_qt_worker(worker: Any) -> Any:
        """Keep a QThread wrapper alive until Qt confirms that its native thread stopped."""
        _LIVE_QT_WORKERS.add(worker)
        worker_ref = weakref.ref(worker)
        worker.finished.connect(
            lambda ref=worker_ref: _LIVE_QT_WORKERS.discard(ref()) if ref() is not None else None
        )
        return worker

    class ExportWorkerThread(QThread):
        progress_changed = Signal(int)
        # (frames per second actually achieved, seconds left). A percentage alone tells the user
        # nothing about whether a 4K export will take two minutes or two hours.
        progress_detail = Signal(float, int)
        # (drawn, total) while the subtitle pictures are being rendered. On a 12-minute project with
        # 349 cues that is a minute of work before FFmpeg starts, and it used to be a blank wait.
        prep_progress = Signal(int, int)
        export_finished = Signal(bool, str)

        def __init__(self, project: VideoStudioProject, output_path: str, resolution_label: str, fps: int,
                     quality: str = "balanced", use_gpu: bool = False, ffmpeg: Optional[str] = None):
            super().__init__()
            self.project = project.clone_for_export()  # the UI may keep editing while we render
            self.output_path = output_path
            self.resolution_label = resolution_label
            self.fps = fps
            self.quality = quality
            self.use_gpu = use_gpu
            self.ffmpeg = ffmpeg
            self._cancelled = False
            self.info: Dict[str, Any] = {}

        def request_cancel(self) -> None:
            self._cancelled = True

        def run(self) -> None:
            total_frames = max(1, int(self.project.total_duration() * self.fps))
            started = time.monotonic()

            # The rate shown must be the rate now, not the average since the process started.
            # Measured on his project: the true rate was 87-104 fps the whole way through while the
            # average climbed 39 -> 71 as it caught up, and across a whole export that average
            # starts at 2 fps and climbs for minutes. That ramp was the number, not the encoder.
            window = {"at": started, "frames": 0, "rate": 0.0}

            def on_progress(percent: int) -> None:
                self.progress_changed.emit(percent)
                now = time.monotonic()
                done = max(1, int(total_frames * percent / 100))
                since = now - window["at"]
                if since >= 0.5:
                    instant = (done - window["frames"]) / since
                    window["rate"] = (instant if window["rate"] <= 0.0
                                      else 0.6 * window["rate"] + 0.4 * instant)
                    window["at"], window["frames"] = now, done
                rate = window["rate"] or (done / max(0.001, now - started))
                remaining = max(0, total_frames - done)
                eta = int(remaining / rate) if rate > 0 else 0
                self.progress_detail.emit(round(rate, 1), eta)

            try:
                ok = self.project.export_project(
                    output_path=self.output_path,
                    resolution_label=self.resolution_label,
                    fps=self.fps,
                    progress_callback=on_progress,
                    cancel_check=lambda: self._cancelled,
                    quality=self.quality,
                    use_gpu=self.use_gpu,
                    ffmpeg_path=self.ffmpeg,
                    prep_callback=lambda done, total: self.prep_progress.emit(done, total),
                )
            except Exception as exc:  # report instead of dying silently inside the thread
                ok = False
                self.project.last_export_info = {"audio": "none", "encoder": "", "error": f"{type(exc).__name__}: {exc}"}
                write_crash_log(type(exc), exc, exc.__traceback__)
            self.info = dict(self.project.last_export_info)
            self.export_finished.emit(ok and not self._cancelled, self.output_path)

    class ProxyWorkerThread(QThread):
        finished_result = Signal(str, str, str)  # clip id, proxy path, error

        def __init__(self, project: VideoStudioProject, clip_id: str, output_dir: Path, ffmpeg: Optional[str]):
            super().__init__()
            self.project = project.clone_for_export()
            self.clip_id = clip_id
            self.output_dir = output_dir
            self.ffmpeg = ffmpeg

        def run(self) -> None:
            try:
                result = self.project.generate_proxy_for_clip(
                    self.clip_id, self.output_dir, ffmpeg_path=self.ffmpeg,
                    cancel_check=self.isInterruptionRequested,
                )
                found = self.project.find_clip(self.clip_id)
                error = str(getattr(self.project, "last_proxy_error", "") or "")
                self.finished_result.emit(self.clip_id, str(result or ""), error)
            except Exception as exc:
                self.finished_result.emit(self.clip_id, "", f"{type(exc).__name__}: {exc}")


    class StabilizationWorkerThread(QThread):
        progress_changed = Signal(str, int)
        finished_result = Signal(str, bool, str)

        def __init__(self, clip_id: str, source_path: str, cache_path: Path):
            super().__init__()
            self.clip_id = clip_id
            self.source_path = source_path
            self.cache_path = cache_path

        def run(self) -> None:
            try:
                from video_studio_stabilization import analyze_video_stabilization

                result = analyze_video_stabilization(
                    self.source_path, self.cache_path,
                    progress_callback=lambda value: self.progress_changed.emit(self.clip_id, int(value)),
                    cancel_check=self.isInterruptionRequested,
                )
                self.finished_result.emit(self.clip_id, bool(result), str(result or ""))
            except Exception as exc:
                self.finished_result.emit(self.clip_id, False, f"{type(exc).__name__}: {exc}")


    class ProductCatalogWorkerThread(QThread):
        finished_catalog = Signal(object, bool, str)

        def __init__(self, products_url: str, cache_dir: Optional[Path], force: bool):
            super().__init__()
            self.products_url = products_url
            self.cache_dir = cache_dir
            self.force = force

        def run(self) -> None:
            try:
                products, is_live = load_products_catalog(
                    products_url=self.products_url, force_refresh=self.force,
                    custom_cache_dir=self.cache_dir, timeout=4.0,
                )
                self.finished_catalog.emit(products, bool(is_live), "")
            except Exception as exc:
                self.finished_catalog.emit([], False, f"{type(exc).__name__}: {exc}")


    class FfmpegDownloadThread(QThread):
        progress_changed = Signal(int)
        finished_ok = Signal(bool, str)

        def __init__(self, data_dir: Path):
            super().__init__()
            self.data_dir = data_dir
            self._cancel = False

        def cancel(self) -> None:
            self._cancel = True

        def run(self) -> None:
            ok, msg = download_ffmpeg(self.data_dir, progress=self.progress_changed.emit, cancel=lambda: self._cancel)
            self.finished_ok.emit(ok, msg)

    class NetworkCheckWorkerThread(QThread):
        # None is emitted too, so dialogs waiting for the first download can
        # leave their loading state and explain the verification failure.
        update_fetched = Signal(object)

        def __init__(self, cache_dir: Path, license_mgr: LicenseManager, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.cache_dir = cache_dir
            self.license_mgr = license_mgr

        def run(self) -> None:
            try:
                data = self.license_mgr.fetch_server_metadata(timeout=45.0)
            except Exception:
                data = None
            self.update_fetched.emit(data)

    class FeatureEntitlementWorkerThread(QThread):
        """Refresh the signed Free/Pro feature document independently of store metadata."""

        done = Signal(str, object)

        def __init__(self, license_mgr: LicenseManager, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.license_mgr = license_mgr

        def run(self) -> None:
            try:
                status = self.license_mgr.refresh_feature_entitlements(timeout=45.0)
                diagnostics = self.license_mgr.feature_entitlement_diagnostics()
            except Exception as exc:
                status = "refresh_error"
                diagnostics = {"status": status, "error_code": "LOCAL_" + type(exc).__name__.upper()[:60]}
            self.done.emit(str(status), diagnostics)

    class IntegrityWorkerThread(QThread):
        done = Signal(str, list)

        def run(self) -> None:
            try:
                exe = launcher_path()
                if exe is None:
                    self.done.emit("skipped", [])
                    return
                status, problems = check_integrity(exe.parent)
                self.done.emit(status, list(problems))
            except Exception:
                self.done.emit("skipped", [])

    class ReverifyWorkerThread(QThread):
        done = Signal(str)

        def __init__(self, mgr: LicenseManager):
            super().__init__()
            self.mgr = mgr

        def run(self) -> None:
            self.done.emit(self.mgr.reverify_current_license())

    class GuideDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("btn_guide", lang))
            self.resize(860, 580)
            layout = QHBoxLayout(self)
            self.nav_list = QListWidget()
            self.nav_list.setMaximumWidth(260)
            self.browser = QTextBrowser()
            self.browser.setOpenExternalLinks(True)
            self.sections = get_guide_sections()
            for sec in self.sections:
                self.nav_list.addItem(sec["title_ar"] if lang == "ar" else sec["title_en"])
            self.nav_list.currentRowChanged.connect(self._on_section_changed)
            layout.addWidget(self.nav_list)
            layout.addWidget(self.browser, 1)
            if self.sections:
                self.nav_list.setCurrentRow(0)

        def _on_section_changed(self, row: int) -> None:
            if 0 <= row < len(self.sections):
                sec = self.sections[row]
                self.browser.setHtml(sec["html_ar"] if self.controller.lang == "ar" else sec["html_en"])

    class ManualPaymentDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("pay_dialog_title", lang))
            self.resize(520, 380)
            layout = QVBoxLayout(self)
            self._payment_cache_path = get_app_data_dir(controller.custom_data_dir) / "manual_payment_cache.json"
            self.lbl_source_status = QLabel()
            self.lbl_source_status.setWordWrap(True)
            self.lbl_source_status.setObjectName("PaymentSourceStatus")
            layout.addWidget(self.lbl_source_status)
            self._payment_area = QVBoxLayout()
            layout.addLayout(self._payment_area, 1)
            btn_close = QPushButton(tr("btn_close", lang))
            btn_close.clicked.connect(self.accept)
            layout.addWidget(btn_close)

            cache_dir = get_app_data_dir(controller.custom_data_dir)
            payment = controller.license_mgr.get_cached_payment_info()
            if payment:
                # This is a verified answer already fetched from the server in this app session.
                fetched_at = float(payment.get("server_fetched_at") or time.time())
                self._save_payment_cache(payment, fetched_at)
                self._show_payment_info(payment)
                self._set_payment_source_status("server", fetched_at)
            else:
                payment, saved_at = self._load_payment_cache()
                if payment:
                    self._show_payment_info(payment)
                    self._set_payment_source_status("cache", saved_at)
                else:
                    self._show_payment_loading()
                    self._set_payment_source_status("loading")
            # Always refresh from the server when the dialog is opened; the
            # last successful server response is retained as an offline fallback.
            self._start_payment_refresh(cache_dir)

        def _load_payment_cache(self) -> tuple[Optional[Dict[str, Any]], float]:
            try:
                saved = json.loads(self._payment_cache_path.read_text(encoding="utf-8"))
                payload = saved.get("payload") if isinstance(saved, dict) else None
                if (saved.get("source") == "hmz-license-server" and isinstance(payload, dict)
                        and payload.get("ok") is True):
                    return payload, float(saved.get("saved_at") or 0.0)
            except Exception:
                pass
            return None, 0.0

        def _save_payment_cache(self, payload: Dict[str, Any], saved_at: float) -> None:
            if not isinstance(payload, dict) or payload.get("ok") is not True:
                return
            target = self._payment_cache_path
            temp = target.with_suffix(target.suffix + ".tmp")
            try:
                temp.write_text(json.dumps({
                    "source": "hmz-license-server",
                    "saved_at": float(saved_at or time.time()),
                    "payload": payload,
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temp, target)
            except Exception:
                pass
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

        def _set_payment_source_status(self, source: str, timestamp: float = 0.0) -> None:
            lang = self.controller.lang
            date_text = (
                datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
                if timestamp else "—"
            )
            key = {
                "loading": "pay_source_loading",
                "server": "pay_source_live",
                "cache": "pay_source_cached",
                "unavailable": "pay_source_unavailable",
            }.get(source, "pay_source_unavailable")
            self.lbl_source_status.setText(tr(key, lang, date=date_text))

        def _clear_payment_area(self) -> None:
            while self._payment_area.count():
                item = self._payment_area.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

        def _show_payment_loading(self) -> None:
            self._clear_payment_area()
            self._set_payment_source_status("loading")
            text = "جاري جلب بيانات الدفع وخيارات الشراء من سيرفر HMZ-Bytes..." if self.controller.lang == "ar" else "Loading payment methods and purchase options from the HMZ-Bytes server..."
            label = QLabel(text)
            label.setWordWrap(True)
            self._payment_area.addWidget(label)

        def _show_payment_info(self, payload: Dict[str, Any]) -> None:
            self._clear_payment_area()
            lang = self.controller.lang
            legacy = payload.get("payment_info") if isinstance(payload.get("payment_info"), dict) else {}
            methods = payload.get("payment_methods") if isinstance(payload.get("payment_methods"), list) else []
            plans = payload.get("manual_purchase_options") if isinstance(payload.get("manual_purchase_options"), list) else []

            if legacy:
                form = QFormLayout()
                for field_key, label_key in (
                    ("price", "pay_price"), ("bank_name", "pay_bank_name"),
                    ("bank_account", "pay_bank_account"), ("instapay", "pay_instapay"),
                    ("wallet", "pay_wallet"),
                ):
                    value = str(legacy.get(field_key) or "").strip()
                    if not value:
                        continue
                    field = QLineEdit(value)
                    field.setReadOnly(True)
                    field.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
                    form.addRow(tr(label_key, lang), field)
                if form.rowCount():
                    self._payment_area.addLayout(form)

            if methods:
                heading = QLabel("وسائل الدفع المتاحة" if lang == "ar" else "Available payment methods")
                heading.setStyleSheet("font-weight: 700;")
                self._payment_area.addWidget(heading)
                for method in methods:
                    if not isinstance(method, dict):
                        continue
                    name = str(method.get("display_name") or method.get("provider_name") or "Payment method")
                    currency = str(method.get("currency") or "")
                    self._payment_area.addWidget(QLabel(f"<b>{name}</b>  ({currency})" if currency else f"<b>{name}</b>"))
                    recipient = str(method.get("recipient_name") or "").strip()
                    if recipient:
                        self._payment_area.addWidget(QLabel(("المستلم: " if lang == "ar" else "Recipient: ") + recipient))
                    account = str(method.get("account_identifier") or "").strip()
                    if account:
                        field = QLineEdit(account)
                        field.setReadOnly(True)
                        field.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
                        self._payment_area.addWidget(field)
                    instructions = str(method.get("instructions") or "").strip()
                    if instructions:
                        note = QLabel(instructions)
                        note.setWordWrap(True)
                        self._payment_area.addWidget(note)

            if plans:
                heading = QLabel("باقات الدفع اليدوي" if lang == "ar" else "Manual purchase plans")
                heading.setStyleSheet("font-weight: 700;")
                self._payment_area.addWidget(heading)
                for plan in plans:
                    if not isinstance(plan, dict):
                        continue
                    name = str(plan.get("display_name") or plan.get("option_code") or "Plan")
                    amount = str(plan.get("price_amount") or "")
                    currency = str(plan.get("currency") or "")
                    desc = str(plan.get("description") or "").strip()
                    label = QLabel(f"{name} — {amount} {currency}".strip(" —"))
                    label.setWordWrap(True)
                    self._payment_area.addWidget(label)
                    if desc:
                        note = QLabel(desc)
                        note.setWordWrap(True)
                        self._payment_area.addWidget(note)

            wa_number = str(legacy.get("whatsapp") or "").strip()
            if wa_number:
                btn_wa = QPushButton(tr("pay_whatsapp_btn", lang))
                btn_wa.setObjectName("AccentButton")
                btn_wa.clicked.connect(lambda: self._open_whatsapp(wa_number))
                self._payment_area.addWidget(btn_wa)

            if not legacy and not methods and not plans:
                note = QLabel(tr("pay_manual_unavailable", lang) if payload.get("ok") is True else "")
                if payload.get("ok") is True:
                    note.setWordWrap(True)
                    self._payment_area.addWidget(note)
                else:
                    self._show_payment_error()

        def _show_payment_error(self) -> None:
            self._clear_payment_area()
            warning_text = (
                "تعذر تحميل بيانات الدفع من سيرفر HMZ-Bytes. تحقق من اتصال الإنترنت وحاول مجددًا."
                if self.controller.lang == "ar" else
                "Payment data could not be loaded from the HMZ-Bytes server. Check your connection and retry."
            )
            warn = QLabel(warning_text)
            warn.setWordWrap(True)
            self._payment_area.addWidget(warn)

        def _start_payment_refresh(self, cache_dir: Path) -> None:
            # Attach the temporary worker to the top-level window, not this
            # modal dialog, so closing the dialog cannot destroy a live QThread.
            root: QWidget = self
            while root.parentWidget() is not None:
                root = root.parentWidget()

            existing = getattr(root, "_payment_update_worker", None)
            if existing is not None and existing.isRunning():
                existing.update_fetched.connect(self._on_payment_update_fetched)
                return

            # Reuse the app's in-flight startup check when it is still running.
            startup_worker = getattr(root, "_net_worker", None)
            if startup_worker is not None and startup_worker.isRunning():
                startup_worker.update_fetched.connect(self._on_payment_update_fetched)
                return

            worker = NetworkCheckWorkerThread(cache_dir, self.controller.license_mgr)
            _track_qt_worker(worker)
            root._payment_update_worker = worker
            worker.update_fetched.connect(self._on_payment_update_fetched)
            worker.finished.connect(lambda: setattr(root, "_payment_update_worker", None))
            worker.start()

        def _on_payment_update_fetched(self, data: Any) -> None:
            if isinstance(data, dict):
                self.controller.license_mgr.apply_server_metadata(data)
            if isinstance(data, dict) and data.get("payment_fetch_ok") is True:
                payment = self.controller.license_mgr.get_cached_payment_info()
                if payment is None:
                    payment = {
                        "ok": True, "payment_info": {},
                        "payment_methods": [], "manual_purchase_options": [],
                    }
                fetched_at = float(data.get("payment_fetched_at") or time.time())
                self._save_payment_cache(payment, fetched_at)
                self._show_payment_info(payment)
                self._set_payment_source_status("server", fetched_at)
                return

            # A failed request must never overwrite a working snapshot. The saved timestamp
            # is retained so the user can tell that the visible account details may be stale.
            payment, saved_at = self._load_payment_cache()
            if payment:
                self._show_payment_info(payment)
                self._set_payment_source_status("cache", saved_at)
            else:
                self._show_payment_error()
                self._set_payment_source_status("unavailable")

        def _open_whatsapp(self, phone: str) -> None:
            clean_phone = "".join(ch for ch in phone if ch.isdigit())
            msg = (
                f"مرحباً، أرغب في شراء سيريال تفعيل لتطبيق Video Studio Pro (VSP).\n"
                f"رقم جهازي (Machine ID): {self.controller.license_mgr.dev_id}"
            )
            webbrowser.open(f"https://wa.me/{clean_phone}?text={urllib.parse.quote(msg)}")

    class LicenseDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("lic_dialog_title", lang))
            self.resize(560, 360)
            layout = QVBoxLayout(self)
            self.lbl_status = QLabel()
            layout.addWidget(self.lbl_status)
            self.lbl_feature_status = QLabel()
            self.lbl_feature_status.setWordWrap(True)
            self.lbl_feature_status.setObjectName("FeatureEntitlementStatus")
            layout.addWidget(self.lbl_feature_status)

            mach_row = QHBoxLayout()
            mach_row.addWidget(QLabel(tr("lic_machine_id", lang)))
            self.txt_machine = QLineEdit(controller.license_mgr.dev_id)
            self.txt_machine.setReadOnly(True)
            self.txt_machine.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            btn_copy = QPushButton(tr("btn_copy_machine_id", lang))
            btn_copy.clicked.connect(self._copy_machine_id)
            mach_row.addWidget(self.txt_machine, 1)
            mach_row.addWidget(btn_copy)
            layout.addLayout(mach_row)

            stored = controller.license_mgr.state.get("license_key", "")
            self.txt_key = QLineEdit("")     # never pre-fill a masked serial: it cannot be submitted
            if stored:
                self.txt_key.setPlaceholderText(stored)
            self.txt_key.setPlaceholderText(tr("lic_input_placeholder", lang))
            self.txt_key.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            layout.addWidget(self.txt_key)

            btn_row1 = QHBoxLayout()
            self.btn_activate = QPushButton(tr("btn_activate", lang))
            self.btn_activate.setObjectName("AccentButton")
            self.btn_activate.clicked.connect(self._on_activate)
            self.btn_reverify = QPushButton(tr("btn_reverify", lang))
            self.btn_reverify.clicked.connect(self._on_reverify)
            btn_activate, btn_reverify = self.btn_activate, self.btn_reverify
            btn_row1.addWidget(btn_activate)
            btn_row1.addWidget(btn_reverify)
            layout.addLayout(btn_row1)

            feature_row = QHBoxLayout()
            self.btn_refresh_features = QPushButton(
                "تحديث صلاحيات الميزات الآن" if lang.startswith("ar") else "Refresh Pro feature access now"
            )
            self.btn_refresh_features.clicked.connect(self._refresh_feature_entitlements)
            feature_row.addWidget(self.btn_refresh_features)
            layout.addLayout(feature_row)

            btn_row2 = QHBoxLayout()
            self.btn_gumroad = QPushButton(tr("btn_buy_gumroad", lang))
            self.btn_gumroad.setObjectName("GumroadPurchaseButton")
            self.btn_gumroad.clicked.connect(self._open_gumroad_purchase)
            self.btn_gumroad.setEnabled(bool(controller.license_mgr.get_gumroad_checkout_url()))
            btn_row2.addWidget(self.btn_gumroad)
            # A Store copy is the free edition and unlocks with a key bought outside the Store, so
            # it offers the purchase. It does not show local transfer details (InstaPay, wallet,
            # bank): those are a direct-sale arrangement, not something a Store listing can point at.
            if install_channel() != STORE:
                btn_manual_pay = QPushButton(tr("btn_manual_payment", lang))
                btn_manual_pay.setObjectName("ManualPaymentButton")
                btn_manual_pay.clicked.connect(lambda: ManualPaymentDialog(self.controller, self).exec())
                btn_row2.addWidget(btn_manual_pay)
            layout.addLayout(btn_row2)
            self._refresh_status_label()
            self._refresh_feature_status_display()
            self._start_server_metadata_refresh()

        def _feature_status_text(self, diagnostics: Dict[str, Any]) -> str:
            lang = self.controller.lang
            status = str(diagnostics.get("status") or "not_started")
            local_plan = str(diagnostics.get("local_plan") or "unknown")
            snapshot_plan = str(diagnostics.get("snapshot_plan") or "none")
            enabled = int(diagnostics.get("snapshot_pro_enabled_count") or 0)
            total = int(diagnostics.get("snapshot_feature_count") or 0)
            error = str(diagnostics.get("error_code") or "")
            channel = str(diagnostics.get("channel") or "unknown")
            request_has_license = bool(diagnostics.get("request_has_license"))
            if status in ("valid", "offline_valid") and snapshot_plan == "pro" and total:
                if lang.startswith("ar"):
                    source = "مخزن دون اتصال" if status == "offline_valid" else "السيرفر"
                    return f"صلاحيات الميزات: Pro مؤكدة من {source}. الميزات المسموحة: {enabled}/{total}. قناة الاتصال: {channel}."
                source = "validated offline cache" if status == "offline_valid" else "server"
                return f"Feature access: Pro verified from {source}. Enabled: {enabled}/{total}. Channel: {channel}."
            if status == "plan_mismatch":
                if lang.startswith("ar"):
                    return f"الترخيص المحلي: Pro، لكن وثيقة الميزات المستلمة ليست Pro. المفتاح في الطلب: {'موجود' if request_has_license else 'غير موجود'}. لن تُفتح الأدوات حتى تتطابق الوثيقة. السبب: {error or 'PLAN_MISMATCH'}."
                return f"Local licence: Pro, but the feature document is not Pro. Licence key in request: {'present' if request_has_license else 'missing'}. Reason: {error or 'PLAN_MISMATCH'}."
            if status == "invalid":
                if lang.startswith("ar"):
                    return f"الترخيص المحلي: {local_plan.upper()}، لكن السيرفر أو التحقق رفض وثيقة صلاحيات الميزات. المفتاح في الطلب: {'موجود' if request_has_license else 'غير موجود'}. رمز التشخيص: {error or 'ENTITLEMENT_REJECTED'}."
                return f"Local licence: {local_plan.upper()}, but the feature document was rejected. Licence key in request: {'present' if request_has_license else 'missing'}. Diagnostic: {error or 'ENTITLEMENT_REJECTED'}."
            if status == "network_error":
                if lang.startswith("ar"):
                    return f"تعذر الاتصال بمسار صلاحيات الميزات. الترخيص المحلي: {local_plan.upper()}. المفتاح في الطلب: {'موجود' if request_has_license else 'غير موجود'}. الرمز: {error or 'NETWORK_ERROR'}."
                return f"Could not reach feature entitlements. Local licence: {local_plan.upper()}. Licence key in request: {'present' if request_has_license else 'missing'}. Code: {error or 'NETWORK_ERROR'}."
            if status == "refresh_error":
                if lang.startswith("ar"):
                    return f"تعذر تجهيز طلب صلاحيات الميزات محليًا قبل اكتماله. الترخيص المحلي: {local_plan.upper()}. الرمز: {error or 'LOCAL_REFRESH_ERROR'}."
                return f"Could not prepare the feature-entitlement request locally. Local licence: {local_plan.upper()}. Code: {error or 'LOCAL_REFRESH_ERROR'}."
            if lang.startswith("ar"):
                return f"حالة صلاحيات الميزات: {status}. الترخيص المحلي: {local_plan.upper()}. الوثيقة: {snapshot_plan.upper()}."
            return f"Feature entitlement status: {status}. Local licence: {local_plan.upper()}. Snapshot: {snapshot_plan.upper()}."

        def _refresh_feature_status_display(self, diagnostics: Optional[Dict[str, Any]] = None) -> None:
            try:
                details = diagnostics or self.controller.license_mgr.feature_entitlement_diagnostics()
            except Exception as exc:
                details = {"status": "refresh_error", "error_code": "LOCAL_" + type(exc).__name__.upper()[:60]}
            self.lbl_feature_status.setText(self._feature_status_text(details))

        def _refresh_feature_entitlements(self) -> None:
            existing = getattr(self, "_feature_worker", None)
            if existing is not None and existing.isRunning():
                return
            self.btn_refresh_features.setEnabled(False)
            self.lbl_feature_status.setText(
                "جاري تحديث صلاحيات الميزات الموقعة من السيرفر..." if self.controller.lang.startswith("ar")
                else "Refreshing signed feature permissions from the server..."
            )
            worker = FeatureEntitlementWorkerThread(self.controller.license_mgr, self)
            _track_qt_worker(worker)
            self._feature_worker = worker
            worker.done.connect(self._on_feature_entitlements_refreshed)
            worker.finished.connect(lambda: setattr(self, "_feature_worker", None))
            worker.start()

        def _on_feature_entitlements_refreshed(self, status: str, diagnostics: Dict[str, Any]) -> None:
            self.btn_refresh_features.setEnabled(True)
            self._refresh_feature_status_display(diagnostics)
            self._refresh_status_label()

        def _start_server_metadata_refresh(self) -> None:
            root: QWidget = self
            while root.parentWidget() is not None:
                root = root.parentWidget()
            existing = getattr(root, "_net_worker", None)
            if existing is not None and existing.isRunning():
                existing.update_fetched.connect(self._on_server_metadata_loaded)
                return
            worker = NetworkCheckWorkerThread(get_app_data_dir(self.controller.custom_data_dir), self.controller.license_mgr)
            _track_qt_worker(worker)
            root._net_worker = worker
            worker.update_fetched.connect(self._on_server_metadata_loaded)
            worker.finished.connect(lambda: setattr(root, "_net_worker", None))
            worker.start()

        def _on_server_metadata_loaded(self, data: Any) -> None:
            if isinstance(data, dict):
                self.controller.license_mgr.apply_server_metadata(data)
                try:
                    diagnostics = self.controller.license_mgr.feature_entitlement_diagnostics()
                except Exception:
                    diagnostics = None
                self._refresh_feature_status_display(diagnostics)
            self.btn_gumroad.setEnabled(bool(self.controller.license_mgr.get_gumroad_checkout_url()))

        def _open_gumroad_purchase(self) -> None:
            url = self.controller.license_mgr.get_gumroad_checkout_url()
            if url:
                webbrowser.open(url)
                return
            QMessageBox.warning(
                self, "Video Studio Pro",
                "تعذر الحصول على رابط الشراء من السيرفر. تحقق من الاتصال ثم أعد فتح نافذة التراخيص."
                if self.controller.lang == "ar" else
                "The purchase link is not available from the server. Check your connection and reopen the license window.",
            )

        def _refresh_status_label(self) -> None:
            lang = self.controller.lang
            if self.controller.license_mgr.is_activated():
                self.lbl_status.setText(f"✅ {tr('pro_status_badge', lang)}")
            else:
                self.lbl_status.setText(f"⏳ {tr('free_plan_badge', lang)}")

        def _copy_machine_id(self) -> None:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self.controller.license_mgr.dev_id)
            QMessageBox.information(self, "Video Studio Pro", tr("copied_toast", self.controller.lang))

        def _run_licence_action(self, call, done) -> None:
            """Run a network licence call off the UI thread.

            activate_key() and reverify_current_license() are server calls with an 8 s timeout; run
            on the UI thread they freeze the whole window, which reads as a hung app while the
            user waits to be told their key is fine.
            """
            lang = self.controller.lang
            self.btn_activate.setEnabled(False)
            self.btn_reverify.setEnabled(False)
            self.lbl_status.setText("⏳ " + tr("lic_checking", lang))

            class _Worker(QThread):
                finished_with = Signal(str)

                def run(inner) -> None:
                    try:
                        result = call()
                    except Exception:
                        result = "network_error"
                    inner.finished_with.emit(result)

            worker = _Worker(self)
            _track_qt_worker(worker)
            self._licence_worker = worker
            worker.finished_with.connect(lambda result: self._licence_action_done(result, done))
            worker.start()

        def _licence_action_done(self, result: str, done) -> None:
            lang = self.controller.lang
            self.btn_activate.setEnabled(True)
            self.btn_reverify.setEnabled(True)
            self._licence_worker = None
            self._refresh_status_label()
            self._refresh_feature_status_display()
            done(result)
            msg_key = license_message_key(result)
            if result == "ok":
                QMessageBox.information(self, "Video Studio Pro", tr(msg_key, lang))
            else:
                QMessageBox.warning(self, "Video Studio Pro", tr(msg_key, lang))

        def _on_activate(self) -> None:
            key = self.txt_key.text().strip()
            if not key:
                QMessageBox.warning(self, "Video Studio Pro", tr("lic_msg_invalid", self.controller.lang))
                return

            def after(result: str) -> None:
                if result == "ok":
                    self.txt_key.clear()      # the serial does not stay on screen

            self._run_licence_action(lambda: self.controller.license_mgr.activate_key(key), after)

        def _on_reverify(self) -> None:
            self._run_licence_action(
                lambda: self.controller.license_mgr.reverify_current_license(), lambda result: None)

    class StoreDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("store_dialog_title", lang))
            self.resize(640, 440)
            layout = QVBoxLayout(self)
            top_row = QHBoxLayout()
            self.lbl_note = QLabel("")
            self.btn_refresh = QPushButton(tr("store_refresh_btn", lang))
            self.btn_refresh.clicked.connect(lambda: self._populate(force=True))
            top_row.addWidget(self.lbl_note, 1)
            top_row.addWidget(self.btn_refresh)
            layout.addLayout(top_row)

            self.list_widget = QListWidget()
            layout.addWidget(self.list_widget, 1)

            btn_open = QPushButton(tr("store_open_btn", lang))
            btn_open.setObjectName("AccentButton")
            btn_open.clicked.connect(self._open_selected)
            layout.addWidget(btn_open)
            self.products: List[Dict[str, str]] = []
            self._catalog_worker: Optional[ProductCatalogWorkerThread] = None
            self._populate(force=True)

        def _render_products(self, products: List[Dict[str, str]]) -> None:
            lang = self.controller.lang
            self.products = list(products or [])
            current = self.list_widget.currentRow()
            self.list_widget.clear()
            for item in self.products:
                name = item.get("name_ar" if lang == "ar" else "name_en", item.get("id", "App"))
                desc = item.get("desc_ar" if lang == "ar" else "desc_en", "")
                price = item.get("price", "")
                price_str = f"  [{price}]" if price else ""
                self.list_widget.addItem(QListWidgetItem(f"{name}{price_str}\n{desc}"))
            if self.products:
                self.list_widget.setCurrentRow(min(max(0, current), len(self.products) - 1))

        def _populate(self, force: bool = False) -> None:
            """Paint the disk cache immediately; fetch/update the catalog off the GUI thread."""
            lang = self.controller.lang
            cached, _ = load_cached_products_catalog(self.controller.custom_data_dir)
            if cached:
                self._render_products(cached)
            if self._catalog_worker is not None and self._catalog_worker.isRunning():
                return
            self.btn_refresh.setEnabled(False)
            self.lbl_note.setText(tr("store_refreshing", lang))
            self._catalog_worker = ProductCatalogWorkerThread(
                self.controller.settings.data.get("products_url", DEFAULT_PRODUCTS_JSON_URL),
                self.controller.custom_data_dir, force,
            )
            self._catalog_worker.finished_catalog.connect(self._on_catalog_loaded)
            self._catalog_worker.finished.connect(self._on_catalog_thread_finished)
            _track_qt_worker(self._catalog_worker)
            self._catalog_worker.start()

        def _on_catalog_loaded(self, products: Any, is_live: bool, error: str) -> None:
            if products:
                self._render_products(list(products))
            lang = self.controller.lang
            status = get_catalog_status()
            source = status.get("source")
            saved_at = float(status.get("updated_at") or 0.0)
            date_text = (
                datetime.datetime.fromtimestamp(saved_at).strftime("%Y-%m-%d %H:%M")
                if saved_at else "—"
            )

            if error:
                key = "store_cached_incomplete" if self.products else "store_unavailable_note"
                self.lbl_note.setText(tr(key, lang, date=date_text, count=len(self.products)))
            elif source == "server" and is_live:
                key = "store_live_note" if self.products else "store_server_empty"
                self.lbl_note.setText(tr(key, lang, count=len(self.products)))
            elif source == "cache":
                key = "store_cached_incomplete" if status.get("error") else "store_cached_note"
                self.lbl_note.setText(tr(key, lang, date=date_text, count=len(self.products)))
            elif source == "partial" and self.products:
                self.lbl_note.setText(tr("store_partial_note", lang, count=len(self.products)))
            else:
                self.lbl_note.setText(tr("store_unavailable_note", lang))

        def _on_catalog_thread_finished(self) -> None:
            worker = self._catalog_worker
            self._catalog_worker = None
            self.btn_refresh.setEnabled(True)
            if worker is not None:
                worker.deleteLater()

        def closeEvent(self, event: Any) -> None:
            worker = self._catalog_worker
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
                # The worker was registered when it started; it remains alive until
                # its finished signal even after this dialog is destroyed.
            super().closeEvent(event)

        def _open_selected(self) -> None:
            row = self.list_widget.currentRow()
            if 0 <= row < len(self.products):
                url = self.products[row].get("url", "")
                if url and url.startswith("https://"):
                    webbrowser.open(url)
                else:
                    QMessageBox.information(self, "Video Studio Pro", "لا يوجد رابط شراء منشور لهذا التطبيق على السيرفر." if self.controller.lang == "ar" else "No purchase URL is currently published for this application.")

    class SuggestionsDialog(QDialog):
        """Original and proposal side by side, one tick per change, nothing applied by itself.

        The list is deliberately short: a proposal the rules were unsure about is not shown at all,
        because a long list of maybes teaches people to ignore the whole feature.
        """

        def __init__(self, parent: QWidget, items: List[tuple], lang: str):
            super().__init__(parent)
            self.setWindowTitle(tr("fix_dialog_title", lang))
            self.resize(640, 380)
            self.items = items
            self.checks: List[QCheckBox] = []
            layout = QVBoxLayout(self)
            layout.addWidget(QLabel(tr("fix_dialog_hint", lang)))
            self.list_host = QWidget()
            self.form = QFormLayout(self.list_host)
            for _field, suggestion in items:
                box = QCheckBox()
                box.setChecked(True)
                before = suggestion.before if suggestion.before else tr("fix_empty", lang)
                after = suggestion.after if suggestion.after else tr("fix_empty", lang)
                reason = suggestion.reason_ar if lang == "ar" else suggestion.reason_en
                box.setText(f"{before}  →  {after}")
                box.setToolTip(reason)
                self.form.addRow(f"{reason}", box)
                self.checks.append(box)
            layout.addWidget(self.list_host, 1)
            buttons = QHBoxLayout()
            buttons.addStretch(1)
            self.btn_none = QPushButton(tr("fix_accept_none", lang))
            self.btn_none.clicked.connect(self.reject)
            self.btn_some = QPushButton(tr("fix_accept_some", lang))
            self.btn_some.setObjectName("AcceptSuggestions")
            self.btn_some.clicked.connect(self.accept)
            buttons.addWidget(self.btn_none)
            buttons.addWidget(self.btn_some)
            layout.addLayout(buttons)

        def accepted_by_field(self) -> Dict[str, List[Any]]:
            out: Dict[str, List[Any]] = {}
            for index, (field, suggestion) in enumerate(self.items):
                if index < len(self.checks) and self.checks[index].isChecked():
                    out.setdefault(field, []).append(suggestion)
            return out

    class AudioCurveWidget(QWidget):
        """Draw the volume curve over the clip's waveform.

        A trackpad is the input, so the hit radius is generous, a drag never needs a second click,
        and the curve is drawn thick enough to see against the waveform behind it.
        """

        changed = Signal()

        def __init__(self, clip: Any, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.clip = clip
            self.setObjectName("AudioCurveWidget")
            self.setMinimumHeight(160)
            self.setMouseTracking(True)
            self.duration = max(0.1, audiocurve.finite_or(getattr(clip, "duration", 1.0), 1.0))
            # The clip's own duration, so a stored time outside the clip is pulled inside it here as
            # well as on load: this was the one conversion that did not pass the bound.
            self.points = audiocurve.to_points((getattr(clip, "keyframes", {}) or {}).get("volume_db", []),
                                               duration=self.duration)
            self._drag = -1
            self._hit_radius = 9
            self._added_at_ms = -10000      # when the last click added a point, for the double-click rule

        # ---- geometry ---------------------------------------------------------------
        # Every geometry helper takes a number that may have come from a mouse event, a clip field
        # or a corrupt project, so each one passes it through `finite_or` first. A NaN must never
        # reach the curve: the maths rejects it, and the widget must not hand it over in the first
        # place, because a click handler that raises takes the whole editor down with it.
        def _x_for(self, time: float) -> float:
            time = audiocurve.finite_or(time)
            return 6.0 + (self.width() - 12.0) * max(0.0, min(1.0, time / self.duration))

        def _time_for(self, x: float) -> float:
            span = max(1.0, self.width() - 12.0)
            x = audiocurve.finite_or(x, 6.0)
            return max(0.0, min(self.duration, (x - 6.0) / span * self.duration))

        def _y_for(self, db: float) -> float:
            db = audiocurve.finite_or(db)
            return self.height() - 8.0 - (self.height() - 16.0) * audiocurve.db_to_fraction(db)

        def _db_for(self, y: float) -> float:
            span = max(1.0, self.height() - 16.0)
            y = audiocurve.finite_or(y, self.height() / 2.0)
            return audiocurve.fraction_to_db((self.height() - 8.0 - y) / span)

        def _tolerances(self):
            """Hit tolerance in clip units, for time and for level, from one radius in pixels.

            There used to be two: the hit test used the radius, and the drag that follows an add used
            a tenth of it, so a point could be added and then not grabbed. One radius, one tolerance.
            """
            time_tol = self.duration * self._hit_radius / max(1.0, self.width() - 12.0)
            level_tol = (audiocurve.MAX_DB - audiocurve.MIN_DB) * self._hit_radius / max(1.0, self.height() - 16.0)
            return time_tol, level_tol

        # ---- painting ---------------------------------------------------------------
        def paintEvent(self, _event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            palette = self.palette()
            painter.fillRect(self.rect(), palette.base())
            for db, _label in ((0.0, "0"), (-6.0, "-6"), (-12.0, "-12"), (-24.0, "-24"), (-48.0, "-48")):
                y = self._y_for(db)
                painter.setPen(QPen(palette.mid().color(), 1, Qt.PenStyle.DotLine))
                painter.drawLine(int(self._x_for(0.0)), int(y), int(self._x_for(self.duration)), int(y))
                painter.setPen(palette.text().color())
                painter.drawText(2, int(y) - 2, _label)

            peaks = list(getattr(self.clip, "waveform_peaks", []) or [])
            if peaks:
                painter.setPen(QPen(palette.mid().color(), 1))
                mid = self.height() / 2.0
                step = max(1, len(peaks) // max(1, self.width()))
                for index in range(0, len(peaks), step):
                    x = self._x_for(self.duration * index / max(1, len(peaks)))
                    amplitude = abs(audiocurve.finite_or(peaks[index])) * (self.height() * 0.42)
                    painter.drawLine(int(x), int(mid - amplitude), int(x), int(mid + amplitude))

            painter.setPen(QPen(palette.highlight().color(), 3))
            if not self.points:
                # No automation is drawn as nothing at all. A flat line at 0 dB looked like a curve
                # the user had drawn, and there was no way to tell an untouched clip from one set to
                # unity by hand.
                pass
            else:
                path = QPainterPath()
                path.moveTo(self._x_for(0.0), self._y_for(self.points[0].db))
                path.lineTo(self._x_for(self.points[0].time), self._y_for(self.points[0].db))
                for point in self.points[1:]:
                    path.lineTo(self._x_for(point.time), self._y_for(point.db))
                path.lineTo(self._x_for(self.duration), self._y_for(self.points[-1].db))
                painter.drawPath(path)

            painter.setBrush(palette.highlight())
            for point in self.points:
                painter.drawEllipse(QPoint(int(self._x_for(point.time)), int(self._y_for(point.db))),
                                    self._hit_radius // 2, self._hit_radius // 2)

        # ---- editing ----------------------------------------------------------------
        def mousePressEvent(self, event) -> None:
            if event.button() != Qt.MouseButton.LeftButton:
                return
            try:
                self._press_at(event)
            except ValueError:
                return          # a non-finite coordinate: ignore the click, store nothing

        def _press_at(self, event) -> None:
            position = event.position()
            # Sanitising a click into a plausible place would edit the curve on its own: a bad
            # coordinate means the event is not a gesture, so it is ignored rather than rounded.
            if not (audiocurve.is_finite(position.x()) and audiocurve.is_finite(position.y())):
                raise ValueError("non-finite click position")
            time = self._time_for(position.x())
            level = self._db_for(position.y())
            time_tol, level_tol = self._tolerances()
            index = audiocurve.nearest_point(self.points, time, time_tol, level, level_tol)
            double = event.type() == event.Type.MouseButtonDblClick
            if index is not None:
                # A double-click deletes a point - except the one the opening click of that same
                # double-click just added, which used to be added and deleted again, so a
                # double-click on empty space did nothing at all.
                just_added = int(event.timestamp()) - self._added_at_ms < 400
                if double and not just_added:
                    self.points = audiocurve.remove_point(self.points, index)
                    self._drag = -1          # the point it pointed at is gone; keep no stale index
                    self._commit()
                    return
                self._drag = index
                return
            if double:
                return                        # nothing under the cursor: a double-click edits nothing
            self.points = audiocurve.add_point(self.points, time, level, self.duration)
            self._added_at_ms = int(event.timestamp())
            self._commit()
            self._drag = audiocurve.nearest_point(self.points, time, time_tol, level, level_tol)

        def mouseMoveEvent(self, event) -> None:
            if self._drag < 0:
                return
            try:
                self._drag_to(event)
            except ValueError:
                return

        def _drag_to(self, event) -> None:
            position = event.position()
            if not (audiocurve.is_finite(position.x()) and audiocurve.is_finite(position.y())):
                raise ValueError("non-finite drag position")
            self.points = audiocurve.move_point(self.points, self._drag, self._time_for(position.x()),
                                                self._db_for(position.y()), self.duration)
            self._commit()

        def mouseReleaseEvent(self, _event) -> None:
            self._drag = -1

        def mouseDoubleClickEvent(self, event) -> None:
            self.mousePressEvent(event)

        def _commit(self) -> None:
            self.update()
            self.changed.emit()

        def apply_to_clip(self) -> None:
            keyframes = getattr(self.clip, "keyframes", None)
            if keyframes is None:
                return
            if self.points:
                keyframes["volume_db"] = audiocurve.to_keyframes(self.points)
            else:
                keyframes.pop("volume_db", None)

    class AudioCurveDialog(QDialog):
        """The curve editor, applied to the selected clip as one undo step."""

        def __init__(self, controller: StudioAppController, clip: Any, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            self.clip = clip
            lang = controller.lang
            self.setWindowTitle(tr("audio_curve_title", lang))
            self.resize(720, 320)
            layout = QVBoxLayout(self)
            self.lbl = QLabel("")
            layout.addWidget(self.lbl)
            self.widget = AudioCurveWidget(clip, self)
            self.widget.changed.connect(self._on_changed)
            layout.addWidget(self.widget, 1)
            hint = QLabel(tr("audio_curve_hint", lang))
            hint.setWordWrap(True)
            layout.addWidget(hint)
            buttons = QHBoxLayout()
            btn_clear = QPushButton(tr("audio_curve_clear", lang))
            btn_clear.clicked.connect(self._clear)
            buttons.addWidget(btn_clear)
            buttons.addStretch(1)
            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.clicked.connect(self.reject)
            btn_ok = QPushButton(tr("audio_curve_apply", lang))
            btn_ok.setObjectName("ApplyAudioCurve")
            btn_ok.clicked.connect(self.accept)
            buttons.addWidget(btn_cancel)
            buttons.addWidget(btn_ok)
            layout.addLayout(buttons)
            self._on_changed()

        def _on_changed(self) -> None:
            lang = self.controller.lang
            points = self.widget.points
            if not points:
                self.lbl.setText(tr("audio_curve_none", lang))
                return
            values = [point.db for point in points]
            self.lbl.setText(tr("audio_curve_summary", lang, n=str(len(points)),
                                lo=f"{min(values):+.1f}", hi=f"{max(values):+.1f}"))

        def _clear(self) -> None:
            self.widget.points = []
            self.widget.update()
            self._on_changed()

        def accept(self) -> None:
            """Write the curve, with one undo step and only when something actually changed.

            Apply used to push an undo snapshot every time, so pressing it without touching anything
            filled the undo history with steps that undo nothing. And it wrote straight through: a
            ValueError from the maths would have come out of the dialog and up into the window. Now
            the result is computed first, the snapshot is taken only for a real change, and a bad
            value keeps the dialog open instead of closing on a half-written clip.
            """
            try:
                planned = audiocurve.to_keyframes(self.widget.points)
            except ValueError as exc:
                QMessageBox.warning(self, "Video Studio Pro", tr("audio_curve_invalid", self.controller.lang, error=str(exc)))
                return
            current = list((getattr(self.clip, "keyframes", {}) or {}).get("volume_db", []))
            unchanged = len(planned) == len(current) and all(
                abs(float(a.time_offset) - float(b.time_offset)) < 1e-9
                and abs(float(a.value) - float(b.value)) < 1e-9
                for a, b in zip(planned, current))
            if not unchanged:
                self.controller.project.push_undo_snapshot()
                try:
                    self.widget.apply_to_clip()
                except ValueError as exc:      # pragma: no cover - apply cannot fail after `planned`
                    QMessageBox.warning(self, "Video Studio Pro", tr("audio_curve_invalid", self.controller.lang, error=str(exc)))
                    return
            super().accept()

    class AudioTemplatesDialog(QDialog):
        """Apply a mix recipe to the clips already on the timeline.

        Nothing is inserted, because an audio template has no media of its own: it sets the levels,
        fades, EQ and ducking that make the user's own voice and music sit together. A role with no
        clips comes back as a warning instead of a silent half-apply.
        """

        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("audio_tpl_title", lang))
            self.resize(560, 420)
            layout = QVBoxLayout(self)
            self.lst = QListWidget()
            self.lst.setObjectName("AudioTemplateList")
            for item in audio_templates:
                self.lst.addItem(item.name_ar if lang == "ar" else item.name_en)
            self.lst.currentRowChanged.connect(self._on_select)
            layout.addWidget(self.lst, 1)
            self.lbl_desc = QLabel("")
            self.lbl_desc.setWordWrap(True)
            layout.addWidget(self.lbl_desc)
            self.lbl_result = QLabel("")
            self.lbl_result.setWordWrap(True)
            layout.addWidget(self.lbl_result)
            buttons = QHBoxLayout()
            buttons.addStretch(1)
            btn_close = QPushButton(tr("btn_close", lang))
            btn_close.clicked.connect(self.accept)
            self.btn_apply = QPushButton(tr("audio_tpl_apply", lang))
            self.btn_apply.setObjectName("ApplyAudioTemplate")
            self.btn_apply.clicked.connect(self._apply)
            buttons.addWidget(btn_close)
            buttons.addWidget(self.btn_apply)
            layout.addLayout(buttons)
            if self.lst.count():
                self.lst.setCurrentRow(0)

        def _selected(self):
            row = self.lst.currentRow()
            items = audio_templates
            return items[row] if 0 <= row < len(items) else None

        def _on_select(self, _row: int) -> None:
            item = self._selected()
            self.lbl_desc.setText(audio_template_describe(item, self.controller.lang) if item else "")
            self.lbl_result.setText("")

        def _apply(self) -> None:
            item = self._selected()
            if item is None:
                return
            lang = self.controller.lang
            with self.controller.project.undo_group():
                result = audio_template_apply(item.id, self.controller.project)
            parts = []
            if result.changed:
                parts.append(tr("audio_tpl_changed", lang, n=len(result.changed)))
            if result.warnings:
                parts.append(tr("audio_tpl_warn", lang, what="; ".join(result.warnings)))
            self.lbl_result.setText("  ".join(parts) or tr("audio_tpl_nothing", lang))

    class SubtitlesDialog(QDialog):
        """Write a bilingual cue and see it as it will burn in.

        The preview is the real renderer drawing the real clips, not a text box: Arabic shaping,
        line breaks, alignment and the stacking of the two languages are only checkable by looking
        at them. Everything shown here is what the export will contain.
        """

        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("subs_dialog_title", lang))
            self.resize(820, 560)
            self._cue_id = ""

            layout = QVBoxLayout(self)
            body = QHBoxLayout()

            left = QVBoxLayout()
            self.txt_ar = QPlainTextEdit()
            self.txt_ar.setObjectName("SubtitleArabic")
            self.txt_ar.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            self.txt_ar.setPlaceholderText(tr("subs_arabic_hint", lang))
            self.txt_ar.setFixedHeight(90)
            left.addWidget(QLabel(tr("subs_arabic", lang)))
            left.addWidget(self.txt_ar)
            self.txt_en = QPlainTextEdit()
            self.txt_en.setObjectName("SubtitleEnglish")
            self.txt_en.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.txt_en.setPlaceholderText(tr("subs_english_hint", lang))
            self.txt_en.setFixedHeight(90)
            locks.apply_lock(self.txt_en, "subtitles_bilingual", lang)
            left.addWidget(QLabel(tr("subs_english", lang)))
            left.addWidget(self.txt_en)

            self.cmb_style = QComboBox()
            self.cmb_style.setObjectName("SubtitleStyleCombo")
            for item in subtitle_styles:
                self.cmb_style.addItem(item.name_ar if lang == "ar" else item.name_en, item.key)
            self.cmb_style.currentIndexChanged.connect(self._refresh_preview)
            locks.apply_lock(self.cmb_style, "subtitle_styles", lang)
            left.addWidget(QLabel(tr("subs_style", lang)))
            left.addWidget(self.cmb_style)

            # One position per language. Arabic reads right to left and English left to right, so a
            # single shared setting always pushes one of them to the wrong side of the picture.
            saved = dict(getattr(self.controller.project, "subtitle_positions", {}) or {})
            self.cmb_ar_pos = QComboBox()
            self.cmb_ar_pos.setObjectName("SubtitleArabicPosition")
            self.cmb_en_pos = QComboBox()
            self.cmb_en_pos.setObjectName("SubtitleEnglishPosition")
            for item in POSITION_PRESETS:
                label = item[1] if lang == "ar" else item[2]
                self.cmb_ar_pos.addItem(label, item[0])
                self.cmb_en_pos.addItem(label, item[0])
            self.spn_ar_x, self.spn_ar_y = self._custom_spins()
            self.spn_en_x, self.spn_en_y = self._custom_spins()

            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.addWidget(QLabel(tr("subs_position_ar", lang)), 0, 0)
            grid.addWidget(self.cmb_ar_pos, 0, 1)
            grid.addWidget(self.spn_ar_x, 0, 2)
            grid.addWidget(self.spn_ar_y, 0, 3)
            grid.addWidget(QLabel(tr("subs_position_en", lang)), 1, 0)
            grid.addWidget(self.cmb_en_pos, 1, 1)
            grid.addWidget(self.spn_en_x, 1, 2)
            grid.addWidget(self.spn_en_y, 1, 3)
            left.addLayout(grid)

            self.cmb_ar_pos.setCurrentIndex(max(0, self.cmb_ar_pos.findData(str(saved.get("ar", "auto")))))
            self.cmb_en_pos.setCurrentIndex(max(0, self.cmb_en_pos.findData(str(saved.get("en", "auto")))))
            self._set_custom_values(self.spn_ar_x, self.spn_ar_y, saved.get("ar_custom"))
            self._set_custom_values(self.spn_en_x, self.spn_en_y, saved.get("en_custom"))
            for combo, xs, ys in ((self.cmb_ar_pos, self.spn_ar_x, self.spn_ar_y),
                                  (self.cmb_en_pos, self.spn_en_x, self.spn_en_y)):
                combo.currentIndexChanged.connect(self._on_position_changed)
                xs.valueChanged.connect(self._on_position_changed)
                ys.valueChanged.connect(self._on_position_changed)
            self._sync_custom_enabled()

            self.lst_cues = QListWidget()
            self.lst_cues.setObjectName("SubtitleCueList")
            self.lst_cues.currentRowChanged.connect(self._on_cue_selected)
            left.addWidget(QLabel(tr("subs_cue_list", lang)))
            left.addWidget(self.lst_cues, 1)

            buttons = QHBoxLayout()
            self.btn_add = QPushButton(tr("subs_add", lang))
            self.btn_add.setObjectName("AccentButton")
            self.btn_add.clicked.connect(self._add_cue)
            self.btn_update = QPushButton(tr("subs_update", lang))
            self.btn_update.setObjectName("SubtitleUpdate")
            self.btn_update.clicked.connect(self._update_cue)
            self.btn_fix = QPushButton(tr("subs_check_text", lang))
            self.btn_fix.setObjectName("SubtitleFixButton")
            self.btn_fix.clicked.connect(self._review_text)
            self.btn_fix.setEnabled(False)
            self.btn_fix.setToolTip(tr("subs_check_text_hint", lang))
            self.btn_delete = QPushButton(tr("subs_delete", lang))
            self.btn_delete.clicked.connect(self._delete_cue)
            for btn in (self.btn_add, self.btn_update, self.btn_delete, self.btn_fix):
                buttons.addWidget(btn)
            left.addLayout(buttons)
            body.addLayout(left, 1)

            right = QVBoxLayout()
            self.lbl_preview = QLabel()
            self.lbl_preview.setObjectName("SubtitlePreview")
            self.lbl_preview.setMinimumSize(360, 220)
            self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_preview.setStyleSheet("background:#101418;border:1px solid #2a3138;")
            right.addWidget(self.lbl_preview, 1)
            self.lbl_info = QLabel("")
            self.lbl_info.setObjectName("SubtitleInfo")
            self.lbl_info.setWordWrap(True)
            right.addWidget(self.lbl_info)
            body.addLayout(right, 1)

            layout.addLayout(body, 1)
            close_row = QHBoxLayout()
            close_row.addStretch(1)
            btn_close = QPushButton(tr("btn_close", lang))
            btn_close.clicked.connect(self.accept)
            close_row.addWidget(btn_close)
            layout.addLayout(close_row)

            self.txt_ar.textChanged.connect(self._refresh_preview)
            self.txt_en.textChanged.connect(self._refresh_preview)
            self._reload_cues()
            self._refresh_preview()

        # ---- state -------------------------------------------------------------------
        def _subtitle_clips(self):
            return [c for t in self.controller.project.tracks if t.track_type == "text"
                    for c in t.clips if (c.ai_metadata or {}).get(subtitle_cue_key)]

        def _reload_cues(self) -> None:
            self.lst_cues.blockSignals(True)
            self.lst_cues.clear()
            for entry in subtitle_cue_groups(self._subtitle_clips()):
                first = entry["lines"][0][1].split("\n")[0] if entry["lines"] else ""
                self.lst_cues.addItem(f"{entry['start']:.1f}s  {first}")
            self.lst_cues.blockSignals(False)

        def _on_cue_selected(self, row: int) -> None:
            groups = subtitle_cue_groups(self._subtitle_clips())
            if row < 0 or row >= len(groups):
                self._cue_id = ""
                return
            entry = groups[row]
            self._cue_id = entry["id"]
            ar = next((text for lang, text in entry["lines"] if lang == "rtl"), "")
            en = next((text for lang, text in entry["lines"] if lang != "rtl"), "")
            self.txt_ar.blockSignals(True)
            self.txt_en.blockSignals(True)
            self.txt_ar.setPlainText(ar)
            self.txt_en.setPlainText(en)
            self.txt_ar.blockSignals(False)
            self.txt_en.blockSignals(False)
            cue_clips = [c for c in self._subtitle_clips()
                         if (c.ai_metadata or {}).get(subtitle_cue_key) == self._cue_id]
            self.btn_fix.setEnabled(self._is_transcript_cue())
            index = self.cmb_style.findData(subtitle_style_of(cue_clips))
            if index >= 0:
                self.cmb_style.blockSignals(True)
                self.cmb_style.setCurrentIndex(index)
                self.cmb_style.blockSignals(False)
            self._refresh_preview()

        # ---- preview ------------------------------------------------------------------
        def _preview_clips(self):
            start = self.controller.project.playhead_sec
            duration = 3.0
            if self._cue_id:
                existing = [c for c in self._subtitle_clips() if (c.ai_metadata or {}).get(subtitle_cue_key) == self._cue_id]
                if existing:
                    start = min(c.timeline_start for c in existing)
                    duration = max(c.duration for c in existing)
            state = self._positions()
            return subtitle_clips(self.controller.project, self.txt_ar.toPlainText(),
                                  self.txt_en.toPlainText(), start, duration,
                                  primary="ar", cue_id=self._cue_id or "preview",
                                  style_key=self._style_key(),
                                  ar_position=state["ar"], en_position=state["en"],
                                  ar_custom=state["ar_custom"],
                                  en_custom=state["en_custom"]), start, duration

        def _style_key(self) -> str:
            return str(self.cmb_style.currentData() or "clean")

        # ---- position ----------------------------------------------------------------
        def _custom_spins(self):
            box_x = QDoubleSpinBox()
            box_y = QDoubleSpinBox()
            for box in (box_x, box_y):
                box.setRange(0.0, 100.0)
                box.setDecimals(0)
                box.setSuffix(" %")
                box.setFixedWidth(70)
            return box_x, box_y

        def _set_custom_values(self, box_x, box_y, values) -> None:
            try:
                box_x.setValue(float(values[0]) * 100.0)
                box_y.setValue(float(values[1]) * 100.0)
            except (TypeError, ValueError, IndexError):
                box_x.setValue(50.0)
                box_y.setValue(92.0)

        def _sync_custom_enabled(self) -> None:
            self.spn_ar_x.setEnabled(self.cmb_ar_pos.currentData() == "custom")
            self.spn_ar_y.setEnabled(self.cmb_ar_pos.currentData() == "custom")
            self.spn_en_x.setEnabled(self.cmb_en_pos.currentData() == "custom")
            self.spn_en_y.setEnabled(self.cmb_en_pos.currentData() == "custom")

        def _positions(self) -> dict:
            return {"ar": str(self.cmb_ar_pos.currentData() or "auto"),
                    "en": str(self.cmb_en_pos.currentData() or "auto"),
                    "ar_custom": [self.spn_ar_x.value() / 100.0, self.spn_ar_y.value() / 100.0],
                    "en_custom": [self.spn_en_x.value() / 100.0, self.spn_en_y.value() / 100.0]}

        def _on_position_changed(self, *_args) -> None:
            """Move the cues already on the timeline, not only the next one typed."""
            state = self._positions()
            project = self.controller.project
            project.subtitle_positions = dict(state)
            self._sync_custom_enabled()
            existing = self._subtitle_clips()
            if existing:
                with project.undo_group():
                    reposition_clips(existing, project, ar_position=state["ar"],
                                     en_position=state["en"], ar_custom=state["ar_custom"],
                                     en_custom=state["en_custom"])
            self._refresh_preview()

        def _check_subtitle_features(self) -> bool:
            if self.txt_en.toPlainText().strip() and not entitlements.allowed_feature("subtitles_bilingual"):
                locks.explain(self, "subtitles_bilingual", self.controller.lang)
                return False
            if self._style_key() != "clean" and not entitlements.allowed_feature("subtitle_styles"):
                locks.explain(self, "subtitle_styles", self.controller.lang)
                return False
            return True

        def _refresh_preview(self) -> None:
            lang = self.controller.lang
            clips, start, duration = self._preview_clips()
            ar_lines = wrap_subtitle(self.txt_ar.toPlainText(), 42) if self.txt_ar.toPlainText().strip() else []
            en_lines = wrap_subtitle(self.txt_en.toPlainText(), 42) if self.txt_en.toPlainText().strip() else []
            info = []
            if ar_lines:
                info.append(tr("subs_info_ar", lang, lines=len(ar_lines),
                               direction=subtitle_direction(self.txt_ar.toPlainText())))
            if en_lines:
                info.append(tr("subs_info_en", lang, lines=len(en_lines)))
            self.lbl_info.setText("  |  ".join(info) if info else tr("subs_info_empty", lang))
            if not clips:
                self.lbl_preview.setPixmap(QPixmap())
                return
            preview = VideoStudioProject(name="subtitle-preview", aspect_ratio=self.controller.project.aspect_ratio)
            for clip in clips:
                next(t for t in preview.tracks if t.track_type == "text").clips.append(clip)
            frame = preview.render_composite_frame(start + duration / 2.0, 0.5)
            rgb = frame[:, :, ::-1].copy()
            height, width = rgb.shape[:2]
            image = QImage(rgb.data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(image)
            # Fit the whole frame in the box: a cropped preview would hide exactly the overflow the
            # preview exists to show.
            box = self.lbl_preview.size()
            if box.width() > 8 and box.height() > 8:
                pixmap = pixmap.scaled(box, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            self.lbl_preview.setPixmap(pixmap)

        # ---- actions ------------------------------------------------------------------
        def _is_transcript_cue(self) -> bool:
            cue_clips = [c for c in self._subtitle_clips()
                         if (c.ai_metadata or {}).get(subtitle_cue_key) == self._cue_id]
            return any(str((c.ai_metadata or {}).get(transcript_source_key, "")).lower() == transcript_flag
                       for c in cue_clips)

        def _review_text(self) -> None:
            """Propose corrections to transcribed text; the accepted ones land in the fields only."""
            lang = self.controller.lang
            items: List[tuple] = []
            for field, editor in (("ar", self.txt_ar), ("en", self.txt_en)):
                for suggestion in suggest_for_transcript(editor.toPlainText(), "transcription"):
                    items.append((field, suggestion))
            if not items:
                self.lbl_info.setText(tr("fix_none", lang))
                return
            dialog = SuggestionsDialog(self, items, lang)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            accepted = dialog.accepted_by_field()
            for field, editor in (("ar", self.txt_ar), ("en", self.txt_en)):
                if field in accepted:
                    editor.setPlainText(apply_textfix(editor.toPlainText(), accepted[field]))
            self._refresh_preview()

        def _insert(self, clips) -> None:
            project = self.controller.project
            with project.undo_group():
                track = next((t for t in project.tracks if t.track_type == "text"), None) or project.add_track("text")
                for clip in clips:
                    track.clips.append(clip)

        def _add_cue(self) -> None:
            if not self._check_subtitle_features():
                return
            clips, _start, _duration = self._preview_clips()
            if not clips:
                return
            self._insert(clips)
            self._cue_id = clips[0].ai_metadata.get(subtitle_cue_key, "")
            self._reload_cues()

        def _update_cue(self) -> None:
            if not self._cue_id:
                return
            if not self._check_subtitle_features():
                return
            project = self.controller.project
            start = min(c.timeline_start for c in self._subtitle_clips()
                        if (c.ai_metadata or {}).get(subtitle_cue_key) == self._cue_id)
            duration = max(c.duration for c in self._subtitle_clips()
                           if (c.ai_metadata or {}).get(subtitle_cue_key) == self._cue_id)
            state = self._positions()
            clips = subtitle_clips(project, self.txt_ar.toPlainText(), self.txt_en.toPlainText(),
                                   start, duration, cue_id=self._cue_id, style_key=self._style_key(),
                                   ar_position=state["ar"], en_position=state["en"],
                                   ar_custom=state["ar_custom"], en_custom=state["en_custom"])
            with project.undo_group():
                for track in project.tracks:
                    track.clips[:] = [c for c in track.clips
                                      if (c.ai_metadata or {}).get(subtitle_cue_key) != self._cue_id]
                self._insert(clips)
            self._reload_cues()

        def _delete_cue(self) -> None:
            if not self._cue_id:
                return
            project = self.controller.project
            with project.undo_group():
                for track in project.tracks:
                    track.clips[:] = [c for c in track.clips
                                      if (c.ai_metadata or {}).get(subtitle_cue_key) != self._cue_id]
            self._cue_id = ""
            self.btn_fix.setEnabled(False)
            self.txt_ar.clear()
            self.txt_en.clear()
            self._reload_cues()

    class TemplatesDialog(QDialog):
        """Pick a template, type the words, insert it at the playhead.

        The slots are the template's own: it fills them with the project's language, and anything
        typed here wins. Nothing is written to the timeline until Insert is pressed, so Cancel is
        always safe.
        """

        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("templates_dialog_title", lang))
            self.resize(680, 520)
            self._fields: Dict[str, QLineEdit] = {}
            self._current: Optional[Template] = None

            layout = QVBoxLayout(self)
            top = QHBoxLayout()
            self.cmb_cat = QComboBox()
            self.cmb_cat.addItem(tr("templates_all", lang), "")
            for key, name_ar, name_en in template_categories():
                self.cmb_cat.addItem(name_ar if lang == "ar" else name_en, key)
            self.cmb_cat.currentIndexChanged.connect(self._reload_list)
            top.addWidget(QLabel(tr("templates_category", lang)))
            top.addWidget(self.cmb_cat, 1)
            layout.addLayout(top)

            body = QHBoxLayout()
            self.lst = QListWidget()
            self.lst.setObjectName("TemplateList")
            self.lst.currentRowChanged.connect(self._on_select)
            body.addWidget(self.lst, 1)
            self.form_host = QWidget()
            self.form = QFormLayout(self.form_host)
            body.addWidget(self.form_host, 1)
            layout.addLayout(body, 1)

            self.lbl_info = QLabel("")
            self.lbl_info.setWordWrap(True)
            layout.addWidget(self.lbl_info)

            buttons = QHBoxLayout()
            buttons.addStretch(1)
            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.clicked.connect(self.reject)
            self.btn_insert = QPushButton(tr("templates_insert", lang))
            self.btn_insert.setObjectName("AccentButton")
            self.btn_insert.setEnabled(False)
            self.btn_insert.clicked.connect(self._insert)
            buttons.addWidget(btn_cancel)
            buttons.addWidget(self.btn_insert)
            layout.addLayout(buttons)

            self._reload_list()

        def _reload_list(self, *_args) -> None:
            lang = self.controller.lang
            category = str(self.cmb_cat.currentData() or "")
            self.lst.clear()
            for item in templates_in_category(category):
                label = item.name_ar if lang == "ar" else item.name_en
                # Latin digits inside an Arabic sentence get reordered by the bidi algorithm, so
                # each run is isolated; otherwise "9:16, 8s" reads as "8 9:16".
                aspect = f"\u2066{item.preferred_aspect}\u2069"
                seconds = f"\u2066{item.duration_s:g}\u2069"
                # A lone "ث" after the number reads as a stray letter; the full word does not.
                unit = "ثانية" if lang == "ar" else "s"
                self.lst.addItem(f"{label}  -  {aspect}  -  {seconds} {unit}")
            if self.lst.count():
                self.lst.setCurrentRow(0)
            else:
                self._current = None
                self.btn_insert.setEnabled(False)

        def _on_select(self, row: int) -> None:
            lang = self.controller.lang
            category = str(self.cmb_cat.currentData() or "")
            items = templates_in_category(category)
            if row < 0 or row >= len(items):
                self._current = None
                self.btn_insert.setEnabled(False)
                return
            self._current = items[row]
            while self.form.rowCount():
                self.form.removeRow(0)
            self._fields.clear()
            for slot in self._current.text_slots:
                edit = QLineEdit(slot.default_ar if lang == "ar" else slot.default_en)
                edit.setObjectName(f"TemplateSlot_{slot.key}")
                if lang == "ar":
                    edit.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
                self._fields[slot.key] = edit
                self.form.addRow(slot.label_ar if lang == "ar" else slot.label_en, edit)
            info = tr("templates_info", lang, aspect=self._current.preferred_aspect,
                      duration=f"{self._current.duration_s:g}")
            if self._current.media_slots:
                names = ", ".join(s.label_ar if lang == "ar" else s.label_en for s in self._current.media_slots)
                info += " " + tr("templates_needs_media", lang, media=names)
            self.lbl_info.setText(info)
            self.btn_insert.setEnabled(True)

        def _insert(self) -> None:
            if self._current is None:
                return
            if not entitlements.allowed("templates"):
                locks.explain(self, "templates", self.controller.lang)
                return
            values = {key: edit.text() for key, edit in self._fields.items() if edit.text().strip()}
            application = apply_template(
                self._current.id, self.controller.project, values=values,
                lang=self.controller.lang, start_at=self.controller.project.playhead_sec,
            )
            insert_template(self.controller.project, application)
            # No "mark dirty" call: this app derives dirtiness from the project digest, so the new
            # clips make it dirty by themselves. (There is no mark_dirty method to call.)
            if application.warnings:
                self.lbl_info.setText(" / ".join(application.warnings))
            self.accept()

    class AboutDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("about_dialog_title", lang))
            self.resize(640, 520)
            layout = QVBoxLayout(self)
            layout.addWidget(QLabel(f"<h2>Video Studio Pro v{APP_VERSION}</h2>"))
            status_txt = (
                tr("pro_status_badge", lang)
                if controller.license_mgr.is_activated()
                else tr("free_plan_badge", lang)
            )
            layout.addWidget(QLabel(f"{tr('lic_status_label', lang)} {status_txt}"))

            mach_row = QHBoxLayout()
            mach_edit = QLineEdit(controller.license_mgr.dev_id)
            mach_edit.setReadOnly(True)
            mach_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            btn_copy = QPushButton(tr("btn_copy_machine_id", lang))
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(controller.license_mgr.dev_id))
            mach_row.addWidget(QLabel(tr("lic_machine_id", lang)))
            mach_row.addWidget(mach_edit, 1)
            mach_row.addWidget(btn_copy)
            layout.addLayout(mach_row)

            layout.addWidget(QLabel(tr("about_integrity", lang, status=controller.integrity_status)))
            layout.addWidget(QLabel(tr("about_copyright", lang)))
            # The components' own copyright lines, where a user will actually look for them, and the
            # versions this process actually loaded: a notice that names a version nobody checks is
            # how a licence reference drifts away from the binaries.
            credits = QLabel(tr("about_component_copyright", lang))
            credits.setWordWrap(True)
            layout.addWidget(credits)
            versions = QLabel(tr("about_component_versions", lang, qt=qVersion(),
                                 pyside=_pyside_version(), python=f"{sys.version_info.major}.{sys.version_info.minor}"))
            versions.setWordWrap(True)
            layout.addWidget(versions)
            # The files actually loaded, with their hashes: the check a buyer makes after swapping
            # in their own build, and the reason this window is worth opening.
            provenance = _make_notices_view("\n".join(qtinfo.lines()), self)
            provenance.setMinimumHeight(92)
            provenance.setMaximumHeight(156)
            provenance.setObjectName("QtProvenanceLabel")
            layout.addWidget(provenance)
            try:
                qtinfo.write_log(get_app_data_dir(controller.custom_data_dir), "about")
            except Exception:  # pragma: no cover
                pass
            btn_support = QPushButton(tr("about_support_btn", lang))
            btn_support.clicked.connect(self._open_support)
            layout.addWidget(btn_support)

            # The same notices that ship beside the EXE are compiled into it, so they can be read
            # from a Store copy or a single downloaded file where no LICENSES folder exists.
            btn_notices = QPushButton(tr("about_notices_btn", lang))
            btn_notices.setObjectName("NoticesButton")
            btn_notices.clicked.connect(self._show_notices)
            layout.addWidget(btn_notices)

            # The terms of sale, from the same copy that ships in the package.
            btn_eula = QPushButton(tr("about_eula_btn", lang))
            btn_eula.setObjectName("EulaButton")
            btn_eula.clicked.connect(self._show_eula)
            layout.addWidget(btn_eula)

        def _show_eula(self) -> None:
            """Show the terms of sale from the copy that ships, or from the compiled-in one."""
            body = ""
            for candidate in (Path("EULA.md"), Path(os.path.abspath(sys.argv[0])).parent / "EULA.md"):
                try:
                    if candidate.is_file():
                        body = candidate.read_text(encoding="utf-8")
                        break
                except OSError:
                    continue
            if not body:
                body = tr("about_eula_missing", self.controller.lang)
            dlg = QDialog(self)
            dlg.setWindowTitle(tr("about_eula_btn", self.controller.lang))
            dlg.resize(760, 560)
            lay = QVBoxLayout(dlg)
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setPlainText(body)
            lay.addWidget(view)
            close = QPushButton(tr("btn_cancel", self.controller.lang))
            close.clicked.connect(dlg.accept)
            lay.addWidget(close)
            dlg.exec()

        def _show_notices(self) -> None:
            try:
                from video_studio_notices import full_text
                body = full_text()
            except Exception as exc:  # pragma: no cover - defensive
                body = f"Third-party notices unavailable: {type(exc).__name__}: {exc}"
            dlg = QDialog(self)
            dlg.setWindowTitle(tr("about_notices_btn", self.controller.lang))
            dlg.resize(760, 560)
            lay = QVBoxLayout(dlg)
            view = _make_notices_view(body, dlg)
            lay.addWidget(view, 1)
            close_btn = QPushButton(tr("btn_close", self.controller.lang))
            close_btn.clicked.connect(dlg.accept)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(close_btn)
            lay.addLayout(row)
            dlg.exec()

        def _open_support(self) -> None:
            url = self.controller.license_mgr.get_support_url()
            if url:
                webbrowser.open(url)
            else:
                QMessageBox.information(
                    self, "HMZ-Bytes",
                    "رابط الدعم غير منشور حاليًا على السيرفر."
                    if self.controller.lang == "ar" else
                    "A support link has not been published on the server yet."
                )

    class FfmpegDialog(QDialog):
        """Explains why FFmpeg is needed and lets the user download it, pick it manually, or continue without it.
        `mode`: startup | export (project has sound; offers 'export without sound') | audio_only (wav/mp3)."""

        def __init__(self, controller: StudioAppController, mode: str = "startup", parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            self.mode = mode
            self.action = "later"  # installed | silent | later | cancel
            self._thread: Optional[Any] = None
            lang = controller.lang
            self.setWindowTitle(tr("ff_title", lang))
            self.resize(520, 300)
            lay = QVBoxLayout(self)
            body = QLabel(tr({"startup": "ff_body_startup", "export": "ff_body_export", "audio_only": "ff_body_audio_only"}[mode], lang))
            body.setWordWrap(True)
            lay.addWidget(body)
            self.progress = QProgressBar()
            self.progress.setVisible(False)
            lay.addWidget(self.progress)
            self.lbl = QLabel("")
            self.lbl.setWordWrap(True)
            lay.addWidget(self.lbl)
            self.btn_dl = QPushButton(tr("ff_btn_download", lang))
            self.btn_dl.setObjectName("AccentButton")
            self.btn_dl.clicked.connect(self._start_download)
            btn_browse = QPushButton(tr("ff_btn_browse", lang))
            btn_browse.clicked.connect(self._browse)
            btn_page = QPushButton(tr("ff_btn_page", lang))
            btn_page.clicked.connect(lambda: webbrowser.open(FFMPEG_DOWNLOAD_PAGE))
            for b in (self.btn_dl, btn_browse, btn_page):
                lay.addWidget(b)
            self.chk_never = QCheckBox(tr("ff_chk_never", lang))
            self.chk_never.setVisible(mode == "startup")
            lay.addWidget(self.chk_never)
            row = QHBoxLayout()
            if mode == "export":
                b_silent = QPushButton(tr("ff_btn_silent", lang))
                b_silent.clicked.connect(lambda: self._finish("silent"))
                row.addWidget(b_silent)
            b_later = QPushButton(tr("ff_btn_later" if mode == "startup" else "ff_btn_cancel", lang))
            b_later.clicked.connect(lambda: self._finish("later" if mode == "startup" else "cancel"))
            row.addWidget(b_later)
            lay.addLayout(row)

        def _finish(self, action: str) -> None:
            if self._thread is not None and self._thread.isRunning():
                self._thread.cancel()
                self._thread.requestInterruption()
            if action == "later" and self.mode == "startup" and self.chk_never.isChecked():
                self.controller.settings.data["ffmpeg_never_ask_startup"] = True
                self.controller.settings.save()
            self.action = action
            self.accept()

        def _set_busy(self, busy: bool) -> None:
            self.btn_dl.setEnabled(not busy)
            self.progress.setVisible(busy)

        def _start_download(self) -> None:
            self._set_busy(True)
            self.progress.setValue(0)
            self.lbl.setText(tr("ff_downloading", self.controller.lang))
            self._thread = FfmpegDownloadThread(get_app_data_dir(self.controller.custom_data_dir))
            _track_qt_worker(self._thread)
            self._thread.progress_changed.connect(self.progress.setValue)
            self._thread.finished_ok.connect(self._on_downloaded)
            self._thread.start()

        def closeEvent(self, event: Any) -> None:
            if self._thread is not None and self._thread.isRunning():
                self._thread.cancel()
            super().closeEvent(event)

        def _on_downloaded(self, ok: bool, msg: str) -> None:
            lang = self.controller.lang
            self._set_busy(False)
            if ok:
                self.controller.settings.data["ffmpeg_path"] = msg
                self.controller.settings.save()
                QMessageBox.information(self, "Video Studio Pro", tr("ff_ok", lang))
                self._finish("installed")
            else:
                self.lbl.setText(tr("ff_fail", lang, err=msg))

        def _browse(self) -> None:
            lang = self.controller.lang
            path, _ = QFileDialog.getOpenFileName(self, tr("ff_btn_browse", lang), "", "ffmpeg (ffmpeg.exe ffmpeg);;All (*)")
            if not path:
                return
            if not validate_ffmpeg(path):
                self.lbl.setText(tr("ff_invalid", lang))
                return
            self.controller.settings.data["ffmpeg_path"] = path
            self.controller.settings.save()
            QMessageBox.information(self, "Video Studio Pro", tr("ff_ok", lang))
            self._finish("installed")

    class ExportDialog(QDialog):
        def __init__(self, controller: StudioAppController, parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.controller = controller
            lang = controller.lang
            self.setWindowTitle(tr("export_dialog_title", lang))
            self.resize(500, 300)
            layout = QVBoxLayout(self)
            form = QFormLayout()
            path_row = QHBoxLayout()
            default_out = str(default_export_path(controller.settings.data))
            self.txt_path = QLineEdit(default_out)
            self.txt_path.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            btn_browse = QPushButton(tr("btn_browse", lang))
            btn_browse.clicked.connect(self._browse_output)
            path_row.addWidget(self.txt_path, 1)
            path_row.addWidget(btn_browse)
            form.addRow(tr("export_output_path", lang), path_row)

            # Platform presets first: most people know where the video is going, not what CRF means.
            self.cmb_preset = QComboBox()
            self.cmb_preset.setObjectName("ExportPresetCombo")
            self.cmb_preset.addItem(tr("export_preset_custom", lang), "")
            for item in social_presets():
                self.cmb_preset.addItem(item.label_ar if lang == "ar" else item.label_en, item.key)
            for index in range(1, self.cmb_preset.count()):
                locks.lock_combo_item(self.cmb_preset, index, "social_presets", lang)
            self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)
            form.addRow(tr("export_preset", lang), self.cmb_preset)

            self.cmb_res = QComboBox()
            for r_label in RESOLUTION_PRESETS:
                self.cmb_res.addItem(r_label)
            for index, r_label in enumerate(RESOLUTION_PRESETS):
                if not entitlements.export_height_allowed(round(1080 * RESOLUTION_PRESETS[r_label])):
                    locks.lock_combo_item(self.cmb_res, index, "export_4k", lang)
            self.cmb_res.setCurrentIndex(1)
            form.addRow(tr("export_resolution", lang), self.cmb_res)

            self.cmb_fps = QComboBox()
            for fps_val in ("24", "30", "60"):
                self.cmb_fps.addItem(fps_val)
            self.cmb_fps.setCurrentIndex(1)
            form.addRow(tr("export_fps", lang), self.cmb_fps)

            self.cmb_quality = QComboBox()
            for key, label_key in (("high", "quality_high"), ("balanced", "quality_medium"), ("compact", "quality_compact")):
                self.cmb_quality.addItem(tr(label_key, lang), key)
            saved_q = str(controller.settings.data.get("export_quality", "balanced"))
            self.cmb_quality.setCurrentIndex(max(0, self.cmb_quality.findData(saved_q)))
            form.addRow(tr("export_quality", lang), self.cmb_quality)

            self.chk_gpu = QCheckBox(tr("export_use_gpu", lang))
            ff = controller.ffmpeg_path()
            # Shown when this machine really has a hardware encoder of any make (NVIDIA, Intel or
            # AMD), probed rather than assumed. On by default: it is the difference between a
            # nine-minute export and a much shorter one, and the owner asked for it.
            self.chk_gpu.setVisible(bool(ff) and bool(detect_hardware_encoder(ff)))
            self.chk_gpu.setChecked(bool(controller.settings.data.get("export_use_gpu", True))
                                    and entitlements.nvenc_allowed())
            locks.apply_lock(self.chk_gpu, "export_nvenc", lang)
            form.addRow("", self.chk_gpu)
            layout.addLayout(form)

            self.lbl_preset_hint = QLabel("")
            self.lbl_preset_hint.setObjectName("ExportPresetHint")
            self.lbl_preset_hint.setWordWrap(True)
            layout.addWidget(self.lbl_preset_hint)
            self._on_preset_changed()

            btn_start = QPushButton(tr("btn_start_export", lang))
            btn_start.setObjectName("AccentButton")
            btn_start.clicked.connect(self.accept)
            layout.addWidget(btn_start)

        def _on_preset_changed(self, *_args) -> None:
            """Apply the chosen platform's shape, and say what it will and will not do."""
            lang = self.controller.lang
            key = str(self.cmb_preset.currentData() or "")
            if key and not entitlements.allowed("social_presets"):
                self.cmb_preset.blockSignals(True)
                self.cmb_preset.setCurrentIndex(0)
                self.cmb_preset.blockSignals(False)
                locks.explain(self, "social_presets", lang)
                self.lbl_preset_hint.setText("")
                return
            target = social_preset(key) if key else None
            if target is None:
                self.lbl_preset_hint.setText("")
                return
            idx = self.cmb_res.findText(target.resolution_label)
            if idx >= 0:
                self.cmb_res.setCurrentIndex(idx)
            fps_idx = self.cmb_fps.findText(str(target.fps))
            if fps_idx >= 0:
                self.cmb_fps.setCurrentIndex(fps_idx)
            q_idx = self.cmb_quality.findData(target.quality)
            if q_idx >= 0:
                self.cmb_quality.setCurrentIndex(q_idx)

            duration = 0.0
            try:
                duration = float(self.controller.project.total_duration())
            except Exception:
                duration = 0.0
            size = human_size(target.expected_size_mb(duration))
            parts = [tr("export_preset_hint", lang, size=size)]
            if social_aspect_mismatch(self.controller.project.aspect_ratio, target):
                parts.append(tr("export_preset_aspect", lang, aspect=target.aspect,
                                current=self.controller.project.aspect_ratio))
            if target.over_length(duration):
                parts.append(tr("export_preset_long", lang, limit=target.max_duration_s,
                                duration=int(duration)))
            self.lbl_preset_hint.setText(" ".join(parts))

        def _browse_output(self) -> None:
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                tr("export_output_path", self.controller.lang),
                self.txt_path.text(),
                "Video / Audio (*.mp4 *.mov *.gif *.wav *.mp3)",
            )
            if file_path:
                self.txt_path.setText(file_path)
                # Remember the folder, not the file: the next export is a different video.
                self.controller.settings.data["export_dir"] = str(Path(file_path).parent)
                self.controller.settings.save()

    class VideoStudioMainWindow(QMainWindow):
        """Main Window implementing the 5-Zone CapCut Pro Desktop Layout."""

        def __init__(self, controller: Optional[StudioAppController] = None, start_home: bool = False):
            super().__init__()
            self.controller = controller or StudioAppController()
            self._export_worker: Optional[ExportWorkerThread] = None
            self._session_started = False       # becomes True once the editor page has been shown
            self._pending_recovery = False      # unsaved work from a crashed session is waiting (offered on Home)
            self._palette: Dict[str, str] = {}
            self._editor_built = False
            self._closing = False
            self._proxy_workers: Dict[str, ProxyWorkerThread] = {}
            self._stabilization_workers: Dict[str, StabilizationWorkerThread] = {}
            self.preview_canvas = None
            self.preview_audio = None
            self._play_timer = QTimer(self)
            self._play_timer.setInterval(33)
            self._play_timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._play_timer.timeout.connect(self._on_playback_tick)
            self._tick_count = 0
            self._ticking = False
            self._autosave_timer = QTimer(self)
            self._autosave_timer.setInterval(60 * 1000)
            self._autosave_timer.timeout.connect(self.controller.autosave_if_dirty)
            self._autosave_timer.start()
            self.resize(
                int(self.controller.settings.data.get("window_width", 1440)),
                int(self.controller.settings.data.get("window_height", 880)),
            )
            self.setAcceptDrops(True)
            icon_path = _resource_path("icon.ico")
            if icon_path.exists():
                self.setWindowIcon(QIcon(str(icon_path)))
            self._build_ui()
            geo = self.controller.settings.data.get("geometry", "")
            if geo:
                try:
                    self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii")))
                except Exception:
                    pass
            self.apply_language_and_theme()
            if start_home:
                self._pending_recovery = self.controller.has_recovery()
                self.show_home()
            else:
                self.show_editor()
            hints = QGuiApplication.styleHints()
            if hints is not None and hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(lambda *_: self.apply_language_and_theme() if self.controller.settings.data.get("theme") == "system" else None)
            if is_compiled():  # integrity check only makes sense for the distributed build
                self._integrity_worker = IntegrityWorkerThread()
                _track_qt_worker(self._integrity_worker)
                self._integrity_worker.done.connect(self._on_integrity_done)
                self._integrity_worker.start()
            QTimer.singleShot(900, self._start_background_update_check)
            if not start_home:  # on the Home screen the recovery offer is a banner instead of a popup
                QTimer.singleShot(600, self._maybe_offer_recovery)
            QTimer.singleShot(2500, self._maybe_prompt_ffmpeg)
            QTimer.singleShot(4000, self._maybe_reverify_license)
            self._hourly_timer = QTimer(self)
            try:
                hours = max(1.0, float(self.controller.license_mgr.update_check_hours(
                    int(self.controller.settings.data.get("update_check_hours", 6)))))
            except (TypeError, ValueError):
                hours = 6.0
            self._hourly_timer.setInterval(int(hours * 3600 * 1000))
            self._hourly_timer.timeout.connect(self._start_background_update_check)
            self._hourly_timer.start()

        def _build_ui(self) -> None:
            """Build only the lightweight Home shell; the editing workspace is lazy."""
            self._stack = QStackedWidget()
            self.home = HomeScreen(self.controller, self)
            self.home.new_project.connect(self._home_new)
            self.home.open_project_dialog.connect(self._home_open_dialog)
            self.home.import_media.connect(self._home_import)
            self.home.resume_editor.connect(self.show_editor)
            self.home.open_recent.connect(self._open_recent)
            self.home.recover_requested.connect(self._on_recover)
            self.home.discard_recovery_requested.connect(self._on_discard_recovery)
            self.home.open_guide.connect(self._open_guide)
            self.home.open_store.connect(self._open_store)
            self.home.open_about.connect(self._open_about)
            self.home.open_license.connect(self._open_license_dialog)
            self.home.toggle_language.connect(self._on_toggle_language)
            self.home.update_clicked.connect(self._open_update_url)
            self.editor_page = QWidget()  # empty placeholder until the user enters the editor
            self._stack.addWidget(self.home)
            self._stack.addWidget(self.editor_page)
            self.setCentralWidget(self._stack)
            self.main_menu = self._build_main_menu()
            self.home.set_menu(self.main_menu)

        def _build_editor_ui(self) -> None:
            """Import/build the full editor only on first entry; preserve it thereafter."""
            if self._editor_built:
                return
            self._build_editor_ui_body()
            try:
                from video_studio_audio import PreviewAudio
            except Exception:
                PreviewAudio = None
            if PreviewAudio is not None and self.controller.settings.data.get("preview_audio", True):
                try:
                    self.preview_audio = PreviewAudio(lambda: self.controller.project, self.controller.ffmpeg_path, self)
                    self.preview_audio.status.connect(self._on_audio_status)
                except Exception:
                    self.preview_audio = None
            self.apply_language_and_theme()

        def _build_editor_ui_body(self) -> None:
            from video_studio_panels import BrowserPanel, InspectorPanel
            from video_studio_timeline import MultiTrackTimelineWidget, PreviewCanvasWidget

            central = self.editor_page
            root_layout = QVBoxLayout(central)
            root_layout.setContentsMargins(4, 4, 4, 2)
            root_layout.setSpacing(3)

            header = QFrame()
            header.setObjectName("HeaderBar")
            h_layout = QHBoxLayout(header)
            h_layout.setContentsMargins(6, 3, 6, 3)
            h_layout.setSpacing(3)

            self.btn_home = QPushButton()
            self.btn_home.setObjectName("GhostButton")
            self.btn_home.clicked.connect(self.show_home)
            self.btn_new = QPushButton()
            self.btn_new.clicked.connect(self._on_new_project)
            self.btn_open = QPushButton()
            self.btn_open.clicked.connect(self._on_open_project)
            self.btn_save = QPushButton()
            self.btn_save.clicked.connect(lambda: self._on_save_project())
            self.btn_import = QPushButton()
            self.btn_import.clicked.connect(self._on_import_media)
            for gb in (self.btn_new, self.btn_open, self.btn_save, self.btn_import):
                gb.setObjectName("GhostButton")

            self.btn_menu = QToolButton()
            self.btn_menu.setObjectName("GhostButton")
            self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.btn_menu.setMenu(self.main_menu)

            self.btn_export = QPushButton()
            self.btn_export.setObjectName("AccentButton")
            self.btn_export.setMinimumWidth(90)
            self.btn_export.clicked.connect(self._on_export_clicked)

            h_layout.addWidget(self.btn_home)
            sep = QFrame()
            sep.setObjectName("VSep")
            sep.setFixedSize(1, 20)
            h_layout.addWidget(sep)
            for w in (self.btn_new, self.btn_open, self.btn_save, self.btn_import):
                h_layout.addWidget(w)
            h_layout.addStretch(1)
            h_layout.addWidget(self.btn_menu)
            h_layout.addSpacing(4)
            h_layout.addWidget(self.btn_export)
            root_layout.addWidget(header)

            main_vsplit = QSplitter(Qt.Orientation.Vertical)
            upper_hsplit = QSplitter(Qt.Orientation.Horizontal)

            self.browser_tabs = BrowserPanel(self)
            upper_hsplit.addWidget(self.browser_tabs)

            center_panel = QFrame()
            center_panel.setObjectName("PanelFrame")
            c_layout = QVBoxLayout(center_panel)
            c_layout.setContentsMargins(4, 4, 4, 4)
            c_layout.setSpacing(3)
            self.preview_canvas = PreviewCanvasWidget(self.controller, self, self)
            c_layout.addWidget(self.preview_canvas, 1)

            transport_row = QHBoxLayout()
            transport_row.setSpacing(4)
            self.btn_play = QPushButton()
            self.btn_play.setObjectName("IconButton")
            self.btn_play.clicked.connect(self._toggle_playback)
            self.btn_stop = QPushButton()
            self.btn_stop.setObjectName("IconButton")
            self.btn_stop.clicked.connect(self._stop_playback)
            self.btn_snapshot = QPushButton()
            self.btn_snapshot.clicked.connect(self._on_snapshot)
            self.lbl_timecode = QLabel("00:00:00:00 / 00:00:05:00")
            self.lbl_timecode.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

            self.cmb_aspect = QComboBox()
            self.cmb_aspect.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            for ar in ASPECT_RATIOS:
                self.cmb_aspect.addItem(ar)
            self.cmb_aspect.currentTextChanged.connect(self._on_aspect_changed)

            self.cmb_prev_quality = QComboBox()
            self.cmb_prev_quality.addItems(["100%", "50%", "25%"])
            self.cmb_prev_quality.setCurrentIndex(1)
            self.cmb_prev_quality.currentIndexChanged.connect(self._on_preview_quality_changed)

            transport_row.addWidget(self.btn_play)
            transport_row.addWidget(self.btn_stop)
            transport_row.addWidget(self.lbl_timecode)
            transport_row.addStretch(1)
            transport_row.addWidget(self.btn_snapshot)
            transport_row.addWidget(self.cmb_aspect)
            transport_row.addWidget(self.cmb_prev_quality)
            c_layout.addLayout(transport_row)
            upper_hsplit.addWidget(center_panel)

            self.inspector_tabs = InspectorPanel(self)
            upper_hsplit.addWidget(self.inspector_tabs)
            upper_hsplit.setSizes([340, 640, 400])
            upper_hsplit.setStretchFactor(0, 0)
            upper_hsplit.setStretchFactor(1, 1)
            upper_hsplit.setStretchFactor(2, 0)
            upper_hsplit.setChildrenCollapsible(False)
            main_vsplit.setChildrenCollapsible(False)
            main_vsplit.addWidget(upper_hsplit)

            timeline_container = QFrame()
            timeline_container.setObjectName("PanelFrame")
            tl_layout = QVBoxLayout(timeline_container)
            tl_layout.setContentsMargins(4, 3, 4, 3)
            tl_layout.setSpacing(3)

            tl_bar = QHBoxLayout()
            tl_bar.setSpacing(3)
            self.btn_split = QPushButton()
            self.btn_split.clicked.connect(self._on_split_clip)
            self.btn_del_clip = QPushButton()
            self.btn_del_clip.clicked.connect(self._on_delete_clip)
            self.btn_undo = QPushButton()
            self.btn_undo.clicked.connect(self._on_undo)
            self.btn_redo = QPushButton()
            self.btn_redo.clicked.connect(self._on_redo)
            self.btn_marker = QPushButton()
            self.btn_marker.clicked.connect(self._on_add_marker)
            self.chk_snap = QCheckBox()
            self.chk_snap.setChecked(True)
            self.chk_snap.toggled.connect(lambda v: setattr(self.controller.project, "snapping_enabled", v))
            self.btn_magnet = QPushButton()
            self.btn_magnet.clicked.connect(lambda: self.close_track_gaps(None))
            self.lbl_tracks = QLabel()
            self.lbl_tracks.setObjectName("HintLabel")
            self.btn_add_vtrack = QPushButton()
            self.btn_add_vtrack.clicked.connect(lambda: self._on_add_track("video"))
            self.btn_add_stracks = QPushButton()
            self.btn_add_stracks.clicked.connect(lambda: self._on_add_track("sticker"))
            self.btn_add_ttrack = QPushButton()
            self.btn_add_ttrack.clicked.connect(lambda: self._on_add_track("text"))
            self.btn_add_atrack = QPushButton()
            self.btn_add_atrack.clicked.connect(lambda: self._on_add_track("audio"))
            self.btn_fit = QPushButton()
            self.btn_fit.clicked.connect(lambda: self.timeline_widget.fit_to_view())

            self.sld_zoom = QSlider(Qt.Orientation.Horizontal)
            self.sld_zoom.setRange(4, 300)
            self.sld_zoom.setValue(65)
            self.sld_zoom.setFixedWidth(110)

            for w in (self.btn_split, self.btn_del_clip, self.btn_undo, self.btn_redo, self.btn_marker, self.chk_snap, self.btn_magnet):
                tl_bar.addWidget(w)
            tl_bar.addSpacing(8)
            tl_bar.addWidget(self.lbl_tracks)
            for w in (self.btn_add_vtrack, self.btn_add_stracks, self.btn_add_ttrack, self.btn_add_atrack):
                tl_bar.addWidget(w)
            tl_bar.addStretch(1)
            tl_bar.addWidget(self.btn_fit)
            tl_bar.addWidget(self.sld_zoom)
            tl_layout.addLayout(tl_bar)

            self.timeline_widget = MultiTrackTimelineWidget(self.controller, self, self)
            self.sld_zoom.valueChanged.connect(lambda v: self.timeline_widget.set_zoom(float(v)))
            self.timeline_widget.playhead_changed.connect(self._on_playhead_changed)
            self.timeline_widget.clip_selected.connect(self._on_clip_selected)
            self.preview_canvas.clip_selected.connect(self._on_clip_selected)
            self.timeline_widget.clip_edit_requested.connect(lambda cid: self.open_inspector_for(cid, focus_text=True))
            self.preview_canvas.edit_requested.connect(lambda cid: self.open_inspector_for(cid, focus_text=True))
            self.preview_canvas.clip_moved.connect(lambda *_: self.inspector_tabs.load_clip())
            self.preview_canvas.clip_changed.connect(lambda: (self.inspector_tabs.load_clip(), self.timeline_widget.update()))
            self.timeline_widget.zoom_changed.connect(lambda v: (self.sld_zoom.blockSignals(True), self.sld_zoom.setValue(int(v)), self.sld_zoom.blockSignals(False)))
            self.timeline_widget.timeline_modified.connect(self.preview_canvas.refresh_frame)
            tl_layout.addWidget(self.timeline_widget, 1)

            main_vsplit.addWidget(timeline_container)
            main_vsplit.setSizes([480, 300])
            main_vsplit.setStretchFactor(0, 1)
            main_vsplit.setStretchFactor(1, 0)
            root_layout.addWidget(main_vsplit, 1)

            status_row = QHBoxLayout()
            status_row.setContentsMargins(4, 0, 4, 0)
            self.lbl_status = QLabel()
            self.lbl_lic_badge = QLabel()
            self.progress_bar = QProgressBar()
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setVisible(False)
            self.btn_cancel_task = QPushButton()
            self.btn_cancel_task.setObjectName("DangerButton")
            self.btn_cancel_task.setVisible(False)
            self.btn_cancel_task.clicked.connect(self._cancel_running_task)

            status_row.addWidget(self.lbl_status)
            status_row.addStretch(1)
            status_row.addWidget(self.progress_bar)
            status_row.addWidget(self.btn_cancel_task)
            status_row.addWidget(self.lbl_lic_badge)
            root_layout.addLayout(status_row)

            QShortcut(QKeySequence("F1"), self, activated=self._open_guide)
            QShortcut(QKeySequence("Ctrl+H"), self, activated=self.show_home)
            QShortcut(QKeySequence("Space"), central, activated=self._toggle_playback)
            QShortcut(QKeySequence("Ctrl+B"), central, activated=self._on_split_clip)
            QShortcut(QKeySequence("Delete"), central, activated=self.delete_selected)
            QShortcut(QKeySequence("Shift+Delete"), central, activated=self.ripple_delete_selected)
            QShortcut(QKeySequence("Ctrl+Z"), central, activated=self._on_undo)
            QShortcut(QKeySequence("Ctrl+Y"), central, activated=self._on_redo)
            QShortcut(QKeySequence("Ctrl+C"), central, activated=self.copy_selected)
            QShortcut(QKeySequence("Ctrl+X"), central, activated=self.cut_selected)
            QShortcut(QKeySequence("Ctrl+V"), central, activated=lambda: self.paste_clipboard(None, self.controller.project.playhead_sec))
            QShortcut(QKeySequence("Ctrl+D"), central, activated=self.duplicate_selected)
            QShortcut(QKeySequence("Ctrl+A"), central, activated=self.select_all)
            QShortcut(QKeySequence("M"), central, activated=self._on_add_marker)
            QShortcut(QKeySequence("Return"), central, activated=lambda: self.controller.selected_clip_id and self.open_inspector_for(self.controller.selected_clip_id, focus_text=True))
            QShortcut(QKeySequence("Left"), central, activated=lambda: self._step_playhead(-1.0 / self.controller.project.fps))
            QShortcut(QKeySequence("Right"), central, activated=lambda: self._step_playhead(1.0 / self.controller.project.fps))
            QShortcut(QKeySequence("Shift+Left"), central, activated=lambda: self._step_playhead(-1.0))
            QShortcut(QKeySequence("Shift+Right"), central, activated=lambda: self._step_playhead(1.0))
            QShortcut(QKeySequence("Home"), central, activated=lambda: self._step_playhead(-1e9))
            QShortcut(QKeySequence("End"), central, activated=lambda: self._step_playhead(1e9))
            QShortcut(QKeySequence("Ctrl+S"), central, activated=lambda: self._on_save_project())
            QShortcut(QKeySequence("Ctrl+Shift+S"), central, activated=lambda: self._on_save_project(save_as=True))
            QShortcut(QKeySequence("Ctrl+O"), central, activated=self._on_open_project)
            QShortcut(QKeySequence("Ctrl+N"), central, activated=self._on_new_project)

            self._editor_built = True
        def _build_browser_tabs(self) -> None:
            pass  # BrowserPanel is created in _build_ui

        def _build_inspector_tabs(self) -> None:
            pass  # InspectorPanel is created in _build_ui

        # ---- shared refresh helpers used by the panels ----
        def register_background_worker(self, worker: Any) -> Any:
            """Register panel-owned QThreads so application shutdown can cancel and join them."""
            return _track_qt_worker(worker)

        def refresh_preview_only(self) -> None:
            self.timeline_widget.update()
            self.preview_canvas.refresh_frame()

        def refresh_all(self, refresh_media: bool = True, refresh_audio: bool = True) -> None:
            if not self._editor_built:
                return
            if self.preview_audio is not None:
                self.preview_audio.project_changed()
            # One cache invalidation + one preview request. Media/audio browsers are independent
            # views and can be skipped for operations (such as text templates) that do not alter them.
            self.timeline_widget.invalidate()
            if refresh_media:
                self.browser_tabs.refresh_media()
            if refresh_audio:
                self.browser_tabs.refresh_audio()
            self.inspector_tabs.load_clip()
            self.cmb_aspect.blockSignals(True)
            self.cmb_aspect.setCurrentText(self.controller.project.aspect_ratio)
            self.cmb_aspect.blockSignals(False)
            self._on_playhead_changed(self.controller.project.playhead_sec)

        # ---- background media jobs -----------------------------------------------
        def generate_proxy_for_clip(self, clip_id: str) -> None:
            if not self._editor_built or clip_id in self._proxy_workers:
                return
            found = self.controller.project.find_clip(clip_id)
            if not found:
                return
            _track, clip = found
            if clip.clip_type != "video" or not Path(clip.source_path).is_file():
                return
            ffmpeg = self.controller.ffmpeg_path()
            if not ffmpeg:
                self.lbl_status.setText("FFmpeg is required to generate a proxy")
                return
            out_dir = get_app_data_dir(self.controller.custom_data_dir) / "proxies"
            worker = ProxyWorkerThread(self.controller.project, clip_id, out_dir, ffmpeg)
            worker.finished_result.connect(self._on_proxy_finished)
            worker.finished.connect(lambda cid=clip_id: self._release_proxy_worker(cid))
            self._proxy_workers[clip_id] = worker
            _track_qt_worker(worker)
            self.lbl_status.setText("Generating proxy in background…")
            worker.start()

        def _on_proxy_finished(self, clip_id: str, proxy_path: str, error: str) -> None:
            if self._closing:
                return
            found = self.controller.project.find_clip(clip_id)
            if proxy_path and found:
                found[1].proxy_path = proxy_path
                self.lbl_status.setText("Proxy ready — preview accelerated; export uses the original media")
                self.preview_canvas.refresh_frame()
            else:
                self.lbl_status.setText("Proxy generation failed" + (f": {error[-180:]}" if error else ""))

        def _release_proxy_worker(self, clip_id: str) -> None:
            worker = self._proxy_workers.pop(clip_id, None)
            if worker is not None:
                worker.deleteLater()

        def prepare_stabilization(self, clip_id: str) -> None:
            if not self._editor_built or clip_id in self._stabilization_workers:
                return
            found = self.controller.project.find_clip(clip_id)
            if not found:
                return
            _track, clip = found
            if not clip.source_path or not Path(clip.source_path).is_file():
                self.lbl_status.setText("Cannot stabilize: source media is missing")
                return
            from video_studio_stabilization import is_stabilization_ready, stabilization_cache_path

            cache_dir = get_app_data_dir(self.controller.custom_data_dir) / "stabilization"
            self.controller.project.stabilization_cache_dir = cache_dir
            cache_path = stabilization_cache_path(clip.source_path, cache_dir)
            if is_stabilization_ready(clip.source_path, cache_dir):
                self.lbl_status.setText("Stabilization cache ready")
                self.preview_canvas.refresh_frame()
                return
            worker = StabilizationWorkerThread(clip_id, clip.source_path, cache_path)
            worker.progress_changed.connect(self._on_stabilization_progress)
            worker.finished_result.connect(self._on_stabilization_finished)
            worker.finished.connect(lambda cid=clip_id: self._release_stabilization_worker(cid))
            self._stabilization_workers[clip_id] = worker
            _track_qt_worker(worker)
            self.lbl_status.setText("Analyzing camera movement for stabilization…")
            worker.start()

        def _on_stabilization_progress(self, clip_id: str, value: int) -> None:
            if self._closing or not hasattr(self, "lbl_status"):
                return
            self.lbl_status.setText(f"Stabilizing clip… {value}%")

        def _on_stabilization_finished(self, clip_id: str, ok: bool, detail: str) -> None:
            if self._closing:
                return
            found = self.controller.project.find_clip(clip_id)
            if ok and found and found[1].stabilize:
                self.lbl_status.setText("Video stabilization ready")
                self.preview_canvas.refresh_frame()
                self.timeline_widget.update()
            elif not ok and found and found[1].stabilize:
                self.lbl_status.setText("Stabilization analysis failed" + (f": {detail[-150:]}" if detail else ""))

        def _release_stabilization_worker(self, clip_id: str) -> None:
            worker = self._stabilization_workers.pop(clip_id, None)
            if worker is not None:
                worker.deleteLater()

        def cancel_stabilization(self, clip_id: str) -> None:
            worker = self._stabilization_workers.get(clip_id)
            if worker is not None and worker.isRunning():
                worker.requestInterruption()

        def handle_dropped_paths(self, paths: List[str]) -> None:
            lang = self.controller.lang
            if paths and not self._confirm_drop_recovery():
                return
            added, rejected = 0, []
            for p in paths:
                pp = Path(p)
                if pp.is_dir() or pp.suffix.lower() not in MEDIA_EXTS or not pp.exists():
                    rejected.append(pp.name or str(p))
                    continue
                try:
                    if self.controller.open_cli_file(p):
                        added += 1
                    else:
                        rejected.append(pp.name)
                except Exception:
                    rejected.append(pp.name)
            if added:
                self.show_editor()
                self.lbl_status.setText(tr("status_dropped", lang))
                self.refresh_all()
            if rejected:
                shown = "\n".join(rejected[:8]) + ("\n..." if len(rejected) > 8 else "")
                QMessageBox.warning(self, "Video Studio Pro", tr("drop_invalid_msg", lang, files=shown))

        def dragEnterEvent(self, event: Any) -> None:
            if event.mimeData().hasUrls() or event.mimeData().hasFormat(STICKER_MIME):
                event.acceptProposedAction()

        def dropEvent(self, event: Any) -> None:
            md = event.mimeData()
            if md.hasFormat(STICKER_MIME):
                try:
                    meta = json.loads(bytes(md.data(STICKER_MIME)).decode("utf-8"))
                except Exception:
                    meta = {}
                self.handle_timeline_drop([u.toLocalFile() for u in md.urls() if u.isLocalFile()], self.controller.project.playhead_sec, None, meta)
                event.acceptProposedAction()
                return
            self.handle_dropped_paths([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

        def apply_language_and_theme(self) -> None:
            lang = self.controller.lang
            direction = Qt.LayoutDirection.RightToLeft if lang == "ar" else Qt.LayoutDirection.LeftToRight
            app = QApplication.instance()
            if app is not None:
                app.setLayoutDirection(direction)
                self._palette = apply_theme_to_app(
                    app, mode=self.controller.settings.data.get("theme", "dark"),
                    accent_key=self.controller.settings.data.get("accent", "cyan"),
                )
            self.setLayoutDirection(direction)
            self.setWindowTitle(tr("app_title", lang))
            self._retranslate_main_menu()
            self.home.apply_palette(self._palette)
            self.home.retranslate()
            if not self._editor_built:
                return
            self.timeline_widget.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.lbl_timecode.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.btn_home.setText(tr("btn_home", lang))
            self.btn_home.setToolTip(tr("btn_home_tip", lang))
            self.btn_new.setText(tr("new_project", lang))
            self.btn_open.setText(tr("open_project", lang))
            self.btn_save.setText(tr("save_project", lang))
            self.btn_import.setText(tr("import_media", lang))
            self.btn_menu.setText(tr("btn_menu", lang))
            self.btn_menu.setToolTip(tr("btn_menu_tip", lang))
            self.btn_export.setText(tr("btn_export", lang))
            self.browser_tabs.retranslate()
            self.inspector_tabs.retranslate()
            self._update_play_button()
            self.btn_stop.setText("⏹")
            self.btn_stop.setToolTip(tr("btn_stop", lang))
            self.btn_snapshot.setText(tr("btn_snapshot", lang))
            self.btn_snapshot.setToolTip(tr("snapshot_tip", lang))
            for btn, short, full in ((self.btn_split, "tb_split", "tool_split"), (self.btn_del_clip, "tb_delete", "tool_delete"),
                                     (self.btn_undo, "tb_undo", "tool_undo"), (self.btn_redo, "tb_redo", "tool_redo"),
                                     (self.btn_marker, "tb_marker", "tool_marker"), (self.btn_magnet, "tb_magnet", "tb_magnet_tip"),
                                     (self.btn_fit, "tb_fit", "tb_fit_tip"), (self.btn_add_vtrack, "tb_add_video", "tool_add_vtrack"),
                                     (self.btn_add_stracks, "tb_add_sticker", "tool_add_stickertrack"), (self.btn_add_ttrack, "tb_add_text", "tool_add_ttrack"),
                                     (self.btn_add_atrack, "tb_add_audio", "tool_add_atrack")):
                btn.setText(tr(short, lang))
                btn.setToolTip(tr(full, lang))
            self.chk_snap.setText(tr("tb_snap", lang))
            self.chk_snap.setToolTip(tr("tool_snap", lang))
            self.lbl_tracks.setText(tr("tb_tracks_label", lang))
            self.lbl_status.setText(tr("status_ready", lang))
            self.btn_cancel_task.setText(tr("btn_cancel_task", lang))
            self._refresh_license_badge()
            self.preview_canvas.refresh_frame()
            self.timeline_widget.invalidate()

        # ---- main menu (theme / accent / language / help) -------------------------------
        def _build_main_menu(self) -> QMenu:
            menu = QMenu(self)
            self.menu_theme = menu.addMenu("")
            self._theme_actions: Dict[str, QAction] = {}
            theme_group = QActionGroup(self)
            theme_group.setExclusive(True)
            for mode in ("dark", "light", "system"):
                act = QAction(self)
                act.setCheckable(True)
                theme_group.addAction(act)
                self.menu_theme.addAction(act)
                act.triggered.connect(lambda _checked=False, m=mode: self._set_theme(m))
                self._theme_actions[mode] = act
            self.menu_accent = menu.addMenu("")
            self._accent_actions: Dict[str, QAction] = {}
            accent_group = QActionGroup(self)
            accent_group.setExclusive(True)
            for key, meta in ACCENT_COLORS.items():
                act = QAction(self)
                act.setCheckable(True)
                swatch = QPixmap(14, 14)
                swatch.fill(QColor(meta["primary"]))
                act.setIcon(QIcon(swatch))
                accent_group.addAction(act)
                self.menu_accent.addAction(act)
                act.triggered.connect(lambda _checked=False, k=key: self._set_accent(k))
                self._accent_actions[key] = act
            self.act_lang = menu.addAction("")
            self.act_lang.triggered.connect(lambda _checked=False: self._on_toggle_language())
            menu.addSeparator()
            self.act_audio_tpl = menu.addAction("")
            self.act_audio_tpl.triggered.connect(lambda _checked=False: self._open_audio_templates())
            self.act_subtitles = menu.addAction("")
            self.act_subtitles.triggered.connect(lambda _checked=False: self._open_subtitles())
            self.act_templates = menu.addAction("")
            self.act_templates.triggered.connect(lambda _checked=False: self._open_templates())
            self.act_guide = menu.addAction("")
            self.act_guide.triggered.connect(lambda _checked=False: self._open_guide())
            self.act_license = menu.addAction("")
            self.act_license.triggered.connect(lambda _checked=False: self._open_license_dialog())
            self.act_store = menu.addAction("")
            self.act_store.triggered.connect(lambda _checked=False: self._open_store())
            self.act_about = menu.addAction("")
            self.act_about.triggered.connect(lambda _checked=False: self._open_about())
            return menu

        def _retranslate_main_menu(self) -> None:
            lang = self.controller.lang
            self.menu_theme.setTitle(tr("menu_theme", lang))
            self.menu_accent.setTitle(tr("menu_accent", lang))
            cur_theme = self.controller.settings.data.get("theme", "dark")
            for mode, key in (("dark", "theme_dark"), ("light", "theme_light"), ("system", "theme_system")):
                self._theme_actions[mode].setText(tr(key, lang))
                self._theme_actions[mode].setChecked(mode == cur_theme)
            cur_accent = self.controller.settings.data.get("accent", "cyan")
            for key, act in self._accent_actions.items():
                act.setText(tr(ACCENT_COLORS[key]["name_key"], lang))
                act.setChecked(key == cur_accent)
            self.act_lang.setText(f"{tr('menu_language', lang)}:  {tr('lang_toggle', lang)}")
            self.act_audio_tpl.setText(tr("btn_audio_templates", lang))
            self.act_subtitles.setText(tr("btn_subtitles", lang))
            self.act_templates.setText(tr("btn_templates", lang))
            self.act_guide.setText(tr("btn_guide", lang))
            self.act_license.setText(tr("btn_license", lang))
            self.act_store.setText(tr("btn_more_apps", lang))
            self.act_about.setText(tr("btn_about", lang))

        def _set_theme(self, mode: str) -> None:
            self.controller.set_theme_and_accent(mode, str(self.controller.settings.data.get("accent", "cyan")))
            self.apply_language_and_theme()

        def _set_accent(self, key: str) -> None:
            self.controller.set_theme_and_accent(str(self.controller.settings.data.get("theme", "dark")), key)
            self.apply_language_and_theme()

        def open_audio_curve(self, clip_id: str = "") -> None:
            clip = None
            target = clip_id or self.controller.selected_clip_id or ""
            for track in self.controller.project.tracks:
                for candidate in track.clips:
                    if candidate.id == target:
                        clip = candidate
                        break
            if clip is None:
                return
            if AudioCurveDialog(self.controller, clip, self).exec() == QDialog.DialogCode.Accepted:
                self.refresh_all()

        def _open_audio_templates(self) -> None:
            AudioTemplatesDialog(self.controller, self).exec()
            self.refresh_all()

        def _open_subtitles(self) -> None:
            if not entitlements.allowed("subtitles"):
                locks.explain(self, "subtitles", self.controller.lang)
                return
            dialog = SubtitlesDialog(self.controller, self)
            dialog.exec()
            self.refresh_all()

        def _open_templates(self) -> None:
            dialog = TemplatesDialog(self.controller, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                # A text-only template does not change the media bin or audio browser.
                self.refresh_all(refresh_media=False, refresh_audio=False)

        def _open_guide(self) -> None:
            GuideDialog(self.controller, self).exec()

        def _open_store(self) -> None:
            StoreDialog(self.controller, self).exec()

        def _open_about(self) -> None:
            AboutDialog(self.controller, self).exec()

        def _open_update_url(self, url: str) -> None:
            if url.lower().startswith("https://"):
                webbrowser.open(url)

        # ---- Home <-> Editor navigation ---------------------------------------------------
        def show_home(self) -> None:
            if self._editor_built and self._play_timer.isActive():
                self._toggle_playback()  # pause (keeps the playhead) before leaving the editor
            self._pending_recovery = self._pending_recovery and self.controller.autosave_path().exists()
            self.home.set_recovery(self._pending_recovery)
            self.home.set_session(self.controller.project.name if self._session_started else None)
            self.home.refresh()
            self._stack.setCurrentWidget(self.home)

        def show_editor(self) -> None:
            self._build_editor_ui()
            self._session_started = True
            self._stack.setCurrentWidget(self.editor_page)
            # refresh_all already invalidates the timeline and refreshes the preview at the
            # current playhead. Re-rendering both immediately afterwards duplicated expensive work.
            self.refresh_all()

        def _confirm_drop_recovery(self) -> bool:
            """Starting something else would overwrite the crash-recovery copy: ask first. True = OK to go on."""
            if not self._pending_recovery:
                return True
            ans = QMessageBox.question(self, "Video Studio Pro", tr("home_recovery_overwrite", self.controller.lang))
            if ans != QMessageBox.StandardButton.Yes:
                return False
            self._pending_recovery = False
            self.home.set_recovery(False)
            return True

        def _home_new(self, aspect: str) -> None:
            if not self._confirm_drop_recovery() or not self._confirm_discard_changes():
                return
            # show_editor performs the one required refresh after the project is replaced.
            self._new_project(aspect if aspect in ASPECT_RATIOS else "16:9", refresh=False)
            self.show_editor()

        def _home_open_dialog(self) -> None:
            if not self._confirm_drop_recovery():
                return
            if self._on_open_project():
                self.show_editor()

        def _home_import(self) -> None:
            if not self._confirm_drop_recovery():
                return
            if self._on_import_media():
                self.show_editor()

        def _open_recent(self, path: str) -> None:
            if not self._confirm_drop_recovery() or not self._confirm_discard_changes():
                return
            try:
                self.controller.open_project_file(path)
            except Exception as exc:  # corrupt / missing file: tell the user, drop it from the list, stay on Home
                QMessageBox.warning(self, "Video Studio Pro", tr("home_open_failed", self.controller.lang, err=str(exc)))
                self.controller.recents.remove(path)
                self.home.refresh()
                return
            self.controller.mark_saved()
            self.refresh_all()
            self.show_editor()

        def _on_recover(self) -> None:
            if self.controller.recover_project():
                self.controller.current_project_path = ""
                self._pending_recovery = False
                self.refresh_all()
                self.show_editor()
            else:
                self._pending_recovery = False
                self.home.set_recovery(False)

        def _on_discard_recovery(self) -> None:
            try:
                self.controller.autosave_path().unlink(missing_ok=True)
            except Exception:
                pass
            self._pending_recovery = False
            self.home.set_recovery(False)

        def _refresh_license_badge(self) -> None:
            if not self._editor_built:
                return
            lang = self.controller.lang
            if self.controller.license_mgr.is_activated():
                self.lbl_lic_badge.setText(f"★ {tr('pro_status_badge', lang)}")
            else:
                self.lbl_lic_badge.setText(tr("free_plan_badge", lang))

        def _on_toggle_language(self) -> None:
            self.controller.toggle_language()
            self.apply_language_and_theme()

        def _on_aspect_changed(self, ratio_str: str) -> None:
            if ratio_str in ASPECT_RATIOS:
                self.controller.project.aspect_ratio = ratio_str
                self.preview_canvas.refresh_frame()

        def _on_preview_quality_changed(self, idx: int) -> None:
            scales = [1.0, 0.5, 0.25]
            self.controller.preview_quality_scale = scales[idx] if 0 <= idx < len(scales) else 0.5
            self.preview_canvas.refresh_frame()

        def _on_audio_status(self, status: str) -> None:
            lang = self.controller.lang
            key = {"preparing": "audio_preparing", "unavailable": "audio_unavailable_hint", "none": "status_ready", "ready": "status_ready"}.get(status, "status_ready")
            if status == "unavailable":
                if self.controller.ffmpeg_path() is not None or self._audio_hint_shown:
                    return  # multimedia backend problem or hint already shown once per session
                self._audio_hint_shown = True
            self.lbl_status.setText(tr(key, lang))

        _audio_hint_shown = False

        def _update_play_button(self) -> None:
            lang = self.controller.lang
            playing = self._play_timer.isActive()
            self.btn_play.setText("⏸" if playing else "▶")
            self.btn_play.setToolTip(tr("btn_pause" if playing else "btn_play", lang))

        def _toggle_playback(self) -> None:
            if self._play_timer.isActive():
                self._play_timer.stop()
                if self.preview_audio is not None:
                    self.preview_audio.pause()
            else:
                self._play_start_sec = self.controller.project.playhead_sec
                self._play_t0 = time.perf_counter()
                self._play_timer.start()
                if self.preview_audio is not None:
                    self.preview_audio.play(self.controller.project.playhead_sec)
            self._update_play_button()

        _play_start_sec = 0.0
        _play_t0 = 0.0

        def _stop_playback(self) -> None:
            self._play_timer.stop()
            if self.preview_audio is not None:
                self.preview_audio.pause()
            self.controller.project.playhead_sec = 0.0
            self._update_play_button()
            self._on_playhead_changed(0.0)
            self.timeline_widget.update()

        def _on_playback_tick(self) -> None:
            """Playhead follows the wall clock, so playback speed is correct even when the machine cannot keep up
            (frames are skipped instead of the video running slow)."""
            p = self.controller.project
            elapsed = time.perf_counter() - self._play_t0
            p.playhead_sec = round(round((self._play_start_sec + elapsed) * p.fps) / p.fps, 3)
            if p.playhead_sec >= p.total_duration():
                p.playhead_sec = 0.0
                self._play_timer.stop()
                if self.preview_audio is not None:
                    self.preview_audio.pause()
                self._update_play_button()
            self._ticking = True
            try:
                self._on_playhead_changed(p.playhead_sec)
            finally:
                self._ticking = False
            self._tick_count += 1
            if self.preview_audio is not None and self._tick_count % 30 == 0 and self._play_timer.isActive():
                self.preview_audio.resync(p.playhead_sec)
            self.timeline_widget.ensure_visible(p.playhead_sec)
            self.timeline_widget.update()

        def _on_playhead_changed(self, sec: float) -> None:
            if not self._ticking and self._play_timer.isActive():
                self._play_start_sec, self._play_t0 = sec, time.perf_counter()  # user seeked while playing: continue from there
                if self.preview_audio is not None:
                    self.preview_audio.seek(sec)
            tc_cur = format_timecode_ltr(sec, self.controller.project.fps)
            tc_tot = format_timecode_ltr(self.controller.project.total_duration(), self.controller.project.fps)
            self.lbl_timecode.setText(f"{tc_cur} / {tc_tot}")
            self.preview_canvas.refresh_frame()

        def _on_snapshot(self) -> None:
            """Save the frame under the playhead as a full-resolution PNG next to the project (or in Pictures)."""
            import cv2

            lang = self.controller.lang
            proj = self.controller.project
            base = Path(self.controller.current_project_path).parent if self.controller.current_project_path else Path.home()
            default = str(base / f"frame_{proj.playhead_sec:.2f}s.png")
            path, _ = QFileDialog.getSaveFileName(self, tr("btn_snapshot", lang), default, "PNG (*.png)")
            if not path:
                return
            if not path.lower().endswith(".png"):
                path += ".png"
            try:
                w, h = proj.canvas_size
                frame = proj.render_composite_frame(proj.playhead_sec, preview_scale=1.0)
                ok, buf = cv2.imencode(".png", frame)
                if not ok:
                    raise ValueError("encode")
                Path(path).write_bytes(buf.tobytes())  # imwrite fails on non-ASCII Windows paths; this does not
            except Exception:
                QMessageBox.warning(self, "Video Studio Pro", tr("snapshot_failed", lang))
                return
            self.lbl_status.setText(tr("snapshot_saved", lang, path=path).replace("\n", " "))

        def close_track_gaps(self, track_id: Optional[str]) -> None:
            c = self.controller
            tid = track_id or self.timeline_widget.selected_track_id
            if not tid and c.selected_clip_id:
                found = c.project.find_clip(c.selected_clip_id)
                tid = found[0].id if found else ""
            if tid and c.project.close_gaps(tid):
                self.refresh_all()

        def handle_timeline_drop(self, paths: List[str], at: float, track_id: Optional[str], meta: Optional[Dict[str, Any]]) -> None:
            """Files / stickers dropped on the timeline or preview. Stickers (internal drag, GIFs, or PNG/WebP dropped on a
            sticker track) go to a sticker track at the drop time; other media is placed where it was dropped."""
            c = self.controller
            if not self._confirm_drop_recovery():
                return
            trk = c.project.find_track(track_id) if track_id else None
            on_sticker_lane = trk is not None and trk.track_type == "sticker"
            added = False
            cursor = at
            for p in paths:
                ext = Path(p).suffix.lower()
                try:
                    if meta is not None or ext == ".gif" or (ext in (".png", ".webp") and on_sticker_lane):
                        use = p
                        if meta is None or not meta.get("sticker_id"):
                            if Path(p).parent != c.my_stickers_dir():
                                imported = c.import_stickers([p])  # keep external stickers in "my stickers" too
                                use = imported[0] if imported else p
                        placed = c.add_sticker_to_timeline(
                            use, at=at, track_id=track_id,
                            meta=(meta or None) if meta and meta.get("sticker_id") else None)
                        if not placed:
                            # A drop that a gate refuses must say so: silence reads as a broken drag.
                            key = "sticker_library" if (meta and meta.get("sticker_id")) else "sticker_own_image"
                            locks.explain(self, key, c.lang)
                        added |= placed
                    elif ext in (".srt", ".hvsp"):
                        added |= c.open_cli_file(p)
                    elif Path(p).suffix.lower() in MEDIA_EXTS:
                        added |= c.add_media_to_timeline(p, at=cursor)
                        found = c.get_selected_clip()
                        if found is not None:
                            cursor = found.timeline_end
                except Exception:
                    continue
            if added:
                self.refresh_all()
                found = c.project.find_clip(c.selected_clip_id)
                if found is not None:
                    self.timeline_widget.ensure_track_visible(found[0].id)
                self.show_editor()

        # ------------------------------------------------------------------
        # Selection / clipboard / quick actions (shared by buttons, shortcuts and context menus)
        # ------------------------------------------------------------------
        def _on_clip_selected(self, cid: str) -> None:
            self.inspector_tabs.show_for_clip(cid) if cid else self.inspector_tabs.load_clip()
            self.browser_tabs.refresh_audio()
            self.timeline_widget.update()
            self.preview_canvas.update()

        def open_inspector_for(self, clip_id: str, focus_text: bool = False) -> None:
            self.controller.select_clip(clip_id)
            self.inspector_tabs.show_for_clip(clip_id, focus_text=focus_text)
            self.timeline_widget.update()
            self.preview_canvas.update()

        def _step_playhead(self, delta: float) -> None:
            p = self.controller.project
            p.playhead_sec = round(max(0.0, min(p.total_duration(), p.playhead_sec + delta)), 3)
            self._on_playhead_changed(p.playhead_sec)
            self.timeline_widget.ensure_visible(p.playhead_sec)
            self.timeline_widget.update()

        def select_all(self) -> None:
            ids = [c.id for t in self.controller.project.tracks for c in t.clips]
            self.controller.selected_ids = ids
            self.controller.selected_clip_id = ids[-1] if ids else None
            self.refresh_all()

        def select_track_clips(self, track_id: str) -> None:
            trk = self.controller.project.find_track(track_id)
            if trk is not None:
                ids = [c.id for c in trk.clips]
                self.controller.selected_ids = ids
                self.controller.selected_clip_id = ids[-1] if ids else None
                self.refresh_all()

        def _selected_or_none(self) -> List[TimelineClip]:
            return self.controller.selected_clips()

        def split_at_playhead(self) -> None:
            c = self.controller
            targets = self._selected_or_none()
            with c.project.undo_group():
                for clip in targets:
                    c.project.split_clip_at(clip.id)
            self.refresh_all()

        def _on_split_clip(self) -> None:
            self.split_at_playhead()

        def trim_to_playhead(self, clip_id: str, side: str) -> None:
            p = self.controller.project
            p.push_undo_snapshot()
            p.trim_clip(clip_id, new_start=p.playhead_sec) if side == "start" else p.trim_clip(clip_id, new_end=p.playhead_sec)
            self.refresh_all()

        def copy_selected(self) -> None:
            import copy as _copy

            self.controller.clipboard = [_copy.deepcopy(cl) for cl in self._selected_or_none()]

        def cut_selected(self) -> None:
            self.copy_selected()
            self.delete_selected()

        def paste_clipboard(self, track_id: Optional[str], at: float) -> None:
            c = self.controller
            if not c.clipboard:
                return
            first = min(cl.timeline_start for cl in c.clipboard)
            new_ids: List[str] = []
            with c.project.undo_group():
                for cl in c.clipboard:
                    new = c.project.paste_clip(cl, track_id if len(c.clipboard) == 1 else None, at + (cl.timeline_start - first))
                    if new is not None:
                        new_ids.append(new.id)
            if new_ids:
                c.selected_ids = new_ids
                c.selected_clip_id = new_ids[-1]
            self.refresh_all()

        def duplicate_selected(self) -> None:
            c = self.controller
            new_ids: List[str] = []
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    d = c.project.duplicate_clip(clip.id)
                    if d is not None:
                        new_ids.append(d.id)
            if new_ids:
                c.selected_ids = new_ids
                c.selected_clip_id = new_ids[-1]
            self.refresh_all()

        def delete_selected(self) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    c.project.delete_clip(clip.id)
            c.select_clip(None)
            self.refresh_all()

        def ripple_delete_selected(self) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in sorted(self._selected_or_none(), key=lambda x: -x.timeline_start):
                    c.project.ripple_delete_clip(clip.id)
            c.select_clip(None)
            self.refresh_all()

        def _on_delete_clip(self) -> None:
            self.delete_selected()

        def set_speed_selected(self, speed: float) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    c.project.set_clip_speed(clip.id, speed)
            self.refresh_all()

        def toggle_clip_flag(self, attr: str) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    setattr(clip, attr, not getattr(clip, attr))
            self.refresh_all()

        def set_clip_value(self, attr: str, value: Any) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    setattr(clip, attr, value)
            self.refresh_all()

        def reset_transform_selected(self) -> None:
            c = self.controller
            with c.project.undo_group():
                for clip in self._selected_or_none():
                    clip.pos_x = clip.pos_y = clip.rotation = 0.0
                    clip.scale = clip.opacity = 100.0
            self.refresh_all()

        def freeze_selected(self) -> None:
            clip = self.controller.get_selected_clip()
            if clip is not None:
                self.controller.project.freeze_frame_at(clip.id)
                self.refresh_all()

        def detach_selected(self) -> None:
            clip = self.controller.get_selected_clip()
            if clip is not None:
                self.controller.project.detach_audio_from_clip(clip.id)
                self.refresh_all()

        def set_track_flag(self, track_id: str, flag: str, value: bool) -> None:
            self.controller.project.set_track_flag(track_id, flag, value)
            self.refresh_all()

        def add_marker_at(self, t: float) -> None:
            p = self.controller.project
            p.markers.append(TimelineMarker(time_sec=round(t, 3), label=f"M {len(p.markers) + 1}"))
            self.timeline_widget.update()

        def remove_marker(self, marker_id: str) -> None:
            p = self.controller.project
            p.markers = [m for m in p.markers if m.id != marker_id]
            self.timeline_widget.update()

        def clear_markers(self) -> None:
            self.controller.project.clear_markers()
            self.timeline_widget.update()

        def add_text_at(self, t: float) -> None:
            self.browser_tabs._add_text("default", start=t)

        def _on_undo(self) -> None:
            if self.controller.project.undo():
                self.refresh_all()

        def _on_redo(self) -> None:
            if self.controller.project.redo():
                self.refresh_all()

        def _on_add_marker(self) -> None:
            t = self.controller.project.playhead_sec
            self.add_marker_at(t)

        def _on_add_track(self, track_type: str) -> None:
            trk = self.controller.project.add_track(track_type)
            self.timeline_widget.selected_track_id = trk.id
            self.timeline_widget.invalidate()

        def _new_project(self, aspect: str = "16:9", refresh: bool = True) -> None:
            lang = self.controller.lang
            self.controller.project = VideoStudioProject(name=tr("new_project_default_name", lang), aspect_ratio=aspect)
            self.controller.project.stabilization_cache_dir = get_app_data_dir(self.controller.custom_data_dir) / "stabilization"
            self.controller.media_bin = []
            self.controller._seed_demo_timeline()
            self.controller.current_project_path = ""
            self.controller.mark_saved()
            if refresh:
                self.refresh_all()

        def _on_new_project(self) -> None:
            if not self._confirm_discard_changes():
                return
            self._new_project("16:9")

        def _on_open_project(self) -> bool:
            path, _ = QFileDialog.getOpenFileName(self, tr("open_project", self.controller.lang), "", "HMZ Project (*.hvsp)")
            if not path or not self._confirm_discard_changes():
                return False
            try:
                self.controller.open_project_file(path)
            except Exception as exc:
                QMessageBox.warning(self, "Video Studio Pro", tr("home_open_failed", self.controller.lang, err=str(exc)))
                self.controller.recents.remove(path)
                return False
            self.controller.mark_saved()
            self.refresh_all()
            return True

        def _on_save_project(self, save_as: bool = False) -> bool:
            """Ctrl+S saves straight to the project's file once it has one; Save As (or the first save) asks for a name."""
            path = self.controller.current_project_path
            if save_as or not path or not Path(path).parent.exists():
                last = path or str(self.controller.settings.data.get("last_project_path", "")) or "project.hvsp"
                path, _ = QFileDialog.getSaveFileName(self, tr("save_project", self.controller.lang), last, "HMZ Project (*.hvsp)")
                if not path:
                    return False
                if not path.lower().endswith(".hvsp"):
                    path += ".hvsp"
            try:
                self.controller.project.save_project_file(path)
            except OSError as exc:
                QMessageBox.warning(self, tr("save_failed_title", self.controller.lang), tr("save_failed_msg", self.controller.lang, err=str(exc)))
                return False
            self.controller.current_project_path = str(Path(path).resolve())
            self.controller.settings.data["last_project_path"] = self.controller.current_project_path
            self.controller.settings.save()
            self.controller.recents.record(self.controller.current_project_path, self.controller.project)
            self.controller.mark_saved()
            self.lbl_status.setText(tr("status_saved", self.controller.lang))
            return True

        def _confirm_discard_changes(self) -> bool:
            """True if it is OK to replace/close the current project (saved, or the user chose to discard)."""
            if not self.controller.is_dirty():
                return True
            lang = self.controller.lang
            box = QMessageBox(self)
            box.setWindowTitle("Video Studio Pro")
            box.setText(tr("unsaved_changes_msg", lang))
            b_save = box.addButton(tr("save_project", lang), QMessageBox.ButtonRole.AcceptRole)
            b_discard = box.addButton(tr("btn_discard", lang), QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(tr("ff_btn_cancel", lang), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is b_save:
                return self._on_save_project()
            return clicked is b_discard

        def _maybe_offer_recovery(self) -> None:
            if not self.controller.has_recovery():
                return
            lang = self.controller.lang
            ans = QMessageBox.question(self, "Video Studio Pro", tr("recover_msg", lang))
            if ans == QMessageBox.StandardButton.Yes and self.controller.recover_project():
                self.refresh_all()
            else:
                try:
                    self.controller.autosave_path().unlink(missing_ok=True)
                except Exception:
                    pass

        def _on_import_media(self) -> bool:
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                tr("import_media", self.controller.lang),
                "",
                "Media Files (*.mp4 *.mov *.mkv *.avi *.webm *.mp3 *.wav *.m4a *.aac *.ogg *.flac *.png *.jpg *.jpeg *.webp *.bmp *.gif *.srt)",
            )
            for p in paths:
                self.controller.open_cli_file(p)
            self.refresh_all()
            return bool(paths)

        def _on_export_clicked(self) -> None:
            lang = self.controller.lang
            if self.controller.integrity_status in ("mismatch", "bad_signature"):
                QMessageBox.warning(self, "Video Studio Pro", tr("lic_msg_integrity", lang))
                return
            # Do not silently export an unstabilized result while a selected clip
            # still has pending analysis. Kick off missing analyses and ask for retry.
            try:
                from video_studio_stabilization import is_stabilization_ready
                pending_stabilization = []
                for track in self.controller.project.tracks:
                    for clip in track.clips:
                        if clip.clip_type == "video" and clip.stabilize and clip.source_path and Path(clip.source_path).is_file():
                            cache_dir = self.controller.project.stabilization_cache_dir or (get_app_data_dir(self.controller.custom_data_dir) / "stabilization")
                            if not is_stabilization_ready(clip.source_path, cache_dir):
                                pending_stabilization.append(clip.id)
                if pending_stabilization:
                    for clip_id in pending_stabilization:
                        self.prepare_stabilization(clip_id)
                    QMessageBox.information(
                        self, "Video Studio Pro",
                        "يتم الآن تحليل اهتزاز المقاطع المحددة في الخلفية. أعد التصدير بعد ظهور رسالة اكتمال التثبيت.\n\n"
                        "Stabilization analysis is running in the background. Retry export when it completes.",
                    )
                    return
            except Exception as exc:
                write_crash_log(type(exc), exc, exc.__traceback__)
                QMessageBox.warning(self, "Video Studio Pro", "تعذر التحقق من حالة تثبيت الفيديو. راجع سجل الأخطاء.")
                return

            dlg = ExportDialog(self.controller, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            out_path = dlg.txt_path.text().strip()
            if not out_path:
                return
            # A remembered folder can be deleted, or live on a drive that is not connected. Falling
            # back to Videos and saying so beats an export that fails at the last step.
            folder_missing = ""
            try:
                folder_ok = Path(out_path).parent.is_dir()
            except OSError:
                folder_ok = False
            if not folder_ok:
                folder_missing = str(Path(out_path).parent)
                out_path = str(default_export_folder(self.controller.settings.data)
                               / (Path(out_path).name or "video_studio_export.mp4"))
            self._export_folder_fallback = folder_missing
            ext = Path(out_path).suffix.lower()
            res_label = dlg.cmb_res.currentText()
            if not entitlements.export_height_allowed(round(1080 * RESOLUTION_PRESETS.get(res_label, 1.0))):
                # Not a refusal: the work is not lost and the export still happens, at 1080p.
                QMessageBox.information(self, "Video Studio Pro", tr("free_export_downscaled", lang))
                res_label = "1080p (Full HD)"
            fps_val = int(dlg.cmb_fps.currentText())
            quality = str(dlg.cmb_quality.currentData() or "balanced")
            use_gpu = dlg.chk_gpu.isChecked()
            st = self.controller.settings.data
            st["export_quality"], st["export_use_gpu"] = quality, use_gpu
            try:
                st["export_dir"] = str(Path(out_path).parent)
            except OSError:
                pass
            self.controller.settings.save()

            ffmpeg = self.controller.ffmpeg_path()
            export_without_audio = False
            plan = export_audio_plan(ffmpeg, ext, project_has_audio(self.controller.project, None))
            if plan != "ok":
                fd = FfmpegDialog(self.controller, "audio_only" if plan == "refuse" else "export", self)
                fd.exec()
                if fd.action == "cancel":
                    return
                if fd.action == "installed":
                    ffmpeg = self.controller.ffmpeg_path()
                if plan == "refuse" and ffmpeg is None:
                    return
                # Either the user chose to export silently, or the install attempt left no runtime.
                # Both mean the file will have no sound, and the user is told that now - on screen
                # while it happens - rather than discovering it when the video plays.
                export_without_audio = ffmpeg is None
            self._export_without_audio = export_without_audio
            # The Qt that produced this export, in the log, at the moment the export starts.
            try:
                qtinfo.write_log(get_app_data_dir(self.controller.custom_data_dir), "export")
            except Exception:  # pragma: no cover
                pass
            self.progress_bar.setValue(0)
            self.progress_bar.setVisible(True)
            self.btn_cancel_task.setVisible(True)
            self.lbl_status.setText(tr("status_export_no_audio" if export_without_audio else "status_rendering", lang))
            self._export_worker = ExportWorkerThread(self.controller.project, out_path, res_label, fps_val, quality, use_gpu, ffmpeg)
            _track_qt_worker(self._export_worker)
            self._export_worker.progress_changed.connect(self.progress_bar.setValue)
            self._export_worker.progress_detail.connect(self._on_export_progress_detail)
            self._export_worker.prep_progress.connect(self._on_export_prep_progress)
            self._export_worker.export_finished.connect(self._on_export_finished)
            self._export_worker.start()

        def _on_export_prep_progress(self, done: int, total: int) -> None:
            """Say what the minute before encoding actually is, and how far into it we are."""
            if total <= 0:
                return
            self.lbl_status.setText(tr("export_preparing", self.controller.lang,
                                       done=done, total=total))

        def _on_export_progress_detail(self, rate: float, eta_seconds: int) -> None:
            """Show how fast the export is actually going, and how long is left."""
            lang = self.controller.lang
            minutes, seconds = divmod(max(0, int(eta_seconds)), 60)
            self.lbl_status.setText(tr("export_progress_detail", lang, fps=f"{rate:.1f}",
                                       eta=f"{minutes}:{seconds:02d}"))

        def _cancel_running_task(self) -> None:
            if self._export_worker is not None and self._export_worker.isRunning():
                self._export_worker.request_cancel()

        def _on_export_finished(self, ok: bool, path: str) -> None:
            lang = self.controller.lang
            self.progress_bar.setVisible(False)
            self.btn_cancel_task.setVisible(False)
            self.lbl_status.setText(tr("status_ready", lang))
            worker = self._export_worker
            info = dict(getattr(worker, "info", {}) or {})
            cancelled = bool(worker is not None and worker._cancelled)
            if ok:
                self._refresh_license_badge()
                msg = tr("export_success_msg", lang, path=path)
                audio_state = info.get("audio", "none")
                if getattr(self, "_export_without_audio", False):
                    audio_state = "skipped_no_ffmpeg"
                msg += "\n\n" + tr({"mixed": "export_audio_mixed", "skipped_no_ffmpeg": "export_audio_skipped"}.get(audio_state, "export_audio_none"), lang)
                if info.get("gpu_fallback"):
                    msg += "\n\n" + tr("export_gpu_fallback", lang)
                if getattr(self, "_export_folder_fallback", ""):
                    msg += "\n\n" + tr("export_folder_fallback", lang,
                                        folder=str(self._export_folder_fallback))
                # Where the wall clock went. Every future "the export is slow" complaint is a
                # measurement instead of a guess once these two numbers are on screen.
                timing = []
                if info.get("compose_seconds") is not None:
                    timing.append(tr("export_timing", lang,
                                     compose=f"{float(info.get('compose_seconds') or 0):.1f}",
                                     encode=f"{float(info.get('encode_seconds') or 0):.1f}"))
                if info.get("mode"):
                    timing.append(tr("export_mode_native" if info["mode"] == "native"
                                     else "export_mode_python", lang))
                if info.get("native_skipped"):
                    # Say why the fast path was not used, in words rather than a field name: a
                    # project that silently took the slow road looks like the fix did not work.
                    from video_studio_native import skip_reason_text

                    timing.append(tr("export_slow_path", lang,
                                     why=skip_reason_text(str(info["native_skipped"]), lang)))
                if info.get("encoder"):
                    # Plain words, no vendor acronyms: the owner does not know what NVENC is and
                    # should not have to. The trade is stated on the same line.
                    timing.append(tr("export_encoder_card" if info.get("encoder") in HARDWARE_ENCODERS
                                     else "export_encoder_cpu", lang))
                if timing:
                    msg += "\n\n" + "  |  ".join(timing)
                QMessageBox.information(self, "Video Studio Pro", msg)
            elif cancelled:
                QMessageBox.information(self, "Video Studio Pro", tr("export_cancelled_msg", lang))
            else:
                err = str(info.get("error", "")) or "unknown"
                if err == "empty_timeline":
                    QMessageBox.information(self, "Video Studio Pro", tr("export_empty_msg", lang))
                elif err == "audio_mix_timeout":
                    QMessageBox.warning(self, "Video Studio Pro", tr("export_audio_timeout_msg", lang))
                elif err == "ffmpeg_required":
                    QMessageBox.warning(self, "Video Studio Pro", tr("ff_body_audio_only", lang))
                elif err == "no_audio":
                    QMessageBox.warning(self, "Video Studio Pro", tr("export_no_audio_msg", lang))
                elif err == "no_h264_encoder":
                    QMessageBox.warning(self, "Video Studio Pro", tr("export_no_encoder", lang))
                else:
                    # Write the whole thing down and name the file: an error the user cannot quote
                    # is an error nobody can fix.
                    log_path = write_export_failure(info, getattr(self.controller, "custom_data_dir", None))
                    QMessageBox.warning(self, "Video Studio Pro",
                                        tr("export_fail_msg", lang, err=err[-600:]) + "\n\n"
                                        + tr("export_log_hint", lang, path=str(log_path)))

        def _maybe_prompt_ffmpeg(self) -> None:
            """Once at startup: tell the user FFmpeg is needed to mix audio into exported videos."""
            if self.controller.ffmpeg_path() is not None or self.controller.settings.data.get("ffmpeg_never_ask_startup"):
                return
            FfmpegDialog(self.controller, "startup", self).exec()

        def _open_license_dialog(self) -> None:
            if self.controller.integrity_status in ("mismatch", "bad_signature"):
                QMessageBox.warning(self, "Video Studio Pro", tr("lic_msg_integrity", self.controller.lang))
                return
            LicenseDialog(self.controller, self).exec()
            self._refresh_license_badge()

        def _on_integrity_done(self, status: str, problems: list) -> None:
            self.controller.integrity_status = status
            if status in ("mismatch", "bad_signature"):
                self.lbl_status.setText("⚠ " + tr("lic_msg_integrity", self.controller.lang))

        def _start_background_update_check(self) -> None:
            """Ask the licence server for the signed update document, off the UI thread.

            There is no update URL in settings any more: the endpoint comes from the server's own
            config document, and the worker asks the package. The old line read a settings key with
            a module constant that no longer exists, so the timer raised NameError four seconds
            after every launch and the update check never ran.
            """
            if getattr(self, "_net_worker", None) is not None and self._net_worker.isRunning():
                return
            self._net_worker = NetworkCheckWorkerThread(get_app_data_dir(self.controller.custom_data_dir), self.controller.license_mgr)
            _track_qt_worker(self._net_worker)
            self._net_worker.update_fetched.connect(self._on_update_json_received)
            self._net_worker.start()

        def _maybe_reverify_license(self) -> None:
            """Re-verify when the server's own schedule says it is due, off the UI thread.

            The old test read a `last_verified_iso` key that the new adapter no longer stores, so it
            always looked a decade overdue and called the server on every launch. The grant carries
            `reverify_after`, so the server decides the interval; a local constant only decides when
            the app is allowed to ask.
            """
            mgr = self.controller.license_mgr
            summary = mgr.license_summary()
            if not summary.get("activated") or not summary.get("reverify_due"):
                return
            if getattr(self, "_reverify_worker", None) is not None and self._reverify_worker.isRunning():
                return
            self._reverify_worker = ReverifyWorkerThread(mgr)
            _track_qt_worker(self._reverify_worker)
            self._reverify_worker.done.connect(self._on_reverify_done)
            self._reverify_worker.start()

        def _on_reverify_done(self, status: str) -> None:
            self._refresh_license_badge()
            if status in ("invalid", "disabled", "expired", "device", "product"):
                QMessageBox.warning(self, "Video Studio Pro", tr(license_message_key(status), self.controller.lang))

        def _on_update_json_received(self, data: Dict[str, Any]) -> None:
            if not isinstance(data, dict):
                return
            mgr = self.controller.license_mgr
            was_active = mgr.state.get("activated", False)
            mgr.apply_server_metadata(data)
            if was_active and not mgr.state.get("activated", False):
                QMessageBox.warning(self, "Video Studio Pro", tr("lic_revoked_notice", self.controller.lang))
            self._refresh_license_badge()
            if updates_managed_externally():
                # Microsoft Store build: the Store owns updates. Never offer a download that would
                # try to replace the packaged app.
                return
            # The package already verified the signed manifest; the update check carries it. There
            # is no second verifier here, and `get_verified_release` no longer exists to call.
            release = data.get("update_manifest")
            if not isinstance(release, dict) or str(data.get("update_state") or "") != "available":
                return
            remote_ver = str(release.get("version", ""))
            if not remote_ver or not is_newer_version(remote_ver, APP_VERSION):
                return
            if self.controller.settings.data.get("skipped_update") == remote_ver:
                return
            lang = self.controller.lang
            dl_url = str(release.get("download_url") or "")
            if not dl_url.lower().startswith("https://"):
                return
            self.home.set_update(remote_ver, dl_url)
            if self._stack.currentWidget() is self.home:
                return  # the Home banner is enough; don't pop a dialog over the start screen
            sha = str(release.get("sha256", ""))
            notes_data = release.get("notes", {})
            if isinstance(notes_data, dict):
                notes = str(notes_data.get("ar" if lang == "ar" else "en") or notes_data.get("en") or notes_data.get("ar") or "")
            else:
                notes = str(notes_data or "")
            if sha:
                notes += f"\nSHA-256: {sha}"
            box = QMessageBox(self)
            box.setWindowTitle(tr("update_available_title", lang))
            box.setText(tr("update_available_body", lang, ver=remote_ver, notes=notes))
            btn_open = box.addButton(tr("update_open_btn", lang), QMessageBox.ButtonRole.AcceptRole)
            btn_skip = box.addButton(tr("update_skip_btn", lang), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is btn_open:
                webbrowser.open(dl_url)
            elif box.clickedButton() is btn_skip:
                self.controller.settings.data["skipped_update"] = remote_ver
                self.controller.settings.save()

        def closeEvent(self, event: Any) -> None:
            if not self._confirm_discard_changes():
                event.ignore()
                return
            self._closing = True
            active_workers = list({worker for worker in _LIVE_QT_WORKERS if worker.isRunning()})
            if self._export_worker is not None and self._export_worker.isRunning():
                self._export_worker.request_cancel()
                active_workers.append(self._export_worker)
            for worker in active_workers:
                if not worker.isRunning():
                    continue
                cancel = getattr(worker, "request_cancel", None) or getattr(worker, "cancel", None)
                if callable(cancel):
                    try:
                        cancel()
                    except Exception:
                        pass
                if hasattr(worker, "requestInterruption"):
                    worker.requestInterruption()
            deadline = time.monotonic() + 7.0
            still_running = []
            for worker in active_workers:
                if not worker.isRunning():
                    continue
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                if remaining_ms <= 0 or not worker.wait(remaining_ms):
                    still_running.append(worker)
            # All workers in this list have either stopped or will be kept in the
            # global registry; release completed wrappers before destroying the UI.
            for worker in active_workers:
                if not worker.isRunning():
                    _LIVE_QT_WORKERS.discard(worker)
            if still_running:
                self._closing = False
                QMessageBox.warning(
                    self, "Video Studio Pro",
                    "ما زالت هناك مهمة وسائط تعمل في الخلفية. أُرسل إليها طلب إيقاف آمن؛ أغلق البرنامج مرة أخرى بعد انتهائها.\n\n"
                    "A background media task is still stopping. The app will remain open to avoid destroying a running worker.",
                )
                event.ignore()
                return
            self.controller.mark_saved()  # clean exit: no stale recovery copy
            if self.preview_audio is not None:
                self.preview_audio.shutdown()
            if self._editor_built and self.preview_canvas is not None:
                self.preview_canvas.shutdown()
            self.controller.settings.data["window_width"] = self.width()
            self.controller.settings.data["window_height"] = self.height()
            self.controller.settings.data["geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.controller.settings.save()
            super().closeEvent(event)


def multimedia_plugin_candidates() -> List[Path]:
    """Every place a Qt multimedia plugin can live in a deployed folder build.

    QLibraryInfo answers with the path compiled into Qt. A Nuitka folder build deploys the plugins
    beside the PySide6 package under a name of its own (PySide6/qt-plugins in the build that first
    reached this check), so asking QLibraryInfo alone reported a healthy package as broken.
    """
    roots: List[Path] = []
    try:
        from PySide6.QtCore import QCoreApplication, QLibraryInfo

        for entry in QCoreApplication.libraryPaths():
            roots.append(Path(str(entry)))
        roots.append(Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)))
    except Exception:
        pass
    here = Path(sys.executable).resolve().parent
    for base in (here, here / "PySide6"):
        # The shapes seen in the wild: PySide6/Qt/plugins in a wheel install, PySide6/qt-plugins in
        # a Nuitka folder build, plugins/ beside the executable in some layouts.
        roots.append(base / "Qt" / "plugins")
        roots.append(base / "qt-plugins")
        roots.append(base / "plugins")
    return roots


def find_multimedia_plugin_dir(roots: List[Path]) -> Tuple[Optional[Path], List[Path]]:
    """The first root that actually holds multimedia plugin files, and those files."""
    seen = set()
    for root in roots:
        try:
            candidate = Path(root) / "multimedia"
        except (TypeError, ValueError):
            continue
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir():
            files = sorted(p for p in candidate.iterdir() if p.is_file())
            if files:
                return candidate, files
    return None, []


def selftest_multimedia(lines: List[str], plugins_root: Optional[str] = None) -> None:
    """Prove the multimedia stack is really in the package.

    This used to be WARN-only: a build that lost the QtMultimedia DLLs logged one warning and still
    wrote RESULT PASS, so a release could ship with playback and recording dead for every user. A
    failed import is a packaging fault and now raises, which `check()` records as FAIL.

    A machine with no sound card is a different thing, not a build fault: the Windows runner that
    builds the EXE has no audio device. An empty device list is recorded as WARN, with the count in
    the log, so the build still passes where it cannot possibly test audio, and the reader can see
    that audio was never exercised there.
    """
    from PySide6.QtMultimedia import QAudioSource, QMediaPlayer  # noqa: F401  (import is the test)
    from PySide6.QtMultimedia import QMediaDevices
    from PySide6.QtCore import QLibraryInfo

    # The import is only half the proof: QtMultimedia imports fine while the multimedia *plugin*
    # that actually decodes audio is missing, and then playback fails at the first Play click with
    # nothing in the build log. The plugin is a separate file in the package, so check for it.
    roots = [Path(plugins_root)] if plugins_root else multimedia_plugin_candidates()
    plugin_dir, plugin_files = find_multimedia_plugin_dir(roots)
    if plugin_dir is None:
        looked = ", ".join(str(root) for root in roots)
        raise RuntimeError(f"no multimedia plugin in the package (looked in: {looked})")
    lines.append(f"INFO multimedia: plugins {len(plugin_files)} in {plugin_dir}")
    # Present is not the same as loadable. A plugin whose dependencies were left behind sits in the
    # folder and fails at the first Play click, so ask Qt to load one and record what it said.
    from PySide6.QtCore import QPluginLoader

    loaded: List[str] = []
    failures: List[str] = []
    for path in plugin_files:
        loader = QPluginLoader(str(path))
        if loader.load():
            loaded.append(path.name)
        else:
            failures.append(f"{path.name}: {loader.errorString()}")
    if not loaded:
        raise RuntimeError("the multimedia plugin is in the package but Qt cannot load it: " + "; ".join(failures))
    lines.append("INFO multimedia: loaded " + ", ".join(loaded))

    outs = QMediaDevices.audioOutputs()
    ins = QMediaDevices.audioInputs()
    lines.append(f"INFO multimedia: {len(outs)} audio output(s), {len(ins)} audio input(s)")
    if not outs:
        lines.append("WARN multimedia: no audio output device on this machine (playback untested here)")
    if not ins:
        lines.append("WARN multimedia: no audio input device on this machine (recording untested here)")


def run_selftest(out_path: Optional[str]) -> int:
    """Build-time smoke test (run against the compiled EXE). Writes PASS/FAIL lines to a file because
    the GUI build has no console. Exit code 0 only if every check passes."""
    lines: List[str] = []
    ok_all = True

    def check(name: str, fn: Any) -> None:
        nonlocal ok_all
        try:
            fn()
            lines.append(f"PASS {name}")
        except Exception as exc:  # report every failure, not just the first
            ok_all = False
            lines.append(f"FAIL {name}: {type(exc).__name__}: {exc}")

    def t_modules() -> None:
        import importlib
        for m in ("cv2", "numpy", "PIL", "cryptography.hazmat.primitives.asymmetric.ed25519", "arabic_reshaper", "bidi", "video_studio_core", "video_studio_text",
                  "video_studio_timeline", "video_studio_textpanel", "video_studio_panels", "video_studio_license",
                  "video_studio_update", "video_studio_integrity", "video_studio_store", "video_studio_guide", "video_studio_guide_more", "video_studio_ffmpeg", "video_studio_plugins", "video_studio_stickers", "video_studio_audio", "video_studio_record", "video_studio_recent", "video_studio_home", "video_studio_stabilization", "hmz_entitlements"):
            importlib.import_module(m)

    def t_ai_dependencies() -> None:
        # Only required for the dedicated AI build; normal builds intentionally omit these.
        if "--require-ai" not in sys.argv:
            return
        import faster_whisper  # noqa: F401
        import ctranslate2  # noqa: F401
        import onnxruntime  # noqa: F401

    def t_render() -> None:
        import numpy as np
        proj = VideoStudioProject(name="selftest", aspect_ratio="16:9", fps=30)
        frame = proj.render_composite_frame(0.0, 0.25)
        assert isinstance(frame, np.ndarray) and frame.ndim == 3

    def t_text() -> None:
        from video_studio_text import render_text_layer, text_shaping_state
        state = text_shaping_state()
        lines.append("INFO text: raqm={raqm} reorders={raqm_reorders} reshaper={reshaper}".format(**state))
        # Without one of the two, Arabic is drawn in logical order and reads backwards on screen.
        assert state["shapes_arabic"], "no Arabic shaping available: raqm is absent or not reordering, and arabic_reshaper/python-bidi are missing"
        ts = TextStyleSettings(text="اختبار Test", shadow_enabled=True, stroke_width=2, reflection_enabled=True)
        bgr, alpha = render_text_layer(ts, 320, 180)
        assert alpha.max() > 0

    def t_stickers() -> None:
        from video_studio_stickers import STICKERS, render_frame
        im = render_frame(next(iter(STICKERS)), 0.3, "#FFD60A")
        assert im.size[0] > 8

    def t_dsp() -> None:
        import numpy as np
        from video_studio_plugins import denoise_audio, detect_beats
        x = (np.random.default_rng(0).normal(0, 0.02, 44100 * 2)).astype("float32")
        assert len(denoise_audio(x, 44100)) == len(x)
        detect_beats(x[:22050], 22050)

    def t_multimedia() -> None:
        selftest_multimedia(lines)

    def t_ffmpeg() -> None:
        """The FFmpeg beside the EXE has to exist and has to run.

        A shared build whose DLLs are missing still leaves ffmpeg.exe on disk, so "the file is
        there" proves nothing: the check runs `ffmpeg -version` and fails the build when it does
        not answer. The folder artefact passes --require-ffmpeg, which turns "no runtime at all"
        into a failure too. The single-file build bundles none on purpose - it offers a download -
        so there a missing runtime stays a warning.
        """
        level, message = selftest_bundled_ffmpeg()
        if level == "PASS":
            lines.append("INFO ffmpeg: " + message)
            configured = ffmpeg_buildconf(str(bundled_ffmpeg_dir() or "") + "/ffmpeg.exe")
            if configured:
                lines.append("INFO ffmpeg: " + configured)
            return
        if level == "WARN" and "--require-ffmpeg" not in sys.argv:
            lines.append("WARN ffmpeg: " + message)
            return
        raise RuntimeError(message)

    def t_i18n() -> None:
        assert tr("app_title", "ar") and tr("app_title", "en")

    def t_guide() -> None:
        assert len(get_guide_sections()) >= 10

    def t_license() -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            mgr = LicenseManager(custom_storage_dir=Path(d))
            assert isinstance(mgr.is_activated(), bool)

    def t_entitlements() -> None:
        import base64
        import hmz_entitlements
        import video_studio_licensing as licensing
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        assert hmz_entitlements.SDK_VERSION == "1.0.0"
        settings = licensing._runtime_settings()
        assert settings["channel"] in ("production", "preview")
        assert settings["api_base"].startswith("https://")
        key = base64.b64decode(settings["entitlement_key"], validate=True)
        assert len(key) == 32, "the build has no pinned 32-byte entitlement trust key"
        Ed25519PublicKey.from_public_bytes(key)

    def t_data_dir() -> None:
        d = get_app_data_dir()
        probe = d / ".selftest"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()

    def t_qt() -> None:
        if not HAS_QT:
            raise RuntimeError("PySide6 missing in build")
        if not sys.platform.startswith("win"):  # on Windows use the real platform plugin that the EXE ships
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication(sys.argv[:1])
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            controller = StudioAppController(custom_data_dir=Path(d))
            apply_theme_to_app(app, "dark", "cyan")
            win = VideoStudioMainWindow(controller)
            win.refresh_all()
            audio_dialog = AudioTemplatesDialog(controller)
            if audio_dialog.lst.count() != len(audio_templates) or audio_dialog._selected() is None:
                raise RuntimeError("Audio template dialog failed to load its template list")
            audio_dialog.close()
            notice_view = _make_notices_view("Notice " + ("very-long-unbroken-url-" * 40))
            if (notice_view.lineWrapMode() != QPlainTextEdit.LineWrapMode.WidgetWidth
                    or notice_view.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff):
                raise RuntimeError("Third-party notices horizontal wrapping is disabled")
            notice_view.close()
            win.close()

    for name, fn in (("modules", t_modules), ("ai-dependencies", t_ai_dependencies), ("render", t_render), ("text", t_text), ("i18n", t_i18n), ("stickers", t_stickers), ("dsp", t_dsp), ("multimedia", t_multimedia), ("ffmpeg", t_ffmpeg), ("guide", t_guide),
                     ("license", t_license), ("feature-entitlements", t_entitlements), ("appdata", t_data_dir), ("qt-window", t_qt)):
        check(name, fn)
    lines.append("RESULT " + ("PASS" if ok_all else "FAIL"))
    text = "\n".join(lines) + "\n"
    if out_path:
        try:
            Path(out_path).write_text(text, encoding="utf-8")
        except Exception:
            ok_all = False
    else:
        print(text)
    return 0 if ok_all else 1


def _pyside_version() -> str:
    """The PySide6 version this process imported, or "unknown". Never raises: About must open."""
    try:
        import PySide6

        return str(getattr(PySide6, "__version__", "unknown"))
    except Exception:  # pragma: no cover - About must open even in a broken build
        return "unknown"


def make_splash(pal: Dict[str, str], lang: str) -> Any:
    """Tiny painted splash shown while the editor window is being built (perceived start-up speed). Never raises."""
    try:
        from PySide6.QtGui import QFont, QLinearGradient

        w, h = 460, 250
        pm = QPixmap(w, h)
        pm.fill(QColor(pal["window_bg"]))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(pal["border_focus"]), 1))
        p.drawRoundedRect(0, 0, w - 1, h - 1, 14, 14)
        grad = QLinearGradient(0, 0, 80, 80)
        grad.setColorAt(0.0, QColor(pal["accent"]))
        grad.setColorAt(1.0, QColor(pal["accent_pressed"]))
        path = QPainterPath()
        path.addRoundedRect(QRectF(w / 2 - 36, 46, 72, 72), 20, 20)
        p.fillPath(path, grad)
        tri = QPainterPath()
        tri.moveTo(w / 2 - 10, 66)
        tri.lineTo(w / 2 + 20, 82)
        tri.lineTo(w / 2 - 10, 98)
        tri.closeSubpath()
        p.fillPath(tri, QColor(pal["text_on_accent"]))
        p.setPen(QColor(pal["text_main"]))
        f = QFont("Segoe UI", 15)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 134, w, 30), Qt.AlignmentFlag.AlignCenter, "Video Studio Pro")
        p.setPen(QColor(pal["text_muted"]))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(0, 172, w, 24), Qt.AlignmentFlag.AlignCenter, tr("splash_loading", lang))
        p.drawText(QRectF(0, 208, w, 20), Qt.AlignmentFlag.AlignCenter, f"v{APP_VERSION}")
        p.end()
        splash = QSplashScreen(pm, Qt.WindowType.WindowStaysOnTopHint)
        splash.show()
        QApplication.processEvents()
        return splash
    except Exception:
        return None


def run_diagnose_text(text: str, family: str, size: int = 64) -> int:
    """Print what the text engine does with one string here.

    Read-only, headless and text-only: no window, no files. It exists so a report of reversed text
    from a machine nobody can log into becomes one command whose output can be pasted back.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    from video_studio_text import diagnose_text

    report = diagnose_text(text, family=family, size=size)
    lines = [
        "Video Studio Pro - text diagnosis",
        f"text: {report['text']}",
        f"family: {report['family']}   size: {report['size']}",
        "shaping: " + " ".join(
            f"{key.replace('shaping_', '')}={report[key]}" for key in report if key.startswith("shaping_")),
        f"resolved font: {report['resolved_font_path']}  ({report['resolved_layout_engine']})",
        f"drawn text: {report['drawn_text']}",
        f"reordered by the engine: {report['reordered']}",
        f"fallback branch fired: {report['fallback_branch_fired']}",
        f"font used for the Arabic run: {report['arabic_run_font_path']}",
    ]
    for index, run in enumerate(report["runs"], start=1):
        lines.append(f"  run {index}: {run['layout_engine']}  {run['font_path']}  {run['text']}")
    lines.append(f"python {report['python']}  Pillow {report['pillow']}  platform {report['platform']}")
    for line in lines:
        print(line)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if "--selftest" in args:
        out = None
        if "--selftest-out" in args:
            i = args.index("--selftest-out")
            out = args[i + 1] if i + 1 < len(args) else None
        return run_selftest(out)
    if "--diagnose-text" in args:
        # Before anything is printed: the usage line below contains Arabic, and on a Windows console
        # whose code page is not UTF-8 that print raises UnicodeEncodeError and exits 1 instead of
        # the intended 2. Same reason the diagnostic itself reconfigures first.
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
        i = args.index("--diagnose-text")
        text = args[i + 1] if i + 1 < len(args) else ""
        family = "Segoe UI"
        if "--diagnose-font" in args:
            j = args.index("--diagnose-font")
            family = args[j + 1] if j + 1 < len(args) else family
        if not text:
            print("--diagnose-text needs a string, for example: --diagnose-text \"نص عربي\"")
            return 2
        return run_diagnose_text(text, family)
    if "--remove-integrations" in args:
        return handle_remove_integrations()

    install_exception_hooks()
    files = [a for a in args if not a.startswith("-")]

    if not HAS_QT:
        controller = StudioAppController()
        for arg in files:
            controller.open_cli_file(arg)
        return 0

    app = QApplication(sys.argv)
    # Which Qt this process loaded, recorded before anything else can go wrong: a buyer who swaps
    # the libraries needs to find this line in the log, not take the About window's word for it.
    try:
        qtinfo.write_log(get_app_data_dir(), "startup")
    except Exception:  # pragma: no cover - never block start-up on a log line
        pass
    app.setStyle("Fusion")  # one consistent, fully style-sheet-able look on every Windows version

    # Single instance: forward file arguments to the running instance and exit.
    sock = QLocalSocket()
    sock.connectToServer(SINGLE_INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write("\n".join(os.path.abspath(f) for f in files).encode("utf-8") or b"\n")
        sock.flush()
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return 0

    controller = StudioAppController()
    opened_files = False
    for arg in files:
        try:
            opened_files = controller.open_cli_file(arg) or opened_files
        except Exception:
            pass  # a broken file passed on the command line must not stop the app from starting
    pal = apply_theme_to_app(app, controller.settings.data.get("theme", "dark"), controller.settings.data.get("accent", "cyan"))
    splash = make_splash(pal, controller.lang)
    win = VideoStudioMainWindow(controller, start_home=not opened_files)

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer()
    server.listen(SINGLE_INSTANCE_KEY)

    def _on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.waitForReadyRead(500)
        paths = [p for p in bytes(conn.readAll()).decode("utf-8", errors="ignore").splitlines() if p.strip()]
        win.handle_dropped_paths(paths)
        win.showNormal()
        win.raise_()
        win.activateWindow()

    server.newConnection.connect(_on_new_connection)

    def _stop_preview_workers() -> None:
        # Belt and braces on the way out: a preview worker left running while the interpreter
        # finalises is a 0xC0000005 on Windows, and quitting through a path that never reaches the
        # window's closeEvent would leave one behind.
        try:
            from video_studio_timeline import stop_all_preview_workers
            stop_all_preview_workers()
        except Exception:
            pass

    app.aboutToQuit.connect(_stop_preview_workers)
    win.show()
    win.refresh_all()
    if splash is not None:
        splash.finish(win)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
