# -*- coding: utf-8 -*-
"""Build the corresponding-source archive for the FFmpeg that ships in the folder artefact.

The LGPL does not ask for a list of links; it asks for the source that corresponds to the binary you
convey. So the build produces one archive that contains it:

  * FFmpeg at the exact commit the shipped binaries were built from, as a source tarball;
  * FFmpeg-Builds at the exact tag whose scripts and configuration produced them;
  * a README that says which binary this corresponds to, which variant was used, what its configure
    line contains, and how to rebuild and replace the DLLs.

The result is attached to the GitHub release next to the ZIP, so the source travels with the build
rather than being reconstructed from a URL later.

Run from the repository root:  python tools/build_ffmpeg_source.py
Output:                        dist/HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip
"""
from __future__ import annotations

import hashlib
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

# The exact FFmpeg commit inside the shipped build. The release asset is named
# ffmpeg-n9.1-55-g7b14643730-...: 55 commits after the n9.1 tag, at 7b14643730.
FFMPEG_COMMIT = "7b146437302f8fa39c94e26a088cc1b9ca0483fc"
FFMPEG_COMMIT_SHORT = "7b14643730"
FFMPEG_URL = f"https://codeload.github.com/FFmpeg/FFmpeg/tar.gz/{FFMPEG_COMMIT}"

# The build scripts and configuration that produced the binaries.
BUILDS_TAG = "autobuild-2026-12-18-12-47"
BUILDS_URL = f"https://codeload.github.com/FFmpeg-Builds/FFmpeg-Builds/tar.gz/refs/tags/{BUILDS_TAG}"

# The binary this source corresponds to, so nobody has to guess which build a tarball belongs to.
SHIPPED_ASSET = "ffmpeg-n9.1-55-g7b14643730-win64-lgpl-shared-9.1.zip"
SHIPPED_ASSET_SHA256 = "df8dc661e5fcfe83ded255c2bd48114db3491e12c10553f54761ea18eebcbc6f"
VARIANT = "win64-lgpl-shared"

README = f"""# Corresponding source for the FFmpeg shipped with HMZ Video Studio Pro

This archive is the source for the FFmpeg binaries that ship in the folder artefact of HMZ Video
Studio Pro, published to satisfy the GNU Lesser General Public License version 3.

## Which binary this corresponds to

- Shipped files: `ffmpeg/ffmpeg.exe`, `ffmpeg/ffprobe.exe` and the shared libraries
  `avcodec-63.dll`, `avformat-63.dll`, `avfilter-12.dll`, `avutil-61.dll`, `avdevice-63.dll`,
  `swresample-7.dll`, `swscale-10.dll`.
- Upstream archive those binaries came from: `{SHIPPED_ASSET}`
  (SHA-256 `{SHIPPED_ASSET_SHA256}`).
- FFmpeg source: commit `{FFMPEG_COMMIT}` - 55 commits after the `n9.1` tag on the
  `release/9.1` branch. Included here as `FFmpeg-{FFMPEG_COMMIT}.tar.gz`.
- Build scripts and configuration: FFmpeg-Builds tag `{BUILDS_TAG}`.
  Included here as `FFmpeg-Builds-{BUILDS_TAG}.tar.gz`.
- Variant: `{VARIANT}`. Its configuration is assembled from `variants/windows-install-shared.sh`,
  `variants/defaults-lgpl-shared.sh` and `variants/defaults-lgpl.sh` in that tag, which set:

      FF_CONFIGURE="--enable-version3 --disable-debug"
      FF_CONFIGURE+=" --enable-shared --disable-static"

  There is no `--enable-gpl` and no `--enable-nonfree`, which is what makes the result LGPL v3
  rather than GPL, and `--enable-shared` is what keeps the code in replaceable DLLs.

## How to rebuild it

The build is reproducible from the two tarballs here, on Linux with Docker, using the FFmpeg-Builds
tooling at the tag above: `makeimage.sh win64 {VARIANT}` followed by `./build.sh win64 {VARIANT}`.
The build scripts download their own dependencies and toolchains; that is what `makeimage.sh` and the
`images/` directory are for. The resulting `bin/` directory is what ships in the application folder.

## How the libraries are replaced

In the folder artefact - the portable ZIP and the installer build - `ffmpeg/` is an ordinary folder
next to `HMZVideoStudioPro.exe`. Replacing those DLLs with your own build of the same major versions
is enough to run the application against a modified FFmpeg; the program loads them from its own
folder and does not verify or restore them.

The Microsoft Store package (MSIX) does not contain FFmpeg at all: that edition fetches a runtime on
first use, so there is no LGPL binary inside the signed package to replace.
"""


def download(url: str, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {url}")
    urllib.request.urlretrieve(url, target)
    return target


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(target: Path, work_dir: Path | None = None) -> Path:
    """Fetch both tarballs and package them with the README. Returns the archive path."""
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(work_dir) if work_dir else Path(tmp)
        ffmpeg_tar = staging / f"FFmpeg-{FFMPEG_COMMIT}.tar.gz"
        builds_tar = staging / f"FFmpeg-Builds-{BUILDS_TAG}.tar.gz"
        download(FFMPEG_URL, ffmpeg_tar)
        download(BUILDS_URL, builds_tar)

        with tarfile.open(ffmpeg_tar) as probe:      # a source tarball, not a zip
            first = probe.getnames()[0]
        expected = f"FFmpeg-{FFMPEG_COMMIT}"
        if not (first == expected or first.startswith(expected + "/")):
            raise SystemExit(f"refusing: {ffmpeg_tar.name} starts with {first!r}, not {expected!r}")

        sums = [f"{sha256_of(ffmpeg_tar)}  {ffmpeg_tar.name}",
                f"{sha256_of(builds_tar)}  {builds_tar.name}"]

        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            bundle.writestr("README.md", README)
            bundle.writestr("SHA256SUMS.txt", "\n".join(sums) + "\n")
            bundle.write(ffmpeg_tar, ffmpeg_tar.name)
            bundle.write(builds_tar, builds_tar.name)
    return target


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    target = Path(args[0]) if args else Path("dist/HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip")
    archive = build(target)
    print(f"wrote {archive} ({archive.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
