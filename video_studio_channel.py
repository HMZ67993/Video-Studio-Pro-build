# -*- coding: utf-8 -*-
"""Which channel this build was installed through.

Two builds ship from the same source:

  * the external build (Inno Setup installer or the portable EXE) updates itself from the signed
    HMZ License Server manifest;
  * the Microsoft Store build is a packaged MSIX. The Store owns its updates, and a packaged app
    must never try to replace its own package - Windows would either refuse or leave a broken
    install behind.

Detection uses the Windows package API first (`GetCurrentPackageFullName`) and falls back to the
package install path, so it also works on older builds where the API is unavailable.
"""

import os
import sys
from pathlib import Path

STORE = "store"
EXTERNAL = "external"

# The Store package identity. A packaged app always lives under this directory.
_WINDOWSAPPS = "windowsapps"


def _packaged_by_api() -> bool:
    """True when the process runs inside an MSIX/appx package (Windows only)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        length = wintypes.UINT(0)
        # APPMODEL_ERROR_NO_PACKAGE = 15700: the documented "not packaged" result.
        result = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return result != 15700
    except Exception:
        return False


def _packaged_by_path() -> bool:
    try:
        exe = Path(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]).resolve()
    except Exception:
        return False
    parts = [part.lower() for part in exe.parts]
    return _WINDOWSAPPS in parts


def install_channel() -> str:
    """Return STORE for a Store/MSIX install, EXTERNAL otherwise."""
    if os.environ.get("HMZ_FORCE_CHANNEL") in (STORE, EXTERNAL):   # diagnostics / tests
        return os.environ["HMZ_FORCE_CHANNEL"]
    return STORE if (_packaged_by_api() or _packaged_by_path()) else EXTERNAL


def updates_managed_externally(channel: str = "") -> bool:
    """True when this build must not download or install an update by itself."""
    return (channel or install_channel()) == STORE


def update_message_key(channel: str = "") -> str:
    """i18n key explaining where updates come from for this channel."""
    return "update_store_managed" if updates_managed_externally(channel) else ""
