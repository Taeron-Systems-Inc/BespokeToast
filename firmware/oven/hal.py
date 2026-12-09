# SPDX-License-Identifier: MIT
"""Hardware interfaces.

Everything else in this package talks to the oven only through the shapes
described here. Nothing in this module imports ``board`` — the real
implementations live in ``hardware.py``, and the tests substitute simulated
ones. That separation is what lets the control and safety logic run under
CPython on a laptop.

These are documentation, not enforced base classes: CircuitPython has no
``abc``, and duck typing costs nothing here.

Clock
    ``monotonic()`` -> float seconds, monotonically increasing.

TempSensor
    ``read()`` -> ``Reading``. Must not raise for ordinary sensor faults;
    report them in the reading so the safety layer decides what they mean.

Relay
    ``set(on)`` and ``is_on()``. ``set(False)`` must be the safe direction.
    The real one is an ``Interlocked`` below, which adds ``hold_off`` and
    ``release``.
"""

# Sensor fault flags, combined as a bitmask on Reading.faults.
FAULT_NONE = 0
FAULT_OPEN_CIRCUIT = 1 << 0    # thermocouple open / disconnected
FAULT_SHORT_CIRCUIT = 1 << 1   # thermocouple shorted
FAULT_BUS = 1 << 2             # I2C or device communication failure
FAULT_RANGE = 1 << 3           # reading outside the sensor's valid range

FAULT_NAMES = (
    (FAULT_OPEN_CIRCUIT, "thermocouple open circuit"),
    (FAULT_SHORT_CIRCUIT, "thermocouple short circuit"),
    (FAULT_BUS, "sensor bus failure"),
    (FAULT_RANGE, "reading out of range"),
)


# The MCP9601's status register (0x04) carries the two probe faults. Bit 4 is
# what the MCP9600 calls "input range"; on this part it is set when the probe
# is open *or* its voltage is outside the type-K range, and at oven
# temperatures only a wiring fault produces the second. Bit 5 is a probe
# shorted to VDD or ground.
MCP9601_STATUS_OPEN_CIRCUIT = 1 << 4
MCP9601_STATUS_SHORT_CIRCUIT = 1 << 5


def mcp9601_status_faults(status):
    """FAULT_* bits for an MCP9601 status register value.

    Here rather than in hardware.py so it runs, and is tested, under CPython.
    """
    faults = FAULT_NONE
    if status & MCP9601_STATUS_OPEN_CIRCUIT:
        faults |= FAULT_OPEN_CIRCUIT
    if status & MCP9601_STATUS_SHORT_CIRCUIT:
        faults |= FAULT_SHORT_CIRCUIT
    return faults


# -- a wedged I2C bus --------------------------------------------------------
#
# An I2C target that loses count of the clock part-way through a byte keeps
# driving SDA low, waiting for clocks that will never come: the controller
# sees a bus someone else owns and will not start a transfer, so it never
# sends them. Nothing times that out. The SAMD51's busio retries each
# transfer and gives up after a polling loop of about 1.4 s, and the next
# read finds the bus exactly as stuck. Only a power cycle used to end it.
#
# The standard cure (I2C specification UM10204, section 3.1.16) is to take
# the pins away from the peripheral, clock SCL by hand until the target lets
# go of SDA -- at most nine clocks finishes any byte it was sending -- and
# then make a STOP. That is all clear_bus does. It is here, and not in
# hardware.py, so that it runs under CPython against simulated pins.

BUS_CLEAR_MAX_CLOCKS = 16


def clear_bus(pins, max_clocks=BUS_CLEAR_MAX_CLOCKS):
    """Release a bus a target is holding. Returns True if both lines are
    high afterwards.

    *pins* drives each line open-drain: ``scl(True)`` releases SCL and
    ``scl(False)`` pulls it low, likewise ``sda``. ``read_scl()`` and
    ``read_sda()`` return the level actually on the wire, and ``wait()``
    holds for half a bit at a slow clock.

    A target stretching the clock (SCL held low) cannot be clocked out of
    it from here, so that ends at once with False rather than toggling a
    line nobody can see move.
    """
    pins.sda(True)
    pins.scl(True)
    pins.wait()
    if not pins.read_scl():
        return False
    clocks = 0
    while not pins.read_sda() and clocks < max_clocks:
        pins.scl(False)
        pins.wait()
        pins.scl(True)
        pins.wait()
        clocks += 1
    # STOP: SDA rising while SCL is high. Pull SDA low first so there is an
    # edge to make; a target still mid-byte would see a START here, which is
    # harmless, and the STOP after it resets it.
    pins.scl(False)
    pins.wait()
    pins.sda(False)
    pins.wait()
    pins.scl(True)
    pins.wait()
    pins.sda(True)
    pins.wait()
    return bool(pins.read_scl() and pins.read_sda())


