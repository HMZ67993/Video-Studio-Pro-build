# -*- coding: utf-8 -*-
"""The hardware-encoder choice: probed, never assumed, and never allowed to break the CPU path.

The owner does not know what NVENC or QSV are. What he needs is for the export to use the graphics
card when the machine really has one, and to fall back to the processor without changing anything
else when it does not. These tests are about that decision, not about the pixels.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import unittest

from video_studio_ffmpeg import (HARDWARE_ENCODERS, detect_hardware_encoder, encoder_args,
                                 hardware_vendor, pick_h264_encoder)

FFMPEG = shutil.which("ffmpeg")


def _probe(name: str) -> bool:
    return subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                           "color=c=black:s=256x256:d=0.1", "-frames:v", "1",
                           "-c:v", name, "-f", "null", "-"],
                          capture_output=True).returncode == 0


@unittest.skipUnless(FFMPEG, "ffmpeg is not on PATH")
class HardwareDetectionTests(unittest.TestCase):
    def test_detection_is_a_probe_not_a_name_in_a_list(self):
        # Whatever it answers has to be something this machine really encodes with.
        detected = detect_hardware_encoder(FFMPEG)
        self.assertIn(detected, ("",) + HARDWARE_ENCODERS)
        if detected:
            self.assertTrue(_probe(detected), detected)

    def test_the_answer_is_remembered_per_binary(self):
        first = detect_hardware_encoder(FFMPEG)
        self.assertEqual(first, detect_hardware_encoder(FFMPEG))

    def test_a_gpu_request_never_returns_an_encoder_that_is_not_there(self):
        chosen = pick_h264_encoder(FFMPEG, use_gpu=True)
        self.assertTrue(chosen, "no H.264 encoder at all")
        detected = detect_hardware_encoder(FFMPEG)
        if detected:
            self.assertEqual(chosen, detected)
        else:
            # No hardware here: the request must fall back to the CPU encoder the owner already
            # tested, not fail and not name something this machine cannot run.
            self.assertNotIn(chosen, HARDWARE_ENCODERS)
            self.assertTrue(_probe(chosen), chosen)

    def test_every_hardware_encoder_gets_flags_its_own_branch_expects(self):
        qsv = encoder_args("balanced", "h264_qsv")
        self.assertIn("h264_qsv", qsv)
        self.assertIn("-global_quality", qsv)     # QSV has no -crf
        self.assertNotIn("-crf", qsv)
        amf = encoder_args("balanced", "h264_amf")
        self.assertIn("h264_amf", amf)
        self.assertIn("-rc", amf)
        self.assertNotIn("-crf", amf)

    def test_the_quality_preset_still_decides_the_quality_on_every_encoder(self):
        for encoder in HARDWARE_ENCODERS:
            compact = encoder_args("compact", encoder)
            high = encoder_args("high", encoder)
            self.assertNotEqual(compact, high, encoder)
        # The smallest-size preset must stay the smallest: a higher number is a smaller file on the
        # encoders that take a quality value, and on libx264 a higher CRF is the same thing.
        self.assertIn("28", encoder_args("compact", "h264_qsv"))
        self.assertIn("18", encoder_args("high", "h264_qsv"))
        self.assertIn("28", encoder_args("compact", "libx264"))

    def test_a_vendor_name_is_only_for_the_code_never_for_the_screen(self):
        self.assertEqual(hardware_vendor("h264_nvenc"), "nvidia")
        self.assertEqual(hardware_vendor("h264_qsv"), "intel")
        self.assertEqual(hardware_vendor("h264_amf"), "amd")
        self.assertEqual(hardware_vendor("libx264"), "")


@unittest.skipUnless(FFMPEG, "ffmpeg is not on PATH")
class ExportWordingTests(unittest.TestCase):
    def test_the_result_says_card_or_processor_and_never_an_acronym(self):
        from video_studio_i18n import TRANSLATIONS

        for key in ("export_encoder_card", "export_encoder_cpu"):
            self.assertIn(key, TRANSLATIONS)
            for text in TRANSLATIONS[key]:
                for acronym in ("NVENC", "QSV", "AMF", "nvenc", "qsv", "amf", "libx264"):
                    self.assertNotIn(acronym, text, key)

    def test_the_checkbox_is_named_for_what_it_does(self):
        from video_studio_i18n import TRANSLATIONS

        for text in TRANSLATIONS["export_use_gpu"]:
            for acronym in ("NVIDIA", "Intel", "AMD", "NVENC", "QSV"):
                self.assertNotIn(acronym, text)


if __name__ == "__main__":
    unittest.main()
