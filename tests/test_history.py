# SPDX-License-Identifier: MIT
"""The chart trace must never grow without bound.

A run died mid-profile because this was a plain list that was appended to for
the length of the run. The oven was at 90 C with the relay at full duty.
"""

import pytest

from oven.history import History


def test_it_never_exceeds_its_bound_however_long_the_run():
    """An MSL bake runs for hours at one sample every two seconds."""
    h = History(max_points=150, interval_s=2.0)
    t = 0.0
    for _ in range(20000):               # ~11 hours of a two-second cadence
        h.add(t, 25.0 + (t % 200))
        t += 2.0
    assert len(h) <= 150


def test_samples_are_rate_limited_to_the_interval():
    h = History(max_points=150, interval_s=2.0)
    assert h.add(0.0, 25.0) is True
    assert h.add(0.5, 25.1) is False, "faster than the interval"
    assert h.add(1.9, 25.2) is False
    assert h.add(2.0, 25.3) is True
    assert len(h) == 2


def test_decimation_keeps_the_whole_run_not_just_one_end():
    """Dropping the oldest would lose the ramp; dropping the newest would
    lose what is happening now. Halving the resolution keeps both."""
    h = History(max_points=10, interval_s=1.0)
    for i in range(11):
        h.add(float(i), float(i))
    pts = h.points
    assert pts[0][0] == 0.0, "the start of the run is still there"
    assert pts[-1][0] == 10.0, "so is the most recent sample"
    assert len(pts) <= 10
    assert h.interval_s == 2.0, "the effective interval doubled"


def test_decimation_never_drops_the_newest_stored_sample():
    """Whatever was just recorded must still be there afterwards.

    Only samples that were actually stored count: once the interval has
    doubled, a sample offered at the old cadence is not due yet, and
    declining it is the point of the rate limit.
    """
    h = History(max_points=6, interval_s=1.0)
    for i in range(40):
        if h.add(float(i), float(i)):
            assert h.points[-1] == (float(i), float(i))


def test_decimation_is_repeatable_and_the_interval_keeps_doubling():
    h = History(max_points=8, interval_s=1.0)
    for i in range(200):
        h.add(float(i), float(i))
    assert h.decimations >= 4
    assert h.interval_s == 1.0 * (2 ** h.decimations)
    assert len(h) <= 8


def test_clear_resets_the_interval_so_the_next_run_is_full_resolution():
    h = History(max_points=8, interval_s=2.0)
    for i in range(100):
        h.add(float(i) * 2, float(i))
    assert h.interval_s > 2.0
    h.clear()
    assert len(h) == 0
    assert h.interval_s == 2.0
    assert h.add(0.0, 25.0) is True


def test_a_missing_reading_is_not_recorded():
    h = History()
    assert h.add(0.0, None) is False
    assert len(h) == 0


def test_points_are_in_order():
    h = History(max_points=12, interval_s=1.0)
    for i in range(60):
        h.add(float(i), float(i))
    ts = [t for t, _ in h.points]
    assert ts == sorted(ts)


def test_it_refuses_a_bound_too_small_to_decimate():
    with pytest.raises(ValueError):
        History(max_points=2)


# --- nothing is allocated mid-run ------------------------------------------

def _run(h, seconds):
    t = 0.0
    while t <= seconds:
        h.add(t, 20.0 + t / 10.0)
        t += 0.25


def test_halving_does_not_build_a_second_list():
    """Run 0065: at 300 s the copy of the points to keep could not be
    allocated, the buffer stayed over its bound, and every sample after it
    failed the same way -- 106 times, with the chart frozen at the peak.
    The list the chart holds must be the same object before and after, and
    nothing may be made in between except the sample's own tuple."""
    import gc
    h = History(max_points=150, interval_s=2.0)
    pts = h.points
    _run(h, 298.0)
    assert len(h) == 150 and h.decimations == 0
    gc.collect()
    gc.disable()
    try:
        before = len(gc.get_objects())
        h.add(300.0, 50.0)          # the 151st: this is the halving
        made = len(gc.get_objects()) - before
    finally:
        gc.enable()
    assert h.decimations == 1 and len(h) == 76
    assert h.points is pts, "the chart was handed a list that is now stale"
    assert made <= 1, "halving made %d objects; only the new point may be" % made


def test_halving_keeps_exactly_what_the_copying_version_kept():
    for n in (150, 151, 37, 4):
        h = History(max_points=n, interval_s=1.0)
        want = [(float(i), float(i)) for i in range(n + 1)]
        for t, v in want:
            h.add(t, v)
        keep = want[::2]
        if keep[-1] != want[-1]:
            keep.append(want[-1])
        assert h.points == keep, "max_points=%d" % n


def test_a_new_history_is_empty_although_its_slots_are_reserved():
    h = History(max_points=150, interval_s=2.0)
    assert len(h) == 0 and h.points == []
    h.add(0.0, 21.0)
    assert h.points == [(0.0, 21.0)]


def test_a_long_run_and_a_second_run_stay_inside_the_same_list():
    h = History(max_points=150, interval_s=2.0)
    pts = h.points
    _run(h, 16 * 3600.0)            # the 16 h desiccant bake
    assert len(h) <= 150 and h.points is pts
    assert h.points[0][0] == 0.0, "the start of the run was lost"
    h.clear()
    _run(h, 500.0)
    assert h.points is pts and h.interval_s == 4.0
