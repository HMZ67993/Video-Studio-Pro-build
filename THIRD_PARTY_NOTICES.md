# Third-party notices

This application is a paid, closed-source product. This file records the licence position of the
components that matter for that, and it ships **inside every distribution**: in the MSIX package
payload, in the installer, and next to the portable build, as well as inside the application itself
(About, "Third-party notices").

## PySide6 and Qt

- Component: PySide6 6.12.1 (Qt for Python) and the Qt 6 libraries it ships.
- Licence: LGPL v3, with a GPL v3 option and a commercial option from The Qt Company.
- How this application uses it: **LGPL v3, unmodified.** No Qt or PySide6 source is changed here.
- Where the libraries are in the shipped artefact: the release and Store artefact is a **folder**,
  built with Nuitka `--standalone`. It contains `HMZVideoStudioPro.exe` with the Qt and PySide6
  DLLs beside it in the same folder, together with this notice and the licence texts in
  `LICENSES/`. Nothing is packed into the executable, and nothing is unpacked at launch.
- **The libraries are replaceable.** A user who wants to run the application against a different
  build of Qt can replace the `Qt6*.dll` files in that folder with their own build of the same major
  version and start the application; the program loads the DLLs from its own folder and does not
  restore or verify them. In the MSIX the same folder is installed under `WindowsApps`, which an
  administrator can modify; in the installer and the portable ZIP it is an ordinary folder.
- A single-file build still exists (`build.bat onefile`) for the author's own testing. It is not the
  artefact that is sold or submitted to the Store, and this notice does not apply to it: inside a
  Nuitka one-file executable the Qt libraries are sealed in the binary, and the launcher restores
  them if they are changed.
- What travels with every copy: the LGPL v3 text in `LICENSES/LGPL-3.0.txt` and the GPL v3 text it
  incorporates in `LICENSES/GPL-3.0.txt`, both inside the folder, inside the MSIX package, inside
  the installer, and inside the application itself (About, "Third-party notices").
- Upstream: https://www.qt.io/qt-licensing and https://www.gnu.org/licenses/lgpl-3.0.html

For the record: this project previously used PyQt6, which is GPL v3 or a paid commercial licence
from Riverbank Computing with no LGPL option. A closed-source paid product cannot ship on the GPL
branch, so the binding was moved to PySide6 and PyQt6 is no longer a dependency.

## FFmpeg

- Bundled: the folder artefact contains `ffmpeg/ffmpeg.exe`, `ffmpeg/ffprobe.exe` and the shared
  libraries they load (`avcodec-63`, `avformat-63`, `avfilter-12`, `avutil-61`, `avdevice-63`,
  `swresample-7`, `swscale-10`), plus the build's own `LICENSE.txt`.
- Which build, and why it can be shipped: an FFmpeg configured with `--enable-gpl` (most "essentials"
  builds) is GPL, and a GPL binary cannot go inside a closed-source paid product. The bundled build
  was configured without `--enable-gpl` and without `--enable-nonfree`, which makes it **LGPL v3**,
  and it is a *shared* build: the code lives in DLLs beside the executables, so the libraries stay
  replaceable by the user in the same way the Qt DLLs do.
- Licence texts: the archive's `LICENSE.txt` is the GNU Lesser General Public License version 3 and
  ships at `ffmpeg/LICENSE.txt`. The archive does **not** contain the GNU GPL version 3 text that the
  LGPL incorporates, so this product ships its own copy at `LICENSES/GPL-3.0.txt`, together with
  `LICENSES/FFMPEG-LGPL-3.0.txt`.
- What is not shipped: `ffplay.exe` is in the archive and is not used by this application, so it is
  not included. An unused binary is an unnecessary licence surface.
- The exact bytes are pinned by SHA-256 in `tools/fetch_ffmpeg.py`; a build whose hash differs is
  refused rather than shipped.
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
