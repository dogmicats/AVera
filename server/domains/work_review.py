"""Decision-time work details with scoped local reuse and a bounded, opt-in lookup queue."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict, defaultdict
from datetime import date

from server.db.connection import utc_now_iso
from server.db.personal_catalog import FIRST_PERSONAL_ID
from server.domains import radar_shelf
from server.ingest import work_records as works
from server.ingest.work_cards import denied_keys, loads
from server.ingest.work_index import REVIEW, current_revision
from server.ingest.inventory import inventory_scope

_MISSING = {"cover": "封面", "actors": "演员", "release_date": "发行日期", "plot": "简介", "tags": "题材"}
_LABELS = {"title": "片名", "original_title": "原名", "studio": "厂牌", "series": "系列",
           "runtime_sec": "片长", "stills": "剧照", "director": "导演", "publisher": "发行方", **_MISSING}
_MANUAL = {"actors_json": "actors", "tags_json": "tags", "poster_path": "cover", "extrafanart_json": "stills"}
_LOOKUP_LIMIT = 40
_CACHE_LIMIT = 1500
_ART_LIMIT = 3600


def _enabled(ctx):
    result = []
    for name, adapter in list(ctx.scraper._adapters.items()):
        try:
            if adapter.is_enabled():
                result.append(name)
        except Exception:
            continue
    return tuple(sorted(result))


def _revision(sources):
    return hashlib.sha256(works.dumps(sources).encode()).hexdigest()


def _settings(c, uid, sources):
    row = c.execute("SELECT enabled,source_revision FROM work_review_options WHERE user_id=?", (uid,)).fetchone()
    admin = c.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND NOT is_disabled", (uid,)).fetchone()
    approved = ()
    if admin and row and row[0] and sources:
        # Older rows only attest to an exact set. New confirmations retain the
        # names so adapter changes cannot grant new destinations or revoke the rest.
        if row[1] == _revision(sources):
            approved = sources
        else:
            confirmed = loads(row[1], [])
            approved = tuple(name for name in sources if name in confirmed)
    return dict(can_manage=bool(admin and sources), enabled=bool(approved)), approved


def _local_data(ctx, uid, keys):
    """Only indexed, caller-visible fields. No implicit metadata-only inserts or remote fetches."""
    if not keys:
        return {}, {}, {}, {}, {}, {}, {}
    args = uid, json.dumps(keys)
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        radar = defaultdict(list)
        for k, encoded in c.execute("SELECT canonical_key,meta_json FROM radar_items WHERE user_id=? "
                                    "AND canonical_key IN (SELECT value FROM json_each(?)) AND state!='ignored' "
                                    "ORDER BY updated_at DESC", args):
            meta = loads(encoded)
            for item in [meta.get("shelf"), meta]:
                if isinstance(item, dict):
                    radar[k].append(works.normalized_fields(item, k))
        lookup = {r["canonical_key"]: r for r in c.execute(
            "SELECT * FROM work_review_cache WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?))", args)}
        manual = {k: loads(enc) for k, enc in c.execute(
            "SELECT canonical_key,fields_json FROM meta_override WHERE user_id=? "
            "AND canonical_key IN (SELECT value FROM json_each(?))", args)}
        hidden = {k for k, in c.execute("SELECT canonical_key FROM personal_hidden_metadata WHERE user_id=? "
                                        "AND canonical_key IN (SELECT value FROM json_each(?))", args)}
        provenance = {}
        personal_covers = {}
        for k, enc, f_enc in c.execute(
            "SELECT canonical_key,credits_json,fields_json FROM personal_works WHERE user_id=? "
            "AND canonical_key IN (SELECT value FROM json_each(?))", args):
            provenance[k] = loads(enc)
            pfields = loads(f_enc)
            pcov = pfields.get("cover") or ""
            if isinstance(pcov, str) and pcov.startswith("/api/v1/pool/art/"):
                tok = pcov.rsplit("/", 1)[-1]
                raw_pic = (pfields.get("pictures") or {}).get(tok, "")
                if raw_pic:
                    personal_covers[pcov] = raw_pic
    hidden.update(denied_keys(ctx.db, uid))
    catalog = {}
    cached = defaultdict(list)
    with ctx.db.catalog_for_user(uid) as c:
        key_list = list(keys)
        for off in range(0, len(key_list), 200):
            chunk = key_list[off:off + 200]
            ph = ",".join("?" * len(chunk))
            for r in c.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", chunk):
                if r["canonical_key"] not in hidden:
                    catalog[r["canonical_key"]] = r
        if inventory_scope(ctx.db, uid) is None:
            for key, source, encoded in c.execute(
                "SELECT canonical_key,source_id,payload_json FROM scrape_raw_cache WHERE "
                "canonical_key IN (SELECT value FROM json_each(?)) AND (expires_at='' OR expires_at>?) "
                "ORDER BY fetched_at DESC", (args[1], utc_now_iso()),
            ):
                if source in ctx.scraper._adapters and key not in hidden:
                    cached[key].append((source, works.normalized_fields(loads(encoded), key)))
            for key, entries in cached.items():
                entries.sort(key=lambda pair: works.cover_rank(pair[1].get("cover", "")))
    return catalog, radar, cached, manual, lookup, provenance, personal_covers


def _rating(scores, sources):
    """Only display a named rating. A feed's ranking or quality score has no rating scale."""
    if isinstance(scores, dict):
        for source in dict.fromkeys(["javdb", "r18dev", "javbus", "emby", "nfo", *sources]):
            value = scores.get(source)
            if not isinstance(value, bool) and (number := works.rating(value)):
                return f"{number:g}", source
    return "", ""


