# -*- coding: utf-8 -*-
"""The Store edition is the free edition, and the licences travel with the package.

Two failures this file exists to catch, both of which a green suite missed before:

* a packaged copy was Pro with no key, which gives the paid edition away to anyone who installs
  from the Store, and a Store copy showed local transfer details (InstaPay, wallet, bank) that
  belong to a direct sale;
* the licence texts lived only in the repository. The LGPL requires the licence to accompany the
  binary, and the artefact people actually receive is the EXE or the MSIX, not the git checkout.

The package tests read the build scripts as text. That is deliberate: the scripts cannot run here
(no PowerShell, no Inno Setup, no Windows), so the only thing provable on this machine is what they
are written to do. Each assertion names the line it depends on so a later edit that drops it fails
here instead of in a release.
"""
import os
import sys
import tempfile
import re
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton  # noqa: E402

import video_studio as vs  # noqa: E402
import video_studio_channel as channel  # noqa: E402
import video_studio_notices as notices  # noqa: E402
from hmz_licensing import pro_entitlement  # noqa: E402
from hmz_licensing.distribution import Distribution  # noqa: E402


class _StubWorker:
    """Stands in for the network worker the licence dialog starts, so no request leaves the box."""

    def __init__(self, *a, **k):
        self.update_fetched = _StubSignal()
        self.finished = _StubSignal()

    def isRunning(self):  # noqa: N802 - Qt spelling
        return False

    def start(self):
        return None


class _StubSignal:
    def connect(self, *_a, **_k):
        return None


def _button_names(dialog) -> set:
    return {b.objectName() for b in dialog.findChildren(QPushButton)}


class StoreEditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        self._real_worker = vs.NetworkCheckWorkerThread
        vs.NetworkCheckWorkerThread = _StubWorker

    def tearDown(self):
        vs.NetworkCheckWorkerThread = self._real_worker
        self.tmp.cleanup()

    def test_a_store_copy_is_not_pro_without_a_key(self):
        self.assertFalse(pro_entitlement(distribution=Distribution.STORE))
        self.assertFalse(self.controller.license_mgr.is_activated())

    def test_the_store_dialog_offers_the_purchase_and_no_manual_transfer(self):
        os.environ["HMZ_FORCE_CHANNEL"] = "store"
        try:
            self.assertEqual(channel.install_channel(), channel.STORE)
            dialog = vs.LicenseDialog(self.controller)
            names = _button_names(dialog)
            dialog.close()
        finally:
            os.environ.pop("HMZ_FORCE_CHANNEL", None)
        self.assertIn("GumroadPurchaseButton", names,
                      "a Store copy must still offer the purchase: Pro unlocks with a key from outside")
        self.assertNotIn("ManualPaymentButton", names,
                         "a Store copy must not show local transfer details")

    def test_a_portable_copy_still_shows_both_paths(self):
        os.environ["HMZ_FORCE_CHANNEL"] = "portable"
        try:
            self.assertEqual(channel.install_channel(), channel.EXTERNAL)
            dialog = vs.LicenseDialog(self.controller)
            names = _button_names(dialog)
            dialog.close()
        finally:
            os.environ.pop("HMZ_FORCE_CHANNEL", None)
        self.assertIn("GumroadPurchaseButton", names)
        self.assertIn("ManualPaymentButton", names)

    def test_the_channel_check_does_not_leak_into_the_entitlement(self):
        """Whatever channel the build thinks it is on, the licence answer is the same."""
        os.environ["HMZ_FORCE_CHANNEL"] = "store"
        try:
            self.assertFalse(pro_entitlement(distribution=Distribution.STORE))
        finally:
            os.environ.pop("HMZ_FORCE_CHANNEL", None)


class PolicyDocumentationTests(unittest.TestCase):
    def test_no_document_still_says_a_store_copy_is_pro(self):
        """hmz_licensing/README.md is the reference for all six apps: a stale line here spreads."""
        phrases = ("Pro with no key", "Store copy is always True", "always True  # store")
        offenders = []
        for path in ROOT.rglob("*"):
            if path.suffix not in (".py", ".md") or "__pycache__" in path.parts:
                continue
            if "tests" in path.parts:
                continue  # the tests quote the old wording to explain what changed
            text = path.read_text(encoding="utf-8", errors="ignore")
            if any(phrase in text for phrase in phrases):
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"stale Store-is-Pro wording in: {offenders}")


class NoticesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_the_notices_and_the_licence_texts_exist(self):
        text = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertGreater(len(text), 1000)
        for name in ("LGPL-3.0.txt", "GPL-3.0.txt"):
            body = (ROOT / "LICENSES" / name).read_text(encoding="utf-8")
            self.assertIn("Version 3", body, name)
            self.assertGreater(len(body), 20000, f"{name} looks truncated")

    def test_the_embedded_copy_matches_the_shipped_files(self):
        """Drift here means the EXE carries a notice nobody reviewed."""
        self.assertEqual(notices.notices_text(),
                         (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8"),
                         "run python tools/embed_notices.py")
        for key, filename in (("LGPL-3.0", "LGPL-3.0.txt"), ("GPL-3.0", "GPL-3.0.txt")):
            self.assertEqual(notices.LICENCE_TEXTS[key],
                             (ROOT / "LICENSES" / filename).read_text(encoding="utf-8"),
                             "run python tools/embed_notices.py")

    def test_the_notice_states_what_the_build_actually_does(self):
        text = notices.notices_text()
        # The distribution claim has to match the flags in the build script, not a hope.
        self.assertIn("onefile-cache-mode=cached", (ROOT / "build.bat").read_text(encoding="utf-8", errors="replace"))
        self.assertIn("LGPL", text)
        self.assertIn("LICENSES/LGPL-3.0.txt", text)
        self.assertIn("inside every distribution", text)
        self.assertIn("not bundled", text.lower(), "FFmpeg and the AI runtime must be described as not bundled")
        # The claim has to match the artefact that ships. The release build is a folder, so the Qt
        # libraries sit beside the EXE and are replaceable; the single-file build is not shipped and
        # the notice says so.
        self.assertIn("replaceable", text)
        self.assertIn("--standalone", text)
        self.assertIn("onefile", text)

    def test_the_about_dialog_opens_the_notices(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            controller = vs.StudioAppController(custom_data_dir=Path(tmp.name))
            dialog = vs.AboutDialog(controller)
            buttons = {b.objectName(): b for b in dialog.findChildren(QPushButton)}
            self.assertIn("NoticesButton", buttons)
            provenance = dialog.findChild(QPlainTextEdit, "QtProvenanceLabel")
            self.assertIsNotNone(provenance, "About diagnostics must use a wrapping text view, not a QLabel")
            self.assertTrue(provenance.isReadOnly())
            self.assertEqual(provenance.lineWrapMode(), QPlainTextEdit.LineWrapMode.WidgetWidth)
            # The text the button opens is the embedded one, so it works with no LICENSES folder.
            self.assertIn("GNU LESSER GENERAL PUBLIC LICENSE", notices.full_text())
            dialog.close()
        finally:
            tmp.cleanup()


class PackagingTests(unittest.TestCase):
    def _read(self, rel: str) -> str:
        return (ROOT / rel).read_text(encoding="utf-8", errors="replace")

    def test_the_msix_script_ships_the_notices(self):
        """The package copies the folder, then refuses to pack one that is missing its paperwork."""
        script = self._read("msix/build_msix.ps1")
        self.assertIn("THIRD_PARTY_NOTICES.md", script)
        self.assertIn("LICENSES/GPL-3.0.txt", script)
        self.assertIn("Qt6Core.dll", script, "the package must refuse a single-file build")
        self.assertIn("qwindows.dll", script, "without the platform plugin the app cannot open a window")
        self.assertIn('Copy-Item (Join-Path $exeDir "*") $layout', script)

    def test_the_msix_script_refuses_a_placeholder_identity(self):
        script = self._read("msix/build_msix.ps1")
        self.assertIn("throw", script)
        self.assertIn("-AllowPlaceholder", script)
        # The refusal has to come before anything is written to the layout.
        self.assertLess(script.index("Refusing to build a Store package"),
                        script.index('New-Item -ItemType Directory -Force $layout'),
                        "the identity check must run before the package is assembled")
        # A structure-only package must be unmistakable.
        self.assertIn("NOT-STORE-READY", script)
        self.assertIn("STORE-READY-NO.txt", script)

    def test_the_msix_version_comes_from_the_application(self):
        script = self._read("msix/build_msix.ps1")
        self.assertIn("APP_VERSION", script, "the script must read the real version, not a literal")
        self.assertNotIn('[string]$Version = "1.0.0.0"', script)

    def test_ci_asks_for_the_structure_only_package_on_purpose(self):
        workflow = self._read(".github/workflows/build-windows.yml")
        self.assertIn("-AllowPlaceholder", workflow)

    def test_the_installer_ships_the_notices(self):
        """They travel inside the folder artefact, so the installer takes them from there once."""
        iss = self._read("installer.iss")
        self.assertIn('Source: "dist\\HMZVideoStudioPro\\*"', iss)
        self.assertIn("recursesubdirs", iss)
        self.assertIn("THIRD_PARTY_NOTICES.md", iss)      # the compile-time guard that refuses a folder without it
        self.assertIn("LICENSES\\GPL-3.0.txt", iss)

    def test_the_shipping_build_is_a_folder(self):
        """The release artefact is a folder so the Qt DLLs stay replaceable beside the EXE."""
        workflow = self._read(".github/workflows/build-windows.yml")
        self.assertIn("--standalone", workflow)
        self.assertNotIn("--onefile ", workflow, "the shipped build must not be the single-file one")
        # Nuitka names the folder after the script (video_studio.dist), so the build must find it by
        # what it is, not by a name it does not have.
        self.assertIn("*.dist", workflow)
        self.assertNotIn("HMZVideoStudioPro.dist", workflow)
        self.assertIn("HMZVideoStudioPro_Windows_x64.zip", workflow)

    def test_the_single_file_build_is_still_available_for_local_testing(self):
        batch = self._read("build.bat")
        self.assertIn("BUILD_KIND", batch)
        self.assertIn("--standalone", batch)
        self.assertIn("--onefile", batch)
        self.assertIn("--onefile-cache-mode=cached", batch, "the onefile option keeps its cache flag")

    def test_ci_builds_on_every_push_to_main(self):
        workflow = self._read(".github/workflows/build-windows.yml")
        head = workflow.split("permissions:")[0]
        self.assertIn("workflow_dispatch:", head)
        self.assertIn("push:", head)
        self.assertIn("branches:", head)
        self.assertIn("- main", head)
        self.assertIn('"v*"', head)

    def test_the_workflow_uploads_the_notices_with_the_build(self):
        workflow = self._read(".github/workflows/build-windows.yml")
        self.assertIn("THIRD_PARTY_NOTICES.md", workflow)
        self.assertIn("LICENSES/*", workflow)

    def test_the_readme_build_example_matches_the_application(self):
        readme = self._read("README.md")
        expected = vs.APP_VERSION + ".0" if vs.APP_VERSION.count(".") == 2 else vs.APP_VERSION
        self.assertIn(f"-Version {expected}", readme)
        self.assertNotIn("-Version 1.0.0.0", readme)
        self.assertNotIn("`v1.0.0`", readme)


class SelfTestMultimediaTests(unittest.TestCase):
    def test_a_missing_multimedia_stack_fails_the_selftest(self):
        """It used to log WARN and still write RESULT PASS with audio dead for every user."""
        saved = sys.modules.get("PySide6.QtMultimedia")
        sys.modules["PySide6.QtMultimedia"] = None  # makes the import raise ImportError
        lines = []
        try:
            with self.assertRaises(ImportError):
                vs.selftest_multimedia(lines)
        finally:
            if saved is None:
                sys.modules.pop("PySide6.QtMultimedia", None)
            else:
                sys.modules["PySide6.QtMultimedia"] = saved

    def test_a_missing_multimedia_plugin_fails_the_selftest(self):
        """The import succeeds without the plugin, so a build could pass and still not play audio."""
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(RuntimeError):
                vs.selftest_multimedia([], plugins_root=empty)

    def test_the_plugin_check_passes_on_a_real_qt_tree(self):
        lines = []
        vs.selftest_multimedia(lines)
        self.assertTrue(any(ln.startswith("INFO multimedia: plugins ") for ln in lines), lines)

    def test_the_plugin_is_found_wherever_the_build_put_it(self):
        """A Nuitka folder build deploys it to PySide6/qt-plugins; QLibraryInfo points elsewhere."""
        for layout in (("PySide6", "qt-plugins"), ("PySide6", "Qt", "plugins"), ("plugins",)):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).joinpath(*layout, "multimedia")
                folder.mkdir(parents=True)
                (folder / "ffmpegmediaplugin.dll").write_bytes(b"x")
                # The candidate roots are the ones multimedia_plugin_candidates() produces for that
                # shape: the folder itself is the plugin root, not the package root.
                found, files = vs.find_multimedia_plugin_dir([Path(tmp).joinpath(*layout)])
                self.assertEqual(found, folder, layout)
                self.assertEqual([f.name for f in files], ["ffmpegmediaplugin.dll"], layout)

    def test_a_layout_with_no_plugin_is_not_mistaken_for_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "PySide6" / "qt-plugins").mkdir(parents=True)
            found, files = vs.find_multimedia_plugin_dir([Path(tmp)])
            self.assertIsNone(found)
            self.assertEqual(files, [])

    def test_a_machine_with_no_audio_device_is_only_a_warning(self):
        """The build runner has no sound card; that is not a fault in the package."""
        lines = []
        vs.selftest_multimedia(lines)
        self.assertTrue(any(ln.startswith("INFO multimedia:") for ln in lines), lines)


