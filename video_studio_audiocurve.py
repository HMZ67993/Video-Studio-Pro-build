# -*- coding: utf-8 -*-
"""The maths behind drawing a volume curve, kept out of the widget so it can be tested.

A clip's volume automation is a list of Keyframe(time_offset, value) where the value is dB. The
editor lets a person draw that list with a mouse, which means three operations that have to behave:
add a point where the curve was clicked, move a point without letting it pass its neighbours, and
delete a point. All three live here, so the widget only has to draw and to translate mouse positions.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

# The range the editor draws in. The mix accepts anything, but a curve drawn outside this is not
# something anyone means: below -60 dB is silence, above +12 dB clips the mix.
MIN_DB = -60.0
MAX_DB = 12.0
MIN_GAP = 0.02          # seconds: two points closer than this cannot be told apart by a mouse


def is_finite(value: object) -> bool:
    """True only for a real number. NaN and the infinities are not numbers a curve may hold."""
    try:
        return math.isfinite(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def finite_or(value: object, fallback: float = 0.0) -> float:
    """A finite float, or `fallback`. For input paths (mouse positions, paint) that must not raise."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def _finite(value: object, what: str = "value") -> float:
    """A real number, or ValueError. Every function below that stores a number goes through here.

    This is not pedantry. `min` and `max` pass NaN straight through, so a NaN that reached the clamp
    was stored as +12 dB - the loudest value the editor can draw - and a corrupt project quietly
    rewrote its own audio at full volume. Infinity clamped to the ends and looked harmless, which is
    worse: it is still not a number anyone drew.
    """
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"{what} must be finite, got {number!r}")
    return number


@dataclass(frozen=True)
class CurvePoint:
    time: float
    db: float


def to_points(keyframes: Sequence[object], duration: Optional[float] = None) -> List[CurvePoint]:
    """Keyframes to drawable points, sorted, with duplicates in time collapsed.

    This is the one place foreign data enters: a project file may be old, hand-edited or truncated.
    A keyframe whose time or value is not a finite number is dropped rather than raised on, because
    a corrupt file must not stop the editor opening - and it must not be drawn at the top of the
    range either, which is what the clamp used to do with a NaN.

    What survives is clamped into the editor's range: a level outside MIN_DB..MAX_DB is pulled to the
    end it belongs to, and, when `duration` is given, a time outside the clip is pulled inside it. A
    project cannot make the editor draw or store a point it could never have been given by a mouse.
    """
    points: List[CurvePoint] = []
    for kf in keyframes or ():
        time_offset = getattr(kf, "time_offset", 0.0)
        value = getattr(kf, "value", 0.0)
        if not (is_finite(time_offset) and is_finite(value)):
            continue
        time_value = float(time_offset)
        if duration is not None:
            time_value = max(0.0, min(max(_finite(duration, "duration"), 0.0), time_value))
        points.append(CurvePoint(time_value, clamp_db(value)))
    points.sort(key=lambda p: p.time)
    out: List[CurvePoint] = []
    for point in points:
        if out and abs(point.time - out[-1].time) < MIN_GAP:
            out[-1] = point
        else:
            out.append(point)
    return out


def clamp_db(value: float) -> float:
    return max(MIN_DB, min(MAX_DB, _finite(value, "dB value")))


def sample(points: Sequence[CurvePoint], time: float, duration: float, base_db: float = 0.0) -> float:
    """The curve's value at a time, using the same linear rule the mixer applies.

    Before the first point and after the last, the nearest point's value holds - matching what the
    mixer does, so the line drawn and the sound heard agree.
    """
    base_db = _finite(base_db, "base dB")
    if not points:
        return base_db
    t = max(0.0, min(max(_finite(duration, "duration"), 0.0), _finite(time, "time")))
    # Sorting here rather than trusting the caller: `points` arrives from a project file, from a
    # widget, and from tests, and an unsorted list produced a curve that disagreed with the mixer.
    ordered = sorted(points, key=lambda p: p.time)
    if t <= ordered[0].time:
        return ordered[0].db
    if t >= ordered[-1].time:
        return ordered[-1].db
    for left, right in zip(ordered, ordered[1:]):
        if left.time <= t <= right.time:
            span = max(1e-6, right.time - left.time)
            ratio = (t - left.time) / span
            return left.db + (right.db - left.db) * ratio
    return ordered[-1].db


