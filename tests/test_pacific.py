# SPDX-License-Identifier: MIT
"""British Columbia time, which is what the oven is read in.

The rule is written out rather than looked up -- CircuitPython has no
timezone database -- so it has to be checked against one that is real.
"""

import pytest

from oven import pacific as P


def test_the_ordinary_cases():
    assert P.local("2026-01-15T12-00-00Z") == ("2026-01-15", "04:00:00", "PST")
    assert P.local("2026-07-15T12-00-00Z") == ("2026-07-15", "05:00:00", "PDT")


def test_the_offset_can_move_the_date():
    """01:19 UTC is the previous evening here. A run listed under the
    wrong day is the whole reason this module exists."""
    assert P.local("2026-09-03T01-19-09Z") == ("2026-09-02", "18:19:09", "PDT")


def test_spring_forward_skips_an_hour():
    """02:00 local never happens on that day."""
    assert P.local("2026-03-08T09-59-59Z")[1] == "01:59:59"
    assert P.local("2026-03-08T10-00-00Z")[1] == "03:00:00"


def test_fall_back_repeated_an_hour_until_bc_stopped():
    assert P.local("2025-11-02T08-59-59Z") == ("2025-11-02", "01:59:59", "PDT")
    assert P.local("2025-11-02T09-00-00Z") == ("2025-11-02", "01:00:00", "PST")


def test_bc_did_not_fall_back_in_2026():
    """From 2026-11-01 BC keeps UTC-7 all year. Run 0067 started at
    17:33:14 UTC on 2026-12-09, which was 10:33 on the clocks in the room;
    the old rule said 09:33 PST."""
    assert P.local("2026-11-01T08-59-59Z") == ("2026-11-01", "01:59:59", "PDT")
    assert P.local("2026-11-01T09-00-00Z") == ("2026-11-01", "02:00:00", "PT")
    assert P.local("2026-12-09T17-33-14Z") == ("2026-12-09", "10:33:14", "PT")
    assert P.local("2027-07-01T12-00-00Z") == ("2027-07-01", "05:00:00", "PT")


def test_a_stamp_that_is_not_one_is_refused_rather_than_guessed():
    """The first run after every power cut has "monotonic+40" here,
    because the clock comes off the network and is not set yet."""
    for junk in ("monotonic+40", "", None, "2026-09-03", "banana"):
        assert P.local(junk) is None


def test_transition_dates_are_the_us_rule():
    """Second Sunday in March, first Sunday in November."""
    assert P._nth_sunday(2026, 3, 2) == 8
    assert P._nth_sunday(2026, 11, 1) == 1
    assert P._nth_sunday(2027, 3, 2) == 14
    assert P._nth_sunday(2027, 11, 1) == 7


def test_it_agrees_with_a_real_timezone_database():
    """Written-out rules drift from reality -- this one did, when BC stopped
    changing its clocks. Checked against America/Vancouver, by offset,
    because tzdata spells the new zone "MST" and BC calls it Pacific Time."""
    zoneinfo = pytest.importorskip("zoneinfo")
    from datetime import datetime, timezone
    import random
    try:
        VAN = zoneinfo.ZoneInfo("America/Vancouver")
    except Exception:
        pytest.skip("no tzdata on this host")
    if datetime(2026, 12, 1, tzinfo=timezone.utc).astimezone(
            VAN).utcoffset().total_seconds() != -7 * 3600:
        pytest.skip("this host's tzdata predates BC's permanent time")
    random.seed(7)
    for _ in range(2000):
        ts = random.randint(1546300800, 2019686400)     # 2019..2034
        dt = datetime.fromtimestamp(ts, timezone.utc)
        truth = dt.astimezone(VAN)
        got = P.local(dt.strftime("%Y-%m-%dT%H-%M-%SZ"))
        assert got[:2] == (truth.strftime("%Y-%m-%d"),
                           truth.strftime("%H:%M:%S")), dt


def test_the_epoch_path_agrees_with_the_stamp_path():
    """Log headers take the epoch route; everything else takes the string
    route. They must not drift."""
    for stamp in ("2026-09-08T19-48-13Z", "2026-01-15T12-00-00Z",
                  "2026-03-08T10-00-00Z", "2026-11-01T08-59-59Z",
                  "2026-11-01T09-00-00Z", "2026-12-09T17-33-14Z"):
        assert P.local(stamp) == P.local_from_epoch(P.parse(stamp))
