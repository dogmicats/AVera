"""Scrape Triage Inbox with Actionable Fix Quadruple and 3-second manual fix (DESIGN_DATA_SCRAPER.md §7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.db.canonical import normalize_number, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.scraper.engine import ScraperEngine, sanitize_diagnostics


def _suggested_number(fp: str, stored: str) -> str:
    if fp:
        ident = parse_media_identity(fp)
        if not ident.is_non_standard and ident.number:
            return ident.number
    return stored


class TriageInboxService:
    def __init__(self, db: DatabaseManager, engine: ScraperEngine) -> None:
        self.db = db
        self.engine = engine

    def list_items(self, status: str = "open") -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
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

        res = self.engine.scrape_number(
            manual_number,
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
            row = conn.execute("SELECT canonical_key, number FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")
            srcs = conn.execute(
                "SELECT id, library_key, file_path FROM catalog_sources WHERE item_id = ? ORDER BY id", (item_id,),
            ).fetchall()

        old_ck = str(row["canonical_key"] or "")
        first_fp = str(srcs[0]["file_path"] or "") if srcs else ""
        first_lib = str(srcs[0]["library_key"] or "") if srcs else ""
        manual = manual_number.strip()
        fallback = "" if old_ck.startswith("NONSTD-") else str(row["number"] or old_ck)
        target_raw = manual or _suggested_number(first_fp, fallback)
        target_num = normalize_number(target_raw)
        if not target_num or target_num.startswith("NONSTD-") or target_raw.upper().startswith("NONSTD-"):
            reason = "未能识别有效番号，请手动输入正确番号"
            return {"ok": False, "item_id": item_id, "canonical_key": old_ck, "error": reason, "reason_human": reason}

        if learn_affix and manual and first_fp:
            try:
                self.engine.affix.learn_from_correction(first_fp, target_num)
            except Exception:
                pass  # An optional learned rule must not block the correction.

        res = self.engine.scrape_number(
            target_num, file_path=first_fp, library_key=first_lib, use_cache=use_cache, persist=True,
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
        now = utc_now_iso()
        paths = [s["file_path"] for s in srcs if s["file_path"]]
        paths.append(f"nonstd://{old_ck}")
        with self.db.catalog_db() as conn:
            if merged:
                conn.execute(
                    "UPDATE OR IGNORE catalog_sources SET item_id = ?, updated_at = ? WHERE item_id = ?",
                    (new_item_id, now, item_id),
                )
                conn.execute("DELETE FROM catalog_sources WHERE item_id = ?", (item_id,))
                if not conn.execute("SELECT 1 FROM catalog_sources WHERE item_id = ? LIMIT 1", (item_id,)).fetchone():
                    conn.execute("DELETE FROM item_completeness WHERE item_id = ?", (item_id,))
                    conn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (item_id,))
                    conn.execute("DELETE FROM catalog_items WHERE id = ?", (item_id,))
            conn.execute(
                "UPDATE scrape_triage_inbox SET status='resolved', resolved_canonical_key=?, updated_at=? "
                f"WHERE file_path IN ({','.join('?' for _ in paths)})",
                (new_ck, now, *paths),
            )
            if old_ck and new_ck != old_ck:
                # Keep the change replayable if the separate user DB is temporarily unavailable.
                conn.execute(
                    "INSERT OR IGNORE INTO pending_key_migrations(old_key, new_key, created_at) VALUES(?,?,?)",
                    (old_ck, new_ck, now),
                )

        if old_ck and new_ck != old_ck:
            self._move_user_records(old_ck, new_ck)
            with self.db.catalog_db() as conn:
                conn.execute("DELETE FROM pending_key_migrations WHERE old_key=? AND new_key=?", (old_ck, new_ck))
        return {
            "ok": True, "item_id": new_item_id, "canonical_key": new_ck, "merged": merged,
            "sources_hit": res.get("sources_hit") or [], "title": str((res.get("metadata") or {}).get("title") or ""),
        }

    def _move_user_records(self, old_ck: str, new_ck: str) -> None:
        # Current and legacy table names. On a duplicate, keep the destination user's entry.
        tables = (
            "favorites", "watch_later", "history", "user_ratings", "comments", "user_comments",
            "annotations", "collection_items", "highlights", "frame_picks", "highlight_scores",
            "subtitles", "subtitle_choice", "subtitle_item", "subtitle_owned", "subtitle_version",
            "chapters", "media_chapters", "stories", "story_scripts", "meta_override",
        )
        with self.db.user_db() as conn:
            for table in tables:
                if not any(col["name"] == "canonical_key" for col in conn.execute(f"PRAGMA table_info({table})")):
                    continue
                conn.execute(f"UPDATE OR IGNORE {table} SET canonical_key = ? WHERE canonical_key = ?", (new_ck, old_ck))
                conn.execute(f"DELETE FROM {table} WHERE canonical_key = ?", (old_ck,))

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
                    "SELECT id, file_path FROM scrape_triage_inbox WHERE status IN ('red', 'yellow')"
                ).fetchall()
                for r in rows:
                    fp = str(r["file_path"] or "")
                    if fp and is_sidecar_video_file(Path(fp)):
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
            return {"ok": True, "action": act, "processed": n, "succeeded": n, "failed": 0}

        succeeded = 0
        failed = 0
        errors: list[str] = []
        for tid in clean_ids:
            try:
                if act == "non_standard":
                    self.mark_non_standard(tid)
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
                    res = self.engine.scrape_number(
                        num,
                        file_path=fp,
                        library_key=str(row["library_key"] or ""),
                        use_cache=False,
                        persist=True,
                    )
                    if not res.get("ok"):
                        raise RuntimeError(res.get("reason_human") or res.get("error") or "重刮失败")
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
        from server.providers.base import canonical_source_path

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
            now = utc_now_iso()
            for t in targets:
                fp = str(t.get("file_path") or "")
                lkey = str(t.get("library_key") or "")
                ident, _hits = self.engine.affix.parse_with_learned_rules(fp)
                if not ident.is_non_standard and ident.number:
                    res = self.engine.scrape_number(
                        ident.number,
                        file_path=fp,
                        library_key=lkey,
                        use_cache=True,
                        persist=True,
                    )
                    if res.get("ok"):
                        succeeded += 1
                        resolved_keys.append(ident.canonical_key)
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
                        norm_p = canonical_source_path(fp)
                        upsert_catalog_source(
                            conn,
                            item_id=iid,
                            provider="local",
                            library_key=lkey or "local",
                            file_path=norm_p,
                            external_id=norm_p,
                            is_online=True,
                            version_tags=ident.version_tags,
                        )
                        conn.execute(
                            "UPDATE scrape_triage_inbox SET status='resolved', resolved_canonical_key=?, updated_at=? WHERE id=?",
                            (ident.canonical_key, now, int(t["id"])),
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
