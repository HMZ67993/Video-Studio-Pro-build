# -*- coding: utf-8 -*-
"""The bundled FFmpeg: which build ships, how it is staged, and that the app finds it.

The licence question is the point of this file. An FFmpeg built with --enable-gpl cannot go inside a
closed-source paid product, so the staging script takes a shared LGPL build and refuses anything it
cannot verify. These tests pin the selection rules and the refusal, not the download.
"""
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
        archive = make_archive(self.root / "a.zip",
                               ["ff-x/bin/ffmpeg.exe", "ff-x/bin/avcodec-63.dll", "ff-x/LICENSE.txt"])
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


if __name__ == "__main__":
    unittest.main()