def add_point(points: Sequence[CurvePoint], time: float, db: float,
              duration: float) -> List[CurvePoint]:
    """Insert a point, refusing to place it on top of another one."""
    t = max(0.0, min(max(_finite(duration, "duration"), 0.0), _finite(time, "time")))
    value = clamp_db(db)
    existing = to_points([_kf(p) for p in points])
    if any(abs(p.time - t) < MIN_GAP for p in existing):
        return existing
    merged = sorted(list(existing) + [CurvePoint(t, value)], key=lambda p: p.time)
    return merged


def move_point(points: Sequence[CurvePoint], index: int, time: float, db: float,
               duration: float) -> List[CurvePoint]:
    """Move one point, kept between its neighbours so the curve cannot fold back on itself."""
    existing = list(points)
    if not (0 <= index < len(existing)):
        return existing
    duration = _finite(duration, "duration")
    time = _finite(time, "time")
    lower = existing[index - 1].time + MIN_GAP if index > 0 else 0.0
    upper = existing[index + 1].time - MIN_GAP if index < len(existing) - 1 else max(duration, 0.0)
    upper = min(upper, max(duration, 0.0))      # a neighbour beyond the clip must not drag it out
    if upper < lower:                     # neighbours closer than the minimum gap: keep the time
        new_time = existing[index].time
    else:
        new_time = max(lower, min(upper, time))
    moved = CurvePoint(new_time, clamp_db(db))
    return [moved if i == index else p for i, p in enumerate(existing)]


def remove_point(points: Sequence[CurvePoint], index: int) -> List[CurvePoint]:
    if 0 <= index < len(points):
        return [p for i, p in enumerate(points) if i != index]
    return list(points)


def nearest_point(points: Sequence[CurvePoint], time: float, tolerance: float,
                  db: Optional[float] = None, db_tolerance: Optional[float] = None) -> Optional[int]:
    """Index of the point near a time (and, when given, near a level), or None.

    Time alone was the wrong test: two points can share a time and sit far apart in level, and
    clicking on one of them selected the other. When `db` and `db_tolerance` are given a point has
    to be close in both, which is what a mouse actually means. A tie goes to the earlier point, so
    the same click always picks the same one.
    """
    time = _finite(time, "time")
    tolerance = _finite(tolerance, "tolerance")
    if db is not None:
        db = _finite(db, "dB value")
        db_tolerance = _finite(db_tolerance if db_tolerance is not None else MAX_DB - MIN_DB, "level tolerance")
    best: Optional[int] = None
    best_gap = tolerance
    for index, point in enumerate(points):
        gap = abs(point.time - time)
        if gap > best_gap:
            continue
        if db is not None and abs(point.db - db) > db_tolerance:
            continue
        if best is None or gap < best_gap:
            best = index
            best_gap = gap
    return best


def db_to_fraction(db: float) -> float:
    """Where a dB value sits between MIN_DB and MAX_DB, as 0..1 from the bottom."""
    return max(0.0, min(1.0, (_finite(db, "dB value") - MIN_DB) / (MAX_DB - MIN_DB)))


def fraction_to_db(fraction: float) -> float:
    return clamp_db(MIN_DB + max(0.0, min(1.0, _finite(fraction, "fraction"))) * (MAX_DB - MIN_DB))


def _kf(point: CurvePoint):
    from video_studio_core import Keyframe

    # By keyword: a positional call silently swapped time and level the day the field order changed.
    return Keyframe(time_offset=point.time, value=point.db)


def to_keyframes(points: Sequence[CurvePoint]):
    """Drawable points back to the Keyframe list the mixer reads.

    Everything that leaves the editor passes through here, so this is the last place a bad number
    could reach the mixer and the render. It raises instead of writing one.
    """
    checked = [CurvePoint(_finite(p.time, "point time"), clamp_db(p.db)) for p in points]
    return [_kf(point) for point in sorted(checked, key=lambda p: p.time)]


def describe(points: Sequence[CurvePoint]) -> str:
    """One short summary for the panel: how many points, and the range they cover."""
    if not points:
        return "no curve"
    values = [clamp_db(p.db) for p in points]
    return f"{len(points)} points, {min(values):+.1f} to {max(values):+.1f} dB"
