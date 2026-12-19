# Third-party notices

This application is a paid, closed-source product. This file records the licence position of the
components that matter for that, and it ships **inside every distribution**: in the MSIX package
payload, in the installer, and next to the portable build, as well as inside the application itself
(About, "Third-party notices").

## The licence you accept when you use this product

`EULA.md` is the end-user licence agreement for this application. It ships in the folder artefact,
inside the MSIX package, inside the installer, and it is reachable from the About window. It is not a
third-party notice; it is here so that every package carries the terms it is sold under as well as
the terms of the components inside it.

## PySide6 and Qt

- Component: PySide6 6.12.1 (Qt for Python) and the Qt 6 libraries it ships.
- Licence: LGPL v3, with a GPL v3 option and a commercial option from The Qt Company.
- How this application uses it: **LGPL v3, unmodified.** No Qt or PySide6 source is changed here.
- Where the libraries are in the shipped artefact: the release and Store artefact is a **folder**,
  built with Nuitka `--standalone`. It contains `HMZVideoStudioPro.exe` with the Qt and PySide6
  DLLs beside it in the same folder, together with this notice and the licence texts in
  `LICENSES/`. Nothing is packed into the executable, and nothing is unpacked at launch.
- **The libraries are replaceable in the portable ZIP and in the installer build.** A user who wants
  to run the application against a different build of Qt can replace the `Qt6*.dll` files in that
  folder with their own build of the same major version and start the application; the program loads
  the DLLs from its own folder and does not restore or verify them.
- **Which LGPL v3 route this is.** The replaceable shared libraries are route **§4(d)(1)** - the
  library is used under a form the user can replace - and that is what the ZIP and the installer
  provide. The alternative route, **§4(d)(0)**, requires conveying the Minimal Corresponding Source
  together with the Corresponding Application Code in a form and under terms that permit relinking;
  this product does not use that route. See the MSIX note below for where that leaves the Store
  package.
- **What every buyer is entitled to, and where to get it.** Every buyer, including one who bought from
  the Microsoft Store, can download the same program free of charge from
  https://hmzbytes.gumroad.com as a ZIP or an installer, and in those the Qt libraries are ordinary
  files that can be replaced; the Store package is a convenience, never the only way to obtain the
  program.
- **Which Qt version ships, and where its source is.** PySide6 `6.12.1` with Qt `6.12.1`, pinned in
  `requirements.txt` and in `build.bat`; the application prints the version it actually loaded in its
  About window, so this line cannot drift from the binaries.
  - Qt `6.12.1`: https://download.qt.io/official_releases/qt/6.12/6.12.1/single/ (per-module archives
    at `.../6.12.1/submodules/`), repositories at
    https://code.qt.io/cgit/qt/qtbase.git/tag/?h=v6.12.1 and the other `qt/*` repositories.
  - PySide6 `6.12.1`: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/
    and https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1.
- **The application code, in a form you can relink.** Every release attaches
  `HMZVideoStudioPro_Application_Source.zip`: the application's source modules, the exact dependency
  pins in `requirements.txt`, and the build scripts (`build.bat`, the workflow, the packaging scripts)
  that produced the shipped artefact. With that and a modified Qt you can rebuild the program, or
  replace the Qt files in the folder as `RELINK.md` describes. It is attached to every release next
  to the download, not kept in a private repository.
- **`RELINK.md` is written for the buyer**, not for the author: which files are Qt and which are the
  application, how to swap a compatible Qt, how to rebuild from source, and what a correct result
  looks like. It ships in the folder artefact and inside the MSIX, and it is in the source archive.
- **Which channel ships what** is published as `SHIPMENT_MANIFEST.md`, generated at build time from
  the folder artefact rather than written by hand: the ZIP and the installer carry the bundled
  runtime, the Store package does not.
- **In the signed MSIX package they are not replaceable, and this notice does not claim otherwise.**
  Windows protects `WindowsApps`, the package payload is signed, and swapping a DLL inside it breaks
  that signature and can be repaired or rolled back by Windows or the Store. Nobody has tested a
  replacement inside a signed package here, so no promise is made about it. The route that does work
  is the plain folder build - the ZIP and the installer carry the same binaries in an ordinary
  folder - and that is the supported way to run this application against your own build of Qt or
  FFmpeg.
- A single-file build still exists (`build.bat onefile`) for the author's own testing. It is not the
  artefact that is sold or submitted to the Store, and this notice does not apply to it: inside a
  Nuitka one-file executable the Qt libraries are sealed in the binary, and the launcher restores
  them if they are changed.
- What travels with every copy: the LGPL v3 text in `LICENSES/LGPL-3.0.txt` and the GPL v3 text it
  incorporates in `LICENSES/GPL-3.0.txt`, both inside the folder, inside the MSIX package, inside
  the installer, and inside the application itself (About, "Third-party notices").
- Copyright: Qt and PySide6 are copyright The Qt Company Ltd. and the Qt and PySide6 contributors,
  licensed to this product under the GNU Lesser General Public License version 3. FFmpeg is
  copyright the FFmpeg developers, under the GNU Lesser General Public License version 2.1 or later.
  These lines also appear in the application's About window.
