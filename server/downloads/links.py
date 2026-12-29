"""Personal bookmarks. Only explicit copy can return a URI to a client.

This module cannot enqueue work, call a receiver, mark a subscription wanted,
or read files. A saved link is not a pending download.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace
from urllib.parse import parse_qsl, unquote

from server.db.canonical import extract_version_tags
from server.db.connection import utc_now_iso
from server.downloads import queue as q
from server.ingest.inventory import inventory_scope
from server.ingest.pool import extract_all_numbers
from server.ingest.source_clues import chosen_resource
from server.providers.base import compute_marks


@dataclass(frozen=True)
class Resource:
    key: str
    uri: str
    title: str
    source: str
    marks: tuple[str, ...]
    item_id: int | None = None
    catalog_id: int | None = None
    conflict: bool = False
    sniff_verified: bool = False
    fulfilled: bool = False


def file_marks(name: str, tags=(), subtitles=False) -> tuple[str, ...]:
    """Parse only the concrete leaf. Never infer one file's features from another."""
    leaf = name.replace("\\", "/").rsplit("/", 1)[-1]
    labels = [*tags, *extract_version_tags(leaf.replace("_", "."), filename=leaf)]
    if subtitles:
        labels.append("中字")
    if any(t.upper() in ("CHS", "CHT") for t in tags):
        labels.append("中字")
    marks = set(compute_marks(labels, subtitles))
    marks.update(t.upper() for t in labels if t.upper() in ("1080P", "720P", "HDR", "60FPS"))
    if "LTX" in marks:
        marks.discard("破解")
    if "流出" in marks or "破解" in marks or "LTX" in marks:
        marks.discard("无码")
    return tuple(sorted(marks))


def filename(uri: str) -> str:
    if uri.lower().startswith("ed2k:"):
        name = unquote(uri.split("|")[2])
    else:
        names = {v for k, v in parse_qsl(uri[8:].split("#", 1)[0], max_num_fields=96)
                 if k.lower() == "dn" and v.strip()}
        if len(names) > 1:
            raise ValueError("资源名称有冲突，请确认文件。")
        name = next(iter(names), "")
    return q.safe_text(name.replace("\\", "/").rsplit("/", 1)[-1], 240)


def _clean_title(title, default=""):
    safe = q.safe_text(title, 140)
    if not safe or re.search(r"(?i)(?:xt=urn|[a-f0-9]{32}|www\.|ed2k:|https?:)", safe):
        return default
    return safe


def _source(row, meta):
    if meta.get("picked_by_plugin"):
        return "插件清单"
    if row["channel"] in ("manual_mcp", "userscript_import"):
        return "短剧" if meta.get("drama_clue") else "国产/网黄" if meta.get("creator_clue") else "手动选片"
    return "订阅池"


def pool_resource(c, uid, item_id, uri, *, sending=False) -> Resource:
    row = c.execute("SELECT * FROM subscription_pool_items WHERE user_id=? AND id=?", (uid, item_id)).fetchone()
    if not row or row["decision"] not in ("new", "pending", "wanted", "upgrade_available"):
        raise ValueError("请重新选择订阅条目。")
    key = row["canonical_key"]
    if sending and c.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?",
                             (uid, key)).fetchone():
        raise ValueError("请先核对原条目。")
    meta = json.loads(row["meta_json"] or "{}")
    selected, _ = chosen_resource(c, uid, key, meta, uri=uri)
    return resolve(c, uid, selected, key, _source(row, meta), meta.get("title"), item_id=item_id)


def resolve(c, uid, uri, key, origin, title="", *, item_id=None, catalog_id=None, sniff_verified=False) -> Resource:
    q.resource_key(uri)
    name = filename(uri)
    if not name and key:
        scoped = c.execute("SELECT title FROM sniff_scoped WHERE user_id=? AND canonical_key=? AND uri=?",
                           (uid, key, uri)).fetchone()
        if scoped:
            name = _clean_title(str(scoped["title"] or "").replace("\\", "/").rsplit("/", 1)[-1])
    numbers = extract_all_numbers(name)
    if not key:
        key = numbers[0] if len(numbers) == 1 else ""
    marks = file_marks(name)
    conflict = (len(numbers) > 1 or bool(key and numbers and q.work_key(key) != q.work_key(numbers[0]))
                or len({"破解", "流出", "LTX"}.intersection(marks)) > 1
                or len({"4K", "1080P", "720P"}.intersection(marks)) > 1)
    if key:
        q.work_key(key)
    return Resource(key, uri, _clean_title(title) or _clean_title(name) or key or "未命名链接",
                    origin, marks, item_id, catalog_id, conflict, sniff_verified)


