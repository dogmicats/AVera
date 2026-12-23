"""Scrape Triage Inbox with Actionable Fix Quadruple and 3-second manual fix (DESIGN_DATA_SCRAPER.md §7)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from server.db.canonical import normalize_number, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.task_logs import TaskLogService
from server.media.classifier import catalog_content_type, infer_dir_default_content_type
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source
from server.scraper.engine import ScraperEngine, sanitize_diagnostics


def _suggested_number(fp: str, stored: str) -> str:
    if fp:
        ident = parse_media_identity(fp)
        if not ident.is_non_standard and ident.number:
            return ident.number
    return stored


class TriageInboxService:
    def __init__(self, db: DatabaseManager, engine: ScraperEngine, task_logs: TaskLogService | None = None) -> None:
        self.db = db
        self.engine = engine
        self.task_logs = task_logs

    def list_items(self, status: str = "open") -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            if status in ("open", "red", "yellow", "all"):
                conn.execute(
                    "WITH ignored_keys(k) AS ("
                    " SELECT upper(extracted_number) FROM scrape_triage_inbox WHERE status='ignored' AND extracted_number<>''"
                    " UNION SELECT upper(file_path) FROM scrape_triage_inbox WHERE status='ignored' AND file_path<>'') "
                    "UPDATE scrape_triage_inbox SET status='ignored', updated_at=? WHERE status IN ('red','yellow') "
                    "AND (upper(extracted_number) IN ignored_keys OR upper(file_path) IN ignored_keys)",
                    (utc_now_iso(),),
                )
            if status == "open":
                rows = conn.execute(
                    "SELECT * FROM scrape_triage_inbox WHERE status IN ('red', 'yellow') ORDER BY updated_at DESC"
                ).fetchall()
            elif status == "all":
                rows = conn.execute("SELECT * FROM scrape_triage_inbox ORDER BY updated_at DESC LIMIT 200").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scrape_triage_inbox WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            fp = d["file_path"] or ""
            stored = (d["extracted_number"] or "").strip()
            d["guessed_number"] = _suggested_number(fp, stored)
            d["auto_suggested"] = d["guessed_number"] != stored
            d["fix_hint"] = d.get("fix_hint") or d["reason_human"] or ""
            d["file_name"] = Path(fp).name
            d["folder_name"] = str(Path(fp).parent) if fp else ""
            d["suggested_fixes"] = json.loads(d.pop("suggested_fixes_json", "[]") or "[]")
            d["diagnostics"] = json.loads(d.pop("diagnostics_json", "{}") or "{}")
            d["candidates"] = json.loads(d.pop("candidates_json", "[]") or "[]")
            out.append(d)
        return out

    def get_sanitized_bundle(self, triage_id: int) -> dict[str, Any]:
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM scrape_triage_inbox WHERE id = ?", (triage_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"Triage record #{triage_id} not found")
        return sanitize_diagnostics({
            "bundle_format": "avera.diagnostic.v1",
            "generated_at": utc_now_iso(),
            "triage_id": int(row["id"]),
            "file_name": Path(row["file_path"]).name,
            "status": row["status"],
            "reason_code": row["reason_code"],
            "reason_human": row["reason_human"],
            "impact_scope": row["impact_scope"],
            "diagnostics": json.loads(row["diagnostics_json"] or "{}"),
            "source_health": self.engine.breaker.snapshot_all(),
            "active_rule_pack_version": self.engine.rules.active.get("version", ""),
        })

    def _relink_file_to_item(
        self, file_path: str, target_item_id: int, target_ck: str, *,
        source_item_id: int = 0, library_key: str = "", historical: bool = False,
        expected_item_id: int = 0,
    ) -> dict[str, Any]:
        """A triage correction owns one path. Only a detail merge owns the whole original item."""
        info = {"relinked_sources": 0, "migrated_from": [], "removed_orphan_items": []}
        now = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "SELECT 1 FROM catalog_items WHERE id=? AND canonical_key=?", (target_item_id, target_ck),
            ).fetchone():
                if historical or expected_item_id:
                    return info
                raise ValueError("目标影片已变更，请刷新后重试")
            if historical and not conn.execute(
                "SELECT 1 FROM scrape_triage_inbox WHERE file_path=? AND status='resolved' AND resolved_canonical_key=?",
                (file_path, target_ck),
            ).fetchone():
                return info

            paths = {file_path} if file_path else set()
            if file_path.startswith("nonstd://"):
                # Synthetic inbox references must never turn into playable files.
                old = conn.execute("SELECT id FROM catalog_items WHERE canonical_key=?",
                                   (file_path.removeprefix("nonstd://"),)).fetchone()
                source_item_id = old["id"] if old else 0
            if source_item_id:
                paths.update(r[0] for r in conn.execute(
                    "SELECT file_path FROM catalog_sources WHERE item_id=? AND file_path<>''", (source_item_id,),
                ))
                old = conn.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (source_item_id,)).fetchone()
                if old:
                    paths.add(f"nonstd://{old[0]}")

            old_ids = {source_item_id} if source_item_id and source_item_id != target_item_id else set()
            for fp in sorted(paths):
                if fp.startswith("nonstd://"):
                    continue
                # Respect legacy native paths as well as the provider's slash-normalized paths.
                norm = canonical_source_path(fp)
                sources = conn.execute(
                    "SELECT DISTINCT item_id, file_path, library_key FROM catalog_sources WHERE file_path IN (?,?)",
                    (fp, norm),
                ).fetchall()
                # Automatic repairs must not recreate vanished paths or move a different library's copy.
                if expected_item_id:
                    owners = {(r["item_id"], r["library_key"]) for r in sources if r["item_id"] != target_item_id}
                    if owners != {(expected_item_id, library_key)}:
                        return info
                for row in sources:
                    old_id = row["item_id"]
                    if old_id == target_item_id:
                        continue
                    old_ids.add(old_id)
                    info["relinked_sources"] += conn.execute(
                        "UPDATE OR IGNORE catalog_sources SET item_id=?, updated_at=? WHERE item_id=? AND file_path=?",
                        (target_item_id, now, old_id, row["file_path"]),
                    ).rowcount
                    # An ignored update must never discard the only playable copy.
                    conn.execute(
                        "DELETE FROM catalog_sources WHERE item_id=? AND file_path=? AND EXISTS "
                        "(SELECT 1 FROM catalog_sources WHERE item_id=? AND file_path=?)",
                        (old_id, row["file_path"], target_item_id, row["file_path"]),
                    )
                if not sources and not historical:
                    upsert_catalog_source(
                        conn, item_id=target_item_id, provider="local", library_key=library_key or "local",
                        file_path=fp, external_id=norm, version_tags=parse_media_identity(fp).version_tags,
                    )
                    info["relinked_sources"] += 1

            if source_item_id and source_item_id != target_item_id:
                # Remote streams can have an empty file_path. Scope them strictly by original item.
                info["relinked_sources"] += conn.execute(
                    "UPDATE catalog_sources SET item_id=?, updated_at=? WHERE item_id=? AND file_path=''",
                    (target_item_id, now, source_item_id),
                ).rowcount

            for old_id in sorted(old_ids):
                old = conn.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (old_id,)).fetchone()
                if not old or conn.execute("SELECT 1 FROM catalog_sources WHERE item_id=? LIMIT 1", (old_id,)).fetchone():
                    continue
                old_ck = old[0]
                # Journal before deleting. The same idempotent replay runs at startup after interruption.
                conn.execute(
                    "INSERT OR IGNORE INTO pending_key_migrations(old_key,new_key,created_at) VALUES(?,?,?)",
                    (old_ck, target_ck, now),
                )
                conn.execute("DELETE FROM item_completeness WHERE item_id=?", (old_id,))
                conn.execute("DELETE FROM catalog_fts WHERE rowid=?", (old_id,))
                conn.execute("DELETE FROM catalog_items WHERE id=?", (old_id,))
                info["migrated_from"].append(old_ck)
                info["removed_orphan_items"].append(old_id)
            conn.executemany(
                "UPDATE scrape_triage_inbox SET status='resolved', resolved_canonical_key=?, updated_at=? "
                "WHERE file_path=? AND status NOT IN ('ignored','non_standard')",
                [(target_ck, now, fp) for fp in paths],
            )
        if info["migrated_from"]:
            self.db.replay_key_migrations()
        return info

    def reconcile_resolved_triage(self) -> dict[str, Any]:
        started = time.perf_counter()
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT t.file_path, dest.id, dest.canonical_key, src.canonical_key AS old_ck "
                "FROM scrape_triage_inbox t JOIN catalog_items dest ON dest.canonical_key=t.resolved_canonical_key "
                "JOIN catalog_sources s ON s.file_path=t.file_path AND s.item_id<>dest.id "
                "JOIN catalog_items src ON src.id=s.item_id "
                "WHERE t.status='resolved' AND t.resolved_canonical_key<>'' AND t.file_path<>'' ORDER BY t.id"
            ).fetchall()
        candidates = {}
        for row in rows:
            key = (row["file_path"], row["id"], row["canonical_key"])
            candidates.setdefault(key, set()).add(row["old_ck"])
        pairs, steps = [], []
        removed = 0

        def record_relink(fp: str, target_id: int, ck: str, old_keys: set[str], info: dict[str, Any]) -> None:
            nonlocal removed
            if not info["relinked_sources"] and not info["removed_orphan_items"]:
                return
            count = len(info["removed_orphan_items"])
            removed += count
            pairs.append({"file_path": fp, "from": sorted(old_keys), "to": ck, "item_id": target_id, **info})
            steps.append({"step": "文件重挂", "status": "ok",
                          "detail": f"{', '.join(sorted(old_keys))} → {ck} · {fp} · 清理 {count} 个空壳"})

        for (fp, target_id, ck), old_keys in candidates.items():
            info = self._relink_file_to_item(fp, target_id, ck, historical=True)
            record_relink(fp, target_id, ck, old_keys, info)

        # Reparse stale fingerprints only when a matching catalog entry already exists.
        with self.db.catalog_db() as conn:
            library_types = {}
            for lib in conn.execute("SELECT library_key, name, root_path, config_json FROM libraries"):
                try:
                    config = json.loads(lib["config_json"] or "{}")
                except ValueError:
                    config = {}
                default = str(config.get("default_content_type") or "").strip() if isinstance(config, dict) else ""
                library_types[lib["library_key"]] = (
                    catalog_content_type(default) if default
                    else infer_dir_default_content_type(lib["name"], lib["root_path"])
                )
            stale = conn.execute(
                "SELECT i.id, i.canonical_key, i.classification_reason, s.library_key, s.file_path "
                "FROM catalog_items i JOIN catalog_sources s ON s.item_id=i.id "
                "WHERE (i.canonical_key LIKE 'FP-%' OR i.canonical_key LIKE 'NONSTD-%' OR i.canonical_key LIKE 'NS-%') "
                "AND s.file_path<>'' AND s.file_path NOT LIKE 'nonstd://%' ORDER BY s.id"
            ).fetchall()
            stale_relinks: list[tuple[str, int, str, str, int, str]] = []
            for row in stale:
                lib_ct = library_types.get(row["library_key"])
                # A dirty name can recover a missing library, never override a known non-JAV library.
                if lib_ct is None and row["classification_reason"] != "ambiguous_dirty_name":
                    continue
                if lib_ct and lib_ct not in ("jav", "fc2"):
                    continue
                fp = row["file_path"]
                ident, _ = self.engine.affix.parse_with_learned_rules(fp, conn=conn)
                if ident.is_non_standard or not ident.canonical_key:
                    continue
                dest = conn.execute(
                    "SELECT id FROM catalog_items WHERE canonical_key=? AND id<>?", (ident.canonical_key, row["id"]),
                ).fetchone()
                if dest:
                    stale_relinks.append((
                        fp, int(dest["id"]), ident.canonical_key,
                        str(row["canonical_key"]), int(row["id"]), str(row["library_key"] or ""),
                    ))

        for fp, dest_id, dest_ck, old_ck, old_item_id, lib_key in stale_relinks:
            info = self._relink_file_to_item(
                fp, dest_id, dest_ck, historical=False,
                expected_item_id=old_item_id, library_key=lib_key,
            )
            record_relink(fp, dest_id, dest_ck, {old_ck}, info)

        # Restore remaining unlocked clips using their first source's library.
        reclassified_clips = 0
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            clips = conn.execute(
                "SELECT i.id, i.classification_reason, "
                "(SELECT library_key FROM catalog_sources WHERE item_id=i.id ORDER BY id LIMIT 1) AS library_key "
                "FROM catalog_items i WHERE i.content_type='clip' "
                "AND COALESCE(i.locked_fields_json,'') NOT LIKE '%\"content_type\"%'"
            ).fetchall()
            now = utc_now_iso()
            for row in clips:
                lib_ct = library_types.get(row["library_key"])
                if not lib_ct or lib_ct == "clip":
                    if row["classification_reason"] != "ambiguous_dirty_name":
                        continue
                    lib_ct = "jav"
                reclassified_clips += conn.execute(
                    "UPDATE catalog_items SET content_type=?, classification_reason='reconciled_from_clip', "
                    "updated_at=? WHERE id=?", (lib_ct, now, row["id"]),
                ).rowcount
        if reclassified_clips:
            steps.append({"step": "分类修正", "status": "ok", "detail": f"修正 {reclassified_clips} 个误归为小视频的条目"})
        summary = f"修复 {len(pairs)} 个文件，清理 {removed} 个空壳，修正 {reclassified_clips} 个小视频分类"
        if self.task_logs:
            self.task_logs.record("triage", "reconcile", "历史空壳", "ok", summary,
                                  steps=steps or [{"step": "检查归属", "status": "ok", "detail": "未发现错挂文件"}],
                                  duration_ms=round((time.perf_counter() - started) * 1000))
        return {"ok": True, "repaired_files": len(pairs), "removed_orphans": removed, "pairs": pairs,
                "reclassified_clips": reclassified_clips}


    def _log_scrape_task(
        self, category: str, action: str, number: str, res: dict[str, Any], *,
        file_path: str = "", relink_info: dict[str, Any] | None = None, duration_ms: int = 0,
    ) -> None:
        if not self.task_logs:
            return
        steps = []

        def add(name: str, status: str, detail: str) -> None:
            steps.append({"step": name, "status": status, "detail": detail})

        ck = res.get("canonical_key") or number
        iid = int(res.get("item_id") or 0)
        add("核对番号", "info", f"{ck} · {file_path}" if file_path else ck)
        errors = res.get("source_errors") or (res.get("diagnostics") or {}).get("source_errors") or {}
        labels = {"hit": "命中", "cache_hit": "缓存命中", "miss": "未命中", "circuit_skipped": "冷却中，已跳过",
                  "error": "请求失败", "blocked_tripped": "访问受限，已暂停", "degraded": "访问受限"}
        seen = set()
        for event in res.get("telemetry") or []:
            name = event.get("source_id") or "未知来源"
            seen.add(name)
            state = event.get("status", "")
            level = "ok" if state in ("hit", "cache_hit") else "warn" if state in ("miss", "circuit_skipped") else "error"
            reason = event.get("error") or errors.get(name)
            detail = f"{name} · {labels.get(state, state)} · {event.get('latency_ms', 0)} ms"
            add(name, level, f"{detail} · {reason}" if reason else detail)
        for name in res.get("sources_hit") or []:
            if name not in seen:
                add(name, "ok", f"{name} · 命中")
        for name, reason in errors.items():
            if name not in seen:
                add(name, "error", f"{name} · {reason}")

        meta = res.get("metadata") or {}
        if res.get("ok"):
            title = meta.get("title") or ck
            summary = f"{title} · 命中 {len(res.get('sources_hit') or [])} 个来源"
            add("影片资料", "ok", f"{title} · {'已保存' if iid else '仅预览'}")
            if iid:
                with self.db.catalog_db() as conn:
                    art = conn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE id=?", (iid,)).fetchone()
            else:
                art = None
            for label, key in (("封面", "poster"), ("背景图", "fanart")):
                path = art[key + "_path"] if art else meta.get(key + "_url")
                if path:
                    add(label, "ok", "已关联远程图片" if path.startswith("http") else "已关联本地图片")
                elif iid:
                    add(label, "warn", "未找到图片")
                else:
                    add(label, "info", "预览模式未保存图片")
        else:
            summary = res.get("reason_human") or res.get("error") or "所有数据源均未命中该番号"
            add("刮削异常", "error", summary)
        if relink_info is not None:
            n = relink_info["relinked_sources"]
            old = "、".join(relink_info["migrated_from"])
            removed = relink_info["removed_orphan_items"]
            add("文件重挂", "ok", f"{file_path} → {ck} · 已关联 {n} 条片源" if n else "无需更改文件归属")
            add("空壳清理", "ok", f"{old} → {ck} · 已迁移用户记录，移除 {len(removed)} 个空壳" if removed else "没有空壳需要移除")
            if n:
                summary += f" · 重挂 {n} 条片源"
        status = "ok" if res.get("ok") else "warn" if action == "cluster_offline" else "error"
        self.task_logs.record(category, action, ck, status, summary,
                              steps=steps, item_id=iid, duration_ms=duration_ms or res.get("elapsed_ms", 0))

    def run_scrape_task(
        self, category: str, action: str, number: str, *, source_item_id: int = 0,
        engine: ScraperEngine | None = None, **options: Any,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        fp = options.get("file_path", "")
        res, relink = {}, None
        try:
            res = (engine or self.engine).scrape_number(number, **options)
            correction = (category == "triage" or source_item_id > 0) and res.get("content_type") != "anime"
            if correction and res.get("ok") and res.get("item_id") and options.get("persist", True):
                relink = self._relink_file_to_item(
                    fp, int(res["item_id"]), res.get("canonical_key") or normalize_number(number),
                    source_item_id=source_item_id, library_key=options.get("library_key", ""),
                )
            return res
        except Exception as exc:
            res = {**res, "ok": False, "reason_human": str(exc)}
            raise
        finally:
            try:
                self._log_scrape_task(category, action, number, res, file_path=fp, relink_info=relink,
                                      duration_ms=round((time.perf_counter() - started) * 1000))
            except Exception:
                logging.getLogger(__name__).exception("无法记录本次刮削日志")

    def fix_with_number(
        self,
        triage_id: int,
        manual_number: str,
        *,
        learn_affix: bool = False,
        only_sources: list[str] | None = None,
    ) -> dict[str, Any]:
        """3-second inbox fix: optionally learn site prefix/suffix, re-scrape, persist, and resolve."""
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM scrape_triage_inbox WHERE id = ?", (triage_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"Triage record #{triage_id} not found")

        learned_rules: list[dict[str, Any]] = []
        if learn_affix:
            learned_rules = self.engine.affix.learn_from_correction(row["file_path"], manual_number)

        res = self.run_scrape_task(
            "triage", "triage_fix", manual_number,
            file_path=row["file_path"],
            library_key=row["library_key"],
            use_cache=True,
            persist=True,
            only_sources=only_sources,
        )
        result = {
            "ok": bool(res.get("ok")),
            "triage_id": triage_id,
            "learned_rules": learned_rules,
            "scrape_result": res,
        }
        if not res.get("ok"):
            result["error"] = result["reason_human"] = res.get("reason_human") or res.get("error") or ""
        return result

    def rescrape_item(
        self, item_id: int, manual_number: str = "", *, learn_affix: bool = True, use_cache: bool = False,
    ) -> dict[str, Any]:
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT canonical_key, number, content_type FROM catalog_items WHERE id = ?",
                               (item_id,)).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")
            srcs = conn.execute(
                "SELECT id, library_key, file_path FROM catalog_sources WHERE item_id = ? ORDER BY id", (item_id,),
            ).fetchall()

        old_ck = str(row["canonical_key"] or "")
        first_fp = str(srcs[0]["file_path"] or "") if srcs else ""
        first_lib = str(srcs[0]["library_key"] or "") if srcs else ""
        manual = manual_number.strip()
        if row["content_type"] == "anime":
            service = self.engine.creator_enrichment
            if not service:
                return {"ok": False, "item_id": item_id, "reason_human": "动画资料服务尚未就绪"}
            result = service.enrich_item_non_jav(item_id)
            return {**result, "canonical_key": old_ck, "merged": False,
                    "sources_hit": [result["provider"]] if result.get("provider") else []}
        fallback = "" if old_ck.startswith("NONSTD-") else str(row["number"] or old_ck)
        target_raw = manual or _suggested_number(first_fp, fallback)
        target_num = normalize_number(target_raw)
        from server.db.number_alias import catalog_pairs, sibling
        if target_num and sibling(old_ck) == target_num:
            with self.db.catalog_db() as conn:
                if catalog_pairs(conn, [target_num]).get(target_num) != old_ck:
                    reason = "两种番号写法可能属于不同档案，请先核对影片。未合并或修改资料。"
                    return {"ok": False, "item_id": item_id, "canonical_key": old_ck,
                            "error": reason, "reason_human": reason}
            target_num = old_ck
            learn_affix = False
        if not target_num or target_num.startswith("NONSTD-") or target_raw.upper().startswith("NONSTD-"):
            reason = "未能识别有效番号，请手动输入正确番号"
            self._log_scrape_task("scrape", "detail_rescrape", target_raw or old_ck,
                                  {"ok": False, "item_id": item_id, "error": reason}, file_path=first_fp)
            return {"ok": False, "item_id": item_id, "canonical_key": old_ck, "error": reason, "reason_human": reason}

        if learn_affix and manual and first_fp:
            try:
                self.engine.affix.learn_from_correction(first_fp, target_num)
            except Exception:
                pass  # An optional learned rule must not block the correction.

        res = self.run_scrape_task(
            "scrape", "detail_rescrape", target_num, source_item_id=item_id,
            file_path=first_fp, library_key=first_lib, use_cache=use_cache, persist=True,
        )
        if not res.get("ok"):
            reason = res.get("reason_human") or res.get("error") or "所有数据源均未命中该番号"
            return {
                "ok": False, "item_id": item_id, "canonical_key": old_ck,
                "error": reason, "reason_human": reason, "scrape_result": res,
            }

        new_item_id = int(res.get("item_id") or 0) or item_id
        new_ck = str(res.get("canonical_key") or target_num)
        merged = new_item_id != item_id
        return {
            "ok": True, "item_id": new_item_id, "canonical_key": new_ck, "merged": merged,
            "sources_hit": res.get("sources_hit") or [], "title": str((res.get("metadata") or {}).get("title") or ""),
        }

    def mark_non_standard(self, triage_id: int, custom_title: str = "") -> dict[str, Any]:
        """Cleanly archive an uncoded/private video under non-standard grouping instead of failing."""
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM scrape_triage_inbox WHERE id = ?", (triage_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"Triage record #{triage_id} not found")
            fp = row["file_path"]
            ident = parse_media_identity(fp)
            ck = ident.canonical_key if ident.is_non_standard else f"NONSTD-{ident.canonical_key}"
            title = custom_title.strip() or Path(fp).stem
            item_id = upsert_catalog_item(
                conn,
                canonical_key=ck,
                number=title[:64],
                title=title,
                is_non_standard=True,
            )
            upsert_catalog_source(
                conn,
                item_id=item_id,
                provider="local",
                library_key=row["library_key"] or "private",
                file_path=fp,
                is_online=True,
                version_tags=ident.version_tags,
            )
            now = utc_now_iso()
            conn.execute(
                "UPDATE scrape_triage_inbox SET status='non_standard', resolved_canonical_key=?, updated_at=? WHERE id=?",
                (ck, now, triage_id),
            )
        return {"ok": True, "triage_id": triage_id, "canonical_key": ck, "item_id": item_id, "title": title}

    def ignore(self, triage_id: int) -> dict[str, Any]:
        return self.batch_action([triage_id], "ignore")

    def batch_action(self, ids: list[int], action: str) -> dict[str, Any]:
        """Batch-process triage inbox items (`ignore` | `non_standard` | `retry` | `purge_sidecars`)."""
        from server.providers.local_dir import is_sidecar_video_file, purge_misclassified_sidecar_items

        act = (action or "").strip().lower()
        if act not in ("ignore", "non_standard", "retry", "purge_sidecars"):
            raise ValueError(f"不支持的批量动作：{action}")

        now = utc_now_iso()
        if act == "purge_sidecars":
            purged_inbox = 0
            with self.db.catalog_db() as conn:
                rows = conn.execute(
                    "SELECT t.id,t.file_path,l.root_path FROM scrape_triage_inbox t "
                    "LEFT JOIN libraries l ON l.library_key=t.library_key AND l.provider IN ('local','strm') "
                    "WHERE t.status IN ('red', 'yellow')"
                ).fetchall()
                for r in rows:
                    fp = str(r["file_path"] or "")
                    if fp and is_sidecar_video_file(Path(fp), r["root_path"]):
                        conn.execute(
                            "UPDATE scrape_triage_inbox SET status='ignored', updated_at=? WHERE id=?",
                            (now, int(r["id"])),
                        )
                        purged_inbox += 1
            cat_purge = purge_misclassified_sidecar_items(self.db)
            return {
                "ok": True,
                "action": act,
                "processed": purged_inbox + int(cat_purge["removed_items"]),
                "purged_inbox": purged_inbox,
                "purged_catalog_sources": int(cat_purge["removed_sources"]),
                "purged_catalog_items": int(cat_purge["removed_items"]),
            }

        clean_ids = [int(i) for i in ids if int(i) > 0]
        if not clean_ids:
            return {"ok": True, "action": act, "processed": 0, "succeeded": 0, "failed": 0, "errors": []}

        if act == "ignore":
            with self.db.catalog_db() as conn:
                ph = ",".join("?" * len(clean_ids))
                cur = conn.execute(
                    f"UPDATE scrape_triage_inbox SET status='ignored', updated_at=? WHERE id IN ({ph})",
                    (now, *clean_ids),
                )
                n = cur.rowcount
                conn.execute(
                    f"WITH targets AS (SELECT extracted_number, file_path FROM scrape_triage_inbox WHERE id IN ({ph})), "
                    "keys(k) AS (SELECT upper(extracted_number) FROM targets WHERE extracted_number<>'' "
                    "UNION SELECT upper(file_path) FROM targets WHERE file_path<>'') "
                    "UPDATE scrape_triage_inbox SET status='ignored', updated_at=? "
                    "WHERE status NOT IN ('ignored','non_standard') AND "
                    "(upper(extracted_number) IN keys OR upper(file_path) IN keys)",
                    (*clean_ids, now),
                )
            return {"ok": True, "action": act, "processed": n, "succeeded": n, "failed": 0}

        succeeded = 0
        failed = 0
        errors: list[str] = []
        resolved_keys = []
        for tid in clean_ids:
            try:
                if act == "non_standard":
                    resolved_keys.append(self.mark_non_standard(tid)["canonical_key"])
                    succeeded += 1
                elif act == "retry":
                    with self.db.catalog_db() as conn:
                        row = conn.execute(
                            "SELECT file_path, extracted_number, library_key FROM scrape_triage_inbox WHERE id = ?",
                            (tid,),
                        ).fetchone()
                    if not row:
                        raise FileNotFoundError("收件箱记录不存在")
                    fp = row["file_path"] or ""
                    num = _suggested_number(fp, (row["extracted_number"] or "").strip()) or Path(fp).stem
                    res = self.run_scrape_task(
                        "triage", "triage_batch_retry", num,
                        file_path=fp,
                        library_key=str(row["library_key"] or ""),
                        use_cache=False,
                        persist=True,
                    )
                    if not res.get("ok"):
                        raise RuntimeError(res.get("reason_human") or res.get("error") or "重刮失败")
                    resolved_keys.append(res.get("canonical_key") or num)
                    succeeded += 1
            except Exception as exc:
                failed += 1
                if len(errors) < 5:
                    errors.append(f"#{tid}: {exc}")
        return {
            "ok": True,
            "action": act,
            "processed": len(clean_ids),
            "succeeded": succeeded,
            "failed": failed,
            "errors": errors,
            "resolved_canonical_keys": resolved_keys,
        }

    # ------------------------------------------------------------------
    # Smart Pattern Clustering (Anti-Inbox-Flooding)
    # ------------------------------------------------------------------

    def list_clusters(self) -> dict[str, Any]:
        """Group open triage inbox items by common ad prefix or parent folder for 1-click batch resolution."""
        import re as _re

        items = self.list_items(status="open")
        prefix_groups: dict[str, list[dict[str, Any]]] = {}
        folder_groups: dict[str, list[dict[str, Any]]] = {}

        prefix_re = _re.compile(
            r"^(\[[^\]]{2,32}\]|[a-z0-9.-]+\.(?:com|cc|net|org|tv|me|xyz|vip|top|la|io|co|pw|club|site|pro|cx|sx)[-_@\s]+)",
            _re.I,
        )

        for it in items:
            fp_raw = str(it.get("file_path") or "")
            p = Path(fp_raw) if fp_raw else None
            fname = p.name if p else ""
            if fname:
                m = prefix_re.match(fname)
                if m:
                    pref = m.group(1).strip()
                    prefix_groups.setdefault(pref, []).append(it)
            if p and str(p.parent) not in ("", "."):
                parent_str = str(p.parent).replace("\\", "/")
                folder_groups.setdefault(parent_str, []).append(it)

        clusters: list[dict[str, Any]] = []
        for pref, members in sorted(prefix_groups.items(), key=lambda kv: -len(kv[1])):
            if len(members) >= 2:
                clusters.append({
                    "cluster_type": "prefix",
                    "cluster_key": pref,
                    "title": f"疑似广告前缀「{pref}」",
                    "count": len(members),
                    "triage_ids": [int(x["id"]) for x in members],
                    "sample_files": [Path(str(x["file_path"])).name for x in members[:4]],
                    "recommended_action": "learn_prefix_and_rescrape",
                    "recommended_label": "记住此广告前缀并批量重刮",
                })

        for folder, members in sorted(folder_groups.items(), key=lambda kv: -len(kv[1])):
            if len(members) >= 2:
                short_name = Path(folder).name or folder
                clusters.append({
                    "cluster_type": "folder",
                    "cluster_key": folder,
                    "library_key": str(members[0].get("library_key") or ""),
                    "title": f"同目录「{short_name}」",
                    "count": len(members),
                    "triage_ids": [int(x["id"]) for x in members],
                    "sample_files": [Path(str(x["file_path"])).name for x in members[:4]],
                    "recommended_action": "reclassify",
                    "recommended_label": "整批归类为里番/小视频/国产并移出收件箱",
                })

        return {"ok": True, "open_total": len(items), "clusters": clusters}

    def resolve_cluster(
        self,
        *,
        cluster_type: str,
        cluster_key: str,
        action: str,
        content_type: str = "",
        set_dir_default: bool = False,
        triage_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Execute a 1-click clustered batch resolution (`reclassify` | `learn_prefix_and_rescrape` | `ignore`)."""
        from server.media.classifier import build_non_standard_canonical_key, normalize_content_type

        act = (action or "").strip().lower()
        if act not in ("reclassify", "learn_prefix_and_rescrape", "ignore"):
            raise ValueError(f"不支持的聚类动作：{action}")

        # Resolve target triage items
        open_items = self.list_items(status="open")
        id_set = {int(i) for i in (triage_ids or []) if int(i) > 0}
        targets: list[dict[str, Any]] = []
        for it in open_items:
            if id_set:
                if int(it["id"]) in id_set:
                    targets.append(it)
            elif cluster_type == "prefix":
                fname = Path(str(it.get("file_path") or "")).name
                if fname.lower().startswith(cluster_key.lower()):
                    targets.append(it)
            elif cluster_type == "folder":
                parent_str = str(Path(str(it.get("file_path") or "")).parent).replace("\\", "/")
                if parent_str == cluster_key.replace("\\", "/"):
                    targets.append(it)

        if not targets:
            return {"ok": True, "processed": 0, "succeeded": 0, "failed": 0, "action": act}

        if act == "ignore":
            return self.batch_action([int(t["id"]) for t in targets], "ignore")

        if act == "learn_prefix_and_rescrape":
            # Add learned prefix rule and re-parse + re-scrape each file in cluster
            learned_rule: dict[str, Any] | None = None
            try:
                learned_rule = self.engine.affix.add_rule(
                    cluster_key,
                    "prefix",
                    Path(str(targets[0].get("file_path") or "")).name,
                )
            except Exception:
                pass
            succeeded = 0
            failed = 0
            resolved_keys: list[str] = []
            for t in targets:
                fp = str(t.get("file_path") or "")
                lkey = str(t.get("library_key") or "")
                ident, _hits = self.engine.affix.parse_with_learned_rules(fp)
                if not ident.is_non_standard and ident.number:
                    res = self.run_scrape_task(
                        "triage", "cluster_rescrape", ident.number,
                        file_path=fp,
                        library_key=lkey,
                        use_cache=True,
                        persist=True,
                    )
                    if res.get("ok"):
                        succeeded += 1
                        resolved_keys.append(res.get("canonical_key") or ident.canonical_key)
                        continue
                    # Even if offline/unscraped, record cleaned canonical identity so user isn't stuck
                    with self.db.catalog_db() as conn:
                        iid = upsert_catalog_item(
                            conn,
                            canonical_key=ident.canonical_key,
                            number=ident.number,
                            title=Path(fp).stem,
                            content_type="jav",
                            is_non_standard=False,
                            tier0_status="pending_scrape",
                        )
                    info = self._relink_file_to_item(fp, iid, ident.canonical_key, library_key=lkey)
                    if self.task_logs:
                        self._log_scrape_task(
                            "triage", "cluster_offline", ident.number,
                            {"item_id": iid, "canonical_key": ident.canonical_key, "ok": False,
                             "reason_human": "暂未刮到资料，已按清洗后的番号归档，等待补刮"},
                            file_path=fp, relink_info=info,
                        )
                    succeeded += 1
                    resolved_keys.append(ident.canonical_key)
                else:
                    failed += 1
            return {
                "ok": True,
                "action": act,
                "learned_rule": learned_rule,
                "processed": len(targets),
                "succeeded": succeeded,
                "failed": failed,
                "resolved_canonical_keys": resolved_keys,
            }

        # act == "reclassify"
        norm_ct = normalize_content_type(content_type)
        if not norm_ct:
            raise ValueError("reclassify 必须指定合法的 content_type（如 anime/cn/western/comic_3d/clip/jav/fc2）")

        now = utc_now_iso()
        succeeded = 0
        resolved_keys = []
        lib_keys_seen: set[str] = set()
        with self.db.catalog_db() as conn:
            for t in targets:
                fp = str(t.get("file_path") or "")
                lkey = str(t.get("library_key") or "")
                if lkey:
                    lib_keys_seen.add(lkey)
                norm_p = canonical_source_path(fp)
                # Find existing item bound to this file_path, or create cleanly
                srow = conn.execute(
                    "SELECT cs.item_id, ci.canonical_key, ci.locked_fields_json "
                    "FROM catalog_sources cs JOIN catalog_items ci ON ci.id = cs.item_id "
                    "WHERE cs.file_path = ? OR cs.external_id = ? LIMIT 1",
                    (norm_p, norm_p),
                ).fetchone()
                if srow:
                    iid = int(srow["item_id"])
                    ck = str(srow["canonical_key"])
                    locked = set(json.loads(srow["locked_fields_json"] or "[]"))
                    locked.add("content_type")
                    conn.execute(
                        "UPDATE catalog_items SET content_type = ?, locked_fields_json = ?, "
                        "classification_confidence = 'high', classification_reason = 'triage_cluster_reclassify', "
                        "updated_at = ? WHERE id = ?",
                        (norm_ct, json.dumps(sorted(locked)), now, iid),
                    )
                    conn.execute(
                        "INSERT INTO item_completeness(item_id, tier0_status, updated_at) VALUES(?, 'complete', ?) "
                        "ON CONFLICT(item_id) DO UPDATE SET tier0_status='complete', updated_at=excluded.updated_at",
                        (iid, now),
                    )
                else:
                    p_obj = Path(fp)
                    ck = build_non_standard_canonical_key(
                        filename=p_obj.name,
                        parent_dir=str(p_obj.parent),
                        content_type=norm_ct,
                    )
                    title = p_obj.stem or ck
                    iid = upsert_catalog_item(
                        conn,
                        canonical_key=ck,
                        number=title[:64],
                        title=title,
                        content_type=norm_ct,
                        is_non_standard=True,
                        tier0_status="complete",
                        classification_confidence="high",
                        classification_reason="triage_cluster_reclassify",
                    )
                    conn.execute(
                        "UPDATE catalog_items SET locked_fields_json = ? WHERE id = ?",
                        (json.dumps(["content_type"]), iid),
                    )
                    upsert_catalog_source(
                        conn,
                        item_id=iid,
                        provider="local",
                        library_key=lkey or "private",
                        file_path=norm_p,
                        external_id=norm_p,
                        is_online=True,
                    )
                conn.execute(
                    "UPDATE scrape_triage_inbox SET status='non_standard', resolved_canonical_key=?, updated_at=? WHERE id=?",
                    (ck, now, int(t["id"])),
                )
                resolved_keys.append(ck)
                succeeded += 1

            # Optionally save directory default content_type on the library for future auto-classification
            if set_dir_default and lib_keys_seen:
                for lk in lib_keys_seen:
                    lrow = conn.execute("SELECT config_json FROM libraries WHERE library_key = ?", (lk,)).fetchone()
                    if lrow:
                        cfg = json.loads(lrow["config_json"] or "{}")
                        cfg["default_content_type"] = norm_ct
                        conn.execute(
                            "UPDATE libraries SET config_json = ?, updated_at = ? WHERE library_key = ?",
                            (json.dumps(cfg, ensure_ascii=False), now, lk),
                        )

        return {
            "ok": True,
            "action": act,
            "content_type": norm_ct,
            "set_dir_default": bool(set_dir_default),
            "processed": len(targets),
            "succeeded": succeeded,
            "failed": 0,
            "resolved_canonical_keys": resolved_keys,
        }
