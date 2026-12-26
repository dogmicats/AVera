"""Local, synthetic HTTP measurements. Run once per size in fresh processes:

    python -m tools.swarm26_scale --size 10000
    python -m tools.swarm26_scale --size 50000
    python -m tools.swarm26_scale --size 100000

JSON lines contain no credentials or media paths. Times cover loopback HTTP through
receipt of the body. P95 is nearest-rank, not an SLO. Single samples are labeled.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import platform
import secrets
import socket
import sqlite3
import tempfile
import threading
import time

import httpx
import uvicorn

from server.app import create_app
from server.config import AveraSettings

WEB = "/api/user/browse"
V1 = "/api/v1/catalog/items"
PAGE = 48
DEFAULT = {"sort": "recent", "order": "desc", "stock": "owned", "series_collapse": 1}
STAMP = "2026-01-01T00:00:00Z"


def peak_mib():
    """High-water mark of this whole process, including SQLite and HTTP client."""
    if os.name == "nt":
        import ctypes as ct
        counters = (ct.c_size_t * 10)()
        if not ct.windll.kernel32.K32GetProcessMemoryInfo(
                ct.c_void_p(-1), ct.byref(counters), ct.sizeof(counters)):
            raise ct.WinError()
        peak = counters[1 if ct.sizeof(ct.c_size_t) == 8 else 2]
    else:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if platform.system() != "Darwin":
            peak *= 1024
    return round(peak / (1024 ** 2), 1)


def log(**data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def seed(db, size):
    # Tied additions and release dates, two libraries, offline files, alternate
    # editions and episode pairs. Stream records so the generator stays small.
    def items():
        for i in range(1, size + 1):
            key = f"SCL-{i:06d}"
            ep = i % 40 if i % 40 in (1, 2) else 0
            title = ("雪桥" if i % 101 == 0 else "星河") + str(i)
            yield (i, key, key, title, f'["样本演员{i % 300}"]',
                   '["晨光"]' if i % 11 == 0 else '["远方"]', f"出品{i % 29}",
                   f"2024-01-{i % 28 + 1:02d}", 1800 + i % 3600,
                   f"group{i // 40}" if ep else "", str(ep) if ep else "", ep, STAMP, STAMP)

    def sources():
        for i in range(1, size + 1):
            library = "east" if i % 3 else "west"
            for edition in range(1 + int(i % 10 == 0)):
                name = f"{i}/{edition}.mp4"
                yield (i, library, f"/{library}/{name}", name, int(i % 7 != 0),
                       1000000000 + i, 1800 + i % 3600, STAMP, STAMP)

    with db.catalog_db() as conn:
        conn.executemany("""INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at)
                            VALUES(?, ?, 'local', ?, ?, ?)""",
                         ((k, k, "/" + k, STAMP, STAMP) for k in ("east", "west")))
        conn.executemany("""INSERT INTO catalog_items(
                            id,canonical_key,number,title,actors_json,tags_json,studio,release_date,
                            runtime_sec,episode_group_key,episode_no,episode_sort_num,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", items())
        conn.executemany("""INSERT INTO catalog_sources(
                            item_id,provider,library_key,file_path,rel_path,is_online,file_size,duration_sec,
                            created_at,updated_at) VALUES(?,'local',?,?,?,?,?,?,?,?)""", sources())
    with db.catalog_db() as conn:
        return dict(items=conn.execute("SELECT count(*) FROM catalog_items").fetchone()[0],
                    sources=conn.execute("SELECT count(*) FROM catalog_sources").fetchone()[0],
                    journal=conn.execute("PRAGMA journal_mode").fetchone()[0],
                    db_mib=round(db.catalog_path.stat().st_size / 1024 ** 2, 1))


@contextmanager
def serving(app):
    # Use the real routes and middleware. Skip unrelated scheduled background jobs.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            while not server.started:
                if not thread.is_alive():
                    raise RuntimeError("local server failed to start")
                time.sleep(0.01)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=120) as client:
                credentials = {"username": "admin", "password": secrets.token_urlsafe(20)}
                client.post("/api/v1/auth/setup", json=credentials).raise_for_status()
                token = client.post("/api/v1/auth/login", json=credentials).raise_for_status().json()["bearer_token"]
                client.headers["Authorization"] = "Bearer " + token
                yield client
        finally:
            server.should_exit = True
            thread.join()


