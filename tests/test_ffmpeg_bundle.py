# -*- coding: utf-8 -*-
"""The bundled FFmpeg: which build ships, how it is staged, and that the app finds it.

The licence question is the point of this file. An FFmpeg built with --enable-gpl cannot go inside a
closed-source paid product, so the staging script takes a shared LGPL build and refuses anything it
cannot verify. These tests pin the selection rules and the refusal, not the download.
"""
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_ffmpeg as ffmpeg_mod  # noqa: E402
from tools import fetch_ffmpeg  # noqa: E402


def make_archive(path: Path, names) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name in names:
            bundle.writestr(name, b"x" * 16)
    return path


class SelectionTests(unittest.TestCase):
    def test_only_the_runtime_and_its_libraries_are_selected(self):
        names = [
            "ffmpeg-n9.1/bin/ffmpeg.exe",
            "ffmpeg-n9.1/bin/ffprobe.exe",
            "ffmpeg-n9.1/bin/ffplay.exe",          # unused: not shipped
            "ffmpeg-n9.1/bin/avcodec-63.dll",
            "ffmpeg-n9.1/bin/swscale-10.dll",
            "ffmpeg-n9.1/bin/ffmpeg.pdb",          # debug symbols: not shipped
            "ffmpeg-n9.1/LICENSE.txt",
            "ffmpeg-n9.1/doc/index.html",          # documentation: not shipped
        ]
        chosen = [Path(n).name for n in fetch_ffmpeg.select_members(names)]
        self.assertIn("ffmpeg.exe", chosen)
        self.assertIn("ffprobe.exe", chosen)
        self.assertIn("avcodec-63.dll", chosen)
        self.assertIn("LICENSE.txt", chosen)
        self.assertNotIn("ffplay.exe", chosen)
        self.assertNotIn("ffmpeg.pdb", chosen)
        self.assertNotIn("index.html", chosen)

    def test_the_pinned_hash_is_a_full_sha256(self):
        self.assertEqual(len(fetch_ffmpeg.SHA256), 64)
        int(fetch_ffmpeg.SHA256, 16)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_installing_flattens_the_runtime_into_the_target(self):
        archive = self.root / "a.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in ("ff-x/bin/ffmpeg.exe", "ff-x/bin/avcodec-63.dll"):
                bundle.writestr(name, b"x" * 16)
            bundle.writestr("ff-x/LICENSE.txt", "GNU LESSER GENERAL PUBLIC LICENSE Version 3")
        written = fetch_ffmpeg.install(archive, self.root / "stage")
        names = sorted(p.name for p in written)
        self.assertEqual(names, ["LICENSE.txt", "avcodec-63.dll", "ffmpeg.exe"])
        self.assertTrue((self.root / "stage" / "ffmpeg.exe").is_file())

    def test_a_static_build_is_refused(self):
        """No DLLs means the code is inside the exe, which breaks the replaceability the licence needs."""
        archive = make_archive(self.root / "static.zip", ["ff-x/bin/ffmpeg.exe"])
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.install(archive, self.root / "stage")

    def test_an_archive_without_ffmpeg_is_refused(self):
        archive = make_archive(self.root / "odd.zip", ["ff-x/bin/avcodec-63.dll"])
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.install(archive, self.root / "stage")

    def test_a_different_archive_is_refused_by_the_hash_check(self):
        archive = make_archive(self.root / "a.zip", ["ff-x/bin/ffmpeg.exe", "ff-x/bin/avcodec-63.dll"])
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.main(["--archive", str(archive), "--target", str(self.root / "stage")])


class DiscoveryTests(unittest.TestCase):
    def test_the_bundled_folder_is_found_before_the_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_dir = root / "app"
            (app_dir / "ffmpeg").mkdir(parents=True)
            exe = app_dir / "ffmpeg" / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
            exe.write_bytes(b"")
            original = sys.argv[0]
            sys.argv[0] = str(app_dir / "HMZVideoStudioPro.exe")
            try:
                found = ffmpeg_mod.find_ffmpeg(root / "data")
            finally:
                sys.argv[0] = original
            self.assertEqual(found, str(exe))

    def test_a_configured_path_still_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chosen = root / "chosen-ffmpeg"
            chosen.write_bytes(b"")
            app_dir = root / "app"
            (app_dir / "ffmpeg").mkdir(parents=True)
            (app_dir / "ffmpeg" / "ffmpeg").write_bytes(b"")
            original = sys.argv[0]
            sys.argv[0] = str(app_dir / "HMZVideoStudioPro.exe")
            try:
                found = ffmpeg_mod.find_ffmpeg(root / "data", str(chosen))
            finally:
                sys.argv[0] = original
            self.assertEqual(found, str(chosen))