class Shelf:
    def __init__(self, center):
        self.center = center
        self.db = center.db
        self._offers = {}
        self._offers_lock = threading.Lock()

    def offer_discovery(self, uid, result):
        """Only native search results can be confirmed in place. Search alone saves nothing."""
        now = time.monotonic()
        with self._offers_lock:
            for item in result.get("items", ()):
                uri = item.get("uri", "")
                if not q.resource_identity(uri) or item.get("source") == "saved":
                    continue
                ticket = secrets.token_hex(16)
                self._offers[ticket] = (uid, uri, now + 900, _clean_title(item.get("title") or ""))
                item["download_ticket"] = ticket
            while self._offers:
                first = next(iter(self._offers))
                if len(self._offers) <= 2048 and self._offers[first][2] > now:
                    break
                del self._offers[first]
        return result

    def _accept_discovery(self, c, uid, resource, ticket):
        with self._offers_lock:
            owner, uri, expiry, title = self._offers.get(ticket, (None, "", 0, ""))
        if (owner != uid or uri != resource.uri or expiry <= time.monotonic() or
                resource.source not in ("发现选片", "国产/网黄", "短剧") or resource.conflict or resource.catalog_id or resource.item_id):
            raise ValueError("结果已变化或已过期，请重新搜索并核对资源。")
        # This namespace is internal to the receiver. Never identify a work by creator or title.
        if title:
            resource = replace(resource, title=title)
        key = resource.key or ("RESOURCE:" + q.resource_key(uri).upper())
        c.execute(
            "INSERT INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,file_size,badges_json,"
            "quality_score,source_plugin,published_at,created_at) VALUES(?,?,?,?,?,0,'[]',0,'creator_discovery','',?) "
            "ON CONFLICT(user_id,canonical_key,uri) DO NOTHING",
            (uid, key, "magnet" if uri.lower().startswith("magnet:") else "ed2k",
             resource.title, uri, utc_now_iso()))
        return replace(resource, key=key)

    def _visible(self, uid, rows):
        if not rows:
            return []
        ids = [r["catalog_id"] for r in rows if r["catalog_id"]]
        keys = [r["canonical_key"] for r in rows if r["canonical_key"]]
        allowed = inventory_scope(self.db, uid)
        hidden = self.center.smart_groups.get_hidden_item_ids(user_id=uid)
        if not ids and not keys:
            return rows
        with self.db.catalog_db() as cat:
            items = cat.execute(
                "SELECT id,canonical_key FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) "
                "OR canonical_key IN (SELECT value FROM json_each(?))",
                (json.dumps(ids), json.dumps(keys)),
            ).fetchall()
            access = None if allowed is None else {r[0] for r in cat.execute(
                "SELECT DISTINCT item_id FROM catalog_sources WHERE item_id IN (SELECT value FROM json_each(?)) "
                "AND library_key IN (SELECT value FROM json_each(?))",
                (json.dumps([x["id"] for x in items]), json.dumps(sorted(allowed))),
            )}
        found = {x["canonical_key"]: x["id"] for x in items}
        def visible(row):
            iid = found.get(row["canonical_key"])
            if row["catalog_id"] and iid != row["catalog_id"]:
                return False
            return iid is None or (iid not in hidden and (access is None or iid in access))
        return [row for row in rows if visible(row)]

    def check(self, uid, resource):
        ref = dict(catalog_id=resource.catalog_id, canonical_key=resource.key)
        if not self._visible(uid, [ref]):
            raise PermissionError

    def _input(self, c, uid, selected_uri, item_id=None, catalog_id=None, canonical_key="", title="", origin="manual"):
        if len(selected_uri) > 8192 or selected_uri != selected_uri.strip():
            raise ValueError("请一次选择一条链接。")
        q.resource_key(selected_uri)
        if item_id is not None:
            if catalog_id is not None or canonical_key:
                raise ValueError("请重新选择来源。")
            return pool_resource(c, uid, item_id, selected_uri)
        if catalog_id is not None:
            with self.db.catalog_db() as cat:
                record = cat.execute("SELECT canonical_key,title,content_type FROM catalog_items WHERE id=?",
                                     (catalog_id,)).fetchone()
            if not record or canonical_key and canonical_key != record["canonical_key"]:
                raise PermissionError
            canonical_key = record["canonical_key"]
            title = record["title"]
            content_type = str(record["content_type"] or "").lower()
        if origin == "candidate":
            # Only the native list handler supplies this value, after matching
            # the exact resource from the active, owner-scoped plugin snapshot.
            label = "插件清单"
        elif canonical_key:
            chosen_resource(c, uid, canonical_key, {}, uri=selected_uri)
            label = "影片详情" if catalog_id else "资源嗅探"
            if catalog_id and content_type in ("cn", "cn_selfie", "cn_studio", "onlyfans", "twitter_creator"):
                label = "国产/网黄"
            elif catalog_id and content_type in ("drama", "comic_3d", "short_drama"):
                label = "短剧"
        else:
            label = {"discovery": "发现选片", "creator": "国产/网黄", "drama": "短剧", "sniff": "资源嗅探"}.get(origin, "手动保存")
        return resolve(c, uid, selected_uri, canonical_key, label, title, catalog_id=catalog_id)

    def save(self, uid, *, download_ticket="", **data):
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            res = self._input(c, uid, **data)
            if download_ticket:
                res = self._accept_discovery(c, uid, res, download_ticket)
            self.check(uid, res)
            rk = q.resource_key(res.uri)
            old = c.execute("SELECT id,canonical_key,catalog_id,uri,pool_item_id,source FROM download_saved_links "
                            "WHERE user_id=? AND resource_id=?", (uid, rk)).fetchone()
            if old:
                if not self._visible(uid, [old]):
                    raise PermissionError
                if download_ticket:
                    if (old["uri"] != res.uri or old["catalog_id"] or old["pool_item_id"]
                            or old["canonical_key"] not in ("", res.key) or old["source"] not in ("发现选片", "国产/网黄", "短剧") or res.source not in ("发现选片", "国产/网黄", "短剧")):
                        raise ValueError("已保存同一资源，请到下载中心核对原链接。")
                    if not old["canonical_key"]:
                        c.execute("UPDATE download_saved_links SET canonical_key=? WHERE id=? AND user_id=?",
                                  (res.key, old["id"], uid))
                    if old["source"] == "发现选片" and res.source in ("国产/网黄", "短剧"):
                        c.execute("UPDATE download_saved_links SET source=? WHERE id=? AND user_id=?", (res.source, old["id"], uid))
                return dict(created=False, id=old["id"])
            lid = secrets.token_hex(16)
            c.execute("INSERT INTO download_saved_links(id,user_id,resource_id,uri,protocol,canonical_key,title,"
                      "source,pool_item_id,catalog_id,marks_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (lid, uid, rk, res.uri, "magnet" if res.uri.lower().startswith("magnet:") else "ed2k",
                       res.key, res.title, res.source, res.item_id, res.catalog_id, json.dumps(res.marks),
                       utc_now_iso()))
            return dict(created=True, id=lid)

    def _rows(self, c, uid, ids):
        if not 1 <= len(ids) <= 50 or len(set(ids)) != len(ids):
            raise ValueError("请重新选择要操作的链接。")
        rows = self._visible(uid, c.execute("SELECT * FROM download_saved_links WHERE user_id=? "
                                           "AND id IN (SELECT value FROM json_each(?))",
                                           (uid, json.dumps(ids))).fetchall())
        found = {row["id"]: row for row in rows}
        if set(found) != set(ids):
            raise ValueError("链接或访问范围已变化。")
        return [found[key] for key in ids]

    def _index(self, c, uid):
        rows = c.execute("SELECT id,canonical_key,catalog_id FROM download_saved_links "
                         "WHERE user_id=? ORDER BY created_at DESC,rowid DESC", (uid,)).fetchall()
        return [r["id"] for r in self._visible(uid, rows)]

    def count(self, c, uid):
        return len(self._index(c, uid))

    def listing(self, uid, query="", offset=0, limit=30):
        qtext = " ".join(query.strip().casefold().split())
        with self.db.user_db() as c:
            c.execute("BEGIN")
            q.check_user(c, uid)
            ids = set(self._index(c, uid))
            results = []
            total = 0
            for row in c.execute("SELECT id,title,canonical_key,protocol,source,created_at,marks_json,resource_id "
                                 "FROM download_saved_links WHERE user_id=? ORDER BY created_at DESC,rowid DESC", (uid,)):
                if row["id"] not in ids:
                    continue
                marks = json.loads(row["marks_json"])
                text = " ".join([row[k] for k in ("title", "canonical_key", "source", "protocol")] + marks).casefold()
                if qtext and not all(word in text for word in qtext.split()):
                    continue
                total += 1
                if total <= offset or len(results) >= limit:
                    continue
                associated = c.execute("SELECT 1 FROM download_tasks WHERE user_id=? AND resource_id=? "
                                       "AND state!='cancelled' LIMIT 1", (uid, row["resource_id"])).fetchone()
                results.append(dict(id=row["id"], title=row["title"], number="" if row["canonical_key"].startswith("RESOURCE:") else row["canonical_key"],
                                    source=row["source"], protocol=row["protocol"], marks=marks,
                                    created_at=row["created_at"], submitted=bool(associated)))
            return dict(user_id=uid, items=results, total=total)

    def copy(self, uid, ids):
        with self.db.user_db() as c:
            c.execute("BEGIN")
            q.check_user(c, uid)
            return dict(uris=[r["uri"] for r in self._rows(c, uid, ids)])

    def remove(self, uid, ids):
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            self._rows(c, uid, ids)
            c.execute("DELETE FROM download_saved_links WHERE user_id=? AND id IN (SELECT value FROM json_each(?))",
                      (uid, json.dumps(ids)))
            return dict(removed=len(ids))

    def resolve(self, c, uid, link_id, restricted):
        row = self._rows(c, uid, [link_id])[0]
        if row["pool_item_id"]:
            # A subscription can be satisfied by a different edition. Keep the
            # completed subscription intact and inspect this exact bookmark.
            pool = c.execute("SELECT canonical_key,decision FROM subscription_pool_items "
                             "WHERE id=? AND user_id=?", (row["pool_item_id"], uid)).fetchone()
            if pool and pool["decision"] == "fulfilled":
                if row["canonical_key"] != pool["canonical_key"] or q.resource_key(row["uri"]) != row["resource_id"]:
                    raise ValueError("原作品或链接已变化，请重新核对。")
                saved = resolve(c, uid, row["uri"], row["canonical_key"], row["source"], row["title"],
                                item_id=row["pool_item_id"], catalog_id=row["catalog_id"])
                return replace(saved, fulfilled=True)
            selected = pool_resource(c, uid, row["pool_item_id"], row["uri"], sending=True)
            if selected.key != row["canonical_key"]:
                raise ValueError("原作品有变化。")
            return selected
        sniff_verified = False
        if restricted:
            sniff_verified = bool(
                row["source"] in ("资源嗅探", "影片详情", "发现选片")
                and row["canonical_key"]
                and c.execute(
                    "SELECT 1 FROM sniff_scoped WHERE user_id=? AND canonical_key=? AND uri=? "
                    "AND (? <> '发现选片' OR source_plugin='creator_discovery')",
                    (uid, row["canonical_key"], row["uri"], row["source"]),
                ).fetchone()
            )
            if not sniff_verified:
                raise PermissionError("此服务只接受从订阅池或资源嗅探逐条确认的链接。")
        return resolve(c, uid, row["uri"], row["canonical_key"], row["source"], row["title"],
                       catalog_id=row["catalog_id"], sniff_verified=sniff_verified)
