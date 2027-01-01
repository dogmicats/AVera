"""Bounded process-local caches for read-heavy service calls."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from server.load_metrics import mark
from copy import deepcopy
from typing import Any, Callable


class TTLCache:
    def __init__(self, ttl: float, maxsize: int) -> None:
        self.ttl = ttl
        self.maxsize = maxsize
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple, tuple[float, Any, Any]] = OrderedDict()
        self._generation = 0
        self._loading: dict[tuple, threading.Event] = {}

    def clear(self, matches: Callable[[tuple], bool] | None = None) -> None:
        with self._lock:
            self._generation += 1
            if matches is None:
                self._entries.clear()
            else:
                for key in list(self._entries):
                    if matches(key):
                        del self._entries[key]

    def get_or_create(self, key: tuple, load: Callable[[], Any], *,
                      version: Any = None, shared: bool = False) -> Any:
        """Coalesce simultaneous misses. Only internal read-only snapshots may be shared."""
        while True:
            with self._lock:
                entry = self._entries.get(key)
                if entry and entry[0] > time.monotonic() and entry[1] == version:
                    mark(4)
                    self._entries.move_to_end(key)
                    value = entry[2]
                    pending = None
                    break
                generation = self._generation
                ticket = (key, version, generation)
                pending = self._loading.get(ticket)
                if pending is None:
                    pending = self._loading[ticket] = threading.Event()
                    break
            before = time.perf_counter_ns()
            pending.wait()
            mark(6, time.perf_counter_ns() - before)
        if pending is not None:
            try:
                mark(5)
                value = load()
                with self._lock:
                    if generation == self._generation:
                        self._entries[key] = (time.monotonic() + self.ttl, version, value)
                        self._entries.move_to_end(key)
                        if len(self._entries) > self.maxsize:
                            self._entries.popitem(last=False)
            finally:
                with self._lock:
                    self._loading.pop(ticket).set()
        return value if shared else deepcopy(value)