class NoticeTests(unittest.TestCase):
    """What the shipped paperwork claims has to match what the build actually does."""

    def test_both_licence_texts_ship(self):
        lgpl = (ROOT / "LICENSES" / "FFMPEG-LGPL-3.0.txt").read_text(encoding="utf-8")
        gpl = (ROOT / "LICENSES" / "GPL-3.0.txt").read_text(encoding="utf-8")
        self.assertIn("GNU LESSER GENERAL PUBLIC LICENSE", lgpl)
        self.assertIn("Version 3, 29 June 2007", lgpl)
        self.assertIn("GNU GENERAL PUBLIC LICENSE", gpl)
        self.assertIn("Version 3, 29 June 2007", gpl)

    def test_the_notice_says_it_is_bundled_and_names_the_build(self):
        notice = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        start = notice.index("## FFmpeg")
        section = notice[start:notice.index("## AI runtime", start)]
        self.assertIn("Bundled", section)
        self.assertIn("LGPL", section)
        self.assertIn("shared", section)
        self.assertIn("ffplay.exe", section)      # the exclusion is stated, not silent
        self.assertIn("LICENSES/GPL-3.0.txt", section)
        self.assertNotIn("not bundled", section.lower())

    def test_the_embedded_copy_matches_the_markdown(self):
        import video_studio_notices as embedded
        self.assertIn("ffplay.exe", embedded.NOTICES_MARKDOWN)
        self.assertIn("LGPL", embedded.NOTICES_MARKDOWN)
        # The embedded copy carries the LGPL and GPL texts once each; the archive's own
        # ffmpeg/LICENSE.txt travels inside the folder and is named in the notice.
        self.assertIn("GNU LESSER GENERAL PUBLIC LICENSE", embedded.LICENCE_TEXTS["LGPL-3.0"])
        self.assertIn("GNU GENERAL PUBLIC LICENSE", embedded.LICENCE_TEXTS["GPL-3.0"])
        self.assertIn("ffmpeg/LICENSE.txt", embedded.NOTICES_MARKDOWN)

    def test_both_build_paths_stage_the_runtime(self):
        bat = (ROOT / "build.bat").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        self.assertIn("tools\\fetch_ffmpeg.py", bat)
        self.assertIn("tools/fetch_ffmpeg.py", workflow)
        self.assertIn("ffmpeg/ffmpeg.exe", workflow)


class PinTests(unittest.TestCase):
    """The pin has two halves and both must be fixed.

    A rolling "latest" URL with a pinned hash fails the build the day upstream rebuilds, for a reason
    that has nothing to do with this repository. A dated tag plus the hash describes one build
    permanently.
    """

    def test_the_url_names_a_dated_release_not_the_rolling_tag(self):
        self.assertNotIn("/download/latest/", fetch_ffmpeg.DOWNLOAD_URL)
        self.assertIn("/releases/download/autobuild-", fetch_ffmpeg.DOWNLOAD_URL)
        self.assertIn(fetch_ffmpeg.RELEASE_TAG, fetch_ffmpeg.DOWNLOAD_URL)
        self.assertTrue(fetch_ffmpeg.DOWNLOAD_URL.endswith(fetch_ffmpeg.ASSET))

    def test_the_pinned_build_is_named_in_the_asset(self):
        self.assertIn("n9.1-55-g7b14643730", fetch_ffmpeg.ASSET)
        self.assertIn("lgpl-shared", fetch_ffmpeg.ASSET)     # GPL builds cannot be redistributed here