def measure(db, client, size, samples):
    # Expectations are computed independently of SQL, cache and query builder.
    descending = range(size, 0, -1)
    folded = [i for i in descending if i % 40 != 2]
    records = []

    def read(case, expected, offset=0, path=WEB, params=DEFAULT, *, after_write=False):
        query = dict(params, offset=offset, limit=PAGE)
        start = time.perf_counter()
        rec = dict(case=case, path=path, query=query)
        try:
            response = client.get(path, params=query)
            rec.update(ms=round((time.perf_counter() - start) * 1000, 2), status=response.status_code)
            data = response.raise_for_status().json()
            cards = data["items"]
            ids = [item["id"] for item in cards]
            want = list(expected[offset:offset + PAGE])
            rec.update(total=data["total"], count=len(ids), first=ids[:1], last=ids[-1:])
            if data["total"] != len(expected) or ids != want:
                rec.update(error="wrong page", expected_total=len(expected), want=want, actual=ids)
            if after_write and not cards[0]["title"].startswith("校正"):
                rec.update(error="stale after commit")
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            rec.update(error=type(exc).__name__)
        return rec

    def batch(name, calls):
        rows = list(calls)
        records.extend(rows)
        times = sorted(r["ms"] for r in rows if "ms" in r)
        summary = dict(stage=name, n=len(rows), errors=sum("error" in r for r in rows), peak_mib=peak_mib())
        if times:
            summary.update(max_ms=times[-1])
            if len(times) > 1:
                summary.update(p50_ms=times[(len(times) - 1) // 2],
                               p95_ms=times[math.ceil(0.95 * len(times)) - 1])
        log(**summary, rows=rows)

    batch("first_web", [read("cold", folded)])
    batch("cached_web", (read("same_page", folded) for _ in range(samples)))
    batch("page_web", (read("next", folded, i * PAGE) for i in range(1, samples + 1)))
    batch("deep_web", [read("tail", folded, len(folded) - 17), read("past_end", folded, len(folded))])
    batch("first_v1", [read("plain", descending, path=V1, params={})])
    batch("sort_v1", [read("release", sorted(descending, key=lambda i: i % 28), size - 70,
                           V1, {"sort": "release", "order": "asc"})])
    batch("filter_v1", [read("combined", [i for i in descending if i % 11 == 0 and i % 3 and i % 7],
                             PAGE, V1, {"tag": "晨光", "library_key": "east", "online_only": 1})])
    batch("search_web", [
        read("number", [size - 1], params={"q": f"SCL-{size - 1:06d}"}),
        read("title", [i for i in descending if i % 101 == 0], PAGE, params={"q": "雪桥"}),
        read("two_terms", [i for i in descending if i % 101 == 0 and i % 11 == 0], params={"q": "雪桥 晨光"}),
        read("empty", [], params={"q": "无此样本"}),
    ])
    with ThreadPoolExecutor(max_workers=3) as pool:
        def mix(i):
            offset = (samples + 1 + i) * PAGE
            if i % 3 == 1:
                return read("v1", descending, offset, V1, {})
            return read("web", folded, offset)
        batch("mixed_3", pool.map(mix, range(samples)))
        # Hold a real WAL transaction open across one read. Record whether that
        # read actually completed during the 200 ms window; then check new data.
        with db.catalog_db() as conn:
            changed = conn.execute("UPDATE catalog_items SET title='校正'||title WHERE id>?", (size - 1000,)).rowcount
            pending = pool.submit(read, "open_write", folded, 7)
            time.sleep(0.2)
            log(stage="write", changed=changed, completed_before_commit=pending.done())
        batch("while_writing", [pending.result()])
        batch("after_commit", [read("updated", folded, after_write=True)])
    errors = sum("error" in row for row in records)
    log(stage="total", reads=len(records), errors=errors, peak_mib=peak_mib())
    return bool(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, choices=(10000, 50000, 100000), default=10000)
    parser.add_argument("--samples", type=int, choices=range(1, 81), default=20, metavar="1..80")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="avera-scale-") as tmp:
        root = Path(tmp)
        app = create_app(AveraSettings(db_dir=root / "db", assets_dir=root / "assets",
                                      plugins_dir=root / "plugins", signing_secret=secrets.token_hex(32),
                                      sandbox_mode=True, discovery_enabled=False))
        db = app.state.ctx.db
        with serving(app) as client:
            log(stage="seed", python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                os=platform.system(), **seed(db, args.size), peak_mib=peak_mib())
            return measure(db, client, args.size, args.samples)


if __name__ == "__main__":
    raise SystemExit(main())
