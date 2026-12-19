# -*- coding: utf-8 -*-
"""Package the application source that a buyer needs in order to relink or rebuild it.

The LGPL's route for a combined work is to convey the corresponding source and the application code
in a form that lets the recipient recombine or relink it with a modified version of the library. For
a Python application that form is concrete: the source modules, the exact dependency pins, and the
build scripts that produced the shipped artefact.

Run from the repository root:  python tools/build_application_source.py
Output:                        dist/HMZVideoStudioPro_Application_Source.zip
"""
from __future__ import annotations

import fnmatch
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGET = ROOT / "dist" / "HMZVideoStudioPro_Application_Source.zip"

# Everything a rebuild needs, and nothing that is generated, private or large.
INCLUDE_GLOBS = (
    "*.py", "*.md", "*.txt", "*.bat", "*.iss", "*.json", "*.ico", "*.yml",
    "tests/*.py", "tools/*.py", "msix/*", ".github/workflows/*.yml",
    "LICENSES/*",
)
EXCLUDE_DIRS = {".git", "build", "dist", "__pycache__", ".pytest_cache", ".hmz_build_venv",
                ".hmz_ai_runtime_stage", ".venv", "venv", "msix/Assets"}
EXCLUDE_GLOBS = ("*.pyc", "hmz_ai_config.json", "*.pfx", "*.key", "*.log", "icon_preview*")


def wanted(relative: Path) -> bool:
    parts = relative.parts
    for directory in EXCLUDE_DIRS:
        # Match whole path segments only: `build.bat` is a file at the root, not the `build` folder.
        if directory in parts[:-1] or (len(parts) == 1 and parts[0] == directory):
            return False
    name = str(relative).replace("\\", "/")
    if any(fnmatch.fnmatch(name, pattern) for pattern in EXCLUDE_GLOBS):
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in INCLUDE_GLOBS)


def build(target: Path = DEFAULT_TARGET) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in ROOT.rglob("*") if p.is_file() and wanted(p.relative_to(ROOT)))
    if not files:
        raise SystemExit("no source files matched; refusing to write an empty archive")
    for required in ("video_studio.py", "requirements.txt", "build.bat", "RELINK.md"):
        if not any(p.name == required for p in files):
            raise SystemExit(f"refusing: {required} is missing from the source archive")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in files:
            bundle.write(path, str(path.relative_to(ROOT)).replace("\\", "/"))
    return target


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    target = Path(args[0]) if args else DEFAULT_TARGET
    archive = build(target)
    with zipfile.ZipFile(archive) as probe:
        count = len(probe.namelist())
    print(f"wrote {archive} ({count} files, {archive.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