def _rich(data, key):
    title = bool(data.get("title") and data["title"] != key)
    return bool(title and ((data.get("cover") and data.get("actors")) or
                           (data.get("plot") and (data.get("tags") or data.get("studio") or data.get("actors")))))


class WorkReview:
    def __init__(self, ctx):
        self.ctx = ctx
        self._condition = threading.Condition()
        self._pending = OrderedDict()
        self._active = None
        self._stop = False
        self._worker = None
        self._pictures = OrderedDict()
        self._failed_art = OrderedDict()
        # ids come from an untrusted client. Only accept a current, incomplete
        # card that this account has actually read with automatic lookup enabled.
        self._eligible = OrderedDict()
        self._generation = defaultdict(int)

    def close(self):
        with self._condition:
            self._stop = True
            self._pending.clear()
            self._condition.notify_all()
        if self._worker:
            self._worker.join(timeout=5)

    def _image(self, uid, item, raw, *, local=False):
        if not raw or not isinstance(raw, str):
            return ""
        if raw.startswith("/api/v1/pool/art/"):
            try:
                iid, token = raw.rsplit("/", 2)[1:]
                if not local or not iid.isdigit() or len(token) != 32:
                    return ""
                with self._condition:
                    return "" if self._failed_art.get((uid, token), 0) > time.monotonic() else raw
            except (ValueError, TypeError):
                return ""
        if not raw.lower().startswith(("http:", "https:")):
            if not local:
                return ""
            # Local catalog art is independent of paper-only subscriptions.
            return self.ctx.public_image_url(raw)
        key = item["canonical_key"]
        if not works.artwork(raw, key):
            return ""
        token = hashlib.sha256(raw.encode()).hexdigest()[:32]
        ref = (uid, item["id"], token)
        with self._condition:
            if self._failed_art.get((uid, token), 0) > time.monotonic():
                return ""
            self._pictures[ref] = (key, raw, time.monotonic() + 3600)
            self._pictures.move_to_end(ref)
            while len(self._pictures) > _ART_LIMIT:
                self._pictures.popitem(last=False)
        return f"/api/v1/pool/art/{item['id']}/{token}"

    def artwork(self, uid, iid, token):
        from server.media.image_proxy import fetch_remote_image_cached
        ref = uid, iid, token
        with self._condition:
            if self._failed_art.get((uid, token), 0) > time.monotonic():
                return None
            hint = self._pictures.get(ref)
        with self.ctx.db.user_db() as c:
            if iid >= FIRST_PERSONAL_ID:
                if not works.can_archive(works.account(c, uid)):
                    return None
                row = c.execute("SELECT canonical_key,fields_json FROM personal_works WHERE user_id=? AND id=?",
                                (uid, iid)).fetchone()
                if not row:
                    return None
                key, url = row[0], loads(row[1]).get("pictures", {}).get(token)
            else:
                if not hint or hint[2] < time.monotonic():
                    return None
                key, url, _ = hint
                if not c.execute("SELECT 1 FROM subscription_pool_items WHERE user_id=? AND id=? AND "
                                 "canonical_key=? AND decision!='tombstoned'", (uid, iid, key)).fetchone():
                    return None
            if not works.artwork(url, key) or key in denied_keys(self.ctx.db, uid):
                return None
        try:
            hit = fetch_remote_image_cached(url, self.ctx, public_art_only=True)
        except (ValueError, OSError, PermissionError):
            hit = None
        if not hit:
            with self._condition:
                # Both the formal record and subscription may contain this exact
                # image. One failed request must suppress both paths for the owner.
                self._failed_art[uid, token] = time.monotonic() + 90
                self._failed_art.move_to_end((uid, token))
                while len(self._failed_art) > _ART_LIMIT:
                    self._failed_art.popitem(last=False)
        return hit

    def populate(self, uid, items, metas, can_write):
        """Merge per field, prioritizing owner edits, locked values and exact catalog records."""
        sources = _enabled(self.ctx)
        with self.ctx.db.user_db() as c:
            prefs, _ = _settings(c, uid, sources)
        with self._condition:
            generation = self._generation[uid]
        keys = list(metas)
        catalog, radar, cached, manual, lookups, provenance, personal_covers = _local_data(self.ctx, uid, keys)
        extras = self.ctx.plugins.review_metadata(uid, keys)
        with self._condition:
            pending, active = set(self._pending), self._active
        for item in items:
            k = item["canonical_key"]
            work, review = item["work"], item["review"]
            row = catalog.get(k)
            lookup = lookups.get(k)
            fields, providers = {}, {}
            credit = provenance.get(k, {})
            locked = set(loads(row["locked_fields_json"], [])) if row else set()
            locked = {_MANUAL.get(t, t) for t in locked if isinstance(t, str)}
            existing = radar_shelf._library_data(row) if row else {}
            rating, rating_site = _rating(loads(row["scores_json"]) if row else {}, sources)
            if existing.get("title") == k:
                existing.pop("title", None)
            overrides = {_MANUAL.get(field, field): value for field, value in manual.get(k, {}).items()}
            local = works.normalized_fields(overrides, k)
            merged = [("本人修订", local), ("片库", existing)]
            merged.extend(cached.get(k, ()))
            merged.extend(("追更资料", r) for r in radar.get(k, ()))
            lookup_prev = {}
            if lookup:
                lookup_prev = loads(lookup["data_json"])
                if not rating and "scores_json" not in locked:
                    rating, rating_site = _rating(lookup_prev.get("scores"), sources)
                merged.append((lookup_prev.get("credit") or "已核对", works.normalized_fields(lookup_prev, k)))
            for m in metas[k]:
                for f in [m.get("shelf"), m]:
                    if isinstance(f, dict):
                        merged.append(("订阅资料", works.normalized_fields(f, k)))
            merged.extend(("历史资料", works.normalized_fields(doc, k)) for doc in extras.get(k, []))
            if self.ctx.scraper.r18.ready and radar_shelf.number_key(k):
                offline = self.ctx.scraper.r18.lookup(k)
                if offline:
                    details = radar_shelf.credits("r18dev", k, offline, clean_cover=lambda url: works.artwork(url, k))
                    merged.append(("离线资料", works.normalized_fields(details, k)))
            fallback_cover = ""
            from server.scraper.source_checks import safe_facts
            for via, values in merged:
                if via != "本人修订":
                    cleaned = safe_facts(values, k)
                    if via == "片库":
                        cleaned.update({f: values[f] for f in locked if f in values})
                    values = cleaned
                for name, v in values.items():
                    if (not v or name not in _LABELS
                            or (name in locked and via not in ("本人修订", "片库"))):
                        continue
                    if fields.get(name) and (name != "cover" or not fallback_cover):
                        continue
                    if name == "cover":
                        # Resolve only the exact personal proxy, never a shared library poster for the same key.
                        raw_cover = personal_covers.get(v, v)
                        if fallback_cover and works.cover_rank(raw_cover) >= works.cover_rank(fallback_cover):
                            continue
                        v = self._image(uid, item, v, local=via == "片库")
                        if v and via != "本人修订" and name not in locked:
                            fallback_cover = raw_cover if works.is_fallback_cover(raw_cover) else ""
                    if name == "stills":
                        v = [s for u in v if (s := self._image(uid, item, u, local=via == "片库"))]
                    if v:
                        fields[name] = v
                        providers[name] = credit.get(name, via) if via == "片库" else via
                        if via == lookup_prev.get("credit"):
                            providers[name] = (lookup_prev.get("field_sources") or {}).get(name, via)
            if not fields.get("cover") and fields.get("stills") and "cover" not in locked:
                fields["cover"] = fields["stills"][0]
                providers["cover"] = providers["stills"]
            if row:
                work["first_seen"] = row["created_at"] or work["first_seen"]
            work["archived"] = bool(row or item["owned"])
            work["item_id"] = int(row["id"]) if row else item.get("matched_item_id")
            work["status_label"] = ("已收录 · 有片源" if item["is_online"] else "已收录 · 片源离线"
                                    if item["owned"] else "已收录 · 暂无片源" if row else "尚未收录")
            valid = works.valid_key(k)
            ready = _rich(fields, k)
            status = "ready" if ready else "partial" if fields else "missing"
            message = ""
            if not valid:
                status, message = "unmatched", "作品身份待核对，未自动关联其他资料。"
            elif (uid, k) in pending:
                status = "queued"
            elif active == (uid, k):
                status = "checking"
            elif not ready and lookup and lookup["status"] in ("error", "miss"):
                status = lookup["status"]
                message = ("已启用的资料源暂时不可用，稍后可重试。" if status == "error"
                           else "当前来源暂未找到更多资料，可稍后决定。")
            elif not can_write and not row:
                message = "当前账号不能新建资料，请联系管理员检查片库权限。"
            elif not ready and not prefs["can_manage"]:
                message = "这里只显示已有资料，可先稍后决定。" if sources else "没有已启用的资料源，可稍后决定。"
            old_cover_url = lookup_prev.get("cover") if isinstance(lookup_prev.get("cover"), str) else ""
            needs_cover_backfill = bool(
                lookup and lookup["status"] == "ok" and not lookup_prev.get("art_v")
                and (not fields.get("cover") or works.is_still_artwork_url(fallback_cover)
                     or works.is_still_artwork_url(old_cover_url))
            )
            can_check = bool(prefs["can_manage"] and radar_shelf.number_key(k) == k
                             and item["state"] not in ("tombstoned", "cancelled", "fulfilled", "needs_review"))
            automatic = bool(prefs["enabled"] and can_check and item["state"] in REVIEW
                             and ((not ready and (not lookup or lookup["next_check"] <= time.time()))
                                  or needs_cover_backfill))
            with self._condition:
                ref = (uid, item["id"])
                self._eligible.pop(ref, None)
                if automatic and self._generation[uid] == generation:
                    self._eligible[ref] = (k, work["revision"], time.monotonic() + 600)
                    while len(self._eligible) > _ART_LIMIT:
                        self._eligible.popitem(last=False)
            if not work["resource_count"] and fields.get("release_date", "") > date.today().isoformat():
                if not work["progress_label"]:
                    work["progress_label"] = "待发行"
                if work.get("resource_state") in ("unsearched", "searched_empty"):
                    work["resource_state"] = "upcoming"
            if rating:
                review["rating"] = rating
                providers["rating"] = rating_site
            review.update(status=status, message=message, can_check=can_check, auto=automatic,
                          sources=list(dict.fromkeys(providers.values())), field_sources=providers,
                          missing=[label for field, label in _MISSING.items() if not fields.get(field)])
            for name in ("stills", "original_title", "series", "publisher", "director"):
                if name in fields:
                    review[name] = fields.pop(name)
            item.update(fields)
            item["payload"]["title"] = item["title"]
        return prefs

    def configure(self, uid, action, ids, confirm):
        sources = _enabled(self.ctx)
        now = int(time.time())
        allow = set()
        with self.ctx.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            prefs, approved = _settings(c, uid, sources)
            if action == "disable":
                if not confirm or ids:
                    raise ValueError("请确认停止自动补资料。")
                c.execute("DELETE FROM work_review_options WHERE user_id=?", (uid,))
                with self._condition:
                    self._generation[uid] += 1
                    for ref in [k for k in self._eligible if k[0] == uid]:
                        del self._eligible[ref]
                    for ref, req in list(self._pending.items()):
                        if ref[0] == uid and req[2]:
                            del self._pending[ref]
                return {"enabled": False}
            if not prefs["can_manage"]:
                raise ValueError("没有已授权可用的资料源，仍可查看已有资料。")
            if action == "enable":
                if ids or not confirm:
                    raise ValueError("请先确认只按作品编号向当前已开启的资料源查询。")
                c.execute("INSERT INTO work_review_options(user_id,enabled,source_revision) VALUES(?,1,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET enabled=1,source_revision=excluded.source_revision",
                          (uid, works.dumps(sources)))
                return {"enabled": True}
            automatic = action == "visible"
            if (not automatic and (action != "refresh" or not confirm or len(ids) != 1)
                    or automatic and (not prefs["enabled"] or confirm or not 0 < len(ids) <= 20)):
                raise ValueError("请检查资料查询授权和所选作品。")
            if automatic:
                sources = approved
            forbidden = denied_keys(self.ctx.db, uid)
            with self._condition:
                generation = self._generation[uid]
                eligible = {iid: self._eligible.get((uid, iid)) for iid in ids}
            for row in c.execute(
                "SELECT p.id,p.canonical_key,p.decision,w.checked_at,w.next_check,w.status AS cache_status,w.data_json "
                "FROM subscription_pool_items p "
                "LEFT JOIN work_review_cache w ON w.user_id=p.user_id AND w.canonical_key=p.canonical_key "
                "WHERE p.user_id=? AND p.id IN (SELECT value FROM json_each(?))", (uid, json.dumps(ids)),
            ):
                key = row["canonical_key"]
                if key in forbidden or not radar_shelf.number_key(key) or row["decision"] in ("tombstoned", "cancelled", "fulfilled"):
                    continue
                cache_data = loads(row["data_json"]) if row["data_json"] else {}
                cached_cov = cache_data.get("cover") if isinstance(cache_data.get("cover"), str) else ""
                cover_backfill = bool(
                    row["cache_status"] == "ok" and not cache_data.get("art_v")
                    and (not cached_cov or works.is_still_artwork_url(cached_cov))
                )
                if automatic and (row["decision"] not in REVIEW or ((row["next_check"] or 0) > now and not cover_backfill)):
                    continue
                if not automatic and (row["checked_at"] or 0) + 5 > now:
                    raise ValueError("刚刚核对过，可稍后重试。")
                rev = current_revision(c, uid, key)
                issued = eligible[row["id"]]
                if automatic and (not issued or issued[:2] != (key, rev) or issued[2] <= time.monotonic()):
                    continue
                allow.add((key, rev))
        if not allow and not automatic:
            raise ValueError("作品或权限已变化，请刷新后再试。")
        queued = 0
        with self._condition:
            if self._stop:
                raise ValueError("服务正在退出，稍后可以再试。")
            if automatic and generation != self._generation[uid]:
                return {"queued": 0}
            for key, rev in sorted(allow):
                ident = (uid, key)
                if ident == self._active:
                    continue
                if ident in self._pending and not automatic:
                    self._pending[ident] = rev, sources, False, generation
                    self._pending.move_to_end(ident, last=False)
                    continue
                if ident in self._pending or len(self._pending) >= _LOOKUP_LIMIT:
                    continue
                self._pending[ident] = rev, sources, automatic, generation
                if not automatic:
                    self._pending.move_to_end(ident, last=False)
                queued += 1
            if self._pending and (not self._worker or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._run, name="review-visible", daemon=True)
                self._worker.start()
            self._condition.notify_all()
        return {"queued": queued}

    def _allowed(self, c, uid, key, revision, sources, auto, generation):
        with self._condition:
            if auto and generation != self._generation[uid]:
                return False
        current = _enabled(self.ctx)
        prefs, approved = _settings(c, uid, current)
        if (not prefs["can_manage"] or not sources or not set(sources).issubset(approved if auto else current)
                or key in denied_keys(self.ctx.db, uid) or current_revision(c, uid, key) != revision):
            return False
        return not c.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?", (uid, key)).fetchone()

    def _run(self):
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._stop or self._pending)
                if self._stop:
                    return
                ident, request = self._pending.popitem(last=False)
                self._active = ident
            try:
                self._lookup(*ident, *request)
            except Exception:
                # Never log the received document or URL.
                import logging
                logging.getLogger(__name__).warning("作品资料核对暂未完成，原资料和选择仍保留。")
            finally:
                with self._condition:
                    self._active = None
                    self._condition.notify_all()
                    self._condition.wait_for(lambda: self._stop, timeout=0.15)

    def _lookup(self, uid, key, revision, sources, auto, generation):
        with self.ctx.db.user_db() as c:
            if not self._allowed(c, uid, key, revision, sources, auto, generation):
                return
        data = {}
        status = "miss"
        try:
            raw, errors = self.ctx.scraper.fetch_sources(key, only_sources=list(sources),
                                                         use_cache=True, cache_results=False)
            valid = {name: obj for name, obj in raw.items() if name in sources
                     and radar_shelf.number_key(obj.canonical_key) == key
                     and (not obj.number or radar_shelf.number_key(obj.number) == key)}
            if valid:
                merged = self.ctx.scraper.normalizer.merge_records(key, valid)
                if merged:
                    data = works.normalized_fields(vars(merged), key)
                    # Collect ranked cover candidates across every valid source so we
                    # never settle for a broken still when a live HD cover exists.
                    cover_cands = []
                    for obj in valid.values():
                        for clean_u in works.ranked_covers(vars(obj), lambda url: works.artwork(url, key)):
                            if clean_u not in cover_cands:
                                cover_cands.append(clean_u)
                    if data.get("cover") and data["cover"] not in cover_cands:
                        cover_cands.append(data["cover"])
                    cover_cands.sort(key=works.cover_rank)
                    if cover_cands:
                        from server.media.image_proxy import fetch_remote_image_cached
                        picked = ""
                        for cand in cover_cands[:3]:
                            try:
                                if fetch_remote_image_cached(cand, self.ctx, public_art_only=True):
                                    picked = cand
                                    break
                            except (ValueError, OSError, PermissionError):
                                continue
                        data["cover"] = picked or cover_cands[0]
                    scores = {source: works.rating(score) for source, score in vars(merged).get("scores", {}).items()
                              if source in valid and not isinstance(score, bool) and works.rating(score)}
                    if scores:
                        data["scores"] = scores
            if data:
                status = "ok"
                data["credit"] = " · ".join(sorted(valid))
                data["field_sources"] = dict(merged.field_sources)
                if data.get("stills") and merged.field_sources.get("extrafanart"):
                    data["field_sources"]["stills"] = merged.field_sources["extrafanart"]
                if data.get("cover"):
                    origin = next((s for s, r in valid.items()
                                   if data["cover"] in (r.poster_url, r.fanart_url)), "")
                    if origin:
                        data["field_sources"]["cover"] = origin
                data["art_v"] = 2
            elif errors and any(e != "未命中该番号" for e in errors.values()):
                status = "error"
        except Exception:
            status = "error"
        now = int(time.time())
        with self.ctx.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            if self._stop or not self._allowed(c, uid, key, revision, sources, auto, generation):
                return
            if data:
                fields = works.normalized_fields(data, key)
                if data.get("scores"):
                    fields["scores"] = data["scores"]
                works.remember(c, uid, key, fields, data["credit"], utc_now_iso(), existing_only=True,
                               field_sources=data.get("field_sources"))
                # Re-run compilation/noise detection once full metadata (runtime, cast, tags) arrives.
                from server.ai.search_and_curate import detect_noise
                noise_reason = detect_noise(
                    key,
                    str(fields.get("title") or data.get("title") or ""),
                    int(fields.get("runtime_sec") or data.get("runtime_sec") or 0) // 60,
                    fields.get("tags") or data.get("tags") or [],
                    len(fields.get("actors") or data.get("actors") or []),
                )
                if noise_reason:
                    c.execute(
                        "UPDATE radar_items SET state='folded_compilation', "
                        "meta_json=json_set(CASE WHEN json_valid(meta_json) THEN meta_json ELSE '{}' END,"
                        "'$.is_compilation',json('true'),'$.noise_reason',?), updated_at=? "
                        "WHERE user_id=? AND canonical_key=? AND state='new'",
                        (noise_reason, utc_now_iso(), uid, key),
                    )
            delay = {"error": 300, "miss": 6 * 3600, "ok": 86400}[status]
            c.execute("INSERT INTO work_review_cache VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key) "
                      "DO UPDATE SET status=excluded.status,checked_at=excluded.checked_at,next_check=excluded.next_check,"
                      "data_json=CASE WHEN excluded.data_json='{}' THEN data_json ELSE excluded.data_json END",
                      (uid, key, status, works.dumps(data), now, now + delay))
            c.execute("DELETE FROM work_review_cache WHERE user_id=? AND (checked_at<? OR rowid IN ("
                      "SELECT rowid FROM work_review_cache WHERE user_id=? ORDER BY checked_at DESC,rowid DESC "
                      "LIMIT -1 OFFSET ?))", (uid, now - 86400 * 30, uid, _CACHE_LIMIT))
