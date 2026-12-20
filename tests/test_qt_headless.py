# -*- coding: utf-8 -*-
"""The Qt binding port, proved by building the real widgets headless.

A suite can pass on PySide6 while no window ever gets constructed, and a Signal that no longer
connects or a slot whose arguments changed is exactly what such a suite misses. This file builds
the controller, the main window, the editor and the dialogs on the offscreen platform, then proves
that signals are actually delivered, not merely declared.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

import video_studio as vs  # noqa: E402
import video_studio_panels as panels  # noqa: E402
import video_studio_timeline as timeline  # noqa: E402


# Directories that hold someone else's code. A developer who ran build.bat has a virtualenv inside
# the project (.hmz_build_venv), and a test that walks the tree and reads every .py then fails on
# three files inside site-packages that this project does not own.
SKIP_DIRS = {
    "__pycache__", "site-packages", "dist-packages", "node_modules",
    ".hmz_build_venv", ".venv", "venv", "env", "build", "dist", ".git", ".mypy_cache",
}


def _source_files(root: Path):
    """Every .py file this project owns, skipping virtualenvs, packaging output and tool caches."""
    for path in root.rglob("*.py"):
        parts = set(path.parts)
        if parts & SKIP_DIRS:
            continue
        if any(part.startswith(".") and part not in (".", "..") for part in path.relative_to(root).parts[:-1]):
            continue
        yield path


class BindingTests(unittest.TestCase):
    def test_the_application_runs_on_pyside6_and_never_imports_pyqt6(self):
        self.assertTrue(vs.HAS_QT)
        self.assertIn("PySide6.QtWidgets", sys.modules)
        old_binding = "Py" + "Qt6"
        self.assertFalse(any(name.startswith(old_binding) for name in sys.modules),
                         "the old Qt binding must not be imported anywhere in the running app")

    def test_no_source_file_still_imports_pyqt6_or_uses_pyqt_only_names(self):
        offenders = []
        # video_studio_notices.py is generated data: it embeds the third-party notice, which
        # explains in prose why the project left the old binding. It imports nothing from Qt at all
        # (asserted below), so it is text, not code that could bind to the wrong library.
        generated_data = {"video_studio_notices.py"}
        for path in _source_files(ROOT):
            if path.name in generated_data:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            # Built from pieces so this file does not itself contain the needles it looks for.
            needles = ("Py" + "Qt6", "pyqt" + "Signal", "pyqt" + "Slot", "pyqt" + "Property")
            if any(needle in text for needle in needles):
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"PyQt-only constructs left: {offenders}")
        # The exclusion above is only safe while that module stays data.
        notices_source = (ROOT / "video_studio_notices.py").read_text(encoding="utf-8")
        statements = [ln for ln in notices_source.splitlines()
                      if re.match(r"\s*(import|from)\s+\S+\s+import\b|\s*import\s+\S+", ln)]
        self.assertEqual(statements, [], "the notices module must stay data: it imports nothing")


class HeadlessWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.controller = vs.StudioAppController(custom_data_dir=Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_main_window_and_editor_build(self):
        window = vs.VideoStudioMainWindow(self.controller, start_home=True)
        window.show()
        self.app.processEvents()
        self.assertTrue(window.isVisible())
        window.show_editor()
        self.app.processEvents()
        self.assertIsNotNone(window._stack.currentWidget())
        window.close()

    def test_the_browser_and_inspector_panels_build(self):
        window = vs.VideoStudioMainWindow(self.controller, start_home=True)
        window.show_editor()
        self.app.processEvents()
        browser = panels.BrowserPanel(window)
        browser.show()
        self.app.processEvents()
        self.assertGreater(browser._stack.count(), 0, "the browser must build its tabs")
        inspector = panels.InspectorPanel(window)
        inspector.show()
        self.app.processEvents()
        self.assertGreater(inspector.count(), 0, "the inspector must build its tabs")
        browser.close()
        inspector.close()
        window.close()

    def test_the_timeline_widget_builds(self):
        window = vs.VideoStudioMainWindow(self.controller, start_home=True)
        window.show_editor()
        self.app.processEvents()
        widget = timeline.MultiTrackTimelineWidget(self.controller, window)
        widget.show()
        self.app.processEvents()
        self.assertIsNotNone(widget)
        widget.close()
        window.close()

    def test_the_dialogs_build(self):
        for name in ("LicenseDialog", "ExportDialog", "StoreDialog", "GuideDialog"):
            cls = getattr(vs, name)
            dialog = cls(self.controller)
            dialog.show()
            self.app.processEvents()
            self.assertTrue(dialog.isVisible(), name)
            dialog.close()

    def test_a_widget_signal_is_delivered(self):
        """The failure a mechanical port hides: the declaration is fine, the connection is not."""
        dialog = vs.LicenseDialog(self.controller)
        seen = []
        dialog.txt_key.textChanged.connect(lambda text: seen.append(text))
        dialog.txt_key.setText("HMZ-VSP-TEST")
        self.app.processEvents()
        self.assertEqual(seen, ["HMZ-VSP-TEST"])
        dialog.close()

    def test_a_custom_signal_on_a_worker_thread_is_delivered(self):
        worker = vs.ExportWorkerThread(self.controller.project, "out.mp4", "1080p (Full HD)", 30)
        seen = []
        worker.progress_detail.connect(lambda rate, eta: seen.append((rate, eta)))
        worker.progress_detail.emit(12.5, 90)
        self.app.processEvents()
        self.assertEqual(seen, [(12.5, 90)])

    def test_the_startup_update_check_does_not_raise(self):
        """It read a settings key and a module constant that no longer exist, so the timer raised
        NameError four seconds after every launch and the update check never ran."""
        window = vs.VideoStudioMainWindow(self.controller, start_home=True)
        original = vs.NetworkCheckWorkerThread
        started = []

        class Stub:
            def __init__(self, cache_dir, license_mgr, parent=None):
                started.append((cache_dir, license_mgr))
                self.update_fetched = _NullSignal()
                self.finished = _NullSignal()

            def isRunning(self):
                return False

            def start(self):
                started.append("started")

        vs.NetworkCheckWorkerThread = Stub
        try:
            window._start_background_update_check()
        finally:
            vs.NetworkCheckWorkerThread = original
            window.close()
        self.assertIn("started", started, "the worker must be created and started")

    def test_the_reverify_scheduler_does_nothing_for_an_unlicensed_install(self):
        window = vs.VideoStudioMainWindow(self.controller, start_home=True)
        before = list(self.controller.license_mgr.license_summary().items())
        window._maybe_reverify_license()          # must not raise, and must not start a worker
        self.assertEqual(list(self.controller.license_mgr.license_summary().items()), before)
        window.close()


class _NullSignal:
    def connect(self, *_args, **_kwargs):
        return None

    def emit(self, *_args, **_kwargs):
        return None


if __name__ == "__main__":
    unittest.main()
