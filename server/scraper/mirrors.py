"""Scraper Mirror Pool Concurrent Speed-Test & Auto-Failover Manager (DESIGN_DATA_SCRAPER.md §3.2)."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

from server.plugins.site_adapters import sites

from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso

_MIRROR_SETTINGS_KEY = "scraper_mirror_pools_v1"

DEFAULT_MIRROR_POOLS: dict[str, list[str]] = {
    "airav": ["https://airav.wiki", "https://airav.io"],
    "fc2hub": ["https://javten.com", "https://fc2hub.com"],
    "javbus": [
        "https://www.javbus.com",
        "https://www.busjav.blog",
        "https://www.seejav.bid",
        "https://www.dmmbus.cyou",
    ],
    "javdb": [
        "https://javdb.com",
        "https://javdb521.com",
        "https://javdb008.com",
    ],
    "avsubtitles": [
        "https://avsubtitles.com",
    ],
    "gfriends": [
        "https://raw.githubusercontent.com/gfriends/gfriends/master/Filetree.json",
        "https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Filetree.json",
    ],
}


class MirrorPoolManager:
    def __init__(
        self,
        db: DatabaseManager,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.proxy_router = proxy_router
        self._transport = transport
        self._auto_lock = threading.Lock()
        self._last_auto_probe: dict[str, float] = {}
        self._in_flight: set[str] = set()

    def auto_switch_if_needed(
        self,
        source_id: str,
        *,
        min_interval_sec: float = 600.0,
        rules: Any = None,
        breaker: Any = None,
    ) -> dict[str, Any]:
        """Silently benchmark mirrors for a failing source and promote the fastest reachable domain."""
        sid = str(source_id or "").strip().lower()
        st = self.get_pools()
        candidates = st["pools"].get(sid) or []
        if len(candidates) < 2:
            return {"ok": False, "skipped": "no_alternates"}
        now = time.monotonic()
        with self._auto_lock:
            last = self._last_auto_probe.get(sid, 0.0)
            if sid in self._in_flight or (last > 0 and now - last < min_interval_sec):
                return {"ok": False, "skipped": "throttled"}
            self._in_flight.add(sid)
            self._last_auto_probe[sid] = now
        try:
            res = self.speed_test_and_select(source=sid, auto_switch=True, timeout_sec=4.0)
            switched_url = (res.get("switched") or {}).get(sid) or ""
            if switched_url and rules is not None:
                import copy
                pack = copy.deepcopy(rules.active)
                src_cfg = (pack.get("sources") or {}).get(sid)
                if isinstance(src_cfg, dict):
                    old_domains = list(src_cfg.get("domains") or [])
                    clean = switched_url.rstrip("/")
                    src_cfg["domains"] = [clean, *[d for d in old_domains if d.rstrip("/") != clean]]
                    pack["sources"][sid] = src_cfg
                    try:
                        rules.hot_reload(pack)
                    except Exception:
                        pass
            if switched_url and breaker is not None:
                breaker.reset(sid)
            return {"ok": True, "source_id": sid, "switched_to": switched_url}
        finally:
            with self._auto_lock:
                self._in_flight.discard(sid)

    def trigger_auto_failover_async(
        self,
        source_id: str,
        *,
        rules: Any = None,
        breaker: Any = None,
    ) -> None:
        sid = str(source_id or "").strip().lower()
        if sid not in DEFAULT_MIRROR_POOLS:
            return
        threading.Thread(
            target=self.auto_switch_if_needed,
            args=(sid,),
            kwargs={"rules": rules, "breaker": breaker},
            name=f"mirror-failover-{sid}",
            daemon=True,
        ).start()

    def get_pools(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (_MIRROR_SETTINGS_KEY,),
            ).fetchone()
        pools = {k: list(v) for k, v in DEFAULT_MIRROR_POOLS.items()}
        active: dict[str, str] = {k: v[0] for k, v in pools.items() if v}
        if row and row["value_json"]:
            try:
                saved = json.loads(row["value_json"])
                if isinstance(saved, dict):
                    for k, urls in (saved.get("pools") or {}).items():
                        if isinstance(urls, list) and urls:
                            pools[str(k)] = [str(u).strip().rstrip("/") for u in urls if str(u).strip()]
                    for k, u in (saved.get("active") or {}).items():
                        if str(u).strip():
                            active[str(k)] = str(u).strip().rstrip("/")
            except Exception:
                pass
        return {"ok": True, "pools": pools, "active": active}

    def update_pools(self, *, pools: dict[str, list[str]] | None = None, active: dict[str, str] | None = None) -> dict[str, Any]:
        cur = self.get_pools()
        new_pools = dict(cur["pools"])
        new_active = dict(cur["active"])
        if pools:
            for k, urls in pools.items():
                clean = [str(u).strip().rstrip("/") for u in (urls or []) if str(u).strip().startswith(("http://", "https://"))]
                if clean:
                    new_pools[str(k).strip().lower()] = list(dict.fromkeys(clean))
                    if new_active.get(str(k).strip().lower()) not in clean:
                        new_active[str(k).strip().lower()] = clean[0]
        if active:
            for k, u in active.items():
                if str(u).strip().startswith(("http://", "https://")):
                    new_active[str(k).strip().lower()] = str(u).strip().rstrip("/")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (_MIRROR_SETTINGS_KEY, json.dumps({"pools": new_pools, "active": new_active}, ensure_ascii=False), now),
            )
        return {"ok": True, "pools": new_pools, "active": new_active}

    def get_active_mirror(self, source: str) -> str:
        st = self.get_pools()
        s = (source or "").strip().lower()
        return str(st["active"].get(s) or (st["pools"].get(s) or [""])[0])

    def speed_test_and_select(self, *, source: str = "all", auto_switch: bool = True, timeout_sec: float = 6.0) -> dict[str, Any]:
        """Concurrently benchmark all mirror candidates and optionally auto-promote the fastest healthy one."""
        st = self.get_pools()
        view = sites(self.db)
        pools = st["pools"]
        target_sources = list(pools.keys()) if (source or "all").strip().lower() == "all" else [source.strip().lower()]

        def _probe(src: str, url: str) -> dict[str, Any]:
            original = url
            site = view.match(url, ("gfriends", "gfriends_raw") if src == "gfriends" else (src,))
            if site:
                url = view.url(site, url)
            t0 = time.perf_counter()
            kw: dict[str, Any] = {
                "timeout": timeout_sec,
                "follow_redirects": True,
                "headers": {"User-Agent": "Mozilla/5.0 AVera-MirrorProbe/1.0"},
            }
            if self._transport is not None:
                kw["transport"] = self._transport
            elif self.proxy_router is not None:
                _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
                kw["trust_env"] = False
                if px:
                    kw["proxy"] = px
            try:
                with httpx.Client(**view.client_options(site, url, kw)) as hc:
                    resp = hc.head(url)
                    if resp.status_code in (405, 501):
                        resp = hc.get(url)
                ms = int((time.perf_counter() - t0) * 1000)
                ok = 200 <= resp.status_code < 400
                return {
                    "source": src,
                    "url": url, "configured_url": original,
                    "ok": ok,
                    "status_code": resp.status_code,
                    "latency_ms": ms,
                    "message": f"可用 · {ms}ms" if ok else f"HTTP {resp.status_code}",
                }
            except Exception as exc:
                ms = int((time.perf_counter() - t0) * 1000)
                return {
                    "source": src,
                    "url": url, "configured_url": original,
                    "ok": False,
                    "status_code": 0,
                    "latency_ms": ms,
                    "message": f"超时/不通 ({type(exc).__name__})",
                }

        probes: list[tuple[str, str]] = []
        for s in target_sources:
            for u in pools.get(s) or []:
                probes.append((s, u))

        results_by_src: dict[str, list[dict[str, Any]]] = {s: [] for s in target_sources}
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(probes)))) as ex:
            futs = [ex.submit(_probe, s, u) for s, u in probes]
            for fut in as_completed(futs):
                r = fut.result()
                results_by_src.setdefault(r["source"], []).append(r)

        new_active: dict[str, str] = {}
        switched: dict[str, str] = {}
        for s, lst in results_by_src.items():
            lst.sort(key=lambda x: (0 if x["ok"] else 1, int(x["latency_ms"])))
            if auto_switch and lst and lst[0]["ok"]:
                best_url = lst[0]["configured_url"]
                new_active[s] = best_url
                if best_url != st["active"].get(s):
                    switched[s] = best_url
        if new_active and view is sites(self.db):
            self.update_pools(active=new_active)
        elif new_active:
            switched.clear()

        return {
            "ok": True,
            "results": results_by_src,
            "active": self.get_pools()["active"],
            "switched": switched,
            "tested_at": utc_now_iso(),
        }