class PackagingSingleSourceTests(unittest.TestCase):
    """Every packaging path takes the program and its paperwork from one place.

    Two sources for the same file is how a shipped notice ends up describing a different build than
    the binaries beside it. The folder artefact is the one source; these tests hold that line.
    """

    def setUp(self):
        self.installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
        self.msix = (ROOT / "msix" / "build_msix.ps1").read_text(encoding="utf-8")
        self.bat = (ROOT / "build.bat").read_text(encoding="utf-8")
        self.workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")

    def test_the_installer_copies_the_folder_once(self):
        self.assertEqual(self.installer.count('Source: "dist\\HMZVideoStudioPro\\*"'), 1)
        self.assertNotIn('Source: "LICENSES\\*"', self.installer)
        self.assertNotIn('Source: "THIRD_PARTY_NOTICES.md"', self.installer)

    def test_the_installer_refuses_to_compile_from_an_incomplete_folder(self):
        for required in ("THIRD_PARTY_NOTICES.md", "LICENSES\\GPL-3.0.txt", "ffmpeg\\ffmpeg.exe"):
            self.assertIn(required, self.installer)
        self.assertGreaterEqual(self.installer.count("#error"), 4)

    def test_the_msix_takes_the_paperwork_from_the_folder_not_the_repository(self):
        self.assertNotIn('Join-Path $root "LICENSES"', self.msix)
        self.assertNotIn('Join-Path $root "THIRD_PARTY_NOTICES.md"', self.msix)
        self.assertIn('Join-Path $exeDir $required', self.msix)

    def test_the_msix_requires_the_libraries_the_app_cannot_start_without(self):
        for dll in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Multimedia.dll", "qwindows.dll"):
            self.assertIn(dll, self.msix)

    def test_both_build_paths_demand_a_working_bundled_runtime(self):
        self.assertIn("--require-ffmpeg", self.bat)
        self.assertIn("--require-ffmpeg", self.workflow)

    def test_the_single_file_build_does_not_demand_one(self):
        """It ships no FFmpeg on purpose, so demanding one there would fail every local build."""
        onefile_block = self.bat.split('if /i "%BUILD_KIND%"=="onefile" (', 1)[1].split(") else (", 1)[0]
        self.assertNotIn("--require-ffmpeg", onefile_block)