class ResolutionOrderTests(unittest.TestCase):
    """Which ffmpeg the application runs, in order, and why that order.

    The bug this pins: the copy the application once downloaded into its own data folder outranked
    the runtime shipped beside the EXE, so an upgrade kept running last year's FFmpeg.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app_dir = self.root / "app"
        (self.app_dir / "ffmpeg").mkdir(parents=True)
        # find_ffmpeg picks the filename by platform: a fixture called "ffmpeg" is invisible on
        # Windows, the lookup fell through to PATH, and the test measured the ffmpeg installed on
        # the runner instead of the one it had just written.
        self.exe_name = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
        self.bundled = self.app_dir / "ffmpeg" / self.exe_name
        self.bundled.write_bytes(b"")
        self.data_dir = self.root / "data"
        (self.data_dir / "ffmpeg").mkdir(parents=True)
        self.downloaded = self.data_dir / "ffmpeg" / self.exe_name
        self.downloaded.write_bytes(b"")
        self.original_argv = sys.argv[0]
        sys.argv[0] = str(self.app_dir / ("HMZVideoStudioPro.exe" if sys.platform.startswith("win") else "HMZVideoStudioPro"))

    def tearDown(self):
        sys.argv[0] = self.original_argv
        self.tmp.cleanup()

    def test_the_bundled_runtime_beats_a_downloaded_copy(self):
        found = ffmpeg_mod.find_ffmpeg(self.data_dir)
        self.assertEqual(found, str(self.bundled))
        self.assertEqual(ffmpeg_mod.LAST_RESOLUTION["source"], "bundled beside the EXE")
        # PATH is where a lookup that found neither copy would land, so it must not be the answer.
        on_path = shutil.which("ffmpeg")
        if on_path:
            self.assertNotEqual(found, on_path, "the answer came from PATH, not from the bundle")

    def test_an_explicit_settings_choice_still_wins(self):
        chosen = self.root / "chosen-ffmpeg"
        chosen.write_bytes(b"")
        self.assertEqual(ffmpeg_mod.find_ffmpeg(self.data_dir, str(chosen)), str(chosen))
        self.assertEqual(ffmpeg_mod.LAST_RESOLUTION["source"], "chosen in settings")

    def test_a_downloaded_copy_is_still_used_when_nothing_is_bundled(self):
        shutil.rmtree(self.app_dir / "ffmpeg")
        found = ffmpeg_mod.find_ffmpeg(self.data_dir)
        self.assertEqual(found, str(self.downloaded))
        self.assertEqual(ffmpeg_mod.LAST_RESOLUTION["source"], "downloaded earlier into app data")
        on_path = shutil.which("ffmpeg")
        if on_path:
            self.assertNotEqual(found, on_path, "the answer came from PATH, not from app data")

    def test_the_resolution_is_written_to_a_log_a_support_case_can_read(self):
        ffmpeg_mod._logged_resolution = None      # the log records changes; start clean for the test
        ffmpeg_mod.find_ffmpeg(self.data_dir)
        log = self.data_dir / ffmpeg_mod.FFMPEG_RESOLUTION_LOG
        self.assertTrue(log.is_file(), "the chosen ffmpeg must be recorded where support can see it")
        text = log.read_text(encoding="utf-8")
        self.assertIn("bundled beside the EXE", text)
        self.assertIn(str(self.bundled), text)


class BundledSelfTestTests(unittest.TestCase):
    """The build self-test's verdict on the FFmpeg beside the EXE."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_bundled_folder_is_only_a_warning(self):
        level, message = ffmpeg_mod.selftest_bundled_ffmpeg(self.root)
        self.assertEqual(level, "WARN")
        self.assertIn("ships none", message)

    def test_a_folder_without_the_executable_fails(self):
        (self.root / "ffmpeg").mkdir()
        level, message = ffmpeg_mod.selftest_bundled_ffmpeg(self.root)
        self.assertEqual(level, "FAIL")

    def test_an_executable_that_does_not_run_fails(self):
        """A shared build with its DLLs left behind keeps ffmpeg.exe on disk and cannot open a file."""
        (self.root / "ffmpeg").mkdir()
        exe = self.root / "ffmpeg" / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
        exe.write_bytes(b"")
        original = ffmpeg_mod.ffmpeg_version
        ffmpeg_mod.ffmpeg_version = lambda _path: None
        try:
            level, message = ffmpeg_mod.selftest_bundled_ffmpeg(self.root)
        finally:
            ffmpeg_mod.ffmpeg_version = original
        self.assertEqual(level, "FAIL")
        self.assertIn("does not run", message)

    def test_a_working_runtime_passes(self):
        (self.root / "ffmpeg").mkdir()
        exe = self.root / "ffmpeg" / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
        exe.write_bytes(b"")
        original = ffmpeg_mod.ffmpeg_version
        ffmpeg_mod.ffmpeg_version = lambda _path: (9, 1, 0)
        try:
            level, message = ffmpeg_mod.selftest_bundled_ffmpeg(self.root)
        finally:
            ffmpeg_mod.ffmpeg_version = original
        self.assertEqual(level, "PASS")
        self.assertIn("9.1.0", message)


