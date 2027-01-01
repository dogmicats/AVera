"""Cloud-safe human-paced single-frame cover drip for coverless cloud-mounted videos.

First-principles guardrails (anti-ban for 115 / CloudDrive2 / FUSE):
1. Concurrency strictly = 1 (single daemon thread, never parallel).
2. Bounded head/index sample only, decoded by pipe.
3. Randomized human-paced interval (30–45s jitter between files).
4. Persisted daily hard cap (default 80/UTC-day) surviving container restarts.
5. Strict yield whenever user playback or local transfer is active.
6. Instant circuit breaker: 2 consecutive mount errors per library -> 6-hour persisted cooldown.
7. Smart priority: series representatives & newest short-drama/domestic items first.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Any, Callable

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import active_transfer_or_cast, get_cloud_mount_scope, is_path_on_cloud_mount

logger = logging.getLogger("avera.cloud_cover_drip")

STATE_SETTING_KEY = "cloud_cover_drip_state_v1"
DEFAULT_DAILY_CAP = 80
DEFAULT_INTERVAL_RANGE = (30.0, 45.0)
DEFAULT_INITIAL_DELAY_SEC = 45.0
DEFAULT_CIRCUIT_COOLDOWN_SEC = 6 * 3600.0
MAX_CONSECUTIVE_ERRORS = 2
RECENT_PLAY_YIELD_SEC = 120


class CloudCoverDripWorker:
    """Zero-burden autonomous single-frame cover drip for cloud-mounted coverless works."""

    def __init__(
        self,
        db: DatabaseManager,
        media_exp: Any,
        *,
        playback_active: Callable[[], bool] | None = None,
        daily_cap: int = DEFAULT_DAILY_CAP,
        interval_range: tuple[float, float] = DEFAULT_INTERVAL_RANGE,
        initial_delay_sec: float = DEFAULT_INITIAL_DELAY_SEC,
        circuit_cooldown_sec: float = DEFAULT_CIRCUIT_COOLDOWN_SEC,
    ) -> None:
        self.db = db
        self._playback = playback_active
        self.media_exp = media_exp
        self.daily_cap = max(1, int(daily_cap))
        self.interval_range = interval_range
        self.initial_delay_sec = max(0.0, float(initial_delay_sec))
        self.circuit_cooldown_sec = max(60.0, float(circuit_cooldown_sec))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._step = threading.Lock()

    # ------------------------------------------------------------------
    # Persisted state & circuit breaker
    # ------------------------------------------------------------------

    @staticmethod
    def _today_utc() -> str:
        return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    def get_state(self) -> dict[str, Any]:
        today = self._today_utc()
        state: dict[str, Any] = {
            "day": today,
            "count": 0,
            "consecutive_errors": 0,
            "circuit_until": 0.0,
            "last_ck": "",
            "last_at": "",
            "last_status": "idle",
        }
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT value_json FROM app_settings WHERE key = ?",
                    (STATE_SETTING_KEY,),
                ).fetchone()
            if row and row["value_json"]:
                saved = json.loads(row["value_json"])
                if isinstance(saved, dict):
                    state.update(saved)
        except Exception:
            logger.warning("Cloud cover state unavailable")
            raise
        if state.get("day") != today:
            state["day"] = today
            state["count"] = 0
            state["attempts"] = 0
            state["consecutive_errors"] = 0
        return state

    def _save_state(self, state: dict[str, Any]) -> None:
        try:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (STATE_SETTING_KEY, json.dumps(state, ensure_ascii=False), utc_now_iso()),
                )
        except Exception:
            logger.warning("Cloud cover state unavailable")
            raise

    def _paused(self):
        with self.db.user_db() as c:
            return bool(c.execute("SELECT 1 FROM app_settings WHERE key=? AND value_json='true'",
                                  (STATE_SETTING_KEY + "_paused",)).fetchone())

    def pause(self, value):
        with self.db.user_db() as c:
            c.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                      (STATE_SETTING_KEY + "_paused", json.dumps(value), utc_now_iso()))
        return {"paused": value}

    def _is_user_busy(self) -> bool:
        if (self._playback and self._playback()) or active_transfer_or_cast(self.db):
            return True
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=RECENT_PLAY_YIELD_SEC)).strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.user_db() as c:
            return bool(c.execute(
                "SELECT 1 WHERE EXISTS(SELECT 1 FROM history WHERE played_at>=?) "
                "OR EXISTS(SELECT 1 FROM play_progress WHERE at>=?)", (cutoff, cutoff)
            ).fetchone())

    def _queue(self, state):
        from collections import Counter
        from server.domains.cn_discovery import pack_key
        from server.domains.creators import _NOT_PRIVATE
        keys, roots = get_cloud_mount_scope(self.db)
        from server.media.cloud_permissions import legacy_keys, legacy_path
        legacy = legacy_keys(self.db)
        if legacy is not None:
            keys.intersection_update(legacy)
            roots = []
        if not keys and not roots:
            return [], 0, {}
        with self.db.user_db() as c:
            frames = {key: sid for key, sid in c.execute(
                "SELECT canonical_key,file_id FROM temp_cover WHERE ready=1 AND user_id=1")}
            ready = {r[0] for r in c.execute(
                "SELECT canonical_key FROM meta_override WHERE user_id=1 AND cover<>'' "
                "UNION SELECT key FROM cover_override WHERE user_id=1 AND kind IN ('film','item') AND url<>''")}
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT ci.id item_id,ci.canonical_key,ci.content_type,ci.series,ci.poster_path,ci.fanart_path,"
                "ci.locked_fields_json,cs.id source_id,cs.file_path,cs.library_key,cs.file_size,cs.updated_at,"
                "ci.title, "
                "(SELECT min(actor_id) FROM item_actors WHERE item_id=ci.id) actor "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
                "WHERE cs.is_online=1 AND cs.is_strm=0 AND cs.file_path<>'' AND "
                "ci.content_type IN ('comic_3d','cn_selfie','cn','cn_studio','western','anime','clip') "
                f"AND {_NOT_PRIVATE} ORDER BY ci.id DESC,cs.id").fetchall()
        # A frame bound to another source must neither count nor be overwritten.
        ready.update(r["canonical_key"] for r in rows
                     if frames.get(r["canonical_key"]) == r["source_id"])
        covered = Counter()
        represented = set()
        waiting, reasons, pending, seen = [], Counter(), set(), set()
        for row in rows:
            iid = row["item_id"]
            series = row["series"]
            pack = pack_key(row) if row["content_type"] == "cn_selfie" else None
            group = ("series", series) if series else ("actor", row["actor"])
            if row["canonical_key"] in ready or row["poster_path"] or row["fanart_path"]:
                if pack:
                    represented.add(pack)
                if iid not in seen:
                    covered[group] += 1
                    seen.add(iid)
                continue
            lib = row["library_key"]
            if lib not in keys and not is_path_on_cloud_mount(row["file_path"], roots):
                continue
            if not legacy_path(legacy, lib, row["file_path"]):
                continue
            pending.add(iid)
            if row["canonical_key"] in frames:
                reasons["source_changed"] += 1
                continue
            if {"poster", "cover", "poster_path", "fanart", "fanart_path"}.intersection(json.loads(row["locked_fields_json"])):
                reasons["locked"] += 1
                continue
            token = str(row["source_id"]) + ":" + str(row["file_size"]) + ":" + row["updated_at"]
            error = state.get("errors", {}).get(token, {})
            if error.get("retry", 0) > time.time():
                reasons[error["reason"]] += 1
                continue
            if state.get("cooldowns", {}).get(lib, 0) > time.time():
                reasons["cooldown"] += 1
                continue
            waiting.append(dict(row, group=group, token=token, pack=pack))
        def priority(r):
            # Prioritize a first image for three slots, keeping the fourth for other works.
            # A failing member backs off individually. The next member stays eligible.
            if (state.get("attempts", 0) % 4 in (0, 1, 2)
                    and r["pack"] and r["pack"] not in represented):
                return -2
            if (state.get("attempts", 0) % 4 == 3 and r["content_type"] == "cn_selfie"
                    and not r["actor"] and not r["series"]):
                return -1
            n = covered[r["group"]]
            if r["series"] and not n:
                return 0
            if r["actor"] and r["content_type"] == "cn_selfie" and n < 3:
                return 1 + n
            return 4 if r["content_type"] in ("comic_3d", "cn_selfie") else 5
        def rank(r):
            score = priority(r)
            return score, bool(r["pack"] in represented), r["file_size"] if score == -2 else 0
        waiting.sort(key=rank)
        return waiting, len(pending), dict(reasons)

    def pick_next_candidate(self):
        waiting, _, _ = self._queue(self.get_state())
        return waiting[0] if waiting else None

    def report(self):
        s = self.get_state()
        rows, missing, reasons = self._queue(s)
        return dict(paused=self._paused(), busy=self._is_user_busy(), count=s["count"],
                    attempts=s.get("attempts", s["count"]), cap=self.daily_cap, missing=missing,
                    eligible=len({r["item_id"] for r in rows}), reasons=reasons,
                    cooling=s["circuit_until"] > time.time(), status=s["last_status"])

    def run_one_step(self, *, ignore_busy=False):
        with self._step:
            return self._step_once(ignore_busy)

    def _step_once(self, ignore_busy):
        from server.media.cloud_sample import read_sample
        from server.media.preview_budget import Deferred
        from tempfile import TemporaryDirectory
        state = self.get_state()
        def result(action, ok=True):
            return dict(ok=ok, action=action, state=state, canonical_key=state["last_ck"])
        selected = mapped = None
        def busy():
            if selected:
                from server.media.cloud_permissions import legacy_keys, legacy_path
                remaining = legacy_keys(self.db)
                if (not legacy_path(remaining, selected, row["file_path"])
                        or mapped and not legacy_path(remaining, selected, mapped, opening=True)):
                    return True
            return self._stop.is_set() or self._paused() or (not ignore_busy and self._is_user_busy())
        if busy():
            return result("yield_busy")
        now = time.time()
        if state["circuit_until"] > now:
            return result("circuit_open")
        if state.setdefault("attempts", state["count"]) >= self.daily_cap:
            return result("daily_cap_reached")
        errors = state.setdefault("errors", {})
        cool = state.setdefault("cooldowns", {})
        for lib in list(cool):
            if cool[lib] <= now:
                del cool[lib]
        for key in list(errors):
            if errors[key]["retry"] <= now:
                del errors[key]
        row = self.pick_next_candidate()
        if not row:
            return result("circuit_open" if cool else "idle")
        selected = row['library_key']
        # Selection may have taken long enough for playback or a copy to start.
        if busy():
            return result("yield_busy")
        ck, fid, lib = row["canonical_key"], row["source_id"], row["library_key"]
        state.update(last_ck=ck, last_at=utc_now_iso(), attempts=state["attempts"]+1, last_status="sampling")
        self._save_state(state)
        def yield_sample():
            state["last_status"] = "yield_busy"
            self._save_state(state)
            return result("yield_busy")

        streaks = state.setdefault("streaks", {})
        reason = "extract_failed"
        directory = self.media_exp.frames_dir / str(fid)
        directory.mkdir(parents=True, exist_ok=True)
        try:
            if busy():
                return yield_sample()
            path = self.media_exp._local_resolver(row["file_path"]) if callable(getattr(self.media_exp, "_local_resolver", None)) else Path(row["file_path"])
            mapped = path
            if busy():
                return yield_sample()
            with path.open("rb", buffering=0) as f:
                data = read_sample(f, busy)
            if busy():
                return yield_sample()
            with TemporaryDirectory(dir=directory) as tmp:
                candidate = Path(tmp) / "preview.jpg"
                if self.media_exp._extract_frame(data, 0, candidate, width=720) and candidate.is_file():
                    if busy():
                        return yield_sample()
                    action = self._install(row, candidate, directory)
                    if action == "changed":
                        errors[row["token"]] = dict(reason="changed", retry=now + 86400)
                    state.update(last_status=action, count=state["count"] + int(action == "extracted"))
                    streaks.pop(lib, None)
                    self._save_state(state)
                    return result(action)
        except Deferred as exc:
            if str(exc) in {"busy", "withdrawn", "quota"}:
                return yield_sample()
            reason = "unsupported"
        except FileNotFoundError:
            reason = "file_missing"
        except OSError:
            reason = "unavailable"
        if busy():
            return yield_sample()
        if reason == "unsupported":
            streaks.pop(lib, None)
        else:
            streaks[lib] = streaks.get(lib, 0) + 1
            if streaks[lib] >= MAX_CONSECUTIVE_ERRORS:
                cool[lib] = now + self.circuit_cooldown_sec
                del streaks[lib]
        delay = 7 * 86400 if reason == "unsupported" else 86400
        errors[row["token"]] = dict(reason=reason, retry=now + delay)
        state.update(last_status=reason)
        self._save_state(state)
        return result("file_missing" if reason == "file_missing" else "extract_failed", False)

    def _install(self, row, candidate, directory):
        # Never replace a concurrent playback frame or manual image.
        import os
        from server.domains.creators import _NOT_PRIVATE
        with self.db.catalog_db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = c.execute(
                "SELECT 1 FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
                "WHERE cs.id=? AND ci.id=? AND ci.canonical_key=? AND cs.file_path=? AND cs.updated_at=? "
                "AND cs.library_key=? AND cs.file_size=? AND cs.is_online=1 AND cs.is_strm=0 AND ci.content_type=? AND ci.title=? "
                "AND ci.poster_path='' AND ci.fanart_path='' "
                f"AND ci.locked_fields_json=? AND {_NOT_PRIVATE}",
                tuple(row[k] for k in ("source_id", "item_id", "canonical_key", "file_path", "updated_at",
                                      "library_key", "file_size", "content_type", "title", "locked_fields_json"))).fetchone()
            if not current:
                return "changed"
            with self.db.user_db() as u:
                u.execute("BEGIN IMMEDIATE")
                if u.execute("SELECT 1 FROM meta_override WHERE user_id=1 AND canonical_key=? AND cover<>'' "
                             "UNION ALL SELECT 1 FROM cover_override WHERE user_id=1 AND kind IN ('film','item') "
                             "AND key=? AND url<>''", (row["canonical_key"],row["canonical_key"])).fetchone():
                    return "changed"
                updated = u.execute(
                    "INSERT INTO temp_cover(user_id,canonical_key,file_id,ms,ready,updated_at) VALUES(1,?,?,0,1,?) "
                    "ON CONFLICT(user_id,canonical_key) DO UPDATE SET file_id=excluded.file_id,ms=0,ready=1,"
                    "updated_at=excluded.updated_at WHERE temp_cover.ready=0",
                    (row["canonical_key"], row["source_id"], utc_now_iso()))
                if not updated.rowcount:
                    return "changed"
                try:
                    os.link(candidate, directory / "0.cover.jpg")
                except FileExistsError:
                    u.rollback()
                    return "changed"
        return "extracted"


    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="avera-cloud-cover-drip", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        with self._lock:
            t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=timeout)

    def _loop(self) -> None:
        if self.initial_delay_sec > 0 and self._stop.wait(self.initial_delay_sec):
            return
        next_legacy = 0.0
        while not self._stop.is_set():
            if hasattr(self, "advanced_tick"):
                try:
                    self.advanced_tick()
                except Exception as exc:
                    logger.warning("Cloud read paused (%s)", type(exc).__name__)
            try:
                remaining = next_legacy - time.monotonic()
                if remaining > 0:
                    self._stop.wait(min(15.0, remaining))
                    continue
                res = self.run_one_step()
                act = res.get("action")
                if act in ("circuit_open", "daily_cap_reached"):
                    wait_sec = 600.0
                elif act == "idle":
                    wait_sec = 300.0
                elif act == "yield_busy":
                    wait_sec = 60.0
                else:
                    lo, hi = self.interval_range
                    wait_sec = random.uniform(lo, hi)
            except Exception as exc:
                logger.warning("Cloud cover check stopped (%s)", type(exc).__name__)
                wait_sec = 120.0
            next_legacy = time.monotonic() + wait_sec
            if self._stop.wait(min(15.0, wait_sec) if hasattr(self, "advanced_tick") else wait_sec):
                return