class RoundTwoPackagingTests(unittest.TestCase):
    def setUp(self):
        self.bat = (ROOT / "build.bat").read_text(encoding="utf-8")
        self.workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        self.msix = (ROOT / "msix" / "build_msix.ps1").read_text(encoding="utf-8")
        self.installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
        self.readme = (ROOT / "README.md").read_text(encoding="utf-8")

    # B7 ------------------------------------------------------------------------------
    def test_all_three_build_paths_agree_on_the_folder_name(self):
        for name, text in (("build.bat", self.bat), ("workflow", self.workflow), ("msix", self.msix)):
            self.assertIn("HMZVideoStudioPro", text, f"{name} must name the same artefact folder")
        self.assertIn('set "APP_NAME=HMZVideoStudioPro"', self.bat)
        self.assertIn("dist/HMZVideoStudioPro", self.workflow)
        self.assertIn("dist/HMZVideoStudioPro", self.msix)
        self.assertIn('dist\\HMZVideoStudioPro\\*', self.installer)

    # B2 ------------------------------------------------------------------------------
    def test_the_build_refuses_to_skip_the_licence_texts(self):
        self.assertNotIn('if exist "LICENSES" xcopy', self.bat)
        self.assertIn('if not exist "LICENSES\\GPL-3.0.txt"', self.bat)
        self.assertIn('if not exist "EULA.md"', self.bat)

    # B5 ------------------------------------------------------------------------------
    def test_the_step_counters_match_the_number_of_steps(self):
        counters = re.findall(r"echo \[(\d+)/(\d+)\]", self.bat)
        self.assertTrue(counters)
        totals = {total for _, total in counters}
        self.assertEqual(totals, {str(len(counters))}, "every step must be numbered out of the real total")
        self.assertEqual([int(step) for step, _ in counters], list(range(1, len(counters) + 1)))

    # B6 + W4 + W5 --------------------------------------------------------------------
    def test_the_build_makes_the_zip_and_the_hashes_travel_with_the_files(self):
        self.assertIn("_Windows_x64.zip", self.bat)
        self.assertIn("%APP_NAME%\\SHA256.txt", self.bat)
        self.assertIn("Compress-Archive -Path dist/HMZVideoStudioPro -DestinationPath", self.workflow)
        self.assertIn("dist/HMZVideoStudioPro/SHA256.txt", self.workflow)

    # B8 ------------------------------------------------------------------------------
    def test_the_readme_describes_what_the_build_now_produces(self):
        self.assertIn("dist\\HMZVideoStudioPro\\", self.readme)
        self.assertIn("_Windows_x64.zip", self.readme)
        self.assertNotIn("الناتج المحلي: `dist\\HMZVideoStudioPro.exe`", self.readme)

    # N1 ------------------------------------------------------------------------------
    def test_both_build_paths_force_the_multimedia_module_in(self):
        self.assertIn("--include-module=PySide6.QtMultimedia", self.bat)
        self.assertIn("--include-module=PySide6.QtMultimedia", self.workflow)

    # L5 ------------------------------------------------------------------------------
    def test_the_eula_ships_in_both_packages(self):
        self.assertTrue((ROOT / "EULA.md").is_file())
        self.assertIn('copy /y "EULA.md"', self.bat)
        self.assertIn("Copy-Item EULA.md", self.workflow)
        self.assertIn('"EULA.md"', self.msix)

    # The Store edition carries no FFmpeg
    def test_the_msix_strips_the_bundled_ffmpeg(self):
        self.assertIn('Remove-Item $ffmpegInLayout', self.msix)
        self.assertIn("must not contain FFmpeg", self.msix)

    # L10 -----------------------------------------------------------------------------
    def test_no_gpl_only_qt_module_is_imported(self):
        """Qt's GPL-only modules cannot go into a closed-source product, so nothing may import one."""
        gpl_only = ("QtCharts", "QtDataVisualization", "QtGraphs", "QtVirtualKeyboard", "Qt3DCore",
                    "QtQuick3D", "QtMultimediaWidgets", "QtPdf", "QtWebEngineWidgets")
        offenders = []
        for path in ROOT.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for module in gpl_only:
                if f"PySide6.{module}" in text:
                    offenders.append(f"{path.name}: {module}")
        self.assertEqual(offenders, [])

    # C1 ------------------------------------------------------------------------------
    def test_the_curve_classes_are_reachable_from_the_module(self):
        import video_studio as vs
        self.assertTrue(callable(vs.AudioCurveWidget))
        self.assertTrue(callable(vs.AudioCurveDialog))


class EulaTests(unittest.TestCase):
    """A document that ships to buyers cannot carry a placeholder or a bracketed decision."""

    def setUp(self):
        import re as _re
        self.eula = _re.sub(r"\s+", " ", (ROOT / "EULA.md").read_text(encoding="utf-8"))

    def test_no_bracketed_placeholders_survive(self):
        self.assertNotIn("[", self.eula)
        self.assertNotIn("]", self.eula)
        self.assertNotIn("draft", self.eula.lower())
        self.assertNotIn("to be confirmed", self.eula.lower())

    def test_the_decisions_he_made_are_in_it(self):
        self.assertIn("msham.2013@gmail.com", self.eula)
        self.assertIn("laws of the Arab Republic of Egypt", self.eula)

    def test_it_points_at_the_component_licences(self):
        self.assertIn("THIRD_PARTY_NOTICES.md", self.eula)

    def test_the_reverse_engineering_clause_carves_out_the_third_party_parts(self):
        """A blanket ban would contradict the LGPL rights the same package grants."""
        self.assertIn("does not apply to Qt, PySide6 or FFmpeg", self.eula)
        self.assertIn("GNU Lesser General Public License version 3", self.eula)
        self.assertIn("version 2.1 or later", self.eula)

    def test_the_installer_refuses_a_folder_without_the_eula(self):
        installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn('dist\\HMZVideoStudioPro\\EULA.md', installer)


