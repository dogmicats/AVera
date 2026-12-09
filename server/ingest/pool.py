"""Multi-Source Subscription Pool, Permanent Tombstone Ledger & Swipe Triage Deck (DESIGN_CARETAKER_ECOSYSTEM.md §2).

Invariants:
  - Strictly physically separated from `catalog_items` (NEVER pollutes library counts, stats, or Shorts).
  - Multi-number auto-splitting: 1 post mentioning 8 numbers splits into 8 clean candidates with context notes.
  - Real-time 4-state reconciliation against live inventory: new | upgrade_available | owned_sufficient | tombstoned.
  - Auto-fulfillment: when a wanted/upgrade film enters `catalog_items`, transitions to `fulfilled` and inherits `ingest_note`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from server.db.canonical import normalize_number
from server.db.connection import DatabaseManager, utc_now_iso
from server.scraper.quality import quality_score_of

_MULTI_NUM_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?<![A-Za-z0-9])FC2[-_\s]*(?:PPV[-_\s]*)?\d{5,8}(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])HEYZO[-_\s]*\d{3,5}(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])\d{6}[-_]\d{2,3}(?!\d)"),
    re.compile(r"(?<![A-Za-z0-9])(?:\d{3}[A-Za-z]{3,5}|[A-Za-z]{2,6})[-_]\d{2,5}(?!\d)", re.I),
]

POOL_CHANNELS = ("actor_radar", "userscript_import", "rss_forum", "quality_upgrade", "manual_mcp")


def extract_all_numbers(text: str) -> list[str]:
    """Extract all distinct canonical movie numbers in text appearance order from a multi-movie post."""
    if not text:
        return []
    hits: list[tuple[int, str]] = []
    for pat in _MULTI_NUM_PATTERNS:
        for m in pat.finditer(text):
            ck = normalize_number(m.group(0))
            if ck and len(ck) >= 4:
                hits.append((m.start(), ck))
    hits.sort(key=lambda pair: pair[0])
    found: list[str] = []
    for _, ck in hits:
        if ck not in found:
            found.append(ck)
    return found


class SubscriptionPoolService:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def _inventory_snapshot(self) -> dict[str, dict[str, Any]]:
        """Map canonical_key -> best owned quality score & label from catalog.db."""
        snap: dict[str, dict[str, Any]] = {}
        with self.db.catalog_db() as cconn:
            items = {
                int(r["id"]): r["canonical_key"]
                for r in cconn.execute("SELECT id, canonical_key FROM catalog_items").fetchall()
            }
            for s in cconn.execute(
                "SELECT item_id, version_tags_json, file_size, has_external_sub, is_online FROM catalog_sources"
            ).fetchall():
                ck = items.get(int(s["item_id"]))
                if not ck:
                    continue
                vtags = json.loads(s["version_tags_json"] or "[]")
                sc, lbl = quality_score_of(vtags, int(s["file_size"] or 0), bool(s["has_external_sub"]))
                cur = snap.get(ck)
                if cur is None or sc > cur["score"]:
                    snap[ck] = {"score": sc, "label": lbl, "is_online": bool(s["is_online"])}
            # Include catalog items that have metadata only
            for ck in items.values():
                snap.setdefault(ck, {"score": 0, "label": "已建档（无本地文件）", "is_online": False})
        return snap

    def _classify_vs_inventory(
        self,
        canonical_key: str,
        incoming_tags: list[str],
        incoming_size: int,
        inv: dict[str, dict[str, Any]],
        tombstones: set[str],
    ) -> tuple[str, dict[str, Any]]:
        if canonical_key in tombstones:
            return "tombstoned", {}
        owned = inv.get(canonical_key)
        if not owned:
            return "new", {}
        inc_score, inc_label = quality_score_of(incoming_tags, incoming_size)
        if inc_score > owned["score"] + 50:
            return "upgrade_available", {
                "current_label": owned["label"],
                "current_score": owned["score"],
                "incoming_label": inc_label,
                "incoming_score": inc_score,
            }
        return "owned_sufficient", {"current_label": owned["label"]}

    def ingest_items(
        self,
        entries: list[dict[str, Any]],
        *,
        source_channel: str = "manual_mcp",
        blocked_keywords: list[str] | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Ingest one or many candidates with multi-number splitting, keyword filtering, tombstone & inventory check."""
        channel = source_channel if source_channel in POOL_CHANNELS else "manual_mcp"
        blocks = [b.strip().lower() for b in (blocked_keywords or []) if b.strip()]
        inv = self._inventory_snapshot()
        with self.db.user_db() as uconn:
            tombstones = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger").fetchall()}

        inserted = 0
        upgrades = 0
        skipped_owned = 0
        skipped_tombstone = 0
        skipped_filtered = 0
        results: list[dict[str, Any]] = []
        now = utc_now_iso()

        with self.db.user_db() as uconn:
            for entry in entries:
                title = str(entry.get("title") or "").strip()
                body = str(entry.get("body") or "").strip()
                note_txt = str(entry.get("ingest_note") or "").strip() or body
                combined_low = f"{title} {body} {note_txt}".lower()
                # Title + body joint keyword blocklist
                if any(b in combined_low for b in blocks):
                    skipped_filtered += 1
                    continue

                raw_num = str(entry.get("number") or entry.get("canonical_key") or "").strip()
                numbers = [normalize_number(raw_num)] if raw_num else extract_all_numbers(f"{title} {body}")
                numbers = [n for n in numbers if n]
                if not numbers:
                    continue

                inc_tags = list(entry.get("version_tags") or [])
                inc_size = int(entry.get("file_size") or 0)
                meta_extra = {
                    "poster_url": str(entry.get("poster_url") or ""),
                    "score": float(entry.get("score") or 0),
                    "version_tags": inc_tags,
                    "file_size": inc_size,
                    "links": list(entry.get("links") or []),
                }

                for ck in numbers:
                    inv_state, cmp_info = self._classify_vs_inventory(ck, inc_tags, inc_size, inv, tombstones)
                    if inv_state == "tombstoned":
                        skipped_tombstone += 1
                        results.append({"canonical_key": ck, "status": "tombstoned"})
                        continue
                    if inv_state == "owned_sufficient":
                        skipped_owned += 1
                        results.append({"canonical_key": ck, "status": "owned_sufficient"})
                        continue

                    pool_state = "upgrade_available" if inv_state == "upgrade_available" else str(entry.get("state") or "new")
                    if pool_state == "upgrade_available":
                        upgrades += 1
                    else:
                        inserted += 1

                    payload = {**meta_extra, "title": title or ck, "compare": cmp_info}
                    uconn.execute(
                        "INSERT INTO subscription_pool_items("
                        "user_id, canonical_key, channel, decision, ingest_note, meta_json, created_at, updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(user_id, canonical_key, channel) DO UPDATE SET "
                        "decision=CASE WHEN subscription_pool_items.decision IN ('wanted','fulfilled') THEN subscription_pool_items.decision ELSE excluded.decision END, "
                        "ingest_note=CASE WHEN excluded.ingest_note != '' THEN excluded.ingest_note ELSE subscription_pool_items.ingest_note END, "
                        "meta_json=excluded.meta_json, updated_at=excluded.updated_at",
                        (
                            user_id,
                            ck,
                            channel,
                            pool_state,
                            note_txt[:400],
                            json.dumps(payload, ensure_ascii=False),
                            now,
                            now,
                        ),
                    )
                    results.append({"canonical_key": ck, "status": pool_state, "compare": cmp_info})

        return {
            "ok": True,
            "source_channel": channel,
            "inserted_new": inserted,
            "upgrade_available": upgrades,
            "skipped_owned": skipped_owned,
            "skipped_tombstone": skipped_tombstone,
            "skipped_filtered": skipped_filtered,
            "results": results,
        }

    def list_pool(
        self,
        *,
        source_channel: str = "",
        state: str = "",
        limit: int = 80,
        user_id: int = 1,
    ) -> dict[str, Any]:
        self.reconcile_fulfilled(user_id=user_id)
        where = ["user_id = ?"]
        params: list[Any] = [user_id]
        if source_channel:
            where.append("channel = ?")
            params.append(source_channel)
        if state:
            where.append("decision = ?")
            params.append(state)
        else:
            where.append("decision NOT IN ('tombstoned', 'owned_sufficient')")

        with self.db.user_db() as uconn:
            rows = uconn.execute(
                f"SELECT * FROM subscription_pool_items WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            counts = {
                r["decision"]: int(r["n"])
                for r in uconn.execute(
                    "SELECT decision, COUNT(*) AS n FROM subscription_pool_items WHERE user_id = ? GROUP BY decision",
                    (user_id,),
                ).fetchall()
            }
        items = []
        for r in rows:
            d = dict(r)
            meta = json.loads(d.pop("meta_json", "{}") or "{}")
            d["source_channel"] = d.get("channel", "")
            d["state"] = d.get("decision", "new")
            d["title"] = str(meta.get("title") or d["canonical_key"])
            d["payload"] = meta
            items.append(d)
        return {"ok": True, "items": items, "total": len(items), "counts_by_state": counts, "counts": counts}

    def decide(
        self,
        item_id: int,
        decision: str,
        *,
        reason: str = "user_skipped",
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Swipe Triage decision: Y ('want') | N ('tombstone') | S ('defer')."""
        if decision not in ("want", "tombstone", "defer"):
            raise ValueError("decision 仅支持 want / tombstone / defer")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT * FROM subscription_pool_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            ).fetchone()
            if not row:
                raise FileNotFoundError(f"订阅池条目 #{item_id} 不存在")
            ck = row["canonical_key"]
            if decision == "want":
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='wanted', updated_at=? WHERE id=?",
                    (now, item_id),
                )
            elif decision == "defer":
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='deferred', updated_at=? WHERE id=?",
                    (now, item_id),
                )
            else:
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='tombstoned', updated_at=? WHERE id=?",
                    (now, item_id),
                )
                uconn.execute(
                    "INSERT INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET reason=excluded.reason, created_at=excluded.created_at",
                    (user_id, ck, reason, row["channel"], now),
                )
        return {"ok": True, "id": item_id, "canonical_key": ck, "decision": decision}

    def list_tombstones(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, reason, source AS source_channel, created_at FROM tombstone_ledger ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def restore_tombstone(self, canonical_key: str) -> dict[str, Any]:
        ck = normalize_number(canonical_key) or canonical_key
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM tombstone_ledger WHERE canonical_key = ?", (ck,))
            uconn.execute(
                "UPDATE subscription_pool_items SET decision='new', updated_at=? WHERE canonical_key=? AND decision='tombstoned'",
                (utc_now_iso(), ck),
            )
        return {"ok": True, "canonical_key": ck, "restored": True}

    def reconcile_fulfilled(self, *, user_id: int = 1) -> int:
        """Auto-promote wanted/new items into `fulfilled` when they land in catalog_items and inherit ingest_note!"""
        inv = self._inventory_snapshot()
        now = utc_now_iso()
        promoted = 0
        notes_to_inherit: list[tuple[str, str]] = []

        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, canonical_key, decision, ingest_note, meta_json FROM subscription_pool_items "
                "WHERE user_id = ? AND decision IN ('new', 'pending', 'wanted', 'upgrade_available', 'deferred')",
                (user_id,),
            ).fetchall()
            for r in rows:
                ck = r["canonical_key"]
                owned = inv.get(ck)
                if not owned:
                    continue
                payload = json.loads(r["meta_json"] or "{}")
                inc_score, _ = quality_score_of(list(payload.get("version_tags") or []), int(payload.get("file_size") or 0))
                if r["decision"] == "upgrade_available" and owned["score"] < inc_score:
                    continue
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='fulfilled', updated_at=? WHERE id=?",
                    (now, r["id"]),
                )
                promoted += 1
                if str(r["ingest_note"] or "").strip():
                    notes_to_inherit.append((ck, str(r["ingest_note"]).strip()))

        if notes_to_inherit:
            with self.db.catalog_db() as cconn:
                for ck, note in notes_to_inherit:
                    exists = cconn.execute(
                        "SELECT 1 FROM catalog_comments WHERE canonical_key=? AND source='subscription_pool' AND body=?",
                        (ck, note),
                    ).fetchone()
                    if not exists:
                        cconn.execute(
                            "INSERT INTO catalog_comments(canonical_key, source, body, created_at, updated_at) "
                            "VALUES(?, 'subscription_pool', ?, ?, ?)",
                            (ck, note, now, now),
                        )
        return promoted
