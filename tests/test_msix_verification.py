# -*- coding: utf-8 -*-
"""The Store package has to say what it is, and the pipeline has to refuse the rest.

build_msix.ps1 already labels a placeholder package NOT-STORE-READY. That is worth nothing if the
workflow does not check it: a green build could carry a package that cannot be submitted, and the
first person to find out would be the one submitting it. These tests pin both directions, on
packages built here rather than on a real Windows run.
"""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import verify_msix  # noqa: E402

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10">
  <Identity Name="{name}" Publisher="{publisher}" Version="{version}" ProcessorArchitecture="x64" />
  <Properties>
    <DisplayName>{display}</DisplayName>
    <PublisherDisplayName>{publisher_display}</PublisherDisplayName>
    <Description>HMZ Video Studio Pro</Description>
    <Logo>Assets\\Square150x150Logo.png</Logo>
  </Properties>
</Package>
"""

REAL = {
    "name": "12345HMZBytes.HMZVideoStudioPro",
    "publisher": "CN=1A2B3C4D-0000-1111-2222-333344445555",
    "publisher_display": "HMZ-Bytes",
    "version": "1.1.1.0",
}
PLACEHOLDER = {
    "name": verify_msix.PLACEHOLDER_NAME,
    "publisher": verify_msix.PLACEHOLDER_PUBLISHER,
    "publisher_display": "HMZ-Bytes",
    "version": "1.1.1.0",
}


class WorkflowGlobTests(unittest.TestCase):
    """The workflow must find the package build_msix.ps1 actually writes."""

    def test_the_workflow_glob_matches_the_not_store_ready_name(self):
        import fnmatch
        import re

        workflow = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        globs = set(re.findall(r"dist/(HMZVideoStudioPro_[^\s'\"]*\.msix)", workflow))
        self.assertTrue(globs, "the workflow has no MSIX glob at all")
        # The suffix lands after x64, so a pattern that ends at "_x64.msix" finds nothing.
        for name in ("HMZVideoStudioPro_1.1.1.0_x64_NOT-STORE-READY.msix",
                     "HMZVideoStudioPro_1.1.1.0_x64.msix"):
            self.assertTrue(any(fnmatch.fnmatch(name, glob) for glob in globs),
                            f"no workflow glob matches {name}: {sorted(globs)}")


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def package(self, identity, marker=True, name=None, extra=(), missing=()):
        filename = name or ("HMZVideoStudioPro_1.1.1.0_x64_NOT-STORE-READY.msix" if marker
                            else "HMZVideoStudioPro_1.1.1.0_x64.msix")
        path = self.root / filename
        manifest = MANIFEST.format(
            name=identity["name"], publisher=identity["publisher"], version=identity["version"],
            display="HMZ Video Studio Pro", publisher_display=identity["publisher_display"])
        files = {
            "AppxManifest.xml": manifest,
            "HMZVideoStudioPro.exe": "MZ",
            "THIRD_PARTY_NOTICES.md": "notices",
            "EULA.md": "eula",
            "RELINK.md": "relink",
            "LICENSES/GPL-3.0.txt": "gpl",
            "LICENSES/LGPL-3.0.txt": "lgpl",
            "Assets/Square150x150Logo.png": "png",
        }
        if marker:
            files[verify_msix.MARKER] = "STORE-READY: NO"
        for key in missing:
            files.pop(key, None)
        for key, value in extra:
            files[key] = value
        with zipfile.ZipFile(path, "w") as archive:
            for key, value in files.items():
                archive.writestr(key, value)
        return path

    # --- test mode -------------------------------------------------------------------------
    def test_a_labelled_test_package_passes(self):
        lines = verify_msix.verify(self.package(PLACEHOLDER), "test")
        self.assertTrue(any("NOT STORE READY" in line for line in lines), lines)

    def test_a_placeholder_package_without_the_marker_fails(self):
        with self.assertRaises(verify_msix.VerificationError) as caught:
            verify_msix.verify(self.package(PLACEHOLDER, marker=False,
                                            name="HMZVideoStudioPro_1.1.1.0_x64.msix"), "test")
        self.assertIn(verify_msix.MARKER, str(caught.exception))

    def test_a_real_identity_cannot_be_built_in_test_mode(self):
        with self.assertRaises(verify_msix.VerificationError):
            verify_msix.verify(self.package(REAL, marker=True), "test")

    # --- store mode ------------------------------------------------------------------------
    def test_a_real_store_package_passes(self):
        lines = verify_msix.verify(self.package(REAL, marker=False), "store", "1.1.1.0")
        self.assertTrue(any("STORE BUILD" in line for line in lines), lines)

    def test_a_store_build_with_the_marker_fails(self):
        with self.assertRaises(verify_msix.VerificationError) as caught:
            verify_msix.verify(self.package(PLACEHOLDER, marker=True), "store", "1.1.1.0")
        self.assertIn("placeholder", str(caught.exception).lower())

    def test_a_placeholder_publisher_fails_the_store_build(self):
        identity = dict(REAL, publisher="CN=HMZ-Bytes-Placeholder")
        with self.assertRaises(verify_msix.VerificationError):
            verify_msix.verify(self.package(identity, marker=False), "store", "1.1.1.0")

    def test_a_version_that_disagrees_with_the_application_fails(self):
        identity = dict(REAL, version="1.1.0.0")
        with self.assertRaises(verify_msix.VerificationError) as caught:
            verify_msix.verify(self.package(identity, marker=False), "store", "1.1.1.0")
        self.assertIn("1.1.0.0", str(caught.exception))

    def test_a_two_part_version_is_refused(self):
        identity = dict(REAL, version="1.1")
        with self.assertRaises(verify_msix.VerificationError):
            verify_msix.verify(self.package(identity, marker=False), "store")

    # --- both modes ------------------------------------------------------------------------
    def test_a_missing_notice_fails_in_either_mode(self):
        for mode, identity in (("test", PLACEHOLDER), ("store", REAL)):
            path = self.package(identity, marker=(mode == "test"), missing=("EULA.md",))
            with self.assertRaises(verify_msix.VerificationError) as caught:
                verify_msix.verify(path, mode, "1.1.1.0")
            self.assertIn("EULA.md", str(caught.exception))

    def test_a_package_carrying_ffmpeg_is_refused(self):
        path = self.package(PLACEHOLDER, extra=(("ffmpeg/ffmpeg.exe", "MZ"),))
        with self.assertRaises(verify_msix.VerificationError) as caught:
            verify_msix.verify(path, "test")
        self.assertIn("ffmpeg", str(caught.exception).lower())

    def test_a_file_that_is_not_a_package_is_refused(self):
        path = self.root / "not-a-package.msix"
        path.write_text("this is not a zip", encoding="utf-8")
        with self.assertRaises(verify_msix.VerificationError):
            verify_msix.verify(path, "test")

    def test_the_command_line_exit_code_is_the_verdict(self):
        good = self.package(PLACEHOLDER)
        self.assertEqual(verify_msix.main(["--package", str(good), "--mode", "test"]), 0)
        self.assertEqual(verify_msix.main(["--package", str(good), "--mode", "store",
                                           "--version", "1.1.1.0"]), 1)


if __name__ == "__main__":
    unittest.main()
