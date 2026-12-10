"""Scrape Triage Inbox with Actionable Fix Quadruple and 3-second manual fix (DESIGN_DATA_SCRAPER.md §7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.scraper.engine import ScraperEngine, sanitize_diagnostics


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
        return {
            "ok": bool(res.get("ok")),
            "triage_id": triage_id,
            "learned_rules": learned_rules,
            "scrape_result": res,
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
            return {"ok": True, "action": act, "processed": 0, "succeeded": 0, "failed": 0}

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
        for tid in clean_ids:
            try:
                if act == "non_standard":
                    self.mark_non_standard(tid)
                    succeeded += 1
                elif act == "retry":
                    with self.db.catalog_db() as conn:
                        row = conn.execute("SELECT file_path, guessed_number, library_key FROM scrape_triage_inbox WHERE id = ?", (tid,)).fetchone()
                    if not row:
                        failed += 1
                        continue
                    num = str(row["guessed_number"] or "").strip() or Path(str(row["file_path"] or "")).stem
                    res = self.engine.scrape_number(
                        num,
                        file_path=str(row["file_path"] or ""),
                        library_key=str(row["library_key"] or ""),
                        use_cache=False,
                        persist=True,
                    )
                    if res.get("ok"):
                        succeeded += 1
                    else:
                        failed += 1
            except Exception:
                failed += 1
        return {
            "ok": True,
            "action": act,
            "processed": len(clean_ids),
            "succeeded": succeeded,
            "failed": failed,
        }