class AboutVersionTests(unittest.TestCase):
    """About prints the Qt the process actually loaded, so the notice's version cannot drift."""

    def test_about_shows_the_runtime_versions(self):
        source = (ROOT / "video_studio.py").read_text(encoding="utf-8")
        self.assertIn("about_component_versions", source)
        self.assertIn("qVersion()", source)
        self.assertIn("def _pyside_version(", source)

    def test_the_version_helper_returns_a_string(self):
        import video_studio as vs
        self.assertIsInstance(vs._pyside_version(), str)
        self.assertTrue(vs._pyside_version())


class RelinkDeliverableTests(unittest.TestCase):
    """The five deliverables that make the relinking route real rather than described."""

    def setUp(self):
        import re as _re
        self.flat = lambda text: _re.sub(r"\s+", " ", text)
        self.notice = self.flat((ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8"))
        self.eula = self.flat((ROOT / "EULA.md").read_text(encoding="utf-8"))
        self.relink = self.flat((ROOT / "RELINK.md").read_text(encoding="utf-8"))

    def test_one_the_qt_and_pyside_sources_are_referenced(self):
        self.assertIn("https://download.qt.io/official_releases/qt/6.12/6.12.1/single/", self.notice)
        self.assertIn("https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/", self.notice)
        self.assertIn("https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1", self.notice)

    def test_two_the_application_source_is_a_shipped_archive(self):
        self.assertIn("HMZVideoStudioPro_Application_Source.zip", self.notice)
        workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        self.assertIn("tools/build_application_source.py", workflow)
        self.assertIn("HMZVideoStudioPro_Application_Source.zip", workflow)
        source = (ROOT / "tools" / "build_application_source.py").read_text(encoding="utf-8")
        for required in ("requirements.txt", "build.bat", "RELINK.md"):
            self.assertIn(required, source)

    def test_three_relink_md_is_written_for_a_buyer(self):
        for section in ("What is what", "Swap a compatible Qt without rebuilding",
                        "Rebuild the application from source", "The acceptance test"):
            self.assertIn(section, self.relink)
        self.assertIn("qwindows.dll", self.relink)
        self.assertIn("RESULT PASS", self.relink)

    def test_four_the_eula_permits_the_acts_the_licences_grant(self):
        self.assertIn("This restriction does not apply to Qt, PySide6 or FFmpeg", self.eula)
        self.assertIn("you may modify, replace and reverse engineer Qt and PySide6", self.eula)
        self.assertIn("rebuild this application against a modified Qt or PySide6", self.eula)

    def test_five_the_channel_manifest_is_generated_not_written(self):
        tool = (ROOT / "tools" / "build_channel_manifest.py").read_text(encoding="utf-8")
        self.assertIn("does not exist. Build the folder artefact first", tool)
        self.assertIn("ffmpeg/", tool)
        self.assertIn("MSIX", tool)
        workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        self.assertIn("tools/build_channel_manifest.py", workflow)
        self.assertIn("SHIPMENT_MANIFEST.md", workflow)

    def test_the_manifest_tool_reads_the_artefact_and_refuses_a_missing_one(self):
        import importlib
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "tools"))
        module = importlib.import_module("build_channel_manifest")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                module.build(Path(tmp) / "m.md", Path(tmp) / "nope")
            folder = Path(tmp) / "artefact"
            (folder / "LICENSES").mkdir(parents=True)
            (folder / "ffmpeg").mkdir()
            for name in ("HMZVideoStudioPro.exe", "THIRD_PARTY_NOTICES.md", "EULA.md", "RELINK.md",
                         "SHA256.txt", "Qt6Core.dll", "LICENSES/GPL-3.0.txt", "LICENSES/LGPL-3.0.txt",
                         "ffmpeg/ffmpeg.exe"):
                (folder / name).write_bytes(b"x")
            written = module.build(Path(tmp) / "m.md", folder)
            text = written.read_text(encoding="utf-8")
            self.assertIn("Portable ZIP and installer", text)
            self.assertIn("Microsoft Store package (MSIX)", text)
            self.assertIn("not** included", text)

    def test_the_folder_artefact_carries_relink_and_the_manifest(self):
        bat = (ROOT / "build.bat").read_text(encoding="utf-8")
        self.assertIn('copy /y "RELINK.md"', bat)
        self.assertIn("SHIPMENT_MANIFEST.md", bat)
        msix = (ROOT / "msix" / "build_msix.ps1").read_text(encoding="utf-8")
        self.assertIn("RELINK.md", msix)


