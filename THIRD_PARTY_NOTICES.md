# Third-party notices

This application is distributed as a paid, closed-source product. The notices below record the
licence position of the components that matter for that decision, so it lives in the repository
rather than in a conversation.

## PySide6 and Qt

- Component: PySide6 6.12.1 (Qt for Python) and the Qt 6 libraries it ships.
- Licence: LGPL v3, with a GPL v3 option and a commercial option from The Qt Company.
- How this application uses it: **LGPL v3**, unmodified. The Qt libraries are used as separate,
  dynamically linked shared libraries, which is what the LGPL requires; nothing in this repository
  modifies Qt or PySide6 source, and the libraries are not statically linked into the executable.
- Obligations we keep: the licence text is included with the distribution, the use of the library
  is stated here, and a user can replace the Qt libraries with their own build (they are ordinary
  DLLs beside the executable, not merged into it).
- Upstream: https://www.qt.io/qt-licensing and https://www.gnu.org/licenses/lgpl-3.0.html

Note for the record: this project previously used PyQt6, which is GPL v3 or a paid commercial
licence from Riverbank Computing, with no LGPL option. A closed-source paid product cannot ship on
the GPL branch, so the Qt binding was moved to PySide6 and PyQt6 is no longer a dependency.

## FFmpeg

Not bundled. FFmpeg is a separate program the user downloads or selects, and the application runs it
as an external process. FFmpeg builds from gyan.dev are GPL, so keeping it outside the package is
what keeps this product's own licence position clean.

## Other dependencies

The remaining runtime libraries (cryptography, requests, numpy, Pillow, opencv-python-headless,
arabic-reshaper, python-bidi) are pinned in `requirements.txt` and keep their own licences, which
permit use in a closed-source product. Their licence texts ship with the wheels that are installed.
