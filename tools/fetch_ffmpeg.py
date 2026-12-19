# -*- coding: utf-8 -*-
"""Fetch and stage the FFmpeg runtime that ships inside the folder artefact.

Why this build: FFmpeg's own licence depends on how it was configured. A build with --enable-gpl
(which includes x264, x265 and most of the "essentials" builds people link to) is GPL, and a GPL
binary cannot be redistributed inside a closed-source paid product. This script fetches a build that
was configured WITHOUT --enable-gpl and WITHOUT --enable-nonfree, which makes it LGPL v3, and it is a
*shared* build, so the code lives in DLLs that sit beside the executables and stay replaceable - the
same property the Qt libraries rely on.

The licence files in the downloaded archive were read, not assumed:
  * the archive carries LICENSE.txt, which is the GNU Lesser General Public License version 3;
  * it does NOT carry the GNU GPL version 3 text that the LGPL incorporates, so this repository
    ships its own copy at LICENSES/GPL-3.0.txt and the installer copies both;
  * the archive also contains ffplay.exe, which this application never uses. It is not shipped: an
    unused binary is an unnecessary licence surface and unnecessary download weight.

Both halves of the pin are fixed: the download URL names one immutable release tag, and the SHA-256
names one set of bytes. The rolling "latest" tag is deliberately not used - it is republished every
day, so a URL pointing at it stops describing what was tested the moment upstream rebuilds, and the
build then fails for a reason that has nothing to do with this repository. With a dated tag, the URL
and the hash agree permanently, and a build that breaks does so because the asset is gone or changed,
which is a fact worth failing on.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path
from typing import Optional

# An immutable dated release, not the rolling "latest" tag. n9.1-55-g7b14643730 is the FFmpeg
# release/9.1 branch 55 commits after the n9.1 tag, at commit 7b14643730.
RELEASE_TAG = "autobuild-2026-12-18-12-47"
ASSET = "ffmpeg-n9.1-55-g7b14643730-win64-lgpl-shared-9.1.zip"
DOWNLOAD_URL = (f"https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
                f"{RELEASE_TAG}/{ASSET}")

# Measured on 2026-12-19 from that exact asset (82,626,756 bytes).
SHA256 = "df8dc661e5fcfe83ded255c2bd48114db3491e12c10553f54761ea18eebcbc6f"

# Only what the application actually runs. ffplay is deliberately absent.
KEEP_BINARIES = ("ffmpeg.exe", "ffprobe.exe")
KEEP_DLL_PREFIXES = ("avcodec-", "avdevice-", "avfilter-", "avformat-", "avutil-",
                     "swresample-", "swscale-")


def download(url: str, target: Path, attempts: int = 3, timeout: int = 60) -> Path:
    """Fetch `url` to `target`, with a timeout per attempt and a few retries.

    A build step that hangs on a stalled connection is worse than one that fails: it holds a CI job
    for an hour and says nothing. Each attempt writes to a temporary file, so a half-finished
    download can never be mistaken for the archive.
    """
    import urllib.request

    last: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        partial = target.with_suffix(target.suffix + ".part")
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response, open(partial, "wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
            partial.replace(target)
            return target
        except Exception as exc:      # network, timeout, disk
            last = exc
            try:
                partial.unlink()
            except OSError:
                pass
            if attempt < attempts:
                print(f"attempt {attempt} failed ({exc}); retrying")
    raise SystemExit(f"could not download {url}: {last}")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_members(names) -> list:
    """The files worth shipping, from an archive's name list."""
    chosen = []
    for name in names:
        base = Path(name).name
        lowered = base.lower()
        if lowered in KEEP_BINARIES:
            chosen.append(name)
        elif lowered.endswith(".dll") and lowered.startswith(KEEP_DLL_PREFIXES):
            chosen.append(name)
        elif lowered == "license.txt":
            chosen.append(name)
    return sorted(chosen)


def install(archive: Path, target: Path) -> list:
    """Extract the runtime into `target`, flat, and return what was written.

    Two refusals that matter more than they look:

    * the archive's own `LICENSE.txt` must be the LGPL. The licence claim in the notice rests on the
      bytes we ship, so the build checks them rather than trusting the file name: a future re-pin to
      a GPL build now fails here instead of shipping quietly.
    * the target is emptied only of files this tool owns. Flattening into a folder that already holds
      something else used to overwrite whatever shared a name with an archive member.
    """
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        members = select_members(bundle.namelist())
        licence_member = next((m for m in members if Path(m).name.lower() == "license.txt"), None)
        if licence_member is None:
            raise SystemExit("refusing: the archive carries no LICENSE.txt, so its licence is unknown")
        licence_text = bundle.read(licence_member).decode("utf-8", errors="replace")
        if "GNU LESSER GENERAL PUBLIC LICENSE" not in licence_text:
            raise SystemExit("refusing: the archive's LICENSE.txt is not the GNU LGPL")
        allowed = {Path(m).name for m in members}
        strangers = [p.name for p in target.iterdir() if p.name not in allowed]
        if strangers:
            raise SystemExit(f"refusing to write into {target}: it already holds {sorted(strangers)[:5]}")
        written = []
        for member in members:
            data = bundle.read(member)
            destination = target / Path(member).name
            destination.write_bytes(data)
            written.append(destination)
    if not any(p.name.lower() == "ffmpeg.exe" for p in written):
        raise SystemExit("archive does not contain ffmpeg.exe")
    if not any(p.suffix.lower() == ".dll" for p in written):
        raise SystemExit("archive contains no shared libraries; a static build cannot be shipped")
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="dist/HMZVideoStudioPro/ffmpeg",
                        help="where the runtime goes inside the artefact")
    parser.add_argument("--archive", default="", help="use a local archive instead of downloading")
    parser.add_argument("--allow-any-hash", action="store_true",
                        help="skip the hash check (for inspecting a candidate build only)")
    parser.add_argument("--list", action="store_true", help="list what would be extracted")
    args = parser.parse_args(argv)

    archive = Path(args.archive) if args.archive else Path("build/ffmpeg-runtime.zip")
    if not args.archive:
        archive.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading {DOWNLOAD_URL}")
        download(DOWNLOAD_URL, archive)

    digest = sha256_of(archive)
    if not args.allow_any_hash and digest != SHA256:
        raise SystemExit(f"refusing this archive: sha256 {digest} does not match the pinned {SHA256}")

    if args.list:
        with zipfile.ZipFile(archive) as bundle:
            for member in select_members(bundle.namelist()):
                print(member)
        return 0

    written = install(archive, Path(args.target))
    total = sum(p.stat().st_size for p in written)
    print(f"{len(written)} files, {total / 1e6:.1f} MB into {args.target}")
    for path in written:
        print(f"  {path.name:24s} {path.stat().st_size / 1e6:6.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
