# -*- coding: utf-8 -*-
"""Verify a built MSIX says what it is, before anyone treats it as shippable.

The packaging script already refuses to produce a submittable-looking package from placeholder
identity values: it names the file NOT-STORE-READY and puts STORE-READY-NO.txt inside the payload.
Nothing checked that, so a green pipeline could carry a package that cannot be submitted and nobody
would notice until submission. This is the check, and it runs in both directions:

  test mode   the package MUST be labelled as unsubmittable, and carry the marker
  store mode  the package MUST carry real Partner Center identity, the right version, the notices,
              and no marker

It also enforces a packaging decision that is easy to undo by accident: the Store package contains
no FFmpeg. That edition is the one where the LGPL relinking requirement is hardest to satisfy, so it
ships no LGPL binary at all and fetches a runtime into the user's profile instead.

  python tools/verify_msix.py --package dist/HMZVideoStudioPro_1.1.1.0_x64.msix --mode test
  python tools/verify_msix.py --package dist/HMZVideoStudioPro_1.1.1.0_x64.msix --mode store \
      --version 1.1.1.0
"""
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

PLACEHOLDER_NAME = "HMZBytes.HMZVideoStudioPro"
PLACEHOLDER_PUBLISHER = "CN=HMZ-Bytes-Placeholder"
MARKER = "STORE-READY-NO.txt"
NAMESPACE = {"f": "http://schemas.microsoft.com/appx/manifest/foundation/windows10"}

REQUIRED_FILES = (
    "AppxManifest.xml",
    "HMZVideoStudioPro.exe",
    "THIRD_PARTY_NOTICES.md",
    "EULA.md",
    "RELINK.md",
    "LICENSES/GPL-3.0.txt",
    "LICENSES/LGPL-3.0.txt",
)
FORBIDDEN_FILES = ("ffmpeg/ffmpeg.exe",)


class VerificationError(Exception):
    """A package that must not be shipped, with the reason a person can act on."""


def _names(package: zipfile.ZipFile) -> List[str]:
    return [name.replace("\\", "/").lstrip("/") for name in package.namelist()]


def _identity(package: zipfile.ZipFile) -> Dict[str, str]:
    try:
        raw = package.read("AppxManifest.xml")
    except KeyError:
        raise VerificationError("the package has no AppxManifest.xml")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise VerificationError(f"AppxManifest.xml is not well-formed XML: {exc}")
    identity = root.find("f:Identity", NAMESPACE)
    if identity is None:
        raise VerificationError("AppxManifest.xml has no Identity element")
    properties = root.find("f:Properties", NAMESPACE)
    values = {
        "name": (identity.get("Name") or "").strip(),
        "publisher": (identity.get("Publisher") or "").strip(),
        "version": (identity.get("Version") or "").strip(),
        "display_name": "",
        "publisher_display_name": "",
    }
    if properties is not None:
        display = properties.find("f:DisplayName", NAMESPACE)
        publisher_display = properties.find("f:PublisherDisplayName", NAMESPACE)
        values["display_name"] = (display.text or "").strip() if display is not None else ""
        values["publisher_display_name"] = (publisher_display.text or "").strip() if publisher_display is not None else ""
    return values


def verify(package_path: Path, mode: str, version: str = "") -> List[str]:
    """Return the lines to print. Raises VerificationError for anything that must not ship."""
    package_path = Path(package_path)
    if not package_path.is_file():
        raise VerificationError(f"no package at {package_path}")
    try:
        package = zipfile.ZipFile(package_path)
    except zipfile.BadZipFile:
        raise VerificationError(f"{package_path.name} is not an MSIX (a zip) at all")
    with package:
        names = _names(package)
        identity = _identity(package)
        lines = [
            f"package      : {package_path.name}",
            f"identity     : {identity['name']}",
            f"publisher    : {identity['publisher']}",
            f"display name : {identity['display_name']}",
            f"publisher    : {identity['publisher_display_name']}",
            f"version      : {identity['version']}",
        ]
        for required in REQUIRED_FILES:
            if required not in names:
                raise VerificationError(f"the package is missing {required}")
        for forbidden in FORBIDDEN_FILES:
            if forbidden in names:
                raise VerificationError(
                    f"the package contains {forbidden}. The Store edition ships no LGPL binary; it "
                    "fetches a runtime into the user's profile instead.")
        if not identity["version"]:
            raise VerificationError("the manifest has no Version")
        if not re.match(r"^\d+\.\d+\.\d+\.\d+$", identity["version"]):
            raise VerificationError(f"version {identity['version']!r} is not a four-part MSIX version")
        if not identity["display_name"]:
            raise VerificationError("the manifest has no DisplayName")

        has_marker = MARKER in names
        if mode == "test":
            if not has_marker:
                raise VerificationError(
                    "this is a test build but the package carries no " + MARKER +
                    ": a placeholder package that does not say so can be mistaken for a submittable one")
            if identity["name"] != PLACEHOLDER_NAME or identity["publisher"] != PLACEHOLDER_PUBLISHER:
                raise VerificationError(
                    "this is a test build, so the identity must be the placeholder "
                    f"({PLACEHOLDER_NAME} / {PLACEHOLDER_PUBLISHER}), not "
                    f"{identity['name']} / {identity['publisher']}")
            if "_NOT-STORE-READY" not in package_path.name:
                raise VerificationError(
                    f"the test package is named {package_path.name}; its name must say "
                    "_NOT-STORE-READY so nobody picks it up by accident")
            lines.append(f"marker       : {MARKER} present")
            lines.append("TEST BUILD: NOT STORE READY - structure only, cannot be submitted")
            return lines

        if mode != "store":
            raise VerificationError(f"unknown mode {mode!r} (expected test or store)")

        if has_marker:
            raise VerificationError(
                f"this is a Store build but the package contains {MARKER}: it was built with a "
                "placeholder identity and cannot be submitted")
        if identity["name"] == PLACEHOLDER_NAME or "placeholder" in identity["publisher"].lower():
            raise VerificationError(
                "the identity is still the placeholder: set MSIX_IDENTITY_NAME and MSIX_PUBLISHER "
                "from Partner Center")
        if not re.match(r"^[0-9A-Za-z][A-Za-z0-9.\-]*\.[A-Za-z0-9.\-]+$", identity["name"]):
            raise VerificationError(
                f"identity name {identity['name']!r} does not look like a Partner Center package name "
                "(it is Name.Publisher style)")
        if not identity["publisher"].upper().startswith("CN="):
            raise VerificationError(f"publisher {identity['publisher']!r} must be a CN= distinguished name")
        if "placeholder" in identity["publisher_display_name"].lower() or not identity["publisher_display_name"]:
            raise VerificationError(
                f"publisher display name {identity['publisher_display_name']!r} is missing or still a placeholder")
        if version:
            if identity["version"] != version:
                raise VerificationError(
                    f"the package is version {identity['version']} but the application is {version}")
            lines.append(f"version matches the application: {version}")
        lines.append("STORE BUILD: identity, version, notices and payload all present")
        return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify a built MSIX before it is shipped.")
    parser.add_argument("--package", required=True, help="path to the .msix")
    parser.add_argument("--mode", required=True, choices=("test", "store"))
    parser.add_argument("--version", default="", help="the application's four-part version, for store mode")
    args = parser.parse_args(argv)
    try:
        lines = verify(Path(args.package), args.mode, args.version)
    except VerificationError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
