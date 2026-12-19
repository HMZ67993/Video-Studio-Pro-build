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
the application reports the file it loaded, that the file is yours, that the report comes from the
run you just started, and that it then does real work.

**What is covered, and what the verification turns on.** The report measures `Qt6Core`, `Qt6Widgets`
and `Qt6Multimedia`. Verification turns on the first two only: those must be confirmed. `Qt6Multimedia`
is recorded as evidence, not required - the application loads it only when a media path that needs it
runs, so before that its line may legitimately read `loaded library unverified (Qt6Multimedia.dll is
not loaded in this process)`, and that does not fail the test. No other Qt library is measured, and
no claim is made about any other.

**Before you begin.** Close every running instance of the application. A second copy still running
holds the old libraries, and its output would be about the old build.

1. Replace the Qt files as described above.
2. Measure the hash of the file you installed, before you launch anything:

       Get-FileHash C:\path\to\your\Qt6Core.dll -Algorithm SHA256

   Do not change, move or re-sign that file during the test. If you rebuild it halfway through, the
   hash you wrote down is no longer the hash of what is on disk and the comparison proves nothing.
3. Start `HMZVideoStudioPro.exe` and note the **run id** it prints, both in About and in the log. It
   looks like `run-12345-1a2b3c4d5e6-9f8a7b6c`: the process id, when that process started, and a
   random suffix. The id must be one that did not exist before you started this test - the log is
   cumulative, so an old id in it proves nothing.
4. Keep that one instance running for the whole test. Every line below must carry that same run id.
5. Open About. Under the version line the window prints three lines, each beginning with the run id:

       [run-...] Qt6Core: C:\path\to\Qt6Core.dll sha256=<64 hex characters> (loaded module, named by Windows)
       [run-...] Qt6Widgets: C:\path\to\Qt6Widgets.dll sha256=<64 hex characters> (loaded module, named by Windows)
       [run-...] Qt6Multimedia: ...

   `Qt6Core` and `Qt6Widgets` must name the files you installed, with the hashes you measured in
   step 2. The `Qt6Multimedia` line may read `loaded library unverified (not loaded in this process)`
   at this point; that is expected and is not a failure. See step 8 if you want to check it too.
6. Play a few seconds of the preview, then export a short clip that has audio. The export must finish
   and the file must play with sound.
7. Read `%APPDATA%\HMZVideoStudioPro\qt-provenance.log`. It holds three blocks from that one run:
   `[startup]`, `[about]` and `[export]`, each headed with the run id. All three must carry the same
   id, and that id must be the one you noted in step 3.

**The rule, stated so it does not depend on judgement.** The verification passes only if, in one run:

- `Qt6Core` and `Qt6Widgets` each have a path named by Windows, not a file found on disk;
- each of those paths is the file you installed, and its hash equals the hash you measured in step 2;
- `Qt6Multimedia` is **not** part of this rule: it is evidence, and its absence or `unverified` line
  does not fail anything;
- the `[startup]`, `[about]` and `[export]` blocks carry the same run id, and that id did not exist
  before the test began;
- the preview played and the export completed with sound.

If any of the `Qt6Core` or `Qt6Widgets` conditions is missing, the verification has **failed**. A
required library with no OS-confirmed path is a failure, not a partial pass. `loaded library unverified`
for `Qt6Core` or `Qt6Widgets` is a failure, with the reason in brackets. A hash with no OS-confirmed path beside it - `package on disk` - is a
statement about a file, not about the process, and does not count.

**The line that proves it** is this one, with your run id, your path and your hash in it:

    [run-...] Qt6Core: <the file you installed> sha256=<the hash you measured> (loaded module, named by Windows)

If it names the shipped file instead, the application is still running the old Qt and the replacement
did not take.

8. **If you also want a claim about Qt6Multimedia**, make it its own check: play a preview with
   sound, then reopen About in the same run. If the audio path loaded the library, its line now names
   the file and its hash, and you can compare it with `Get-FileHash` of the multimedia file you
   installed. If it still reads `loaded library unverified`, loading was not confirmed; nothing follows
   from that about whether the application uses it, no conclusion can be drawn either way, and no
   claim is made about it. The export block written when an export starts
   is recorded before the export runs, so it is not where a multimedia check belongs.

If you rebuilt the application rather than only swapping files, its own self-test is the second half
of the proof: run `HMZVideoStudioPro.exe --selftest --selftest-out selftest.txt`, and the last line of
`selftest.txt` must read `RESULT PASS`.

## Where the source of the components is

- Qt 6.12.1: https://download.qt.io/official_releases/qt/6.12/6.12.1/single/ (per-module archives at
  `.../6.12.1/submodules/`), repositories at https://code.qt.io/cgit/qt/qtbase.git/tag/?h=v6.12.1 and
  the other `qt/*` repositories.
- PySide6 6.12.1: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/ and
  https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1.
- FFmpeg for the bundled runtime: the corresponding-source archive attached to every release, and the
  routes named in `THIRD_PARTY_NOTICES.md`.
- The application itself: `HMZVideoStudioPro_Application_Source.zip`, attached to every release.
