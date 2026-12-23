"""Bounded multi-site lookups. Workers never save late results or change the catalogue."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import BoundedSemaphore, Lock
from time import monotonic

_POOL = ThreadPoolExecutor(max_workers=10, thread_name_prefix="source-read")
_SLOTS = BoundedSemaphore(20)


class SourcePolicy:
    def __init__(self):
        self._lock = Lock()
        self.stats = {}

    def report(self, result):
        sid, _, record, ms, error = result
        score = (0 if error else 1 if record else 0.5) - min(ms / 10000, 1) * 0.3
        with self._lock:
            self.stats[sid] = 0.65 * self.stats.get(sid, 0.6) + 0.35 * score
        return result

    def fetch(self, sources, run, key, *, seconds=8):
        with self._lock:
            rank = self.stats.copy()
        ordering = sorted(sources, key=lambda pair: -rank.get(pair[0], 0.6))
        pending, done, deferred = {}, [], []
        end = monotonic() + seconds

        def collect(sid, adapter):
            return self.report(run(sid, adapter))

        for sid, adapter in ordering:
            if not _SLOTS.acquire(timeout=min(.15, max(0, end - monotonic()))):
                deferred.append(sid)
                continue
            try:
                f = _POOL.submit(collect, sid, adapter)
            except RuntimeError:
                _SLOTS.release()
                raise
            f.add_done_callback(lambda _: _SLOTS.release())
            pending[f] = sid
        try:
            for f in as_completed(list(pending), timeout=max(0, end - monotonic())):
                pending.pop(f)
                done.append(f.result())
                # Never stop at a solitary result. Explicit maintenance requests
                # use the exhaustive path instead.
                complete = [r for sid, _, r, _, error in done if not error and r
                            and r.canonical_key == r.number == key and r.source_id == sid
                            and r.title and r.actors and r.release_date and (r.poster_url or r.fanart_url)]
                if any(a.verified_synopsis and a.plot and a.release_date == b.release_date
                       and set(a.actors) == set(b.actors) and family(a.source_id) != family(b.source_id)
                       for a in complete for b in complete):
                    break
        except TimeoutError:
            pass  # Pending sources are returned explicitly below.
        finally:
            for f, sid in pending.items():
                f.cancel()
                deferred.append(sid)
        order = {sid: i for i, (sid, _) in enumerate(ordering)}
        return sorted(done, key=lambda row: order[row[0]]), deferred


def family(sid):
    # Treat mirrors and data derived from the same publisher conservatively.
    if sid in ("r18dev", "avbase", "javtrailers", "javdatabase", "dmm", "fanza") or sid.startswith("official_"):
        return "distribution"
    # AirAV and FC2Hub contribute independent evidence under their own source IDs.
    return sid


def corroborated(values):
    """Count exact agreement by upstream family. Preserve configured order on ties."""
    families = {}
    keys = {}
    for sid, value in values:
        group = family(sid)
        normalized = (tuple(sorted(str(v).strip().casefold() for v in value))
                      if isinstance(value, list) else str(value).strip().casefold())
        keys[sid] = normalized
        families.setdefault(normalized, set()).add(group)
    return sorted(values, key=lambda pair: -len(families[keys[pair[0]]]))
