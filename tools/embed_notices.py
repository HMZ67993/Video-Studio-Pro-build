"""Regenerate video_studio_notices.py from THIRD_PARTY_NOTICES.md and LICENSES/.

Run from the repository root: python tools/embed_notices.py
The app compiles the result in, so the notices travel inside the single-file EXE instead of only
sitting next to it.
"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
TARGET = ROOT / "video_studio_notices.py"

TEMPLATE = '''"""Third-party notices, compiled into the executable.

Generated from THIRD_PARTY_NOTICES.md and LICENSES/ by tools/embed_notices.py. Do not edit by
hand: a test compares this module with those files and fails if they drift apart.

Why it is embedded: the single-file EXE is the artefact most people receive, and a notice that only
exists as a file beside it does not travel with the program. Shipping the same text in both places
means the LGPL's requirement to accompany the binary is met however the program is distributed.
"""

APP_NAME = "HMZ Video Studio Pro"

NOTICES_MARKDOWN = r"""{notices}"""

LICENCE_TEXTS = {{
    "LGPL-3.0": r"""{lgpl}""",
    "GPL-3.0": r"""{gpl}""",
}}


def notices_text() -> str:
    return NOTICES_MARKDOWN


def full_text() -> str:
    parts = [NOTICES_MARKDOWN]
    for name, text in LICENCE_TEXTS.items():
        parts.append("\\n\\n" + "=" * 78 + "\\n" + name + "\\n" + "=" * 78 + "\\n\\n" + text)
    return "".join(parts)
'''


def main() -> int:
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    lgpl = (ROOT / "LICENSES" / "LGPL-3.0.txt").read_text(encoding="utf-8")
    gpl = (ROOT / "LICENSES" / "GPL-3.0.txt").read_text(encoding="utf-8")
    TARGET.write_text(TEMPLATE.format(notices=notices, lgpl=lgpl, gpl=gpl), encoding="utf-8")
    print(f"wrote {TARGET} ({TARGET.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
