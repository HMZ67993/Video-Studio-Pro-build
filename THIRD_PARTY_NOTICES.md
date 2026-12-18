# Third-party notices

This application is a paid, closed-source product. This file records the licence position of the
components that matter for that, and it ships **inside every distribution**: in the MSIX package
payload, in the installer, and next to the portable build, as well as inside the application itself
(About, "Third-party notices").

## PySide6 and Qt

- Component: PySide6 6.12.1 (Qt for Python) and the Qt 6 libraries it ships.
- Licence: LGPL v3, with a GPL v3 option and a commercial option from The Qt Company.
- How this application uses it: **LGPL v3, unmodified.** No Qt or PySide6 source is changed here.
- Where the libraries are in the shipped artefact: the Windows build is a Nuitka one-file
  executable, built with `--onefile-tempdir-spec="{CACHE_DIR}/HMZ-Bytes/VideoStudioPro/{VERSION}"`
  and `--onefile-cache-mode=cached`. On first launch it unpacks its payload to
  `%LOCALAPPDATA%\HMZ-Bytes\VideoStudioPro\<version>\` and **keeps it there**; later launches
  reuse those files instead of unpacking again. The Qt and PySide6 DLLs are inside the executable
  and appear as ordinary files in that folder after the first launch. In the MSIX the same
  executable is installed under `WindowsApps`.
- **They are not replaceable in place, and this notice does not claim they are.** Before reusing
  the unpacked folder the Nuitka one-file launcher compares every file against the payload it
  carries, by size and by timestamp, and unpacks the whole payload again if any of them differs
  (Nuitka, `nuitka/build/static_src/OnefileBootstrap.c`, `checkPayloadCache`). A Qt DLL replaced in
  that folder is therefore restored from the executable on the next launch. Inside the MSIX the
  install folder is not writable by the user either.
- So the bundled Qt libraries are not a "suitable shared library mechanism" in the LGPL's sense:
  the program does not run against a modified copy of the library, because the launcher puts the
  original back. HMZ-Bytes has not yet chosen the route it will take for this - either shipping a
  directory build whose DLLs stay where the user can replace them, or the LGPL's relinking
  alternative - and this paragraph will be replaced when it does. It is written out here rather
  than left implied, because the earlier wording of this notice claimed replaceability the build
  does not provide.
- What does travel with every copy: the LGPL v3 text in `LICENSES/LGPL-3.0.txt` and the GPL v3 text
  it incorporates in `LICENSES/GPL-3.0.txt`, both inside the MSIX package, inside the installer,
  beside the portable build, and inside the application itself (About, "Third-party notices").
- Upstream: https://www.qt.io/qt-licensing and https://www.gnu.org/licenses/lgpl-3.0.html

For the record: this project previously used PyQt6, which is GPL v3 or a paid commercial licence
from Riverbank Computing with no LGPL option. A closed-source paid product cannot ship on the GPL
branch, so the binding was moved to PySide6 and PyQt6 is no longer a dependency.

## FFmpeg

Not bundled, and not installed by the application. FFmpeg is a separate program: the user either
points the app at an `ffmpeg.exe` they already have or asks the app to download one, and the app
then runs it as an external process. FFmpeg builds from gyan.dev are GPL, so keeping it outside the
package is what keeps this product's own licence position clean. Without it the app still edits and
exports video; audio mixing and audio preview are what need it.

## AI runtime (optional)

Not bundled. Captions, cutout and the other model-based tools need a separate runtime the user
downloads on request, stored under `%APPDATA%\HMZVideoStudioPro\`. Without it those tools report
that the model is missing; nothing else changes.

## Other dependencies

cryptography, requests, numpy, Pillow, opencv-python-headless, arabic-reshaper and python-bidi are
pinned in `requirements.txt` and keep their own licences, which permit use in a closed-source
product. Their licence texts ship with the wheels that are installed.