class SourceRouteTests(unittest.TestCase):
    """The LGPL needs the source for the shipped build to be reachable, so the notice must say how."""

    def setUp(self):
        self.notice = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        start = self.notice.index("## FFmpeg")
        self.section = self.notice[start:self.notice.index("## AI runtime", start)]

    def test_the_exact_build_is_named(self):
        self.assertIn("7b14643730", self.section)
        self.assertIn("autobuild-2026-12-18-12-47", self.section)

    def test_the_source_route_is_concrete(self):
        self.assertIn("https://github.com/FFmpeg/FFmpeg", self.section)
        self.assertIn("https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/autobuild-2026-12-18-12-47", self.section)
        self.assertIn("HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip", self.section)

    def test_the_embedded_copy_carries_the_same_route(self):
        import video_studio_notices as embedded
        self.assertIn("7b14643730", embedded.NOTICES_MARKDOWN)


class ReplaceabilityClaimTests(unittest.TestCase):
    """The notice must not promise replaceability inside a signed MSIX unless it was proved."""

    def test_the_msix_claim_is_scoped_to_the_artefacts_that_allow_it(self):
        notice = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertNotIn("WindowsApps`, which an administrator can modify", notice)
        self.assertIn("In the signed MSIX package they are not replaceable", notice)


