# Relinking and rebuilding HMZ Video Studio Pro with your own Qt

This file is for the person who bought the program and wants to run it against a modified or
compatible build of Qt. It says which files are Qt, which are the application, how to swap one, how
to rebuild the program from source, and what a correct result looks like.

## What is what

**Qt and PySide6.** In the folder you downloaded these are ordinary files next to
`HMZVideoStudioPro.exe`:

- `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`, `Qt6Network.dll`, `Qt6Multimedia.dll` and the other
  `Qt6*.dll` files;
- `PySide6/` - the Python binding, its plugins (`PySide6/plugins/platforms/qwindows.dll` and the
  rest) and its own DLLs;
- `python3*.dll` and the Python standard library that PySide6 runs on.

**The application.** Everything else: `HMZVideoStudioPro.exe`, the `video_studio*.py` modules
compiled into it, the `Assets` folder, the icons, `THIRD_PARTY_NOTICES.md`, `EULA.md`, `LICENSES/`
and - in the ZIP and installer editions only - `ffmpeg/`.

**FFmpeg** is a separate program this application runs as a child process. It is not linked into the
application, so replacing it is only a matter of putting different files in `ffmpeg/`. The Microsoft
Store package does not bundle it; that edition downloads one into your own profile on first use, and
Qt's own multimedia backend inside that package is Qt's distribution, not this runtime.

## Swap a compatible Qt without rebuilding

1. Install or build a Qt of the same major and minor version (6.12) with the same Python binding
   (PySide6 6.12.1), for Windows x64.
2. Close the application.
3. Copy your `Qt6*.dll` files and your `PySide6` folder over the ones in the program folder. Keep the
   folder layout: the plugins stay under `PySide6/plugins/`.
4. Start `HMZVideoStudioPro.exe`. Open About: the window prints the Qt and PySide6 versions the
   process actually loaded, so you can see at a glance whether your build is the one running.

If the application does not start, the most common causes are a different major version of Qt, a
missing `qwindows.dll` under `PySide6/plugins/platforms/`, or a PySide6 built for a different Python
version. Nothing is restored or verified behind your back: the program loads what is in its folder.

## Rebuild the application from source

You need Windows 10/11 x64 and Python 3.12 x64.

1. Unpack `HMZVideoStudioPro_Application_Source.zip`.
2. `python -m pip install -r requirements.txt` - the pins are exact, and they are the versions the
   shipped build used.
3. `build.bat` builds the folder artefact: Nuitka `--standalone`, the Qt libraries beside the EXE,
   the notices, the licences and the bundled FFmpeg. `build.bat onefile` builds a single-file EXE for
   testing, which is not the distributed form.
4. To build against your own Qt instead of the pinned one, install your PySide6 6.12.1 build into the
   build environment before step 3, or edit the `PySide6==6.12.1` pin in `requirements.txt` to your
   own build of the same version. Nuitka copies the Qt it finds in the environment into the artefact.
5. `dist\HMZVideoStudioPro\` is the result. `dist\HMZVideoStudioPro_Windows_x64.zip` is the same
   folder zipped.

The build script runs the test suite and then the compiled program's own self-test before it reports
success, so a build that cannot start fails there rather than on your machine.

## The acceptance test

"It starts" is not the test. A swapped build that starts could still be the old one. The test is that
the application reports the files it loaded, and that those are yours, and that it then does real
work. Do this in order.

1. Close the application and replace the Qt files as described above.
2. Note the hash of the file you installed:

       Get-FileHash C:\path\to\your\Qt6Core.dll -Algorithm SHA256

3. Start `HMZVideoStudioPro.exe` and open About. Under the version line the window prints two lines:

       Qt6Core: C:\path\to\Qt6Core.dll sha256=<64 hex characters>
       Qt6Widgets: C:\path\to\Qt6Widgets.dll sha256=<64 hex characters>

   The path must be the file you installed, and the hash must equal the one from step 2. If the
   window says `path not determinable` instead, it also says why, and the same block in the log says
   the same thing: that is the honest answer on a layout where the process cannot name its own
   module, not a pass.

4. The same block is written to `%APPDATA%\HMZVideoStudioPro\qt-provenance.log`, labelled
   `[startup]` when the program starts and `[about]` when you open About. A third block, `[export]`,
   is written at the moment an export begins, so the export you are looking at is tied to the Qt that
   produced it.

5. Play a few seconds in the preview, then export a short clip that has audio. The export must
   finish, the file must play with sound, and the `[export]` block in the log must show your Qt's
   path and hash.

**The line that proves it** is this one, with your path and your hash in it:

    Qt6Core: <the file you installed> sha256=<the hash you measured>

If you rebuilt the application rather than only swapping files, its own self-test is the second half
of the proof: run `HMZVideoStudioPro.exe --selftest --selftest-out selftest.txt`, and the last line of
`selftest.txt` must read `RESULT PASS`.

If that line names your file with your hash, and the preview played and the export completed with
sound, the replacement worked. If the line names the shipped file instead, the application is still
running the old Qt and the replacement did not take.

## Where the source of the components is

- Qt 6.12.1: https://download.qt.io/official_releases/qt/6.12/6.12.1/single/ (per-module archives at
  `.../6.12.1/submodules/`), repositories at https://code.qt.io/cgit/qt/qtbase.git/tag/?h=v6.12.1 and
  the other `qt/*` repositories.
- PySide6 6.12.1: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/ and
  https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1.
- FFmpeg for the bundled runtime: the corresponding-source archive attached to every release, and the
  routes named in `THIRD_PARTY_NOTICES.md`.
- The application itself: `HMZVideoStudioPro_Application_Source.zip`, attached to every release.
