"""Private collection of source hints, and receipts for the user's explicit handoff."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Callable

from server.db.connection import utc_now_iso
from server.downloads.queue import finish_bridge, reserve_bridge, resource_identity
from server.ingest.sniffer import parse_resource_links


def _safe_label(text: str) -> str:
    text = " ".join(text.split())
    if re.search(r"(?i)(?:[a-z]+://|magnet:|[?&](?:key|token|auth|sign)\s*=|cookie\s*:)", text):
        return ""
    return text[:240]


def dedup_links(links: list[str]) -> list[str]:
    seen = {}
    for link in links:
        if isinstance(link, str) and link.strip():
            seen.setdefault(resource_identity(link) or link, link)
    return list(seen.values())


_ORIGIN_NAMES = {"creator": "创作者", "companion": "浏览器伴侣", "drama": "热门短剧"}


def clue_label(origin: str) -> str:
    return _ORIGIN_NAMES[origin]


def keep_creator_clue(pool, user_id: int, title: str, uri: str, *, origin: str = "creator") -> dict:
    from server.ingest.pool import extract_all_numbers

    link = uri.strip()
    identity = resource_identity(link)
    parsed = parse_resource_links(link, "")
    if not identity or len(parsed) != 1 or resource_identity(parsed[0]["uri"]) != identity:
        raise ValueError("这条线索缺少可核对的文件标识，请使用原有的复制入口。")
    title = _safe_label(title) or _safe_label(parsed[0]["title"]) or "创作者作品"
    # Episode numbers such as EP-01 never identify a library film.
    numbers = [] if origin == "drama" else extract_all_numbers(title + " " + parsed[0]["title"])
    # A compilation or untitled post is a personal lead only. Do not invent a
    # catalog match from a creator's name, an approximate title or a date.
    key = numbers[0] if len(numbers) == 1 else "CR-" + hashlib.sha256(identity.encode()).hexdigest()[:24].upper()
    result = pool.ingest_items(
        [{"canonical_key": key, "title": title, "state": "wanted", "links": [link]}],
        user_id=user_id, source_channel="manual_mcp", clue_origin=origin,
    )
    if not result["results"]:
        raise ValueError("此条目未加入。请检查订阅池的手动录入开关和过滤条件。")
    receipt = result["results"][0]
    if receipt["status"] == "tombstoned":
        return {"state": "ignored", "message": "已忽略这部作品，可在订阅池的已忽略列表恢复。"}
    if receipt["status"] == "deferred":
        return {"state": "deferred", "message": "这部作品已延后，保留原来的安排。"}
    if receipt["status"] in ("owned_sufficient", "fulfilled"):
        return {"state": "owned", "message": "片库里已有这部作品，可从原作品查看片源。"}
    if receipt.get("linked"):
        return {"state": "shared", "message": "线索已合在原条目中，已有安排和备注都保留。"}
    return {"state": "wanted", "message": "已保留在订阅池，可稍后选择处理方式。"}


def add_clue(conn, user_id: int, key: str, origin: str, links: list[str], note: str, now: str,
             *, can_add: bool) -> dict | None:
    """Converge only explicit companion / creator hints; preserve distinct channel subscriptions."""
    if origin not in _ORIGIN_NAMES:
        return None
    row = conn.execute(
        "SELECT id,meta_json,decision,ingest_note FROM subscription_pool_items "
        "WHERE user_id=? AND canonical_key=? AND (channel='userscript_import' OR "
        "(channel='manual_mcp' AND json_extract(meta_json,'$.creator_clue')=1)) "
        "ORDER BY decision='wanted' DESC,id LIMIT 1", (user_id, key),
    ).fetchone()
    if not row and links:
        # A kept episode may already have a named subscription from a creator
        # or the companion. Merge only when the actual file identity agrees.
        ids = {resource_identity(link) for link in links}
        ids.discard("")
        if len(ids) == 1 and (origin == "drama" or len(links) == 1):
            for candidate in conn.execute(
                "SELECT id,meta_json,decision,ingest_note,canonical_key FROM subscription_pool_items "
                "WHERE user_id=? AND (channel='userscript_import' OR "
                "(channel='manual_mcp' AND json_extract(meta_json,'$.creator_clue')=1)) "
                "AND (? OR json_extract(meta_json,'$.drama_clue')=1) "
                "ORDER BY decision='wanted' DESC,id", (user_id, origin == "drama"),
            ):
                old = json.loads(candidate["meta_json"]).get("links", [])
                if any(isinstance(link, str) and resource_identity(link) in ids for link in old):
                    row, key = candidate, candidate["canonical_key"]
                    break
    if not row:
        return None
    state = row["decision"]
    if state in ("tombstoned", "deferred"):
        return {"status": state, "canonical_key": key}
    meta = json.loads(row["meta_json"])
    updated = dict(meta)
    notes = list(dict.fromkeys([row["ingest_note"], *meta.get("clue_notes", []), note]))
    notes = [s for s in notes if s][:12]
    updated["clue_notes"] = notes
    updated["origins"] = list(dict.fromkeys([*meta.get("origins", ["浏览器伴侣"]), clue_label(origin)]))
    if origin == "drama":
        updated["drama_clue"] = True
    updated["links"] = dedup_links([*meta.get("links", []), *links])[:48]
    if can_add and state in ("new", "pending"):
        state = "wanted"
    if updated != meta or state != row["decision"]:
        conn.execute(
            "UPDATE subscription_pool_items SET meta_json=?,decision=?,ingest_note=?,updated_at=? "
            "WHERE user_id=? AND id=?",
            (json.dumps(updated, ensure_ascii=False), state, row["ingest_note"] or note, now, user_id, row["id"]),
        )
    return {"status": state, "linked": True, "canonical_key": key,
            "links_added": updated["links"] != meta.get("links", []),
            "marked_wanted": state == "wanted" and row["decision"] != "wanted"}


def public_notes(meta: dict, note: str) -> list[str]:
    notes = [_safe_label(s) for s in [note, *meta.get("clue_notes", [])] if isinstance(s, str)]
    return list(dict.fromkeys(s for s in notes if s))


REPORT = {
    "failed": "工具没有接收，想看和线索已保留。",
    "unknown": "还没有可靠回执，请先在工具中核对，再决定是否重新交付。",
    "sent": "工具已接收，正在等文件入库。",
    "sending": "正在交给工具。",
}


def delivery_info(state: str, decision: str) -> dict | None:
    if not state or decision != "wanted":
        return None
    return {"state": state, "message": REPORT[state], "can_retry": state == "failed"}


def chosen_resource(conn, user_id: int, key: str, meta: dict, *, uri: str = "", prior: str = "",
                    include_history: bool = True) -> tuple[str, str]:
    """Resolve a selection against the live entry, including its account's sniff results."""
    digest = prior or hashlib.sha256(uri.encode()).hexdigest()
    def known_links():
        yield from (meta.get("links") or [])
        if include_history:
            for row in conn.execute("SELECT resources_json FROM work_origins WHERE user_id=? AND canonical_key=?",
                                    (user_id, key)):
                yield from json.loads(row["resources_json"])
        for row in conn.execute("SELECT uri FROM sniff_scoped WHERE user_id=? AND canonical_key=?", (user_id, key)):
            yield row["uri"]
    for candidate in known_links():
        if (isinstance(candidate, str) and candidate.lower().startswith(("magnet:?", "ed2k://|file|"))
                and resource_identity(candidate) and hashlib.sha256(candidate.encode()).hexdigest() == digest):
            return candidate, digest
    raise ValueError("所选链接已变化，请刷新后重新选择。")


