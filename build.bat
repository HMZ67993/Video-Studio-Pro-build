@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
title HMZ Video Studio Pro - Local Windows Build

set "APP_NAME=HMZVideoStudioPro"
set "ENTRY=video_studio.py"
set "PYTHON_VERSION=3.12"
set "VENV=%CD%\.hmz_build_venv"
set "PY=%VENV%\Scripts\python.exe"
set "BUILD_DIR=%CD%\build"
set "DIST_DIR=%CD%\dist"
set "AI_DIR=%CD%\.hmz_ai_runtime_stage"
set "TEST_APPDATA=%BUILD_DIR%\selftest-appdata"
set "UNIT_TEST_APPDATA=%BUILD_DIR%\unit-test-appdata"
set "SELFTEST_FILE=%BUILD_DIR%\selftest-ai.txt"
rem Shipping artefact is a directory: the EXE with the Qt DLLs beside it, so the libraries stay
rem replaceable, which is what the LGPL asks for and what a single self-extracting file cannot give.
rem Pass "onefile" as the first argument to build the old single-file EXE for local testing.
set "BUILD_KIND=%~1"
if "%BUILD_KIND%"=="" set "BUILD_KIND=standalone"
set "BUILD_CHANNEL=%~2"
if /i not "%BUILD_CHANNEL%"=="preview" if /i not "%BUILD_CHANNEL%"=="production" (
    echo [ERROR] Choose an explicit trust channel: build.bat [standalone^|onefile] [preview^|production]
    goto :failed
)
for /f "delims=" %%b in ('git branch --show-current 2^>nul') do set "GIT_BRANCH=%%b"
if /i "%BUILD_CHANNEL%"=="preview" if /i not "%GIT_BRANCH:~0,8%"=="preview/" (
    echo [ERROR] Preview builds are allowed only from a preview/* Git branch. Current branch: %GIT_BRANCH%
    goto :failed
)
if /i "%BUILD_CHANNEL%"=="production" if /i "%GIT_BRANCH:~0,8%"=="preview/" (
    echo [ERROR] A preview/* branch cannot build against Production. Choose the Preview channel.
    goto :failed
)

echo ============================================================
echo  HMZ Video Studio Pro - LOCAL BUILD
echo  Python 3.12 x64 / Nuitka / Separate AI runtime
echo ============================================================
echo.

rem ------------------------------------------------------------
rem 1) Require the same Python ABI used by the published AI wheels.
rem    Do not silently build with Python 3.13/3.14 or 32-bit Python.
echo [1/10] Checking Python 3.12 x64 ...
where py >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python Launcher "py" was not found.
    echo Install Python 3.12 x64 from python.org and enable the Python Launcher.
    goto :failed
)
py -3.12 -c "import sys,struct; print('Python:',sys.version); print('Architecture:',struct.calcsize('P')*8,'bit'); raise SystemExit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 (
    echo [ERROR] Python 3.12 x64 is required. This build intentionally rejects other versions.
    goto :failed
)

if not exist "%ENTRY%" (
    echo [ERROR] Entry point not found: %ENTRY%
    goto :failed
)
if not exist "icon.ico" (
    echo [ERROR] icon.ico was not found beside build.bat.
    goto :failed
)

rem ------------------------------------------------------------
rem 2) Always use a clean isolated virtual environment. This avoids
rem    mixing globally installed packages or another Python version.
echo.
echo [2/10] Preparing isolated build environment ...
if exist "%VENV%" rmdir /s /q "%VENV%"
if not exist "%BUILD_DIR%" mkdir "%BUILD_DIR%"
py -3.12 -m venv "%VENV%"
if errorlevel 1 goto :failed
if not exist "%PY%" (
    echo [ERROR] Virtual environment Python was not created.
    goto :failed
)
"%PY%" -m pip install --disable-pip-version-check --upgrade "pip==26.3"
if errorlevel 1 goto :failed

rem ------------------------------------------------------------
rem 3) Pin the build stack to the versions used by the successful
rem    Windows/Python 3.12 build. This prevents surprise major upgrades.
echo.
echo [3/10] Installing pinned application/build dependencies ...
(
 echo PySide6==6.12.1
 echo cryptography==50.0.2
 echo opencv-python-headless==5.0.0.93
 echo numpy==2.5.4
 echo Pillow==13.0.0
 echo arabic-reshaper==3.1.0
 echo python-bidi==0.6.12
 echo nuitka==4.3.5
 echo ordered-set==4.1.0
 echo zstandard==0.25.0
 echo pytest==9.2.0
) > "%BUILD_DIR%\local-build-constraints.txt"
if not exist "%BUILD_DIR%" mkdir "%BUILD_DIR%"
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt -c "%BUILD_DIR%\local-build-constraints.txt"
if errorlevel 1 (
    echo [ERROR] Installing the pinned application/build dependencies failed.
    goto :failed
)
"%PY%" -m pip check
if errorlevel 1 (
    echo [ERROR] Dependency conflict detected in the isolated build environment.
    goto :failed
)

rem ------------------------------------------------------------
rem 4) Install the separate AI runtime into a target folder.
rem    It is NOT embedded in the main EXE. Exact direct versions and
rem    Python 3.12 wheels keep the runtime ABI aligned with the EXE.
echo.
echo [4/10] Building the separate Python 3.12 AI runtime ...
if exist "%AI_DIR%" rmdir /s /q "%AI_DIR%"
mkdir "%AI_DIR%"
(
 echo faster-whisper==1.2.1
 echo ctranslate2==4.8.5
 echo onnxruntime==1.31.1
 echo huggingface-hub==0.36.2
 echo numpy==2.5.4
) > "%BUILD_DIR%\local-ai-constraints.txt"
"%PY%" -m pip install --disable-pip-version-check --target "%AI_DIR%" -r requirements-ai.txt -c "%BUILD_DIR%\local-ai-constraints.txt"
if errorlevel 1 (
    echo [ERROR] Creating the separate AI runtime failed.
    goto :failed
)
"%PY%" -c "import sys; sys.path.insert(0, r'%AI_DIR%'); import asyncio, ctypes.wintypes, faster_whisper, ctranslate2, onnxruntime; print('AI imports OK | faster-whisper', faster_whisper.__version__ if hasattr(faster_whisper,'__version__') else 'loaded', '| ctranslate2', ctranslate2.__version__, '| onnxruntime', onnxruntime.__version__)"
if errorlevel 1 (
    echo [ERROR] AI runtime import test failed before compiling the EXE.
    goto :failed
)
echo local-build> "%AI_DIR%\.hmz_ai_runtime_ready"

rem ------------------------------------------------------------
rem 5) Resolve compiler. Prefer MSVC; otherwise use Nuitka's MinGW64
rem    on Python 3.12. No GitHub Actions dependency.
echo.
echo [5/10] Checking C compiler ...
set "CC_ARG="
set "VS_PATH="
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if exist "%VSWHERE%" (
    for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS_PATH=%%i"
)
if defined VS_PATH (
    echo MSVC Build Tools found.
    set "CC_ARG=--msvc=latest"
) else (
    echo MSVC not found. Nuitka will use MinGW64 ^(first build needs internet^).
    set "CC_ARG=--mingw64"
)

rem ------------------------------------------------------------
rem 6) Version/configuration.
echo.
echo [6/10] Preparing version and application configuration ...
for /f "delims=" %%v in ('"%PY%" tools\print_version.py') do set "APP_VER=%%v"
for /f "delims=" %%v in ('"%PY%" tools\print_version.py --four') do set "FILE_VER=%%v"
if not defined APP_VER (
    echo [ERROR] Could not read application version.
    goto :failed
)
if not defined FILE_VER (
    echo [ERROR] Could not read Windows file version.
    goto :failed
)
rem Keep the repository configurable for the app's online AI-runtime installer.
rem Leave HMZ_AI_REPOSITORY empty for a local/offline build.
"%PY%" -c "import json,os; json.dump({'repository':os.environ.get('HMZ_AI_REPOSITORY','').strip()},open('hmz_ai_config.json','w',encoding='utf-8'))"
if errorlevel 1 goto :failed
"%PY%" tools\write_version_iss.py
if errorlevel 1 (
    echo [ERROR] Could not write build\version.iss from APP_VERSION.
    goto :failed
)
echo Version: %APP_VER%  File version: %FILE_VER%
rem Trust configuration is mandatory and explicit. Never infer Production from a missing file.
if /i "%BUILD_CHANNEL%"=="preview" (
    set "PREVIEW_API=https://hmz-license-server-preview.hmz-bytes.workers.dev"
    for /f "delims=" %%k in ('powershell -NoProfile -Command "(Invoke-RestMethod -Uri '!PREVIEW_API!/api/v1/public-key' -TimeoutSec 20).public_key_b64"') do set "PREVIEW_KEY=%%k"
    if not defined PREVIEW_KEY (
        echo [ERROR] Could not obtain the Preview public key from the Preview Worker.
        goto :failed
    )
    "%PY%" tools\stamp_release.py --from-git --channel preview --api-base "!PREVIEW_API!" --license-key-b64 "!PREVIEW_KEY!" --entitlement-key-b64 "!PREVIEW_KEY!"
) else (
    "%PY%" tools\stamp_release.py --from-git --channel production
)
if errorlevel 1 (
    echo [ERROR] Could not stamp the requested trust channel.
    goto :failed
)
"%PY%" -c "import video_studio_build_info as b,sys; expected='%BUILD_CHANNEL%'; assert b.RELEASE_CHANNEL == expected, (b.RELEASE_CHANNEL, expected); print('Trust channel verified:', b.RELEASE_CHANNEL, '| API:', b.API_BASE)"
if errorlevel 1 (
    echo [ERROR] Generated build trust configuration does not match the requested channel.
    goto :failed
)

rem ------------------------------------------------------------
rem 7) Unit tests before compilation.
rem    Use a clean temporary APPDATA so a previously installed AI runtime
rem    on this PC cannot leak into tests that verify the missing-runtime case.
echo.
echo [7/10] Running unit tests in an isolated user-data folder ...
if exist "%UNIT_TEST_APPDATA%" rmdir /s /q "%UNIT_TEST_APPDATA%"
mkdir "%UNIT_TEST_APPDATA%"
if errorlevel 1 goto :failed
set "OLD_APPDATA=%APPDATA%"
set "APPDATA=%UNIT_TEST_APPDATA%"
set "QT_QPA_PLATFORM=offscreen"
"%PY%" -m pytest -q tests
set "TEST_EXIT=%ERRORLEVEL%"
set "APPDATA=%OLD_APPDATA%"
set "QT_QPA_PLATFORM="
if not "%TEST_EXIT%"=="0" (
    echo [ERROR] Unit tests failed. Build stopped.
    goto :failed
)

rem ------------------------------------------------------------
rem 8) Compile the lean EXE. asyncio and ctypes.wintypes are explicit
rem    because external AI wheels import these stdlib modules lazily.
echo.
echo [8/10] Compiling with Nuitka (%BUILD_KIND%) ...
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
if exist "%DIST_DIR%" rmdir /s /q "%DIST_DIR%"
mkdir "%BUILD_DIR%"
mkdir "%DIST_DIR%"
rem The AI target is recreated after cleaning build; preserve it temporarily.
mkdir "%BUILD_DIR%\ai_runtime"
"%PY%" -c "import os,shutil; shutil.copytree(r'%AI_DIR%',r'%BUILD_DIR%\ai_runtime',dirs_exist_ok=True)"
if errorlevel 1 (
    echo [ERROR] Could not restore the prepared AI runtime after cleaning build.
    goto :failed
)

if /i "%BUILD_KIND%"=="onefile" (
    set "PACK_FLAGS=--onefile --onefile-tempdir-spec={CACHE_DIR}/HMZ-Bytes/VideoStudioPro/{VERSION} --onefile-cache-mode=cached"
    set "APP_EXE=%DIST_DIR%\%APP_NAME%.exe"
    rem The single-file build ships no FFmpeg on purpose: it offers the user a download instead, so
    rem a missing runtime is a warning there, not a build failure.
    set "SELFTEST_EXTRA="
) else (
    set "PACK_FLAGS=--standalone"
    set "APP_EXE=%DIST_DIR%\%APP_NAME%\%APP_NAME%.exe"
    rem The folder artefact carries its own FFmpeg. If it is missing or will not run, the build stops.
    set "SELFTEST_EXTRA=--require-ffmpeg"
)

"%PY%" -m nuitka ^
  %PACK_FLAGS% ^
  --enable-plugin=pyside6 ^
  --include-qt-plugins=sensible,multimedia ^
  --include-module=PySide6.QtMultimedia ^
  --windows-console-mode=disable ^
  --output-dir=build ^
  --output-filename=%APP_NAME%.exe ^
  --report=build\nuitka-report.xml ^
  --company-name="HMZ-Bytes" ^
  --product-name="HMZ Video Studio Pro" ^
  --file-description="HMZ Video Studio Pro" ^
  --file-version=%FILE_VER% ^
  --product-version=%FILE_VER% ^
  --include-module=video_studio_guide_more ^
  --include-module=video_studio_record ^
  --include-module=video_studio_home ^
  --include-module=video_studio_recent ^
  --include-module=video_studio_ai_runtime ^
  --include-module=video_studio_stabilization ^
  --include-package=arabic_reshaper ^
  --include-package=bidi ^
  --include-package=asyncio ^
  --include-module=ctypes.wintypes ^
  --nofollow-import-to=tests ^
  --nofollow-import-to=tools ^
  --nofollow-import-to=pytest ^
  --nofollow-import-to=tkinter ^
  --assume-yes-for-downloads ^
  --remove-output ^
  --include-data-files=hmz_ai_config.json=hmz_ai_config.json ^
  --windows-icon-from-ico=icon.ico ^
  --include-data-files=icon.ico=icon.ico ^
  %CC_ARG% ^
  %ENTRY%
if errorlevel 1 (
    echo [ERROR] Nuitka compilation failed.
    goto :failed
)
if /i "%BUILD_KIND%"=="onefile" (
    if not exist "%BUILD_DIR%\%APP_NAME%.exe" (
        echo [ERROR] Nuitka did not produce the expected EXE.
        goto :failed
    )
    copy /y "%BUILD_DIR%\%APP_NAME%.exe" "%DIST_DIR%\%APP_NAME%.exe" >nul
    if errorlevel 1 goto :failed
) else (
    rem Nuitka names the folder after the script it compiled (video_studio.py -> video_studio.dist).
    rem --output-filename only names the EXE inside it, so looking for the product name found nothing
    rem on a build that had in fact succeeded. Take whatever .dist folder Nuitka produced.
    set "STAGE_DIR="
    for /d %%D in ("%BUILD_DIR%\*.dist") do set "STAGE_DIR=%%~fD"
    if not defined STAGE_DIR (
        echo [ERROR] Nuitka did not produce a standalone folder.
        goto :failed
    )
    if not exist "%STAGE_DIR%\%APP_NAME%.exe" (
        echo [ERROR] The standalone folder has no %APP_NAME%.exe.
        goto :failed
    )
    if exist "%DIST_DIR%\%APP_NAME%" rmdir /s /q "%DIST_DIR%\%APP_NAME%"
    xcopy /e /i /y /q "%STAGE_DIR%" "%DIST_DIR%\%APP_NAME%" >nul
    if errorlevel 1 goto :failed
    rem The licence material ships inside the folder, beside the DLLs it refers to. It is required,
    rem not optional: a build that quietly skipped it produced an artefact with no notices at all.
    if not exist "LICENSES\GPL-3.0.txt" (
        echo [ERROR] LICENSES\GPL-3.0.txt is missing. The licence texts must ship with the binaries.
        goto :failed
    )
    if not exist "EULA.md" (
        echo [ERROR] EULA.md is missing. The terms of sale must ship with the binaries.
        goto :failed
    )
    if not exist "RELINK.md" (
        echo [ERROR] RELINK.md is missing. The relinking instructions must ship with the binaries.
        goto :failed
    )
    copy /y "THIRD_PARTY_NOTICES.md" "%DIST_DIR%\%APP_NAME%\THIRD_PARTY_NOTICES.md" >nul
    xcopy /e /i /y /q "LICENSES" "%DIST_DIR%\%APP_NAME%\LICENSES" >nul
    copy /y "EULA.md" "%DIST_DIR%\%APP_NAME%\EULA.md" >nul
    copy /y "RELINK.md" "%DIST_DIR%\%APP_NAME%\RELINK.md" >nul
    rem FFmpeg ships as separate files in its own subfolder: an LGPL shared build, so the
    rem libraries stay replaceable. tools\fetch_ffmpeg.py pins the exact archive by SHA-256 and
    rem refuses anything else, including any GPL-configured build.
    echo Staging the bundled FFmpeg runtime ...
    "%PY%" tools\fetch_ffmpeg.py --target "%DIST_DIR%\%APP_NAME%\ffmpeg"
    if errorlevel 1 (
        echo [ERROR] Could not stage the FFmpeg runtime.
        goto :failed
    )
)

rem ------------------------------------------------------------
rem 9) Package runtime and test the actual compiled EXE against it.
echo.
echo [9/10] Packaging AI runtime and testing the compiled EXE ...
"%PY%" -c "import os,zipfile; root=r'%AI_DIR%'; out=r'%DIST_DIR%\HMZ_AI_Runtime_Windows_Py312.zip'; z=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=6); [(z.write(os.path.join(dp,f),os.path.relpath(os.path.join(dp,f),root))) for dp,ds,fs in os.walk(root) for f in fs]; z.close()"
if errorlevel 1 goto :failed

if exist "%TEST_APPDATA%" rmdir /s /q "%TEST_APPDATA%"
mkdir "%TEST_APPDATA%\HMZVideoStudioPro\ai_runtime"
"%PY%" -c "import shutil; shutil.copytree(r'%AI_DIR%',r'%TEST_APPDATA%\HMZVideoStudioPro\ai_runtime',dirs_exist_ok=True)"
if errorlevel 1 goto :failed

if exist "%SELFTEST_FILE%" del /q "%SELFTEST_FILE%"
set "OLD_APPDATA=%APPDATA%"
set "APPDATA=%TEST_APPDATA%"
"%APP_EXE%" --selftest --require-ai %SELFTEST_EXTRA% --selftest-out "%SELFTEST_FILE%"
set "EXE_EXIT=%ERRORLEVEL%"
set "APPDATA=%OLD_APPDATA%"
if not exist "%SELFTEST_FILE%" (
    echo [ERROR] Compiled EXE did not produce its AI self-test report. Exit code: %EXE_EXIT%
    goto :failed
)
type "%SELFTEST_FILE%"
findstr /b /c:"RESULT PASS" "%SELFTEST_FILE%" >nul
if errorlevel 1 (
    echo [ERROR] The compiled EXE failed its self-test with the external AI runtime.
    goto :failed
)

certutil -hashfile "%APP_EXE%" SHA256 > "%DIST_DIR%\SHA256.txt"
if errorlevel 1 goto :failed
if /i not "%BUILD_KIND%"=="onefile" (
    rem The hash has to travel with the file it describes. A SHA256.txt in dist\ that names an EXE
    rem inside a ZIP nobody can match it against is not a check anyone can perform.
    "%PY%" -c "import hashlib,pathlib; p=pathlib.Path(r'%APP_EXE%'); h=hashlib.sha256(p.read_bytes()).hexdigest(); pathlib.Path(r'%DIST_DIR%\%APP_NAME%\SHA256.txt').write_text(h+'  '+p.name+'\n',encoding='ascii')"
    if errorlevel 1 goto :failed
)
"%PY%" -c "import hashlib,pathlib; p=pathlib.Path(r'%DIST_DIR%\HMZ_AI_Runtime_Windows_Py312.zip'); h=hashlib.sha256(p.read_bytes()).hexdigest(); pathlib.Path(r'%DIST_DIR%\HMZ_AI_Runtime_Windows_Py312.sha256').write_text(h+'  '+p.name+'\n',encoding='ascii')"
if errorlevel 1 goto :failed

rem ------------------------------------------------------------
rem 10) Package the artefact. The folder is the product; the ZIP is how it travels, and its root
rem     is the folder itself so extracting it cannot scatter 160 MB of DLLs into Downloads.
echo.
echo [10/10] Packaging the folder artefact ...
if /i not "%BUILD_KIND%"=="onefile" (
    if exist "%DIST_DIR%\%APP_NAME%_Windows_x64.zip" del /q "%DIST_DIR%\%APP_NAME%_Windows_x64.zip"
    "%PY%" -c "import pathlib,zipfile; root=pathlib.Path(r'%DIST_DIR%'); folder=root/'%APP_NAME%'; out=root/'%APP_NAME%_Windows_x64.zip'; z=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=6); [z.write(f, str(f.relative_to(root))) for f in sorted(folder.rglob('*')) if f.is_file()]; z.close(); print('ZIP:', out)"
    if errorlevel 1 goto :failed
    "%PY%" -c "import hashlib,pathlib; p=pathlib.Path(r'%DIST_DIR%\%APP_NAME%_Windows_x64.zip'); h=hashlib.sha256(p.read_bytes()).hexdigest(); pathlib.Path(r'%DIST_DIR%\%APP_NAME%_Windows_x64.sha256').write_text(h+'  '+p.name+'\n',encoding='ascii')"
    if errorlevel 1 goto :failed
    rem What each channel ships, generated from the folder that was just built, and the source a
    rem buyer needs in order to relink the program against their own Qt.
    "%PY%" tools\build_channel_manifest.py --target "%DIST_DIR%\SHIPMENT_MANIFEST.md" --folder "%DIST_DIR%\%APP_NAME%"
    if errorlevel 1 goto :failed
    copy /y "%DIST_DIR%\SHIPMENT_MANIFEST.md" "%DIST_DIR%\%APP_NAME%\SHIPMENT_MANIFEST.md" >nul
    "%PY%" tools\build_application_source.py
    if errorlevel 1 goto :failed
)

echo.
echo ============================================================
if /i "%BUILD_KIND%"=="onefile" (
    echo [SUCCESS] Local build completed. Single-file EXE + AI runtime self-test passed.
) else (
    echo [SUCCESS] Local build completed. Folder build + AI runtime self-test passed.
)
echo EXE: %APP_EXE%
echo ZIP: %DIST_DIR%\%APP_NAME%_Windows_x64.zip
echo AI : %DIST_DIR%\HMZ_AI_Runtime_Windows_Py312.zip
echo Python used: 3.12 x64 in .hmz_build_venv
echo ============================================================
echo NOTE: The AI runtime ZIP is a separate package; it is not embedded in the EXE.
echo For online in-app AI runtime download, set HMZ_AI_REPOSITORY to owner/repository
echo when building and publish the runtime ZIP plus its SHA256 sidecar as release assets.
endlocal
exit /b 0

:failed
echo.
echo ============================================================
echo [FAILED] Local build stopped. Review the FIRST error above.
echo No successful build is being reported.
echo ============================================================
endlocal
exit /b 1
