# -*- coding: utf-8 -*-
"""The volume curve editor: the maths a mouse needs, and the widget that draws it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_audiocurve as curve  # noqa: E402
import video_studio_core as core  # noqa: E402


class CurveMathTests(unittest.TestCase):
    def test_sampling_matches_the_mixer_between_points(self):
        points = [curve.CurvePoint(0.0, 0.0), curve.CurvePoint(2.0, -12.0), curve.CurvePoint(4.0, 0.0)]
        self.assertAlmostEqual(curve.sample(points, 1.0, 4.0), -6.0, places=3)
        self.assertAlmostEqual(curve.sample(points, 3.0, 4.0), -6.0, places=3)

    def test_the_ends_hold_the_nearest_point(self):
        points = [curve.CurvePoint(1.0, -3.0), curve.CurvePoint(3.0, -9.0)]
        self.assertAlmostEqual(curve.sample(points, 0.0, 5.0), -3.0)
        self.assertAlmostEqual(curve.sample(points, 5.0, 5.0), -9.0)

    def test_an_empty_curve_reads_as_the_clip_level(self):
        self.assertEqual(curve.sample([], 1.0, 5.0, base_db=-4.0), -4.0)

    def test_adding_a_point_keeps_the_list_sorted(self):
        points = curve.add_point([curve.CurvePoint(2.0, -6.0)], 1.0, -3.0, 5.0)
        self.assertEqual([p.time for p in points], [1.0, 2.0])

    def test_a_point_is_not_added_on_top_of_another(self):
        points = curve.add_point([curve.CurvePoint(2.0, -6.0)], 2.005, -3.0, 5.0)
        self.assertEqual(len(points), 1)

    def test_a_point_cannot_pass_its_neighbours(self):
        points = [curve.CurvePoint(1.0, 0.0), curve.CurvePoint(2.0, -6.0), curve.CurvePoint(3.0, 0.0)]
        moved = curve.move_point(points, 1, 0.0, -6.0, 5.0)
        self.assertGreater(moved[1].time, moved[0].time)
        moved = curve.move_point(points, 1, 99.0, -6.0, 5.0)
        self.assertLess(moved[1].time, moved[2].time)

    def test_the_level_range_is_clamped(self):
        self.assertEqual(curve.clamp_db(-500), curve.MIN_DB)
        self.assertEqual(curve.clamp_db(500), curve.MAX_DB)

    def test_deleting_a_point_leaves_the_rest(self):
        points = [curve.CurvePoint(1.0, 0.0), curve.CurvePoint(2.0, -6.0)]
        self.assertEqual([p.time for p in curve.remove_point(points, 0)], [2.0])
        self.assertEqual(len(curve.remove_point(points, 99)), 2)

    def test_the_db_to_screen_mapping_round_trips(self):
        for db in (-60.0, -24.0, 0.0, 12.0):
            self.assertAlmostEqual(curve.fraction_to_db(curve.db_to_fraction(db)), db, places=3)

    def test_points_convert_back_to_the_keyframes_the_mixer_reads(self):
        points = [curve.CurvePoint(0.0, 0.0), curve.CurvePoint(1.5, -9.0)]
        keyframes = curve.to_keyframes(points)
        self.assertIsInstance(keyframes[0], core.Keyframe)
        self.assertEqual([(k.time_offset, k.value) for k in keyframes], [(0.0, 0.0), (1.5, -9.0)])


class NonFiniteTests(unittest.TestCase):
    """NaN and infinity are not numbers a curve may hold.

    The bug this pins: `min`/`max` pass NaN straight through, so `clamp_db(nan)` used to return
    +12 dB - the loudest value the editor can draw - and a corrupt project silently rewrote its own
    audio at full volume. Infinity looked harmless because it clamped to the ends, which is still a
    number nobody drew. Every entry point now refuses, and the one place foreign data enters
    (`to_points`, from a project file) drops the bad point instead of raising, so a corrupt file
    cannot stop the editor opening.
    """

    def test_the_clamp_refuses_nan_and_infinity(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                curve.clamp_db(bad)

    def test_the_screen_mapping_refuses_nan_and_infinity(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                curve.db_to_fraction(bad)
            with self.assertRaises(ValueError):
                curve.fraction_to_db(bad)

    def test_adding_a_point_refuses_a_non_finite_value_or_time(self):
        base = [curve.CurvePoint(1.0, -6.0)]
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                curve.add_point(base, bad, 0.0, 5.0)
            with self.assertRaises(ValueError):
                curve.add_point(base, 2.0, bad, 5.0)

    def test_moving_a_point_refuses_a_non_finite_value_or_time(self):
        base = [curve.CurvePoint(1.0, -6.0), curve.CurvePoint(3.0, -3.0)]
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                curve.move_point(base, 1, bad, -3.0, 5.0)
            with self.assertRaises(ValueError):
                curve.move_point(base, 1, 2.0, bad, 5.0)

    def test_sampling_and_nearest_refuse_non_finite_arguments(self):
        points = [curve.CurvePoint(1.0, -6.0)]
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                curve.sample(points, bad, 5.0)
            with self.assertRaises(ValueError):
                curve.sample(points, 1.0, bad)
            with self.assertRaises(ValueError):
                curve.nearest_point(points, bad, 0.5)

    def test_a_corrupt_keyframe_is_dropped_not_drawn_at_the_top(self):
        good = core.Keyframe(1.0, -6.0)
        broken_value = core.Keyframe(2.0, float("nan"))
        broken_time = core.Keyframe(float("inf"), 0.0)
        points = curve.to_points([good, broken_value, broken_time])
        self.assertEqual([(p.time, p.db) for p in points], [(1.0, -6.0)])

    def test_points_that_leave_for_the_mixer_are_checked(self):
        with self.assertRaises(ValueError):
            curve.to_keyframes([curve.CurvePoint(1.0, float("nan"))])

    def test_a_nan_keyframe_in_a_project_cannot_reach_the_clip(self):
        points = curve.to_points([core.Keyframe(0.0, 0.0), core.Keyframe(1.0, float("nan"))])
        self.assertEqual(len(points), 1)
        self.assertEqual([(k.time_offset, k.value) for k in curve.to_keyframes(points)], [(0.0, 0.0)])


class WidgetNonFiniteTests(unittest.TestCase):
    """The same rule on the widget path: no crash, and nothing bad stored."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        import video_studio as vs
        self.vs = vs
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        self.clip = core.TimelineClip(clip_type="audio", name="Bed", source_path="/tmp/x.wav",
                                      duration=10.0, source_out=10.0)
        self.clip.waveform_peaks = [0.2, float("nan"), 0.9, float("inf")] * 20
        next(t for t in self.controller.project.tracks if t.track_type == "audio").clips.append(self.clip)

    def tearDown(self):
        self.tmp.cleanup()

    def _dialog(self):
        dialog = self.vs.AudioCurveDialog(self.controller, self.clip)
        dialog.resize(720, 320)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_a_click_at_a_non_finite_position_stores_nothing_and_does_not_raise(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        dialog = self._dialog()
        widget = dialog.widget
        for bad in (float("nan"), float("inf"), float("-inf")):
            event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(bad, bad),
                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
            widget.mousePressEvent(event)
            widget.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(bad, bad),
                                              Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        self.assertEqual(widget.points, [])
        self.assertNotIn("volume_db", self.clip.keyframes)
        dialog.close()

    def test_the_geometry_helpers_survive_non_finite_input(self):
        dialog = self._dialog()
        widget = dialog.widget
        for bad in (float("nan"), float("inf"), float("-inf")):
            for value in (widget._y_for(bad), widget._x_for(bad), widget._time_for(bad), widget._db_for(bad)):
                self.assertTrue(curve.is_finite(value), f"{bad} produced {value!r}")
        dialog.close()

    def test_painting_with_a_non_finite_waveform_does_not_raise(self):
        dialog = self._dialog()
        pixmap = dialog.widget.grab()          # forces a real paintEvent
        self.assertFalse(pixmap.isNull())
        dialog.close()


class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        import video_studio as vs
        self.vs = vs
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        self.clip = core.TimelineClip(clip_type="audio", name="Bed", source_path="/tmp/x.wav",
                                      duration=10.0, source_out=10.0)
        self.clip.waveform_peaks = [0.2, 0.6, 0.9, 0.4] * 40
        next(t for t in self.controller.project.tracks if t.track_type == "audio").clips.append(self.clip)

    def tearDown(self):
        self.tmp.cleanup()

    def _click(self, widget, fraction_x, fraction_y):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        event = QMouseEvent(QEvent.Type.MouseButtonPress,
                            QPointF(widget.width() * fraction_x, widget.height() * fraction_y),
                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
        widget.mousePressEvent(event)
        self.app.processEvents()

    def test_clicking_adds_a_point_and_dragging_moves_it(self):
        dialog = self.vs.AudioCurveDialog(self.controller, self.clip)
        dialog.resize(720, 320)
        dialog.show()
        self.app.processEvents()
        widget = dialog.widget
        self._click(widget, 0.5, 0.4)
        self.assertEqual(len(widget.points), 1)
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(widget.width() * 0.7, widget.height() * 0.6),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        widget.mouseMoveEvent(move)
        self.assertAlmostEqual(widget.points[0].time, 7.0, delta=0.6)
        dialog.close()

    def test_applying_writes_the_curve_to_the_clip_as_one_undo_step(self):
        self.clip.keyframes["volume_db"] = [core.Keyframe(0.0, 0.0)]
        dialog = self.vs.AudioCurveDialog(self.controller, self.clip)
        dialog.resize(720, 320)
        dialog.show()
        self.app.processEvents()
        self._click(dialog.widget, 0.3, 0.3)
        dialog.accept()
        self.app.processEvents()
        self.assertEqual(len(self.clip.keyframes["volume_db"]), 2)
        self.controller.project.undo()
        restored = next(t for t in self.controller.project.tracks if t.track_type == "audio").clips[0]
        self.assertEqual(len(restored.keyframes.get("volume_db", [])), 1, "one undo must remove the drawing")

    def test_clearing_removes_the_automation(self):
        self.clip.keyframes["volume_db"] = [core.Keyframe(0.0, -6.0)]
        dialog = self.vs.AudioCurveDialog(self.controller, self.clip)
        dialog.show()
        self.app.processEvents()
        dialog._clear()
        dialog.accept()
        self.assertNotIn("volume_db", self.clip.keyframes)

    def test_the_widget_draws_without_a_waveform(self):
        self.clip.waveform_peaks = []
        dialog = self.vs.AudioCurveDialog(self.controller, self.clip)
        dialog.resize(600, 240)
        dialog.show()
        self.app.processEvents()
        pixmap = dialog.widget.grab()
        self.assertFalse(pixmap.isNull())
        dialog.close()


if __name__ == "__main__":
    unittest.main()
