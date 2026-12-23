# -*- coding: utf-8 -*-
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from video_studio import _make_notices_view


def test_third_party_notices_wrap_long_words_without_horizontal_scroll():
    app = QApplication.instance() or QApplication([])
    view = _make_notices_view("https://example.invalid/" + ("very-long-unbroken-section-" * 80))

    assert view.lineWrapMode() == QPlainTextEdit.LineWrapMode.WidgetWidth
    assert view.wordWrapMode() == QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
    assert view.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff

    view.close()
