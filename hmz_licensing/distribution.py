# -*- coding: utf-8 -*-
"""Which copy of the app is running: Store (MSIX), Setup, or Portable.

The Store case is detected with the Windows package API only. The spec forbids detecting it
from a file name, an install path or an environment variable, and forbids letting licence
state influence the answer - so this module imports nothing from the licence code.

Portable vs Setup cannot be inferred from the package API. The installer drops a marker file
(`installed.marker`) next to the executable; its absence means the app was unzipped. That is
a build-time fact, not a guess from a path.
"""

from __future__ import annotations

import os
import sys
from enum import Enum
from pathlib import Path

MARKER_NAME = "installed.marker"


class Distribution(str, Enum):
    STORE = "store"
    SETUP = "setup"
    PORTABLE = "portable"


def _packaged() -> bool:
    """True when the process runs inside an MSIX/appx package. Windows package API only."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        length = wintypes.UINT(0)
        # APPMODEL_ERROR_NO_PACKAGE == 15700 is the documented "not packaged" answer.
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None) != 15700
    except Exception:
        # An API failure is not evidence of packaging; treat it as unpackaged.
        return False


def _marker_dir(executable: str | None) -> Path:
    exe = executable or sys.argv[0]
    try:
        return Path(exe).resolve().parent
    except Exception:
        return Path.cwd()


def detect(executable: str | None = None, marker_dir: str | None = None) -> Distribution:
    """STORE if packaged, else SETUP when the installer left its marker, else PORTABLE."""
    if _packaged():
        return Distribution.STORE
    base = Path(marker_dir) if marker_dir else _marker_dir(executable)
    return Distribution.SETUP if (base / MARKER_NAME).is_file() else Distribution.PORTABLE


def is_store(executable: str | None = None, marker_dir: str | None = None) -> bool:
    return detect(executable, marker_dir) is Distribution.STORE


def store_update_page() -> str:
    """The Store's own updates page, for the packaged build's "Check for updates" action."""
    return "ms-windows-store://downloadsandupdates"


def store_package_uri(package_identity: str) -> str:
    """Deep link to this app's Store page, when the identity is known."""
    return f"ms-windows-store://pdp/?PFN={package_identity}" if package_identity else ""