class LicenceGateTests(unittest.TestCase):
    """The build refuses an archive it cannot vouch for, and refuses to trample a folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _archive(self, licence_text, name="a.zip"):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("ff/bin/ffmpeg.exe", b"x")
            bundle.writestr("ff/bin/avcodec-63.dll", b"x")
            bundle.writestr("ff/LICENSE.txt", licence_text)
        return path

    def test_a_gpl_archive_is_refused(self):
        archive = self._archive("GNU GENERAL PUBLIC LICENSE Version 3")
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.install(archive, self.root / "stage")

    def test_an_archive_with_no_licence_text_is_refused(self):
        archive = self.root / "nolic.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("ff/bin/ffmpeg.exe", b"x")
            bundle.writestr("ff/bin/avcodec-63.dll", b"x")
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.install(archive, self.root / "stage")

    def test_a_folder_holding_something_else_is_not_overwritten(self):
        target = self.root / "stage"
        target.mkdir()
        (target / "someone-elses.dll").write_bytes(b"keep me")
        archive = self._archive("GNU LESSER GENERAL PUBLIC LICENSE Version 3")
        with self.assertRaises(SystemExit):
            fetch_ffmpeg.install(archive, target)
        self.assertTrue((target / "someone-elses.dll").is_file(), "the stranger must survive")

    def test_an_lgpl_archive_installs(self):
        archive = self._archive("GNU LESSER GENERAL PUBLIC LICENSE Version 3, 29 June 2007")
        written = fetch_ffmpeg.install(archive, self.root / "stage")
        self.assertEqual(sorted(p.name for p in written), ["LICENSE.txt", "avcodec-63.dll", "ffmpeg.exe"])

    def test_the_download_has_a_timeout_and_retries(self):
        source = (ROOT / "tools" / "fetch_ffmpeg.py").read_text(encoding="utf-8")
        self.assertIn("timeout=timeout", source)
        self.assertIn("attempts: int = 3", source)


class LicenceWordingTests(unittest.TestCase):
    """The notice has to state FFmpeg's licence correctly, and name the LGPL clause it relies on."""

    def setUp(self):
        import re as _re
        self.notice = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.qt = _re.sub(r"\s+", " ", self.notice[:self.notice.index("## FFmpeg")])
        start = self.notice.index("## FFmpeg")
        self.ffmpeg = _re.sub(r"\s+", " ", self.notice[start:self.notice.index("## AI runtime", start)])

    def test_ffmpeg_is_described_as_lgpl_2_1_or_later(self):
        self.assertIn("version 2.1 or later", self.ffmpeg)
        self.assertNotIn("which makes it **LGPL v3**", self.ffmpeg)

    def test_the_qt_route_names_the_clause_and_the_alternative(self):
        self.assertIn("§4(d)(1)", self.qt)
        self.assertIn("§4(d)(0)", self.qt)

    def test_ffmpeg_is_not_described_as_linked_in_process(self):
        self.assertIn("does not link the FFmpeg libraries", self.ffmpeg)

    def test_the_editions_are_explained(self):
        self.assertIn("does not bundle the runtime this application uses", self.ffmpeg)
        # The claim this replaced was not true: Qt's own multimedia backend carries FFmpeg-derived
        # code, so "the package contains no FFmpeg" could not be published unproven.
        self.assertNotIn("no FFmpeg at all", self.ffmpeg)
        self.assertIn("Qt's own multimedia backend", self.ffmpeg)

    def test_the_source_archive_is_named(self):
        self.assertIn("HMZVideoStudioPro_FFmpeg_Corresponding_Source.zip", self.ffmpeg)

    def test_the_eula_is_named(self):
        self.assertIn("EULA.md", self.notice)

    def test_the_entitlement_sentence_and_address(self):
        self.assertIn("Every buyer, including one who bought from the Microsoft Store", self.qt)
        self.assertIn("https://hmzbytes.gumroad.com", self.qt)
        self.assertIn("never the only way to obtain the program", self.qt)

    def test_the_qt_version_and_its_source_are_named(self):
        self.assertIn("6.12.1", self.qt)
        self.assertIn("https://download.qt.io/official_releases/qt/6.12/6.12.1/single/", self.qt)
        self.assertIn("https://code.qt.io/cgit/qt/qtbase.git/tag/?h=v6.12.1", self.qt)

    def test_the_embedded_copy_carries_the_same_sentence(self):
        import video_studio_notices as embedded
        self.assertIn("hmzbytes.gumroad.com", embedded.NOTICES_MARKDOWN)


class ApplicationDirTests(unittest.TestCase):
    def test_the_launcher_path_is_resolved_in_one_place(self):
        source = (ROOT / "video_studio_ffmpeg.py").read_text(encoding="utf-8")
        uses = [line for line in source.splitlines()
                if "os.path.abspath(sys.argv[0])" in line and line.strip().startswith("return")]
        self.assertEqual(len(uses), 1,
                         "two copies of the launcher lookup is how the orders drift apart")
        self.assertIn("def application_dir(", source)

    def test_buildconf_reads_the_configure_line(self):
        self.assertEqual(ffmpeg_mod.ffmpeg_buildconf("/nonexistent/ffmpeg"), "")


class SourceArchiveTests(unittest.TestCase):
    """The corresponding-source build must pin its inputs, not trust whatever arrived."""

    def setUp(self):
        self.source = (ROOT / "tools" / "build_ffmpeg_source.py").read_text(encoding="utf-8")

    def test_both_tarballs_are_pinned(self):
        import importlib
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "tools"))
        module = importlib.import_module("build_ffmpeg_source")
        for digest in (module.FFMPEG_SHA256, module.BUILDS_SHA256):
            self.assertEqual(len(digest), 64)
            int(digest, 16)

    def test_the_download_has_a_timeout_retries_and_a_hash_check(self):
        self.assertIn("timeout=timeout", self.source)
        self.assertIn("attempts: int = 3", self.source)
        self.assertIn("does not match the pinned", self.source)

    def test_the_readme_inside_says_the_tarballs_are_content_identical_only(self):
        self.assertIn("content-identical", self.source)


if __name__ == "__main__":
    unittest.main()
