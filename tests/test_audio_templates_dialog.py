# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QApplication

from video_studio import AudioTemplatesDialog, StudioAppController
from video_studio_audio_templates import TEMPLATES


def test_audio_templates_dialog_loads_and_selects_without_crashing(tmp_path):
    app = QApplication.instance() or QApplication([])
    controller = StudioAppController(custom_data_dir=tmp_path)
    dialog = AudioTemplatesDialog(controller)

    assert dialog.lst.count() == len(TEMPLATES)
    assert dialog._selected() is TEMPLATES[0]
    assert dialog.lbl_desc.text()

    dialog.close()