def send_to_tool(db, user_id: int, item_id: int, runner: Callable, *, action: str = "", retry=False,
                 selected_uri: str = ""):
    """Reserve one explicit handoff. A timeout or a restart never silently resends it."""
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT i.*,d.state AS delivery,d.action,d.attempts FROM subscription_pool_items i "
            "LEFT JOIN pool_deliveries d ON i.user_id=d.user_id AND i.id=d.item_id "
            "WHERE i.id=? AND i.user_id=? AND i.decision='wanted' AND NOT EXISTS ("
            "SELECT 1 FROM tombstone_ledger t WHERE t.user_id=i.user_id AND t.canonical_key=i.canonical_key)",
            (item_id, user_id),
        ).fetchone()
        if not row:
            raise ValueError("条目已经变化，请刷新后查看。")
        previous = row["delivery"]
        if retry:
            if previous != "failed":
                raise ValueError("没有明确失败的交付，请先查看原工具。")
            action = row["action"]
        if not action:
            raise ValueError("请先选择接收工具。")
        if previous in ("sending", "sent", "unknown"):
            return delivery_info(previous, row["decision"])
        meta = json.loads(row["meta_json"] or "{}")
        links = list(meta.get("links") or [])
        prior_choice = meta.get("delivery_link_digest") if retry else ""
        if selected_uri or prior_choice or action.startswith("download_bridge:"):
            # A saved choice is addressed by its digest. A replacement result in
            # the first position must not redirect a retry to a different file.
            # Historical channel evidence may still contain a link that disappeared from
            # the current entry and its live clues. It cannot re-authorize a retry.
            picked, digest = chosen_resource(conn, user_id, row["canonical_key"], meta, uri=selected_uri,
                                             prior=prior_choice or "", include_history=not retry)
            links = [picked]
            meta["delivery_link_digest"] = digest
        else:
            meta.pop("delivery_link_digest", None)
        task, known = reserve_bridge(
            conn, user_id=user_id, item_id=item_id, canonical_key=row["canonical_key"],
            title=meta.get("title") or row["canonical_key"], links=links, action=action, retry=retry,
        )
        if known:
            if known in ("sent", "unknown"):
                conn.execute(
                    "INSERT OR REPLACE INTO pool_deliveries(user_id,item_id,action,state,attempts,updated_at) "
                    "VALUES(?,?,?,?,0,?)", (user_id, item_id, action, known, utc_now_iso()),
                )
            return delivery_info(known, "wanted")
        if not retry and (links or previous == "failed"):
            conn.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=? AND user_id=?",
                         (json.dumps(meta, ensure_ascii=False), item_id, user_id))
        payload = {"item_id": item_id, "canonical_key": row["canonical_key"], "channel": row["channel"],
                   "ingest_note": row["ingest_note"], "title": str(meta.get("title") or row["canonical_key"]),
                   "links": links}
        attempt = (row["attempts"] or 0) + 1
        conn.execute(
            "INSERT OR REPLACE INTO pool_deliveries(user_id,item_id,action,state,attempts,updated_at) "
            "VALUES(?,?,?,'sending',?,?)", (user_id, item_id, action, attempt, utc_now_iso()),
        )
    state = "unknown"
    try:
        response = runner(action, payload)
        if isinstance(response, dict):
            inner = response.get("result")
            if response.get("ok") is False or inner is False or isinstance(inner, dict) and (
                inner.get("ok") is False or inner.get("success") is False or inner.get("accepted") is False
            ):
                state = "failed" if not response.get("uncertain") else "unknown"
            elif response.get("ok") is True and (
                inner is True or isinstance(inner, dict) and any(
                    inner.get(k) is True for k in ("ok", "accepted", "success", "queued", "pushed")
                ) or "result" not in response
            ):
                state = "sent"
    except (FileNotFoundError, PermissionError):
        state = "failed"
    except Exception:
        state = "unknown"
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        finish_bridge(conn, task, state)
        conn.execute(
            "UPDATE pool_deliveries SET state=?,updated_at=? WHERE user_id=? AND item_id=? "
            "AND state='sending' AND attempts=?", (state, utc_now_iso(), user_id, item_id, attempt),
        )
    return delivery_info(state, "wanted")
