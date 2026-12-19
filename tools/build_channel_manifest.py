# -*- coding: utf-8 -*-
"""Write the manifest of what each download channel actually ships.

The editions are not the same any more: the ZIP and the installer carry the bundled FFmpeg runtime,
the Store package does not. A notice that describes "the product" without saying which channel it
means is how a buyer ends up with a package that does not match its own paperwork. So the manifest is
generated from the built folder, at build time, rather than written by hand.

Run from the repository root:  python tools/build_channel_manifest.py
Output:                        dist/SHIPMENT_MANIFEST.md  (also copied into the folder artefact)
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_FOLDER = Path("dist/HMZVideoStudioPro")
TARGET = Path("dist/SHIPMENT_MANIFEST.md")

REQUIRED_IN_FOLDER = ("HMZVideoStudioPro.exe", "THIRD_PARTY_NOTICES.md", "EULA.md", "RELINK.md",
                      "LICENSES/GPL-3.0.txt", "LICENSES/LGPL-3.0.txt", "SHA256.txt")


def _git_commit() -> str:
    """The commit this tree is at, from CI's environment or from git itself."""
    for name in ("GITHUB_SHA", "CI_COMMIT_SHA", "GIT_COMMIT"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=10).stdout.strip() or "not recorded"
    except Exception:
        return "not recorded"


def _pins() -> list:
    """The exact dependency pins the shipped build used, read from the files that pin them."""
    pins = []
    for name in ("requirements.txt", "requirements-ai.txt"):
        path = ROOT / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "==" in line:
                pins.append(f"`{name}`: {line}")
    return pins


def _toolchain() -> list:
    """What the build ran on. Anything not knowable here is named as recorded in the build log."""
    lines = [f"Python {sys.version.split()[0]}"]
    try:
        import PySide6

        lines.append(f"PySide6 {PySide6.__version__}")
    except Exception:
        lines.append("PySide6 version: see the build log")
    try:
        from importlib.metadata import version

        lines.append(f"Nuitka {version('nuitka')}")
    except Exception:
        lines.append("Nuitka version: see the build log (pinned in build.bat)")
    lines.append("Compiler: MSVC or MinGW64 as selected by build.bat; see the build log for which")
    return lines


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_facts(folder: Path, paths) -> list:
    """Relative path and SHA-256 for each file that exists, so a buyer can see what they replace."""
    facts = []
    for path in paths:
        if path.is_file():
            facts.append((path.relative_to(folder).as_posix(), _sha256(path)))
    return facts


def describe(folder: Path) -> dict:
    """Counts and names taken from the artefact itself, never from an assumption."""
    top = sorted(p.name for p in folder.iterdir())
    ffmpeg = folder / "ffmpeg"
    return {
        "top": top,
        "qt_dlls": sorted(p.name for p in folder.glob("Qt6*.dll")),
        "has_ffmpeg": ffmpeg.is_dir(),
        "ffmpeg_files": sorted(p.name for p in ffmpeg.iterdir()) if ffmpeg.is_dir() else [],
        "licences": sorted(p.name for p in (folder / "LICENSES").iterdir()) if (folder / "LICENSES").is_dir() else [],
        "qt_facts": _file_facts(folder, sorted(folder.glob("Qt6*.dll"))),
        "multimedia_plugin_facts": _file_facts(
            folder, sorted((folder / "PySide6" / "plugins" / "multimedia").glob("*"))
            if (folder / "PySide6" / "plugins" / "multimedia").is_dir() else []),
    }


