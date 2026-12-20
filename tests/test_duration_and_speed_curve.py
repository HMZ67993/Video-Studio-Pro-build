# -*- coding: utf-8 -*-
"""A project is as long as its content, and a speed curve uses the whole clip.

Two defects found while auditing the export, both fixed here and pinned so they cannot come back:

* `total_duration()` started at 5.0, so a four second project exported as five seconds with a
  frozen frame over silence at the end.
* A fast speed curve asked for more source than the clip had. "Montage" averages 1.87x, so on a
  clip whose slot equalled its source length the source ran out about a third of the way in and the
  rest of the clip was a frozen frame over silence.
"""
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402


def clip(duration=4.0, source_out=4.0, curve="constant", speed=1.0):
    return core.TimelineClip(name="c", clip_type="video", source_path="/tmp/x.mp4",
                             duration=duration, source_out=source_out,
                             speed_curve=curve, speed=speed)


def test_an_empty_project_is_zero_seconds_long():
    assert core.VideoStudioProject().total_duration() == 0.0


def test_a_project_is_as_long_as_its_last_clip():
    project = core.VideoStudioProject()
    project.tracks[0].clips.append(clip(duration=4.0))
    assert project.total_duration() == pytest.approx(4.0)


def test_a_zero_length_clip_still_occupies_one_frame():
    project = core.VideoStudioProject()
    project.tracks[0].clips.append(clip(duration=0.0))
    assert project.total_duration() == pytest.approx(0.05)


def test_a_project_of_one_frame_is_one_frame():
    """A clip never occupies less than 0.05 s (the guard against zero-length clips), and at 24 fps
    that is one frame: the export renders one frame, not twelve."""
    project = core.VideoStudioProject()
    project.tracks[0].clips.append(clip(duration=1.0 / 24.0, source_out=1.0))
    assert project.total_duration() == pytest.approx(0.05, abs=1e-3)
    assert project.total_duration() < 2.0 / 24.0


def test_an_empty_timeline_refuses_to_export_and_says_why(tmp_path):
    project = core.VideoStudioProject()
    out = tmp_path / "empty.mp4"
    assert project.export_project(str(out), "540p (Proxy)", 24) is False
    assert project.last_export_info["error"] == "empty_timeline"
    assert not out.exists()


def test_a_speed_curve_that_would_overrun_the_source_is_fitted_to_it():
    """The curve is a shape over the clip: if it would ask for more source than exists, the whole
    shape is scaled down so the clip's slot consumes exactly the source it has."""
    for source_out in (4.0, 6.0, 8.0):
        c = clip(duration=6.0, source_out=source_out, curve="montage")
        assert core.speed_source_offset(c, 6.0) == pytest.approx(source_out, abs=0.02)


def test_a_speed_curve_that_fits_is_left_alone():
    """Nothing changes for a clip with more source than the curve needs."""
    c = clip(duration=6.0, source_out=20.0, curve="montage")
    consumed = core.speed_source_offset(c, 6.0)
    assert consumed == pytest.approx(11.19, abs=0.05)
    assert consumed < 20.0


def test_a_constant_speed_is_not_fitted():
    """A constant speed is a rate the user chose, not a shape: 2x stays 2x."""
    c = clip(duration=3.0, source_out=8.0, speed=2.0)
    assert core.speed_source_offset(c, 3.0) == pytest.approx(6.0, abs=0.001)


def test_the_fitted_curve_is_monotonic_and_ends_at_the_source():
    """No going backwards, and the whole source is used exactly once."""
    c = clip(duration=6.0, source_out=5.0, curve="jump_cut")
    values = [core.speed_source_offset(c, t / 10) for t in range(0, 61)]
    assert values[0] == pytest.approx(0.0, abs=1e-6)
    assert all(b >= a - 1e-6 for a, b in zip(values, values[1:])), "the source position went backwards"
    assert values[-1] == pytest.approx(5.0, abs=0.02)
