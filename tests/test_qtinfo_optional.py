# -*- coding: utf-8 -*-
from video_studio import qtinfo


def test_unloaded_optional_multimedia_module_is_not_reported_as_an_error(monkeypatch):
    monkeypatch.setattr(qtinfo.sys, "platform", "win32")
    monkeypatch.setattr(
        qtinfo, "_loaded_on_windows",
        lambda name: (None, f"{name}.dll is not loaded in this process (GetModuleHandleW returned null)"),
    )

    entry = qtinfo.module_report("Qt6Multimedia")

    assert entry["origin"] == "not_loaded"
    monkeypatch.setattr(qtinfo, "provenance", lambda: [entry])
    assert "not loaded in this process (optional Qt module; informational)" in "\n".join(qtinfo.lines())


def test_missing_required_qt_module_remains_unverified(monkeypatch):
    monkeypatch.setattr(qtinfo.sys, "platform", "win32")
    monkeypatch.setattr(
        qtinfo, "_loaded_on_windows",
        lambda name: (None, f"{name}.dll is not loaded in this process (GetModuleHandleW returned null)"),
    )

    assert qtinfo.module_report("Qt6Core")["origin"] == "unverified"
