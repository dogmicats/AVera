"""Cloud-safe human-paced single-frame cover drip for coverless cloud-mounted videos.

First-principles guardrails (anti-ban for 115 / CloudDrive2 / FUSE):
1. Concurrency strictly = 1 (single daemon thread, never parallel).
2. Single-frame fast seek only (1 FFmpeg invocation per file, near start, minimal bytes).
3. Randomized human-paced interval (30–45s jitter between files).
4. Persisted daily hard cap (default 80/UTC-day) surviving container restarts.
5. Strict yield whenever user playback or local transfer is active.
6. Instant circuit breaker: 2 consecutive errors -> 6-hour persisted cooldown.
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
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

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
        daily_cap: int = DEFAULT_DAILY_CAP,
        interval_range: tuple[float, float] = DEFAULT_INTERVAL_RANGE,
        initial_delay_sec: float = DEFAULT_INITIAL_DELAY_SEC,
        circuit_cooldown_sec: float = DEFAULT_CIRCUIT_COOLDOWN_SEC,
    ) -> None:
        self.db = db
        self.media_exp = media_exp
        self.daily_cap = max(1, int(daily_cap))
        self.interval_range = interval_range
        self.initial_delay_sec = max(0.0, float(initial_delay_sec))
        self.circuit_cooldown_sec = max(60.0, float(circuit_cooldown_sec))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._session_failed_cks: set[str] = set()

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
            pass
        if state.get("day") != today:
            state["day"] = today
            state["count"] = 0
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
            pass

    def _is_user_busy(self) -> bool:
        """Yield immediately whenever user playback or active transfer is running."""
        cutoff = (
            dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=RECENT_PLAY_YIELD_SEC)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        try:
            with self.db.user_db() as uconn:
                for sql in (
                    "SELECT 1 FROM history WHERE played_at >= ? LIMIT 1",
                    "SELECT 1 FROM play_progress WHERE at >= ? LIMIT 1",
                ):
                    try:
                        if uconn.execute(sql, (cutoff,)).fetchone():
                            return True
                    except Exception:
                        pass
                try:
                    if uconn.execute(
                        "SELECT 1 FROM download_tasks WHERE state IN ('copying', 'sending') LIMIT 1"
                    ).fetchone():
                        return True
                except Exception:
                    pass
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    # Candidate selection (series rep -> comic_3d -> newest coverless)
    # ------------------------------------------------------------------

    def pick_next_candidate(self) -> dict[str, Any] | None:
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)
        if not cloud_keys and not cloud_roots:
            return None

        with self.db.user_db() as uconn:
            ready_cks = {
                str(r[0])
                for r in uconn.execute(
                    "SELECT DISTINCT canonical_key FROM temp_cover WHERE ready = 1"
                ).fetchall()
                if r[0]
            }

        with self.db.catalog_db() as cconn:
            # Find which series already have at least one covered item (so uncovered series go first!)
            covered_series: set[str] = set()
            for (ser,) in cconn.execute(
                "SELECT DISTINCT series FROM catalog_items "
                "WHERE series != '' AND (poster_path != '' OR fanart_path != '')"
            ).fetchall():
                if ser:
                    covered_series.add(str(ser))
            if ready_cks:
                for ck_row in cconn.execute(
                    "SELECT canonical_key, series FROM catalog_items WHERE series != ''"
                ).fetchall():
                    if str(ck_row["canonical_key"]) in ready_cks:
                        covered_series.add(str(ck_row["series"]))

            rows = cconn.execute(
                "SELECT ci.id, ci.canonical_key, ci.content_type, ci.series, ci.runtime_sec, "
                "cs.id AS source_id, cs.file_path, cs.library_key, cs.duration_sec, cs.is_strm "
                "FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE ci.poster_path = '' AND ci.fanart_path = '' "
                "AND cs.is_online = 1 AND cs.is_strm = 0 AND cs.file_path != '' "
                "AND ci.content_type IN ('comic_3d', 'cn_selfie', 'cn', 'cn_studio', 'western', 'anime', 'clip') "
                "GROUP BY ci.id "
                "ORDER BY CASE WHEN ci.content_type = 'comic_3d' THEN 0 ELSE 1 END, ci.id DESC "
                "LIMIT 400"
            ).fetchall()

        best_uncovered_series: dict[str, Any] | None = None
        best_general: dict[str, Any] | None = None
        for r in rows:
            ck = str(r["canonical_key"])
            if ck in ready_cks or ck in self._session_failed_cks:
                continue
            lkey = str(r["library_key"] or "")
            fp = str(r["file_path"] or "")
            is_cloud = (lkey in cloud_keys) or is_path_on_cloud_mount(fp, cloud_roots)
            if not is_cloud:
                continue
            cand = {
                "item_id": int(r["id"]),
                "canonical_key": ck,
                "content_type": str(r["content_type"] or ""),
                "series": str(r["series"] or ""),
                "source_id": int(r["source_id"]),
                "file_path": fp,
                "duration_sec": float(r["duration_sec"] or r["runtime_sec"] or 60),
            }
            if cand["series"] and cand["series"] not in covered_series and best_uncovered_series is None:
                best_uncovered_series = cand
                break
            if best_general is None:
                best_general = cand
        return best_uncovered_series or best_general

    # ------------------------------------------------------------------
    # Single-frame execution step
    # ------------------------------------------------------------------

    def run_one_step(self, *, ignore_busy: bool = False) -> dict[str, Any]:
        """Process at most ONE cloud-mounted coverless item with single-frame fast seek."""
        state = self.get_state()
        now_ts = time.time()
        if float(state.get("circuit_until") or 0.0) > now_ts:
            return {"ok": True, "action": "circuit_open", "state": state}
        if int(state.get("count") or 0) >= self.daily_cap:
            return {"ok": True, "action": "daily_cap_reached", "state": state}
        if not ignore_busy and self._is_user_busy():
            return {"ok": True, "action": "yield_busy", "state": state}

        cand = self.pick_next_candidate()
        if not cand:
            return {"ok": True, "action": "idle", "state": state}

        ck = cand["canonical_key"]
        fid = cand["source_id"]
        fp_str = cand["file_path"]
        video_p = self.media_exp._local_resolver(fp_str) if callable(getattr(self.media_exp, "_local_resolver", None)) else Path(fp_str)
        if not video_p.is_file():
            self._session_failed_cks.add(ck)
            state["consecutive_errors"] = int(state.get("consecutive_errors") or 0) + 1
            if state["consecutive_errors"] >= MAX_CONSECUTIVE_ERRORS:
                state["circuit_until"] = now_ts + self.circuit_cooldown_sec
                state["last_status"] = "circuit_tripped_missing_file"
            self._save_state(state)
            return {"ok": False, "action": "file_missing", "canonical_key": ck, "state": state}

        # Single fast seek near start (15% capped at 25s, minimum 3s) -> 1 frame only!
        dur = max(10.0, float(cand["duration_sec"] or 60.0))
        seek_sec = min(25.0, max(3.0, dur * 0.15))
        ms = int(seek_sec * 1000.0)
        dst = self.media_exp.frames_dir / str(fid) / f"{ms}.cover.jpg"
        ok = False
        try:
            ok = bool(self.media_exp._extract_frame(video_p, ms, dst, width=720))
        except Exception as exc:
            logger.debug("cloud drip extract failed for %s: %s", ck, exc)
            ok = False

        now_iso = utc_now_iso()
        if ok and dst.is_file():
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(1,?,?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET file_id=excluded.file_id, ms=excluded.ms, "
                    "ready=1, updated_at=excluded.updated_at",
                    (ck, fid, ms, 1, now_iso),
                )
            state["count"] = int(state.get("count") or 0) + 1
            state["consecutive_errors"] = 0
            state["last_ck"] = ck
            state["last_at"] = now_iso
            state["last_status"] = "ok"
            self._save_state(state)
            return {"ok": True, "action": "extracted", "canonical_key": ck, "cover": dst.name, "state": state}

        self._session_failed_cks.add(ck)
        state["consecutive_errors"] = int(state.get("consecutive_errors") or 0) + 1
        state["last_ck"] = ck
        state["last_at"] = now_iso
        if state["consecutive_errors"] >= MAX_CONSECUTIVE_ERRORS:
            state["circuit_until"] = now_ts + self.circuit_cooldown_sec
            state["last_status"] = "circuit_tripped"
            logger.warning("CloudCoverDrip tripped 6h circuit breaker after %d consecutive errors", state["consecutive_errors"])
        else:
            state["last_status"] = "error"
        self._save_state(state)
        return {"ok": False, "action": "extract_failed", "canonical_key": ck, "state": state}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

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
        while not self._stop.is_set():
            try:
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
                logger.debug("CloudCoverDrip loop error: %s", exc)
                wait_sec = 120.0
            if self._stop.wait(wait_sec):
                return
