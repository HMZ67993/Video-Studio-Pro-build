# -*- coding: utf-8 -*-
"""Install-channel detection and the Store package definition.

A packaged (MSIX) build must never download or install its own update: the Store owns updates for it.
These tests cover the decision logic and the manifest/assets that the packaging step depends on.
"""
import os
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from video_studio_channel import (  # noqa: E402
    EXTERNAL, STORE, install_channel, update_message_key, updates_managed_externally,
)


class ChannelTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("HMZ_FORCE_CHANNEL", None)

    def test_external_build_updates_itself(self):
        os.environ["HMZ_FORCE_CHANNEL"] = EXTERNAL
        self.assertEqual(install_channel(), EXTERNAL)
        self.assertFalse(updates_managed_externally())
        self.assertEqual(update_message_key(), "")

    def test_store_build_never_self_updates(self):
        os.environ["HMZ_FORCE_CHANNEL"] = STORE
        self.assertEqual(install_channel(), STORE)
        self.assertTrue(updates_managed_externally(), "a Store build must not replace its own package")
        self.assertEqual(update_message_key(), "update_store_managed")

    def test_detection_defaults_to_external_off_windows(self):
        os.environ.pop("HMZ_FORCE_CHANNEL", None)
        if not sys.platform.startswith("win"):
            self.assertEqual(install_channel(), EXTERNAL)


class StoreManifestTests(unittest.TestCase):
    NS = {
        "f": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
        "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
        "rescap": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
    }

    def setUp(self):
        self.msix = ROOT / "msix"
        self.manifest_path = self.msix / "AppxManifest.xml"

    def test_manifest_is_well_formed_and_complete(self):
        tree = ET.parse(self.manifest_path)
        root = tree.getroot()
        identity = root.find("f:Identity", self.NS)
        self.assertIsNotNone(identity)
        for attr in ("Name", "Publisher", "Version", "ProcessorArchitecture"):
            self.assertTrue(identity.get(attr), f"Identity@{attr} is required by the Store")
        app = root.find("f:Applications/f:Application", self.NS)
        self.assertEqual(app.get("EntryPoint"), "Windows.FullTrustApplication")
        self.assertEqual(app.get("Executable"), "HMZVideoStudioPro.exe")
        caps = [c.get("Name") for c in root.findall("f:Capabilities/rescap:Capability", self.NS)]
        self.assertIn("runFullTrust", caps)

    def test_every_declared_asset_exists(self):
        root = ET.parse(self.manifest_path).getroot()
        logos = [root.find("f:Properties/f:Logo", self.NS).text]
        visual = root.find("f:Applications/f:Application/uap:VisualElements", self.NS)
        logos += [visual.get("Square150x150Logo"), visual.get("Square44x44Logo")]
        tile = visual.find("uap:DefaultTile", self.NS)
        logos += [tile.get("Wide310x150Logo"), tile.get("Square71x71Logo"), tile.get("Square310x310Logo")]
        logos.append(visual.find("uap:SplashScreen", self.NS).get("Image"))
        for rel in logos:
            path = self.msix / rel.replace("\\", "/")
            self.assertTrue(path.is_file(), f"missing Store asset: {rel}")
            self.assertGreater(path.stat().st_size, 100, f"suspiciously small asset: {rel}")

    def test_packaging_script_is_present_and_tolerates_placeholder_identity(self):
        script = (self.msix / "build_msix.ps1").read_text(encoding="utf-8")
        self.assertIn("STORE-READY: NO", script)
        self.assertIn("MSIX_IDENTITY_NAME", script)
        self.assertIn("makeappx", script)

    def test_icon_is_a_multi_size_ico(self):
        """Nuitka embeds icon.ico; a single oversized entry fails on Windows."""
        from PIL import Image
        ico = ROOT / "icon.ico"
        self.assertTrue(ico.is_file())
        image = Image.open(ico)
        sizes = image.ico.sizes()
        self.assertGreaterEqual(len(sizes), 4, f"icon.ico should carry several sizes, got {sizes}")
        self.assertIn((256, 256), sizes)


if __name__ == "__main__":
    unittest.main()
