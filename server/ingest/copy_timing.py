"""Bounded, owner-local phase totals from existing callbacks. No extra reads on a mount."""
from __future__ import annotations

import time

_PHASES = ("prepare", "receiving", "waiting_review", "verifying", "transferring", "checking", "indexing")
_NUMERIC = {phase + "_ms" for phase in _PHASES} | {"elapsed_ms", "observed_bytes", "observed_ms", "gaps"}


_DETAILS = {"readback_ms", "probe_ms", "rename_ms", "fingerprint_ms", "db_wait_ms", "db_write_ms",
            "recheck_ms", "index_probe_ms"}
_NUMERIC.update(_DETAILS)


def public_timing(raw):
    if not isinstance(raw, dict):
        return None
    clean = {k: v for k, v in raw.items() if k in _NUMERIC and type(v) is int and 0 < v < 2**53}
    if not clean.get("elapsed_ms"):
        return None
    if raw.get("estimated") is True:
        clean["estimated"] = True
    return clean


class TransferTiming:
    """One attempt, monotonic clock. Exclude disconnected periods from the sampled rate."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.start = self.last = clock()
        self.durations = {}
        self.phase = "prepare"
        self.last_point = None
        self.observed = 0.0
        self.delta = self.gaps = self.points = 0
        self.estimated = False
        self.details = {}

    def measured(self, key, start):
        if key not in _DETAILS:
            raise ValueError("Unknown copy timing")
        self.details[key] = self.details.get(key, 0) + max(0, round((self.clock()-start)*1000))

    def step(self, phase, *, done=None, precision="percent", interval=0):
        now = self.clock()
        if phase not in _PHASES:
            return
        if self.phase != phase:
            self.durations[self.phase] = self.durations.get(self.phase, 0.0) + max(0, now - self.last)
            self.phase, self.last = phase, now
            self.last_point = None
            if phase == "waiting_review":
                self.gaps += 1
        if phase != "receiving" or done is None:
            return
        if self.last_point is not None:
            at, prev, quality = self.last_point
            elapsed = now - at
            if interval <= 0 or elapsed > max(6, interval * 3) or quality != precision or done < prev:
                self.gaps += 1
            elif elapsed > 0:
                self.delta += done - prev
                self.observed += elapsed
                self.estimated |= precision == "percent"
                self.points += 1
        self.last_point = now, done, precision

    def snapshot(self):
        now = self.clock()
        times = self.durations.copy()
        times[self.phase] = times.get(self.phase, 0.0) + max(0, now - self.last)
        record = {k + "_ms": round(v * 1000) for k, v in times.items() if v >= 0.001}
        record.update(self.details)
        record["elapsed_ms"] = round((now - self.start) * 1000)
        if self.gaps:
            record["gaps"] = self.gaps
        if self.delta > 0 and self.points >= 2 and self.observed >= (20 if self.estimated else 2):
            record.update(observed_ms=round(self.observed * 1000), observed_bytes=self.delta,
                          estimated=self.estimated)
        return record