class ManifestRecordsTheBuildTests(unittest.TestCase):
    """The manifest has to show that the source materials match what was actually distributed."""

    def _manifest(self, msix: bool = False):
        import importlib
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "tools"))
        module = importlib.import_module("build_channel_manifest")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "artefact"
            (folder / "LICENSES").mkdir(parents=True)
            (folder / "ffmpeg").mkdir()
            for name in ("HMZVideoStudioPro.exe", "THIRD_PARTY_NOTICES.md", "EULA.md", "RELINK.md",
                         "SHA256.txt", "Qt6Core.dll", "LICENSES/GPL-3.0.txt", "LICENSES/LGPL-3.0.txt",
                         "ffmpeg/ffmpeg.exe"):
                (folder / name).write_bytes(b"x")
            package = Path(tmp) / "HMZVideoStudioPro_1.1.1.0_x64.msix"
            if msix:
                package.write_bytes(b"package bytes")
            return module.build(Path(tmp) / "m.md", folder, package if msix else None).read_text(encoding="utf-8")

    def test_it_records_the_commit_pins_and_script(self):
        text = self._manifest()
        self.assertIn("source commit:", text)
        self.assertIn("PySide6==6.12.1", text)
        self.assertIn("build.bat", text)
        self.assertIn("--include-module=PySide6.QtMultimedia", text)

    def test_it_records_the_toolchain(self):
        text = self._manifest()
        self.assertIn("toolchain:", text)
        self.assertIn("Python ", text)

    def test_it_records_the_package_hash_when_it_has_the_package(self):
        text = self._manifest(msix=True)
        self.assertIn("HMZVideoStudioPro_1.1.1.0_x64.msix", text)
        self.assertIn("SHA-256", text)

    def test_it_says_what_reproduction_means_and_what_differs(self):
        text = self._manifest()
        self.assertIn("will not be byte-identical", text)
        self.assertIn("timestamps", text)
        self.assertIn("RELINK.md", text)


class ApplicationSourceArchiveTests(unittest.TestCase):
    """The archive a buyer rebuilds from is inspected, not just counted."""

    @classmethod
    def setUpClass(cls):
        import importlib
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "tools"))
        cls.module = importlib.import_module("build_application_source")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.archive = cls.module.build(Path(cls.tmp.name) / "app-source.zip")
        import zipfile
        with zipfile.ZipFile(cls.archive) as bundle:
            cls.names = set(bundle.namelist())
            cls.contents = {name: bundle.read(name) for name in cls.names}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_input_relink_md_tells_the_buyer_to_use_is_in_it(self):
        relink = (ROOT / "RELINK.md").read_text(encoding="utf-8")
        import re as _re
        quoted = set(_re.findall(r"`([A-Za-z0-9_.\/-]+\.(?:py|txt|bat|md|iss|yml|json))`", relink))
        # Files RELINK.md names that are build outputs or the archive itself, not inputs.
        outputs = {"HMZVideoStudioPro.exe", "selftest.txt", "HMZVideoStudioPro_Application_Source.zip"}
        for name in sorted(quoted - outputs):
            self.assertTrue(any(entry == name or entry.endswith("/" + name) for entry in self.names),
                            f"RELINK.md tells the buyer to use {name}, which the archive does not contain")

    def test_the_pins_in_the_archive_are_the_pins_the_build_used(self):
        self.assertIn("requirements.txt", self.names)
        self.assertEqual(self.contents["requirements.txt"],
                         (ROOT / "requirements.txt").read_bytes(),
                         "the archive must carry the same pins as the tree it was built from")
        self.assertIn("requirements-ai.txt", self.names)

    def test_the_build_script_and_its_pins_agree_with_requirements(self):
        bat = (ROOT / "build.bat").read_text(encoding="utf-8")
        pins = {}
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "==" in line:
                name, _, version = line.partition("==")
                pins[name] = version
        for name, version in pins.items():
            in_bat = f"echo {name}=={version}" in bat
            mentioned = f"echo {name}==" in bat
            if mentioned:
                self.assertTrue(in_bat, f"build.bat pins {name} to a different version than requirements.txt")

    def test_it_carries_the_paperwork_and_the_relink_guide(self):
        for name in ("RELINK.md", "EULA.md", "THIRD_PARTY_NOTICES.md", "build.bat", "video_studio.py"):
            self.assertIn(name, self.names)

    def test_it_carries_no_build_output_caches_or_keys(self):
        for name in self.names:
            self.assertFalse(name.startswith(("build/", "dist/", "__pycache__/", ".git/")), name)
            self.assertFalse(name.endswith((".pyc", ".pfx", ".key")), name)


