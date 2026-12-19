# -*- coding: utf-8 -*-
"""The build must be reproducible and the version must come from one place.

Two failures are covered:
  * requirements.txt asking for ">=" ranges, so the same commit could build against different
    library versions in CI than on the machine that was tested;
  * a version number written in three files that quietly drift apart (the app, the installer, the
    MSIX manifest is patched from the app at build time).
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from video_studio_i18n import APP_VERSION  # noqa: E402


def _requirements_lines(name: str):
    for raw in (ROOT / name).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            yield line


class PinnedRequirementsTests(unittest.TestCase):
    def test_every_requirement_is_pinned_exactly(self):
        for name in ("requirements.txt", "requirements-ai.txt"):
            for line in _requirements_lines(name):
                self.assertIn("==", line, f"{name}: {line!r} is not pinned to an exact version")
                self.assertNotIn(">=", line, f"{name}: {line!r} uses a range")
                self.assertNotIn("~=", line, f"{name}: {line!r} uses a range")
                self.assertNotIn(">", line.replace("==", ""), f"{name}: {line!r} uses a lower bound")

    def test_build_script_and_requirements_agree(self):
        """build.bat installs with a constraints file; it must not contradict requirements.txt."""
        text = (ROOT / "build.bat").read_text(encoding="utf-8", errors="replace")
        pinned = {m.group(1).lower(): m.group(2) for m in re.finditer(r"echo\s+([A-Za-z0-9_.\-]+)==([0-9][0-9A-Za-z.\-]*)", text)}
        self.assertTrue(pinned, "no pinned versions found in build.bat")
        required = {}
        for line in _requirements_lines("requirements.txt"):
            name, version = line.split("==", 1)
            required[name.strip().lower()] = version.strip()
        for name, version in pinned.items():
            if name in required:
                self.assertEqual(required[name], version,
                                 f"build.bat pins {name}=={version} but requirements.txt says {required[name]}")

    def test_the_ai_runtime_is_pinned_to_the_same_versions_as_the_build_script(self):
        text = (ROOT / "build.bat").read_text(encoding="utf-8", errors="replace")
        ai_pins = dict(re.findall(r"echo\s+([A-Za-z0-9_.\-]+)==([0-9][0-9A-Za-z.\-]*)", text))
        declared = {}
        for line in _requirements_lines("requirements-ai.txt"):
            name, version = line.split("==", 1)
            declared[name.strip().lower()] = version.strip()
        for name, version in declared.items():
            if name in ai_pins:
                self.assertEqual(ai_pins[name], version,
                                 f"requirements-ai.txt pins {name}=={version}, build.bat says {ai_pins[name]}")


class VersionTests(unittest.TestCase):
    def test_the_version_is_a_three_part_number(self):
        self.assertRegex(APP_VERSION, r"^\d+\.\d+\.\d+$")

    def test_the_installer_takes_the_version_from_the_application(self):
        """One source: APP_VERSION. The installer includes build\version.iss, generated from it."""
        text = (ROOT / "installer.iss").read_text(encoding="utf-8", errors="replace")
        self.assertIn("build\\version.iss", text, "installer.iss must include the generated version")
        self.assertIsNone(re.search(r'#define MyAppVersion "\d', text),
                          "a second hardcoded version is how the two drifted apart before")
        import importlib
        sys.path.insert(0, str(ROOT / "tools"))
        writer = importlib.import_module("write_version_iss")
        self.assertEqual(writer.app_version(), APP_VERSION)

    def test_the_msix_manifest_placeholder_is_replaced_by_the_build(self):
        """The manifest keeps a placeholder; build_msix.ps1 rewrites it from APP_VERSION."""
        manifest = (ROOT / "msix" / "AppxManifest.xml").read_text(encoding="utf-8", errors="replace")
        script = (ROOT / "msix" / "build_msix.ps1").read_text(encoding="utf-8", errors="replace")
        self.assertIn('Version="1.0.0.0"', manifest)
        self.assertIn('Version="1.0.0.0"', script, "the build script must replace the manifest placeholder")


if __name__ == "__main__":
    unittest.main()


class StandaloneFolderTests(unittest.TestCase):
    """Nuitka names its output folder after the script, not after --output-filename."""

    def test_the_workflow_looks_for_the_folder_nuitka_actually_creates(self):
        text = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        self.assertNotIn("HMZVideoStudioPro.dist", text,
                         "the folder is video_studio.dist; a hardcoded name made a finished build look failed")
        self.assertIn("*.dist", text)

    def test_build_bat_looks_for_the_folder_nuitka_actually_creates(self):
        text = (ROOT / "build.bat").read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("%APP_NAME%.dist\\%APP_NAME%.exe", text)
        self.assertIn("*.dist", text)
