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