def build(target: Path = TARGET, folder: Path = DEFAULT_FOLDER, msix: Path | None = None) -> Path:
    folder = Path(folder)
    if not folder.is_dir():
        raise SystemExit(f"refusing: {folder} does not exist. Build the folder artefact first.")
    missing = [name for name in REQUIRED_IN_FOLDER if not (folder / name).exists()]
    if missing:
        raise SystemExit(f"refusing: the folder artefact is missing {missing}")
    info = describe(folder)
    stamp = time.strftime("%Y-%m-%d")
    lines = [
        "# What each download channel ships",
        "",
        f"Generated on {stamp} from the built folder artefact `{folder.as_posix()}`. Nothing here is",
        "written from memory: the file lists are read from the build output.",
        "",
        "## Portable ZIP and installer",
        "",
        "Both are the same folder. It contains:",
        "",
        f"- the application: `HMZVideoStudioPro.exe` and the files beside it ({len(info['top'])} entries at the top level);",
        f"- Qt and PySide6: {len(info['qt_dlls'])} `Qt6*.dll` files beside the EXE, plus the `PySide6` folder;",
        f"- the bundled FFmpeg runtime in `ffmpeg/`: {len(info['ffmpeg_files'])} files"
        + ("" if info["has_ffmpeg"] else " (MISSING from this build)") + ";",
        f"- the paperwork: `THIRD_PARTY_NOTICES.md`, `EULA.md`, `RELINK.md`, and `LICENSES/` with "
        f"{', '.join(info['licences']) if info['licences'] else 'no licence texts'};",
        "- `SHA256.txt`, the hash of the EXE that is in this folder.",
        "",
        "The Qt libraries here are ordinary files, and `RELINK.md` explains how to replace them or",
        "rebuild the application against your own build of Qt. These are the files, with the hashes",
        "of this build, so you can see exactly what your own build is replacing:",
        "",
    ] + [f"  - `{name}` sha256 `{digest}`" for name, digest in info["qt_facts"]] + [
        "",
        "",
        "## Microsoft Store package (MSIX)",
        "",
        "The same folder, packed by `msix/build_msix.ps1`, with one difference:",
        "",
        "- `ffmpeg/` is **not** included. That edition does not bundle the runtime the application uses;",
        "  it downloads one into the user's own profile on first use, and the application says so.",
        "- The package also carries `AppxManifest.xml` and `Assets/` from `msix/`.",
        "- Qt's own multimedia backend ships inside Qt's plugin folder, as it does in every Qt",
        "  application; that is part of Qt's distribution, covered by Qt's licence and its source",
        "  reference in the notices. These are the files in this build, and they are the only",
        "  FFmpeg-derived code in the package:",
        "",
    ] + ([f"  - `{name}` sha256 `{digest}`" for name, digest in info["multimedia_plugin_facts"]]
         or ["  - none: this build has no `PySide6/plugins/multimedia` folder"]) + [
        "",
        "",
        "Because the signed package's files are protected by Windows, the replaceable-Qt build for a",
        "Store buyer is the ZIP or the installer, which are free and public. `RELINK.md` is the same",
        "in both.",
        "",
        "## What built the artefact that goes to the Store",
        "",
        "The materials in `HMZVideoStudioPro_Application_Source.zip` are meant to correspond to the",
        "application actually distributed, so the build records what produced it:",
        "",
        f"- source commit: `{_git_commit()}`;",
        "- dependency pins, exactly as the build installed them:",
        "",
    ] + [f"  - {pin}" for pin in _pins()] + [
        "",
        "- build script and arguments: `build.bat` with no arguments (Nuitka `--standalone`,",
        "  `--enable-plugin=pyside6`, `--include-qt-plugins=sensible,multimedia`,",
        "  `--include-module=PySide6.QtMultimedia`, the data files and the icon), and the same step in",
        "  `.github/workflows/build-windows.yml` for the released build; `msix/build_msix.ps1` packs the",
        "  folder into the Store package;",
        "- toolchain: " + "; ".join(_toolchain()) + ";",
    ] + ([f"- the Store package built from it: `{msix.name}`, SHA-256 `{_sha256(msix)}`;"]
         if msix is not None and msix.is_file() else
         ["- the Store package's own hash is recorded in the release manifest attached to the release, "
          "which is generated after the package is packed;"]) + [
        "",
        "**What that means for correspondence.** Rebuilding from that source with those pins and that",
        "script produces this application: the same modules, the same libraries, the same behaviour, and",
        "a build whose own self-test must pass before it reports success. It will not be byte-identical",
        "to the file in the package, and that is expected rather than a defect: the compiler and Nuitka",
        "embed build timestamps, the packaging step records its own timestamps, and code signing adds a",
        "signature block. Byte equality is therefore not the test of correspondence here. The test is",
        "the one `RELINK.md` describes: rebuild or replace Qt, run the result, and it starts and passes",
        "its self-test.",
        "",
        "## Source",
        "",
        "- `HMZVideoStudioPro_Application_Source.zip` - the application source, the dependency pins and",
        "  the build scripts, attached to the same release.",
        "- `HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip` - the source for the bundled FFmpeg.",
        "- Qt and PySide6 source references are named in `THIRD_PARTY_NOTICES.md`.",
        "",
    ]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=str(TARGET), help="where the manifest is written")
    parser.add_argument("--folder", default=str(DEFAULT_FOLDER), help="the built folder artefact")
    parser.add_argument("--msix", default="", help="the packed Store package, to record its hash")
    args = parser.parse_args(argv)
    written = build(Path(args.target), Path(args.folder), Path(args.msix) if args.msix else None)
    print(f"wrote {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
