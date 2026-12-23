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


@pytest.fixture(autouse=True)
def explicit_test_build_channel(monkeypatch):
    """Tests use a deliberate pinned profile; source runs never infer Production implicitly."""
    from types import SimpleNamespace
    import video_studio_licensing as licensing

    key = licensing.LICENSE_PUBLIC_KEY_B64
    metadata = SimpleNamespace(
        RELEASE_CHANNEL="production",
        API_BASE=licensing.PRODUCTION_API_BASE,
        LICENSE_PUBLIC_KEY_B64=key,
        ENTITLEMENT_PUBLIC_KEY_B64=key,
        UPDATE_PUBLIC_KEY_B64=licensing.UPDATE_PUBLIC_KEY_B64,
        LICENSE_KEY_CHANNEL="production",
        ENTITLEMENT_KEY_CHANNEL="production",
    )
    monkeypatch.setattr(licensing, "_build_info", lambda: metadata)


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
