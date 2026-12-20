# -*- coding: utf-8 -*-
"""`--diagnose-text`: the read-only command that answers "it is still reversed on my machine".

It prints what the text engine does with one string on the machine that shows the problem, and
writes the rendered line beside it. Nothing about rendering changes, so a diagnostic cannot become
a second bug. What is tested here is that it reports the truth for each branch and that it never
needs a display.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_studio_text as T  # noqa: E402

ARABIC = "استوديو المونتاج الاحترافي"


class _CoverageWithoutArabic:
    def covers(self, ch: str) -> bool:
        return not ("\u0600" <= ch <= "\u06ff")


class DiagnoseTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.out = Path(self._dir.name)

    def test_it_reports_the_shaping_state_and_writes_the_line(self):
        report = T.diagnose_text(ARABIC, out_dir=self.out)
        for key in ("shaping_raqm", "shaping_raqm_reorders", "shaping_reshaper",
                    "shaping_shapes_arabic", "resolved_font_path", "drawn_text",
                    "fallback_branch_fired", "arabic_run_font_path", "reordered", "files"):
            self.assertIn(key, report, key)
        self.assertEqual(len(report["files"]), 2, report.get("render_error", "no error reported"))
        for written in report["files"]:
            self.assertTrue(Path(written).is_file(), written)
            self.assertGreater(Path(written).stat().st_size, 1000, written)

    def test_it_reports_when_the_fallback_branch_fires(self):
        # Pinned like the fallback tests: the runner has no raqm, a desktop has one, and the branch
        # being reported here is the font fallback, not the shaping strategy.
        real_cov, real_raqm = T.font_coverage, T.usable_raqm
        T.font_coverage = lambda font: _CoverageWithoutArabic()  # type: ignore[assignment]
        T.usable_raqm = lambda: True  # type: ignore[assignment]
        try:
            T._CACHE.clear()
            report = T.diagnose_text(ARABIC, out_dir=self.out)
        finally:
            T.font_coverage = real_cov  # type: ignore[assignment]
            T.usable_raqm = real_raqm  # type: ignore[assignment]
            T._CACHE.clear()
        self.assertTrue(report["fallback_branch_fired"],
                        "a family with no Arabic must be reported as taking the fallback branch")
        self.assertTrue(report["reordered"],
                        "the drawn string must be reported as reordered on that branch")

    def test_it_does_not_change_what_the_renderer_draws(self):
        """The diagnostic renders its own image; the layer for the same text is unchanged."""
        from video_studio_core import TextStyleSettings

        style = TextStyleSettings(text=ARABIC, font_family="Segoe UI", font_size=64,
                                  bold=False, stroke_width=0, shadow_enabled=False)
        before_bgr, before_alpha = T.render_text_layer(style, 800, 600)
        T.diagnose_text(ARABIC, out_dir=self.out)
        after_bgr, after_alpha = T.render_text_layer(style, 800, 600)
        import numpy as np

        self.assertTrue(np.array_equal(before_alpha, after_alpha))
        self.assertTrue(np.array_equal(before_bgr, after_bgr))

    def test_the_command_runs_headless_and_prints_the_answer(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "video_studio.py"), "--diagnose-text", ARABIC,
             "--diagnose-out", str(self.out)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        )
        self.assertEqual(result.returncode, 0, result.stderr[-800:])
        out = result.stdout
        self.assertIn("shaping:", out)
        self.assertIn("resolved font:", out)
        self.assertIn("fallback branch fired:", out)
        self.assertIn("drawn text:", out)
        self.assertIn("wrote:", out)

    def test_a_missing_string_is_a_clear_exit_not_a_crash(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "video_studio.py"), "--diagnose-text"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("needs a string", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