- Upstream: https://www.qt.io/qt-licensing and https://www.gnu.org/licenses/lgpl-3.0.html

For the record: this project previously used PyQt6, which is GPL v3 or a paid commercial licence
from Riverbank Computing with no LGPL option. A closed-source paid product cannot ship on the GPL
branch, so the binding was moved to PySide6 and PyQt6 is no longer a dependency.

## FFmpeg

- Bundled: the folder artefact contains `ffmpeg/ffmpeg.exe`, `ffmpeg/ffprobe.exe` and the shared
  libraries they load (`avcodec-63`, `avformat-63`, `avfilter-12`, `avutil-61`, `avdevice-63`,
  `swresample-7`, `swscale-10`), plus the build's own `LICENSE.txt`.
- Which build, and why it can be shipped: FFmpeg itself is licensed under the **GNU Lesser General
  Public License, version 2.1 or later** - that is its own statement, not a version this product
  chooses. A build configured with `--enable-gpl` (most "essentials" builds) adds GPL-only parts and
  the whole binary becomes GPL, which cannot go inside a closed-source paid product. The bundled
  build was configured without `--enable-gpl` and without `--enable-nonfree`, and with
  `--enable-version3`, so it is conveyed here under **LGPL v3**: the "or later" in FFmpeg's own
  licence is what allows that, and the version 3 text is the one that ships with it. It is a *shared*
  build, so the FFmpeg code lives in DLLs beside the executables.
- Licence texts: the archive's `LICENSE.txt` is the GNU Lesser General Public License version 3 and
  ships at `ffmpeg/LICENSE.txt`. The archive does **not** contain the GNU GPL version 3 text that the
  LGPL incorporates, so this product ships its own copy at `LICENSES/GPL-3.0.txt`, together with
  `LICENSES/FFMPEG-LGPL-3.0.txt`.
- What is not shipped: `ffplay.exe` is in the archive and is not used by this application, so it is
  not included. An unused binary is an unnecessary licence surface.
- Exact build shipped: FFmpeg `release/9.1`, commit `7b14643730` (the asset is named
  `ffmpeg-n9.1-55-g7b14643730-win64-lgpl-shared-9.1.zip`), produced by FFmpeg-Builds at the release
  tag `autobuild-2026-12-18-12-47`.
- **Where the corresponding source is.** The LGPL requires the source for the shipped binary to be
  available, so here is the route, concretely:
  - FFmpeg itself: https://github.com/FFmpeg/FFmpeg at commit `7b14643730`, or the release tarball
    for the 9.1 branch from https://ffmpeg.org/releases/.
  - The scripts and the exact configuration that produced this build:
    https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/autobuild-2026-12-18-12-47
  - `tools/fetch_ffmpeg.py` in this repository records the pinned URL and SHA-256, so anyone can
    fetch the same archive and check it.
  This application runs `ffmpeg.exe` as a separate process; it does not link the FFmpeg libraries
  into itself. So the FFmpeg obligation here is the one for conveying the binaries: the
  corresponding source, available as described above and shipped with the release (see the next
  point). Replacing the DLLs is a convenience of the shared build, not the thing the licence
  depends on for FFmpeg. The replaceable-library route belongs to Qt, described in its own section.
  If a link above ever stops working, ask and the source for this build will be supplied directly.
- **The source archive itself travels with the release.** Every tagged release attaches
  `HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip`, built by `tools/build_ffmpeg_source.py` from
  the same pinned commit: the FFmpeg source tarball, the FFmpeg-Builds scripts at that tag, a README
  naming the exact binary it corresponds to, and SHA-256 sums of both tarballs. It is attached next
  to the ZIP on the release page, so the source is delivered with the object code rather than
  reconstructed from a URL later. See https://github.com/HMZ67993/Video-Studio-Pro/releases.
- **The editions differ on purpose.** The portable ZIP and the installer carry this runtime; the
  Microsoft Store package (MSIX) does not bundle the runtime this application uses, and downloads one
  into the user's own profile on first use. That is what this notice can state: Qt's own multimedia
  backend ships its own FFmpeg-derived code inside Qt's plugin, and that code is part of Qt's
  distribution, covered by Qt's licence and the Qt source reference above - it is not a copy of the
  `ffmpeg/` runtime described here, and this application neither ships nor updates it.
- The exact bytes are pinned by SHA-256 in `tools/fetch_ffmpeg.py`, together with a fixed release
  URL rather than the rolling "latest" tag, so the URL and the hash describe the same build
  permanently; a different archive is refused rather than shipped.
- The portable single-file build (`build.bat onefile`) does not bundle FFmpeg; it still offers to
  download it, as before.

## AI runtime (optional)

Not bundled. Captions, cutout and the other model-based tools need a separate runtime the user
downloads on request, stored under `%APPDATA%\HMZVideoStudioPro\`. Without it those tools report
that the model is missing; nothing else changes.

## Other dependencies

cryptography, requests, numpy, Pillow, opencv-python-headless, arabic-reshaper and python-bidi are
pinned in `requirements.txt` and keep their own licences, which permit use in a closed-source
product. Their licence texts ship with the wheels that are installed.
