# SPDX-License-Identifier: MIT
"""The chart's trace, bounded.

This existed as a bare list in code.py that was appended to every two seconds
and never trimmed. A run died at 90 C, mid-profile with the relay at full
duty, because growing that list wanted 256 contiguous bytes and the heap --
~22 kB free, no hole above ~900 bytes -- could not provide them. The relay
was driven low by the exit handler, so the failure was safe, but the run was
lost and the oven stopped responding to the console.

An unbounded buffer was also wrong on its own terms: the longest shipped
profile is an MSL bake measured in hours, and the chart is 308 pixels wide.
There was never any point holding more points than the chart can draw.

When the buffer fills, every second point is dropped and the sampling
interval doubles. The trace keeps the shape of the whole run at half the
resolution rather than losing either its beginning or its end, and the
allocation ceiling is fixed from then on.

Bounded was not enough, and run 0065 showed why. Halving built a second
list of the points to keep, and the list itself had grown to its full size
during the run, so the two largest things this module ever asks for -- 1072
contiguous bytes for 151 slots, measured on the board, and about half that
again for the copy -- were both asked for mid-profile, from a heap whose
largest free block is 1.4 kB when the oven is doing nothing. At 300 s the
halving failed, left the buffer over its bound, and so was retried and
failed again on every sample: 106 times, until the run ended and memory
came back. The chart stood still from the peak onward.

So the slots are reserved once, when the oven starts and the heap is whole,
and halving moves points down inside them. Deleting a slice from a list
keeps its storage on this firmware (measured: 0 bytes to regrow to 151
afterwards), where pop() gives half of it back and regrowing costs 560. A
sample now costs its one 16-byte tuple and nothing else, whatever the run.
"""


class History(object):
    def __init__(self, max_points=150, interval_s=2.0):
        if max_points < 4:
            raise ValueError("max_points must leave room to decimate")
        self.max_points = max_points
        self.base_interval_s = interval_s
        self.interval_s = interval_s
        # One list of (t, value) tuples, kept live. Rebuilding this per frame
        # to hand to the chart would allocate 150 tuples and a list at 2 Hz,
        # which is the same churn that killed a run.
        self._points = []
        # Reserve every slot the buffer will ever use, now. Appending past
        # the bound by one is what triggers a halving, hence the +1; the
        # slice delete empties the list and keeps the storage.
        for _ in range(max_points + 1):
            self._points.append(None)
        del self._points[:]
        self._last_t = None
        self.decimations = 0

    def __len__(self):
        return len(self._points)

    @property
    def points(self):
        """(t, value) pairs, oldest first.

        The live list, not a copy: the caller reads it and must not hold on
        to it across a clear().
        """
        return self._points

    def add(self, t, value):
        """Record a sample if one is due. Returns True if it was stored."""
        if value is None:
            return False
        if self._last_t is not None and t - self._last_t < self.interval_s:
            return False
        self._last_t = t
        self._points.append((t, value))
        if len(self._points) > self.max_points:
            self._decimate()
        return True

    def clear(self):
        # del l[:] rather than rebinding: the list object is reused, so a
        # cleared history costs no allocation at all.
        del self._points[:]
        self._last_t = None
        self.interval_s = self.base_interval_s
        self.decimations = 0

    def _decimate(self):
        """Halve the resolution, in place, keeping the first and last points.

        In place, because a copy of the points to keep is an allocation and
        this runs mid-profile -- see the top of this file. Every second
        point moves down over the ones being dropped and the tail is cut
        off. The cut is a plain slice delete: del l[::2] would do all of
        this in one line and raises NotImplementedError on this firmware,
        and pop() would hand the storage back.
        """
        pts = self._points
        n = len(pts)
        newest = pts[n - 1]
        kept = 0
        for i in range(0, n, 2):
            pts[kept] = pts[i]
            kept += 1
        # The most recent sample is the one being watched; never drop it.
        if pts[kept - 1] is not newest:
            pts[kept] = newest
            kept += 1
        del pts[kept:]
        self.interval_s *= 2.0
        self.decimations += 1