class BusRecovery(object):
    """When to try bringing a failed sensor bus back, and what to say.

    The sensor calls :meth:`lost` when a transfer fails, :meth:`due` before
    each attempt, :meth:`failed` when one does not work and
    :meth:`recovered` when one does. Attempts are spaced by *interval_s*:
    each costs a few milliseconds when the bus is free, and a control step
    has to stay well inside its 250 ms.

    It also keeps the numbers the console reports, because a bus failure
    that leaves no trace except "sensor bus failure" on the fault screen is
    how this went undiagnosed for two months.
    """

    def __init__(self, interval_s=1.0):
        self.interval_s = interval_s
        self.down_since = None
        self.cause = None
        self.attempts = 0
        self.episodes = 0
        self.last_cause = None
        self.last_outage_s = None
        self._next = None

    @property
    def down(self):
        return self.down_since is not None

    def lost(self, now, cause):
        if self.down_since is None:
            self.down_since = now
            self.cause = cause
            self.attempts = 0
            self.episodes += 1
        self._next = now                  # the first attempt is immediate

    def due(self, now):
        return self.down and now >= self._next

    def failed(self, now):
        self.attempts += 1
        self._next = now + self.interval_s

    def recovered(self, now):
        """Returns the outage in seconds."""
        self.attempts += 1
        outage = now - self.down_since if self.down_since is not None else 0.0
        self.last_cause = self.cause
        self.last_outage_s = outage
        self.down_since = None
        self.cause = None
        return outage

    def describe(self, now):
        """One line for the console's STATUS."""
        if self.down:
            return ("down %.0f s, %d attempts, cause %s"
                    % (now - self.down_since, self.attempts, self.cause))
        if not self.episodes:
            return "ok, no bus failures since boot"
        return ("ok, %d bus failure(s) since boot, last %s, out %.1f s"
                % (self.episodes, self.last_cause, self.last_outage_s or 0.0))


def describe_faults(faults):
    """Human-readable list of the fault bits set in *faults*."""
    if not faults:
        return []
    return [name for bit, name in FAULT_NAMES if faults & bit]


class Reading(object):
    """One temperature sample.

    ``hot`` is the thermocouple junction in °C, or None if unavailable.
    ``cold`` is the sensor's own cold-junction temperature in °C, which
    doubles as a measure of how warm the enclosure is getting. ``faults`` is
    a bitmask of the FAULT_* constants above.

    A reading with faults set may still carry a value; it is the safety
    layer's job to refuse it, not the driver's job to hide it.
    """

    __slots__ = ("hot", "cold", "faults", "t", "cpu")

    def __init__(self, hot, cold=None, faults=FAULT_NONE, t=None, cpu=None):
        self.hot = hot
        self.cold = cold
        self.faults = faults
        self.t = t
        # Controller die temperature: a second thermometer in the same box on
        # a different chip. The difference between it and ``cold`` is what
        # shows whether the enclosure is warming or just the sensor.
        self.cpu = cpu

    @property
    def ok(self):
        return self.faults == FAULT_NONE and self.hot is not None

    def __repr__(self):
        return "Reading(hot=%r, cold=%r, faults=%d)" % (
            self.hot, self.cold, self.faults)


class Interlocked(object):
    """A relay that something else can hold open, whatever is asking for heat.

    The logic of hardware.Relay, kept here so it runs under CPython; the
    subclass supplies ``_drive(on)``, which writes the pin.

    ``hold_off(who)`` drives the relay open at once, and until every holder
    has called ``release(who)``, ``set(True)`` drives it open too. It exists
    for the speaker: there is no watchdog on this board, so a speaker call
    that hung with the relay closed would heat without bound. Holding the
    relay open first means any such hang happens with the oven cold. It is
    enforced here, in the object that owns the pin, because that is the one
    place no caller can go around.

    The holder is recorded before the pin is written, so a hold that fails
    part-way still refuses heat until it is released.
    """

    def __init__(self):
        self._on = False
        self._holds = []
        self.actuations = 0

    def _drive(self, on):
        raise NotImplementedError

    def set(self, on):
        on = bool(on) and not self._holds
        # Written first, recorded after: if the write raises, is_on() goes
        # on reporting what the pin was last known to be, not what was
        # asked for. A relay that could not be opened must not read open.
        self._drive(on)
        if on != self._on:
            self.actuations += 1
            self._on = on

    def is_on(self):
        return self._on

    def off(self):
        self.set(False)

    def hold_off(self, who):
        if who not in self._holds:
            self._holds.append(who)
        self.set(False)

    def release(self, who):
        if who in self._holds:
            self._holds.remove(who)

    @property
    def held(self):
        return bool(self._holds)
