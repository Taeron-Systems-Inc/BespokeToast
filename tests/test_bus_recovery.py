"""A wedged sensor bus, and getting it back without a power cycle.

On 2026-12-07 a run and on the night of 2026-12-07 to 08 the idle oven both
latched "sensor bus failure, 4 readings in a row", and the bus stayed dead
until the board was power-cycled: every later read failed, each one
blocking the main loop for busio's ~1.4 s give-up. These test the pieces of
the cure that run without a board: the bus clear, the retry policy, and what
the fault says when it comes straight back after ACKNOWLEDGE.
"""

import pytest

from oven import hal
from test_app import rig, run_for  # noqa: F401  (fixture)
from oven.app import STATE_FAULT, STATE_IDLE


class WedgedTarget(object):
    """Open-drain SCL/SDA with one target holding SDA low.

    The target lets go after *hold_clocks* falling edges on SCL, the way a
    device left part-way through a byte does once it is clocked to the end
    of it. *scl_stuck* is a target stretching the clock forever.
    """

    def __init__(self, hold_clocks=3, scl_stuck=False):
        self.hold_clocks = hold_clocks
        self.scl_stuck = scl_stuck
        self.scl_driven_low = False
        self.sda_driven_low = False
        self.clocks = 0
        self.edges = []          # (scl, sda) on the wire after each change

    def _target_sda_low(self):
        return self.clocks < self.hold_clocks

    def _note(self):
        self.edges.append((self.read_scl(), self.read_sda()))

    def scl(self, level):
        was_high = self.read_scl()
        self.scl_driven_low = not level
        if was_high and not self.read_scl():
            self.clocks += 1
        self._note()

    def sda(self, level):
        self.sda_driven_low = not level
        self._note()

    def read_scl(self):
        return not (self.scl_driven_low or self.scl_stuck)

    def read_sda(self):
        return not (self.sda_driven_low or self._target_sda_low())

    def wait(self):
        pass


@pytest.mark.parametrize("hold", [0, 1, 3, 8, 9])
def test_clear_bus_clocks_a_held_sda_free_and_ends_with_a_stop(hold):
    pins = WedgedTarget(hold_clocks=hold)
    assert hal.clear_bus(pins) is True
    assert pins.read_scl() and pins.read_sda()
    # The last thing on the wire is a STOP: SDA rising while SCL is high.
    assert pins.edges[-2:] == [(True, False), (True, True)]


def test_clear_bus_gives_up_on_a_target_that_never_lets_go():
    pins = WedgedTarget(hold_clocks=10 ** 6)
    assert hal.clear_bus(pins) is False
    assert pins.clocks <= hal.BUS_CLEAR_MAX_CLOCKS + 1


def test_clear_bus_does_not_toggle_a_clock_someone_is_holding_low():
    pins = WedgedTarget(hold_clocks=3, scl_stuck=True)
    assert hal.clear_bus(pins) is False
    assert pins.clocks == 0


def test_recovery_tries_at_once_then_spaces_its_attempts():
    r = hal.BusRecovery(interval_s=1.0)
    assert not r.down and not r.due(0.0)
    r.lost(10.0, "OSError(5,)")
    assert r.down and r.due(10.0)
    r.failed(10.0)
    assert not r.due(10.5)
    assert r.due(11.0)
    r.failed(11.0)
    # A second failure inside the same outage is the same episode.
    r.lost(11.2, "something else")
    assert r.episodes == 1 and r.cause == "OSError(5,)"
    assert r.recovered(12.5) == pytest.approx(2.5)
    assert not r.down
    assert "1 bus failure" in r.describe(13.0)
    assert "OSError(5,)" in r.describe(13.0)


def test_recovery_describes_an_outage_in_progress():
    r = hal.BusRecovery()
    assert "no bus failures" in r.describe(0.0)
    r.lost(5.0, "OSError(5,)")
    r.failed(5.0)
    assert r.describe(65.0).startswith("down 60 s, 1 attempts")


# -- ACKNOWLEDGE with the cause still present --------------------------------

def bus_dead(sensor):
    sensor.temp = None
    sensor.faults = hal.FAULT_BUS


def test_a_fault_that_returns_right_after_acknowledge_says_so(rig):
    app, clock, _, sensor, _, _ = rig
    bus_dead(sensor)
    run_for(app, clock, 6.0)
    assert app.state == STATE_FAULT
    first = app.fault.message
    assert "again" not in first

    app.acknowledge_fault()
    assert app.state == STATE_IDLE
    run_for(app, clock, 6.0)
    assert app.state == STATE_FAULT
    assert app.fault.message.startswith(first)
    assert "again, 5 s after acknowledge" in app.fault.message


def test_a_fault_long_after_acknowledge_is_reported_plainly(rig):
    app, clock, _, sensor, _, _ = rig
    bus_dead(sensor)
    run_for(app, clock, 6.0)
    app.acknowledge_fault()
    sensor.temp, sensor.faults = 25.0, hal.FAULT_NONE
    run_for(app, clock, 120.0)
    assert app.state == STATE_IDLE
    bus_dead(sensor)
    run_for(app, clock, 6.0)
    assert app.state == STATE_FAULT
    assert "again" not in app.fault.message
