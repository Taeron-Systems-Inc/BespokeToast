# SPDX-License-Identifier: MIT
"""Ask the network what time it is.

The oven has no battery-backed clock. Until it is told, every run it
records is stamped with seconds-since-boot, which is enough to plot a run
against itself and useless for saying which run it was. A reflow log that
cannot be placed in time cannot be matched to a board.

The wire format is handled here, away from the radio, because it is the
part worth testing: a malformed or hostile reply must not be able to set
the clock to something absurd. It is 48 bytes of UDP, which is also why
this does not need an HTTP client -- see docs/network.md for what that
saved.
"""

import struct

# NTP counts from 1900, POSIX from 1970.
NTP_TO_UNIX = 2208988800

PACKET_SIZE = 48
NTP_PORT = 123

# Anything outside this is not a clock error, it is a wrong answer.
#
# The lower bound is after this project started. The upper one is not a
# policy choice: NTP's transmit timestamp is 32 bits of seconds since 1900,
# so era 0 runs out on 2036-02-07 and 4294967295 is the largest value the
# field can hold. A bound beyond that could never be reached and would be
# a guard that does nothing.
#
# When era 1 arrives this needs an era offset, and a reply will otherwise
# read as 1900. The lower bound catches that rather than letting it set
# the clock back 126 years.
EARLIEST = 1735689600      # 2025-01-01
LATEST = 4294967295 - NTP_TO_UNIX      # 2036-02-07, the end of NTP era 0


class TimeError(Exception):
    pass


def request():
    """A client request packet: mode 3, version 4."""
    packet = bytearray(PACKET_SIZE)
    # LI = 0, VN = 4, Mode = 3
    packet[0] = 0b00100011
    return packet


def parse(data):
    """The POSIX timestamp in an NTP reply.

    Raises TimeError rather than returning something plausible: a clock set
    from a bad reply is worse than a clock that is admittedly unset, because
    every log written afterwards carries the wrong date without saying so.
    """
    if data is None:
        raise TimeError("no reply")
    if len(data) < PACKET_SIZE:
        raise TimeError("reply is %d bytes, expected at least %d"
                        % (len(data), PACKET_SIZE))

    mode = data[0] & 0b111
    if mode not in (4, 5):               # server, broadcast
        raise TimeError("reply mode is %d, not a server reply" % mode)

    leap = (data[0] >> 6) & 0b11
    if leap == 3:
        raise TimeError("server says its own clock is not synchronised")

    stratum = data[1]
    if stratum == 0:
        raise TimeError("stratum 0: a kiss-of-death packet, not a time")
    if stratum > 15:
        raise TimeError("stratum %d is not usable" % stratum)

    # Transmit timestamp, seconds part, at offset 40.
    seconds = struct.unpack_from(">I", data, 40)[0]
    if seconds == 0:
        raise TimeError("transmit timestamp is zero")

    unix = seconds - NTP_TO_UNIX
    if not EARLIEST <= unix <= LATEST:
        raise TimeError("time %d is outside anything believable" % unix)
    return unix


def looks_set(timestamp):
    """Whether a timestamp is a real date rather than seconds since boot."""
    return timestamp is not None and EARLIEST <= timestamp <= LATEST


def iso(timestamp):
    """A sortable UTC stamp, without importing anything to format it.

    Used in log filenames and headers, so it avoids characters a FAT
    filesystem would object to.
    """
    if not looks_set(timestamp):
        return None
    days, rem = divmod(int(timestamp), 86400)
    hh, rem = divmod(rem, 3600)
    mm, ss = divmod(rem, 60)

    year = 1970
    while True:
        length = 366 if _leap(year) else 365
        if days < length:
            break
        days -= length
        year += 1
    month = 1
    for count in _months(year):
        if days < count:
            break
        days -= count
        month += 1
    return "%04d-%02d-%02dT%02d-%02d-%02dZ" % (year, month, days + 1,
                                               hh, mm, ss)


def _leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _months(year):
    return (31, 29 if _leap(year) else 28, 31, 30, 31, 30,
            31, 31, 30, 31, 30, 31)


# -- keeping the clock right -------------------------------------------------
#
# The PyPortal has no 32 kHz crystal. CircuitPython runs the SAMD51's RTC,
# and with it time.time() and time.monotonic(), from the chip's internal
# ultra-low-power oscillator, which is specified to a few percent. On this
# board it runs 0.64% fast at room temperature (+6 400 ppm, 500 s over
# 21.75 h against an NTP-disciplined host, 2026-12-09) and about 0.74% fast
# with the enclosure warm during a bake. That is 23 s an hour, nine minutes
# a day, and the clock used to be set only on a power-up.
#
# The ESP32 co-processor keeps its own time from SNTP on its own crystal,
# and reading it is one SPI call. So while the oven is idle the RTC is put
# back to the co-processor's time every RESYNC_INTERVAL_S, and the drift
# found each time is kept, so a run log can say how fast its clock was.

RESYNC_INTERVAL_S = 600.0

# A correction is only applied, and the rate only estimated, past these. A
# second or two of error is the RTC's own resolution; a rate from less than ten
# minutes is mostly that resolution.
MIN_CORRECTION_S = 2
MIN_RATE_SPAN_S = 600.0

# Anything beyond this is not oscillator drift: the clock was set by hand,
# or one of the two answers is wrong. The correction is still applied --
# the network's time is the better of the two -- but no rate is learned.
MAX_BELIEVABLE_PPM = 50000


class Discipline(object):
    """When to read the network's time again, and what the last ones said.

    Pure bookkeeping: the caller reads both clocks and does the setting.
    ``observe(true_epoch, board_epoch, mono)`` takes the network's time, the
    board's own time.time() at the same moment, and time.monotonic(), and
    returns the correction to apply in seconds (true minus board), or 0
    when the board is close enough.
    """

    def __init__(self, interval_s=RESYNC_INTERVAL_S):
        self.interval_s = interval_s
        self.ppm = None
        self.last_error_s = None
        self.syncs = 0
        self._next = None
        self._anchor = None          # (true_epoch, mono) at the last sync

    def due(self, mono):
        return self._next is None or mono >= self._next

    def failed(self, mono):
        """No answer this time; try again in a minute, not ten."""
        self._next = mono + min(60.0, self.interval_s)

    def observe(self, true_epoch, board_epoch, mono):
        self._next = mono + self.interval_s
        error = int(true_epoch) - int(board_epoch)
        self.last_error_s = error
        self.syncs += 1
        if self._anchor is not None:
            true_span = true_epoch - self._anchor[0]
            mono_span = mono - self._anchor[1]
            if true_span >= MIN_RATE_SPAN_S:
                ppm = (mono_span - true_span) / true_span * 1e6
                if abs(ppm) <= MAX_BELIEVABLE_PPM:
                    self.ppm = ppm
                self._anchor = (true_epoch, mono)
        else:
            self._anchor = (true_epoch, mono)
        return error if abs(error) >= MIN_CORRECTION_S else 0

    def describe(self):
        if not self.syncs:
            return "not resynced yet"
        rate = ("%+.0f ppm" % self.ppm) if self.ppm is not None \
            else "rate not known yet"
        return "%d resyncs, last off by %+d s, board clock %s" % (
            self.syncs, self.last_error_s, rate)