class QtProvenanceTests(unittest.TestCase):
    """The running process must be able to say which Qt file it loaded, or why it cannot."""

    def test_it_reports_a_path_and_a_hash_for_the_loaded_qt(self):
        import video_studio_qtinfo as qtinfo
        lines = qtinfo.lines()
        self.assertEqual(len(lines), len(qtinfo.WATCHED))
        for line in lines:
            self.assertIn(line.split("] ", 1)[1].split(":", 1)[0], ("Qt6Core", "Qt6Widgets", "Qt6Multimedia"))
            self.assertTrue("sha256=" in line or "unverified" in line or "not determinable" in line, line)
        joined = " ".join(lines)
        self.assertIn("sha256=", joined, "on this machine the libraries are findable; the report must show them")

    def test_off_windows_the_report_says_it_is_the_package_on_disk(self):
        """A file on disk is not evidence of what the process loaded, and the output must say so."""
        import video_studio_qtinfo as qtinfo
        if sys.platform.startswith("win"):
            self.skipTest("Windows reports the loaded module instead")
        for line in qtinfo.lines():
            self.assertIn("package on disk, not a loaded module", line)

    def test_windows_never_substitutes_a_disk_file_for_the_loaded_module(self):
        """The failure that matters: the OS will not name the module, so the answer is 'unverified'."""
        import video_studio_qtinfo as qtinfo
        original_platform = qtinfo.sys.platform
        original_lookup = qtinfo._loaded_on_windows
        qtinfo.sys.platform = "win32"
        qtinfo._loaded_on_windows = lambda name: (None, f"{name}.dll is not loaded in this process")
        try:
            lines = qtinfo.lines()
            required_lines = [line for line in lines if "Qt6Core:" in line or "Qt6Widgets:" in line]
            optional_lines = [line for line in lines if "Qt6Multimedia:" in line]
            self.assertEqual(len(required_lines), 2)
            for line in required_lines:
                self.assertIn("loaded library unverified", line)
                self.assertNotIn("sha256=", line, "a disk hash must never stand in for the loaded module")
            self.assertEqual(len(optional_lines), 1)
            self.assertIn("optional Qt module; informational", optional_lines[0])
            self.assertNotIn("sha256=", optional_lines[0])
        finally:
            qtinfo.sys.platform = original_platform
            qtinfo._loaded_on_windows = original_lookup

    def test_the_windows_calls_declare_their_types(self):
        """Untyped ctypes truncates an HMODULE to a C int on 64-bit Windows."""
        source = (ROOT / "video_studio_qtinfo.py").read_text(encoding="utf-8")
        self.assertIn("GetModuleHandleW.argtypes = [ctypes.c_wchar_p]", source)
        self.assertIn("GetModuleHandleW.restype = ctypes.c_void_p", source)
        self.assertIn("GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]", source)
        self.assertIn("GetModuleFileNameW.restype = ctypes.c_uint32", source)
        self.assertIn("written >= size", source, "a path that fills the buffer is a truncated path")
        self.assertIn("returned null", source)

    def test_a_module_that_cannot_be_found_says_so_instead_of_printing_nothing(self):
        import video_studio_qtinfo as qtinfo
        entry = qtinfo.module_report("Qt6DefinitelyNotAModule")
        self.assertEqual(entry["path"], "")
        self.assertTrue(entry["note"])

    def test_every_line_carries_the_run_id_and_the_log_heads_each_block_with_it(self):
        import video_studio_qtinfo as qtinfo
        run = qtinfo.run_id()
        self.assertTrue(run.startswith("run-"))
        self.assertIn(str(os.getpid()), run, "the run id names the process")
        for line in qtinfo.lines():
            self.assertTrue(line.startswith(f"[{run}] "), line)
        with tempfile.TemporaryDirectory() as tmp:
            log = qtinfo.write_log(Path(tmp), "startup")
            header = log.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn(run, header)
            self.assertIn("[startup]", header)

    def test_two_runs_cannot_share_an_identity(self):
        import importlib
        import video_studio_qtinfo as qtinfo
        first = qtinfo.run_id()
        reloaded = importlib.reload(qtinfo)
        self.assertNotEqual(first, reloaded.run_id(), "a new process must not reuse the old run id")

    def test_the_verdict_is_mechanical_and_fails_closed(self):
        import video_studio_qtinfo as qtinfo
        ok, reasons = qtinfo.verified([
            {"module": "Qt6Core", "origin": "loaded", "path": "C:/x/Qt6Core.dll", "sha256": "a" * 64, "note": ""},
            {"module": "Qt6Widgets", "origin": "loaded", "path": "C:/x/Qt6Widgets.dll", "sha256": "b" * 64, "note": ""},
        ])
        self.assertTrue(ok, reasons)
        for broken in (
            [{"module": "Qt6Core", "origin": "unverified", "path": "", "sha256": "", "note": "no"},
             {"module": "Qt6Widgets", "origin": "loaded", "path": "C:/x/Qt6Widgets.dll", "sha256": "b" * 64, "note": ""}],
            [{"module": "Qt6Core", "origin": "disk", "path": "C:/x/Qt6Core.dll", "sha256": "a" * 64, "note": ""},
             {"module": "Qt6Widgets", "origin": "loaded", "path": "C:/x/Qt6Widgets.dll", "sha256": "b" * 64, "note": ""}],
            [{"module": "Qt6Core", "origin": "loaded", "path": "C:/x/Qt6Core.dll", "sha256": "", "note": ""},
             {"module": "Qt6Widgets", "origin": "loaded", "path": "C:/x/Qt6Widgets.dll", "sha256": "b" * 64, "note": ""}],
        ):
            ok, reasons = qtinfo.verified(broken)
            self.assertFalse(ok, "a required library without an OS-confirmed path and hash is a failure")
            self.assertTrue(reasons)

    def test_the_failure_rule_covers_only_the_two_required_libraries(self):
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertIn("Verification turns on the first two only", relink)
        self.assertIn("`Qt6Multimedia` is **not** part of this rule", relink)
        self.assertIn("that is expected and is not a failure", relink)
        self.assertIn("If you also want a claim about Qt6Multimedia", relink)
        self.assertIn("no claim is made about it", relink)

    def test_no_failure_sentence_is_left_unscoped(self):
        """The defect this pins: a general failure rule sitting two lines under a Multimedia exemption.

        Any sentence that calls an unverified library a failure has to name Qt6Core or Qt6Widgets,
        or the document argues with itself and a buyer reads a pass as a failure.
        """
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertNotIn("`loaded library unverified` in the output is a failure", relink,
                         "the old unscoped sentence must not come back")
        for sentence in _re.split(r"(?<=[.!?]) ", relink):
            lowered = sentence.lower()
            if "unverified" in lowered and "failure" in lowered and "not a failure" not in lowered:
                self.assertTrue("qt6core" in lowered or "qt6widgets" in lowered,
                                f"a failure sentence must name the required libraries: {sentence!r}")

    def test_no_conclusion_is_drawn_from_an_unverified_multimedia_line(self):
        """Unverified means loading was not confirmed. It does not mean the library is unused."""
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertNotIn("the application is not using it", relink)
        self.assertIn("no conclusion can be drawn either way", relink)

    def test_the_claim_is_scoped_to_the_modules_that_are_measured(self):
        import video_studio_qtinfo as qtinfo
        self.assertEqual(tuple(qtinfo.WATCHED), ("Qt6Core", "Qt6Widgets", "Qt6Multimedia"))
        self.assertEqual(tuple(qtinfo.REQUIRED), ("Qt6Core", "Qt6Widgets"))
        relink = (ROOT / "RELINK.md").read_text(encoding="utf-8")
        self.assertIn("No other Qt library is measured", relink)

    def test_relink_md_makes_the_run_id_rule_mechanical(self):
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertIn("note the **run id**", relink)
        self.assertIn("did not exist before you started this test", relink)
        self.assertIn("carry the same run id", relink)
        self.assertIn("A required library with no OS-confirmed path is a failure, not a partial pass", relink)

    def test_the_log_records_the_context_and_the_lines(self):
        import video_studio_qtinfo as qtinfo
        with tempfile.TemporaryDirectory() as tmp:
            log = qtinfo.write_log(Path(tmp), "startup")
            text = log.read_text(encoding="utf-8")
            self.assertIn("[startup]", text)
            self.assertIn("Qt6Core:", text)

    def test_the_app_writes_it_at_startup_in_about_and_at_export(self):
        source = (ROOT / "video_studio.py").read_text(encoding="utf-8")
        for context in ('"startup"', '"about"', '"export"'):
            self.assertIn(f'"{"startup" if False else context[1:-1]}"', source)
        self.assertIn("qtinfo.write_log", source)
        self.assertIn("QtProvenanceLabel", source)

    def test_relink_md_says_how_to_avoid_a_false_pass(self):
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertIn("Close every running instance", relink)
        self.assertIn("before you launch anything", relink)
        self.assertIn("Do not change, move or re-sign that file during the test", relink)
        self.assertIn("Keep that one instance running for the whole test", relink)
        self.assertIn("A hash with no OS-confirmed path beside it", relink)

    def test_relink_md_states_the_acceptance_test_and_the_proving_line(self):
        import re as _re
        relink = _re.sub(r"\s+", " ", (ROOT / "RELINK.md").read_text(encoding="utf-8"))
        self.assertIn("The acceptance test", relink)
        self.assertIn("sha256=", relink)
        self.assertIn("Get-FileHash", relink)
        self.assertIn("the export completed with sound", relink)
        self.assertIn("If it names the shipped file instead", relink)

    def test_no_document_claims_the_store_package_contains_no_ffmpeg(self):
        """That claim cannot be made until the package's file list has been inspected."""
        for name in ("THIRD_PARTY_NOTICES.md", "RELINK.md", "README.md", "EULA.md"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("does not contain it at all", text, name)
            self.assertNotIn("no ffmpeg at all", text, name)
            self.assertNotIn("contains no ffmpeg", text, name)

    def test_the_manifest_records_the_shipped_qt_hashes(self):
        import importlib
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "tools"))
        module = importlib.import_module("build_channel_manifest")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "artefact"
            (folder / "LICENSES").mkdir(parents=True)
            (folder / "ffmpeg").mkdir()
            (folder / "PySide6" / "plugins" / "multimedia").mkdir(parents=True)
            for name in ("HMZVideoStudioPro.exe", "THIRD_PARTY_NOTICES.md", "EULA.md", "RELINK.md",
                         "SHA256.txt", "LICENSES/GPL-3.0.txt", "LICENSES/LGPL-3.0.txt",
                         "ffmpeg/ffmpeg.exe", "PySide6/plugins/multimedia/ffmpegmediaplugin.dll"):
                (folder / name).write_bytes(b"payload")
            (folder / "Qt6Core.dll").write_bytes(b"core")
            text = module.build(Path(tmp) / "m.md", folder).read_text(encoding="utf-8")
            self.assertIn("Qt6Core.dll", text)
            self.assertIn("sha256", text)
            self.assertIn("ffmpegmediaplugin.dll", text)


if __name__ == "__main__":
    unittest.main()



class PaymentCacheUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_manual_payment_dialog_saves_server_data_and_labels_offline_cache(self):
        from hmz_licensing import payments as payment_state

        # Keep this UI test independent of the order in which other payment tests run.
        payment_state._payment_data_cache = {}
        payment_state._payment_fetch_ok = False
        payment_state._payment_fetched_at = 0.0
        tmp = tempfile.TemporaryDirectory()
        try:
            controller = vs.StudioAppController(custom_data_dir=Path(tmp.name))
            with patch.object(vs, "NetworkCheckWorkerThread", _StubWorker):
                first = vs.ManualPaymentDialog(controller)
                first._on_payment_update_fetched({
                    "payment_fetch_ok": True,
                    "payment_fetched_at": 1234567890,
                })
                first.close()

                second = vs.ManualPaymentDialog(controller)
                self.assertIn("آخر بيانات دفع محفوظة", second.lbl_source_status.text())
                payload, saved_at = second._load_payment_cache()
                self.assertIsNotNone(payload)
                self.assertEqual(saved_at, 1234567890)
                second.close()
        finally:
            tmp.cleanup()
