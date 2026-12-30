# -*- coding: utf-8 -*-
"""Shared test setup.

A modal QMessageBox blocks until someone clicks it, and in a headless run nobody can. Any test that
drives a control the free edition locks would hang for ever rather than fail, which is worse than a
failure: it hides the rest of the suite. So the harness stubs the modal boxes and leaves the decision
under test where it belongs - tests assert on video_studio_locks.explain being called, not on a
window appearing.
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# Unit tests run without a generated build-info module. Give the test process an explicit,
# pinned Production profile at collection time (before unittest setUpClass hooks run). Read the
# public-key constants dynamically so individual tests can replace them with throwaway test keys.
from types import SimpleNamespace
import video_studio_licensing as licensing


def _test_build_info():
    key = licensing.LICENSE_PUBLIC_KEY_B64
    return SimpleNamespace(
        RELEASE_CHANNEL="production",
        API_BASE=licensing.PRODUCTION_API_BASE,
        LICENSE_PUBLIC_KEY_B64=key,
        ENTITLEMENT_PUBLIC_KEY_B64=key,
        UPDATE_PUBLIC_KEY_B64=licensing.UPDATE_PUBLIC_KEY_B64,
        LICENSE_KEY_CHANNEL="production",
        ENTITLEMENT_KEY_CHANNEL="production",
    )


licensing._build_info = _test_build_info


@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    """Replace the blocking message boxes with a stub that returns at once."""
    try:
        from PySide6.QtWidgets import QMessageBox
    except Exception:  # pragma: no cover - PySide6 missing means no UI tests to protect
        return
    ok = getattr(QMessageBox, "StandardButton", None)
    answer = ok.Ok if ok is not None else 0
    for name in ("information", "warning", "critical"):
        try:
            monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: answer))
        except Exception:
            pass


def pro_snapshot_patch():
    """A copy that is Pro because a signed snapshot says so.

    The owner's rule of 28 December 2026: a machine with no signed snapshot behaves as Free, so the
    local licence (is_pro/plan) no longer opens a gate. Tests that used to simulate a Pro copy by
    patching is_pro or plan patch this instead, and keep asserting the same thing about the UI.
    """
    from unittest import mock

    import video_studio_entitlements as entitlements

    return mock.patch.object(entitlements, "_sdk_feature_decision",
                             side_effect=lambda feature_id: (True, "sdk"))


def pytest_sessionfinish(session, exitstatus):
    """Close what the tests opened, while the interpreter is still healthy.

    Build #146 attempt 1 printed "941 passed, 44 skipped" and then the Windows interpreter died at
    exit with 0xC0000005 (an access violation), which turned a green suite into a red gate with no
    failing test to point at. What is still alive at that point is the Qt application the widget
    tests create and the per-thread frame-reader pools. Both are closed here, in the order the app
    closes them, and the summary says so: a crash after that line is a different fault from a crash
    before it, and the log then says which one happened.
    """
    # A shutdown that blocks is as bad as one that crashes, and build #147 lost forty minutes of
    # runner time to one. If this does not finish in two minutes, print every thread's stack and
    # exit, so the log names the line that hung instead of just going quiet.
    import faulthandler
    faulthandler.dump_traceback_later(120, exit=True)
    steps = []
    try:
        from video_studio_timeline import stop_all_preview_workers
        stopped = stop_all_preview_workers()
        if stopped:
            steps.append(f"preview_workers:{stopped}")
    except Exception as exc:                      # pragma: no cover - diagnostics only
        steps.append(f"preview_failed:{type(exc).__name__}")
    try:
        from video_studio_core import close_reader_pool
        close_reader_pool()
        steps.append("reader_pool")
    except Exception as exc:                      # pragma: no cover - diagnostics only
        steps.append(f"reader_pool_failed:{type(exc).__name__}")
    # Only the event loop is asked to stop. Closing the widgets was tried in build #147 and the
    # unit-test step hung on the Windows runner: a window's close handler can open a modal box, and
    # a headless run has nobody to click it. Nothing here may block.
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()
            steps.append("qt_quit")
    except Exception as exc:                      # pragma: no cover - diagnostics only
        steps.append(f"qt_failed:{type(exc).__name__}")
    import threading
    leftover = [t.name for t in threading.enumerate()
                if t is not threading.main_thread() and t.is_alive()]
    faulthandler.cancel_dump_traceback_later()
    session.config._hmz_teardown = ("TESTS TEARDOWN: " + (", ".join(steps) or "nothing_open") +
                                    f"; threads left: {len(leftover)}" +
                                    (f" {leftover[:6]}" if leftover else ""))


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    line = getattr(config, "_hmz_teardown", "")
    if line:
        terminalreporter.write_line(line)
