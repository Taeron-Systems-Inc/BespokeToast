"""The board's clock gains about 23 s an hour, and is put back while idle.

Measured 2026-12-09: the RTC was 500 s ahead after 21.75 h, +6 400 ppm,
because the PyPortal has no 32 kHz crystal (see oven/timesync.py).
"""

import pytest

from oven import timesync
from oven.logstore import LogStore

PPM = 6400.0


def board_after(true_s, ppm=PPM):
    """Board seconds elapsed for *true_s* real ones."""
    return true_s * (1 + ppm / 1e6)


def test_due_at_once_then_every_interval():
    d = timesync.Discipline(interval_s=600.0)
    assert d.due(0.0)
    d.observe(1796783004, 1796783004, 0.0)
    assert not d.due(599.0)
    assert d.due(600.0)


def test_a_failed_read_retries_within_a_minute():
    d = timesync.Discipline(interval_s=600.0)
    d.failed(100.0)
    assert not d.due(159.0)
    assert d.due(160.0)


def test_small_errors_are_left_alone():
    d = timesync.Discipline()
    assert d.observe(1796783004, 1796783005, 0.0) == 0      # 1 s: resolution


def test_the_drift_is_corrected_and_the_rate_learned():
    d = timesync.Discipline(interval_s=600.0)
    t0 = 1796783004
    assert d.observe(t0, t0, 1000.0) == 0
    assert d.ppm is None, "one sync says nothing about rate"
    # Ten minutes of real time later the board has run 3.84 s fast.
    true = t0 + 600
    mono = 1000.0 + board_after(600)
    board = t0 + int(board_after(600))
    correction = d.observe(true, board, mono)
    assert correction == -3
    assert d.ppm == pytest.approx(PPM, abs=50)
    assert "+64" in d.describe()      # +6400 ppm


def test_a_full_day_without_resync_is_what_the_board_showed():
    d = timesync.Discipline()
    t0 = 1796783004
    d.observe(t0, t0, 0.0)
    span = 78306
    correction = d.observe(t0 + span, t0 + span + 500, board_after(span))
    assert correction == -500
    assert d.ppm == pytest.approx(6385, abs=20)


def test_a_clock_set_by_hand_is_corrected_but_teaches_no_rate():
    d = timesync.Discipline()
    t0 = 1796783004
    d.observe(t0, t0, 0.0)
    # Someone ran CLOCK with a time an hour out: the monotonic span is
    # fine but the error is huge. Corrected, and the rate is still derived
    # from monotonic, which nobody can set.
    correction = d.observe(t0 + 3600, t0 + 7200, board_after(3600))
    assert correction == -3600
    assert d.ppm == pytest.approx(PPM, abs=50)


def test_an_unbelievable_rate_is_not_learned():
    d = timesync.Discipline()
    t0 = 1796783004
    d.observe(t0, t0, 0.0)
    d.observe(t0 + 600, t0 + 600, 900.0)    # 50% fast: not an oscillator
    assert d.ppm is None


def test_the_log_header_says_how_fast_the_clock_ran(tmp_path):
    store = LogStore(root=str(tmp_path / "logs"))
    path = store.begin("TEST", "v2.0", "x", epoch=1796837920,
                       clock_ppm=6400.0)
    store.close()
    head = open(path).read()
    assert "# board_clock_ppm,+6400\n" in head
    assert "elapsed_s / (1 + board_clock_ppm / 1e6)" in head
