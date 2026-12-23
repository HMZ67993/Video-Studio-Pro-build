# -*- coding: utf-8 -*-
"""Which Qt the running process actually loaded, with its path and hash.

Why this exists: the licence route this product relies on says a buyer may replace the Qt libraries
with their own build. A claim like that is worth nothing unless the buyer can see, from the
application's own output, that their build is the one running. `qVersion()` says which version
number was compiled in; it does not say which file on disk is loaded, and a swapped Qt of the same
version would look identical. So this module asks the operating system which module is loaded, hashes
that file, and reports both.

Headless on purpose: no Qt import is needed to describe what is already loaded, and every function
returns a sentence rather than raising, because a provenance report that crashes is worse than one
that says it could not tell.
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# What this report covers, and nothing more: the library that carries Qt's core, the one that proves
# the widgets stack, and the multimedia library the export path uses. Other Qt libraries ship and are
# not measured here, so no claim is made about them.
WATCHED = ("Qt6Core", "Qt6Widgets", "Qt6Multimedia")
# The ones a verification must confirm. The third is measured evidence, not a pass condition.
REQUIRED = ("Qt6Core", "Qt6Widgets")
LOG_NAME = "qt-provenance.log"

# One identity per run. The log is cumulative across launches, so a line without this could belong to
# any process; with it, the startup line, the About line and the export line can be shown to come
# from the same run, and a run that did not exist before the test started is a run the test caused.
_RUN_ID = f"run-{os.getpid()}-{int(time.time() * 1000):x}-{uuid.uuid4().hex[:8]}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _loaded_on_windows(name: str) -> Tuple[Optional[Path], str]:
    """Ask Windows for the full path of a module loaded into this process.

    The declarations matter here. `GetModuleHandleW` returns HMODULE, a pointer-sized handle: without
    `restype = c_void_p` ctypes treats the return as a C int, which truncates it on 64-bit Windows
    and hands a wrong handle to the next call. A provenance report that quietly reports the wrong
    file is worse than no report at all, so every argument and every return is declared, and a null
    handle, a zero length and a length that fills the buffer are all treated as failure.
    """
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
        kernel32.GetModuleFileNameW.restype = ctypes.c_uint32

        handle = kernel32.GetModuleHandleW(name + ".dll")
        if not handle:
            return None, f"{name}.dll is not loaded in this process (GetModuleHandleW returned null)"
        size = 32768
        buffer = ctypes.create_unicode_buffer(size)
        written = int(kernel32.GetModuleFileNameW(handle, buffer, size))
        if written == 0:
            return None, f"Windows would not name {name}.dll (error {ctypes.get_last_error()})"
        if written >= size:
            return None, f"the path of {name}.dll is longer than {size} characters; a truncated path is not evidence"
        return Path(buffer.value), ""
    except Exception as exc:  # pragma: no cover - Windows only
        return None, f"could not ask Windows for {name}.dll: {type(exc).__name__}: {exc}"


def _found_in_package(name: str) -> Tuple[Optional[Path], str]:
    """Elsewhere: find the library inside the installed PySide6 package and report that file.

    On Linux and macOS the library is not asked for by DLL name, so the file in the package is what
    this process is using. It is named as found, and the report says which route found it.
    """
    try:
        import PySide6

        base = Path(PySide6.__file__).resolve().parent
    except Exception as exc:
        return None, f"PySide6 is not importable here: {type(exc).__name__}"
    patterns = (f"{name}.*", f"lib{name}.*")
    for pattern in patterns:
        for candidate in sorted(base.rglob(pattern)):
            if candidate.is_file() and candidate.suffix in (".so", ".dylib", ".dll") or ".so." in candidate.name:
                return candidate, "found inside the installed PySide6 package"
    return None, f"no file matching {name} inside {base}"


def module_report(name: str) -> Dict[str, str]:
    """One entry: the module's name, its path, its hash, its origin and any note.

    `origin` is the honest part. On Windows it is "loaded" only when the OS named the module that is
    in this process, and "unverified" when it would not - never a file found on disk, because a file
    on disk is a different claim from a loaded module and this report exists to keep them apart.
    Elsewhere the package on disk really is what is in use, and the report says that it is the
    package on disk rather than a loaded module, so nobody reads it as Windows evidence.
    """
    path: Optional[Path] = None
    note = ""
    origin = "none"
    if sys.platform.startswith("win"):
        path, note = _loaded_on_windows(name)
        if path is not None:
            origin = "loaded"
        elif name not in REQUIRED and "is not loaded in this process" in note:
            origin = "not_loaded"
        else:
            origin = "unverified"
    else:
        path, note = _found_in_package(name)
        origin = "disk" if path is not None else "none"
        if path is not None:
            note = "package on disk, not a loaded module"
    entry = {"module": name, "path": str(path) if path else "", "sha256": "", "note": note, "origin": origin}
    if path is not None:
        try:
            entry["sha256"] = _sha256(path)
        except OSError as exc:
            entry["note"] = f"could not read {path}: {type(exc).__name__}"
    return entry


def run_id() -> str:
    """This process's run identity: process id, the time it started, and a random suffix."""
    return _RUN_ID


def provenance() -> List[Dict[str, str]]:
    return [module_report(name) for name in WATCHED]


def lines() -> List[str]:
    """One line per watched module, stamped with this run's id. Never empty, never raises."""
    out = []
    for entry in provenance():
        if entry["path"] and entry["sha256"]:
            if entry["origin"] == "loaded":
                body = (f"{entry['module']}: {entry['path']} sha256={entry['sha256']} "
                        f"(loaded module, named by Windows)")
            else:
                body = (f"{entry['module']}: {entry['path']} sha256={entry['sha256']} "
                        f"(package on disk, not a loaded module: not evidence of what the process loaded)")
        elif entry["path"]:
            body = f"{entry['module']}: {entry['path']} (hash unavailable: {entry['note']})"
        elif entry["origin"] == "not_loaded":
            body = f"{entry['module']}: not loaded in this process (optional Qt module; informational)"
        elif entry["origin"] == "unverified":
            body = f"{entry['module']}: required loaded library could not be verified ({entry['note']})"
        else:
            body = f"{entry['module']}: not determinable ({entry['note']})"
        out.append(f"[{_RUN_ID}] {body}")
    return out


def verified(entries: Optional[List[Dict[str, str]]] = None) -> Tuple[bool, List[str]]:
    """Mechanical verdict: every REQUIRED module must have an OS-confirmed path and a hash.

    No judgement, no partial pass: a required library with no OS-confirmed path, or with no hash, is
    a failed verification, and the reasons are returned with it.
    """
    entries = entries if entries is not None else provenance()
    by_name = {entry["module"]: entry for entry in entries}
    reasons = []
    for name in REQUIRED:
        entry = by_name.get(name)
        if entry is None:
            reasons.append(f"{name} was not measured")
        elif entry.get("origin") != "loaded":
            reasons.append(f"{name} has no OS-confirmed path ({entry.get('note') or entry.get('origin')})")
        elif not entry.get("sha256"):
            reasons.append(f"{name} has no hash")
    return (not reasons), reasons


def write_log(data_dir: Path, context: str) -> Optional[Path]:
    """Append a provenance block to the log, labelled with why it was written. Never raises."""
    try:
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        log = directory / LOG_NAME
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"{stamp} [{context}] {_RUN_ID}\n")
            for line in lines():
                handle.write("  " + line + "\n")
        if log.stat().st_size > 64 * 1024:
            keep = log.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
            log.write_text("\n".join(keep) + "\n", encoding="utf-8")
        return log
    except OSError:
        return None
