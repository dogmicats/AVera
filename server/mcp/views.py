"""Personal, account-filtered projections. No signed media, file paths or network refresh."""
from __future__ import annotations

from collections import Counter
import json
import re
from types import SimpleNamespace

from server.db.canonical import normalize_number
from server.domains import playback_history
from server.downloads import queue
from server.media.cloud_guard import configured_cloud_mount
from server.mcp import capabilities, history
from server.providers.base import compute_marks

PRIVATE = (" NOT EXISTS (SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
           "WHERE gm.item_id=ci.id AND sg.visibility_mode='private')")
CARD = "id item_id canonical_key number title studio release_date content_type runtime_sec marks actors tags"
SENSITIVE = re.compile(
    r"(?i)(?:[a-z]+://|(?:^|[\s\"'])(?:[a-z]:[\\/]|/[^/\s]+/)|[\\]|magnet:|\bbearer\s+|"
    r"(?:secret|password|token|cookie|authorization|api[-_]?key|sig)\s*[=:]|data:[^,]+;base64,)"
)
PRIVATE_KEY = re.compile(
    r"(?i)(?:token|cookie|password|secret|passphrase|api_?key|authorization|credentials|session_id|"
    r"file_key|folder_id|account_ref|_link|_path|_url|^url$|^uri$|^path$|webhook|^headers$|^signed|_uri)"
)


def safe(value, level=0):
    """Defense in depth for free-text metadata and trusted plugin replies."""
    if level > 10:
        return None
    if isinstance(value, str):
        return "[已隐藏]" if SENSITIVE.search(value) else value[:6000]
    if isinstance(value, dict):
        return {k: safe(v, level + 1) for k, v in value.items() if isinstance(k, str)
                and not PRIVATE_KEY.search(k) and not SENSITIVE.search(k)}
    if isinstance(value, (tuple, set, list)):
        return [safe(x, level + 1) for x in list(value)[:200]]
    if type(value) in (int, bool, float) or value is None:
        return value
    return None


def fields(row, names):
    if row is None:
        return None
    return {key: row[key] for key in names.split() if key in row.keys()}


def page(items, args):
    offset, limit = args.get("offset", 0), args.get("limit", 20)
    return {"ok": True, "total": len(items), "items": items[offset:offset + limit], "offset": offset}


class Views:
    def __init__(self, ctx, uid, allowed, scope):
        self.ctx, self.db, self.uid, self.scope = ctx, ctx.db, uid, scope
        self.allowed = set(allowed) if allowed is not None else None
        self.me = SimpleNamespace(user_id=uid, is_admin=scope == "admin")
        self.condition = PRIVATE
        self.params = ()
        if allowed is not None:
            self.condition += (" AND EXISTS (SELECT 1 FROM catalog_sources sx WHERE sx.item_id=ci.id"
                               " AND sx.library_key IN (SELECT value FROM json_each(?)))")
            self.params = (json.dumps(sorted(self.allowed)),)

    def visible(self, keys, *, allow_missing=False):
        if not keys:
            return set()
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT ci.canonical_key,(" + self.condition + ") AS visible FROM catalog_items ci "
                "WHERE ci.canonical_key IN (SELECT value FROM json_each(?))",
                (*self.params, json.dumps(list(keys))),
            ).fetchall()
        permitted = {r[0] for r in rows if r[1]}
        if allow_missing:
            permitted.update(set(keys) - {r[0] for r in rows})
        return permitted

    def item(self, key):
        ck = str(key or "").strip()
        with self.db.catalog_db() as c:
            row = c.execute(
                "SELECT ci.id,ci.canonical_key,ci.number,ci.title,ci.original_title,ci.plot,ci.actors_json,ci.tags_json,"
                "ci.studio,ci.series,ci.publisher,ci.director,ci.release_date,ci.runtime_sec,ci.content_type,"
                "ci.poster_path<>'' AS has_cover,(" + self.condition + ") AS visible FROM catalog_items ci "
                "WHERE ci.canonical_key IN (?,?) ORDER BY ci.canonical_key=? DESC LIMIT 1",
                (*self.params, ck, normalize_number(ck) or ck, ck),
            ).fetchone()
        if row is None or not row["visible"]:
            raise PermissionError("当前片库找不到可见的作品。")
        return row

    def detail(self, key):
        row = self.item(key)
        real = row["canonical_key"]
        item = fields(row, CARD + " original_title plot series publisher director has_cover")
        item["actors"] = json.loads(row["actors_json"] or "[]")
        item["tags"] = json.loads(row["tags_json"] or "[]")
        with self.db.catalog_db() as c:
            sources = []
            all_tags = set()
            for r in c.execute(
                "SELECT id,provider,library_key,is_online,is_strm,disc_part,file_size,duration_sec,"
                "file_path,media_info_json,version_tags_json,has_external_sub FROM catalog_sources WHERE item_id=? ORDER BY id", (row["id"],)
            ):
                if self.allowed is not None and r["library_key"] not in self.allowed:
                    continue
                src = dict(r)
                from server.providers.base import source_edition_marks
                marks = source_edition_marks(src)
                src.pop("file_path", None)
                src.pop("media_info_json", None)
                tags = src["version_tags"] = json.loads(src.pop("version_tags_json") or "[]")
                src["marks"] = compute_marks(marks)
                all_tags.update(marks)
                sources.append(src)
            completeness = c.execute(
                "SELECT tier0_status,updated_at FROM item_completeness WHERE item_id=?", (row["id"],)
            ).fetchone()
        item["sources"] = sources
        item["marks"] = compute_marks(all_tags, has_external_sub=any(s["has_external_sub"] for s in sources))
        item["completeness"] = dict(completeness) if completeness else None
        with self.db.user_db() as c:
            palette = c.execute("SELECT dominant,secondary,muted_bg,glow,on_dominant FROM media_palettes "
                                "WHERE canonical_key=?", (real,)).fetchone()
            item["palette"] = dict(palette) if palette else None
            item["subtitles"] = c.execute("SELECT count(*) FROM subtitle_owned WHERE canonical_key=? AND analysis_only=0",
                                           (real,)).fetchone()[0]
        plot = self.ctx.subtitles.get_chapters(real, user_id=self.uid)
        item["chapters"] = fields(plot, "summary status updated_at tags")
        if plot:
            item["chapters"]["chapters"] = [fields(ch, "title start_sec end_sec start_ms end_ms")
                                              for ch in plot.get("chapters") or [] if isinstance(ch, dict)]
        return {"ok": True, "item": item}

    def search(self, args):
        qp = {"q": args.get("query", ""), "limit": str(args.get("limit", 20)), "offset": str(args.get("offset", 0))}
        for k in ("actor", "tag", "library_key"):
            if args.get(k):
                qp[k] = args[k]
        if args.get("online_only"):
            qp["online_only"] = "1"
        if self.allowed is not None and qp.get("library_key") and qp["library_key"] not in self.allowed:
            raise PermissionError("该片库不可见。")
        result = self.ctx.query_builder.query_items(qp, user_id=self.uid, sign_fn=lambda iid: {},
                                                    card_style="v1", allowed_library_keys=self.allowed)
        keys = self.visible([r["canonical_key"] for r in result["items"]])
        return {"ok": True, "total": result["total"], "items": [
            fields(r, CARD) for r in result["items"] if r["canonical_key"] in keys
        ]}

    def library(self):
        with self.db.catalog_db() as c:
            libs = []
            for r in c.execute("SELECT library_key,name,provider,root_path,config_json FROM libraries ORDER BY id"):
                if self.allowed is not None and r["library_key"] not in self.allowed:
                    continue
                cfg = json.loads(r["config_json"] or "{}")
                libs.append(dict(fields(r, "library_key name provider"), content_type=cfg.get("content_type", ""),
                                 is_cloud_mount=configured_cloud_mount(r["provider"], r["name"], r["root_path"], cfg)))
            groups = [dict(r) for r in c.execute(
                "SELECT sg.id,sg.group_key,sg.name,count(ci.id) AS item_count FROM smart_groups sg "
                "JOIN group_members gm ON sg.id=gm.group_id JOIN catalog_items ci ON ci.id=gm.item_id "
                "WHERE sg.visibility_mode!='private' AND sg.owner_user_id IN (0,?) AND " + self.condition +
                " GROUP BY sg.id ORDER BY sg.pinned DESC,sg.sort_order,sg.id", (self.uid, *self.params),
            )]
        creators = self.creators({"limit": 12})
        return {"ok": True, "libraries": libs, "smart_groups": groups,
                "creators_summary": {"total": creators["total"], "top": creators["items"]}}

    def health(self):
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT cs.library_key,count(DISTINCT ci.id) AS items,count(*) AS sources,"
                "count(DISTINCT CASE WHEN cs.is_online=1 THEN ci.id END) AS online,"
                "count(DISTINCT CASE WHEN ci.poster_path='' THEN ci.id END) AS missing_poster,"
                "count(DISTINCT CASE WHEN cs.has_external_sub THEN ci.id END) AS external_subtitles "
                "FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id WHERE " + self.condition +
                " GROUP BY cs.library_key ORDER BY cs.library_key", self.params,
            )
            return {"ok": True, "libraries": [dict(r, offline=r["items"] - r["online"]) for r in rows
                                              if self.allowed is None or r["library_key"] in self.allowed]}

    def creators(self, args):
        result = self.ctx.creators.list_creators(user_id=self.uid, owned_only=True, q=args.get("query", ""),
                                                 limit=args.get("limit", 20), offset=args.get("offset", 0),
                                                 allowed_library_keys=self.allowed)
        return {"ok": True, "total": result["total"], "items": [
            fields(r, "id creator_kind name display_name canonical_name aliases platform work_count movie_count "
                      "film_count item_count creator_key count") for r in result["items"]
        ]}

    def actor(self, name):
        # Use only local metadata. Never start a wardrobe analysis from a read tool.
        with self.db.catalog_db() as c:
            actor = c.execute("SELECT canonical_name,aliases_json FROM actors WHERE canonical_name=? OR "
                              "EXISTS (SELECT 1 FROM json_each(aliases_json) WHERE value=?) "
                              "ORDER BY canonical_name=? DESC LIMIT 1", (name, name, name)).fetchone()
            canon = actor[0] if actor else name
            films = c.execute(
                "SELECT ci.id,ci.canonical_key,ci.number,ci.title,ci.release_date,ci.actors_json,ci.tags_json "
                "FROM catalog_items ci WHERE EXISTS(SELECT 1 FROM json_each(ci.actors_json) WHERE value=?) AND "
                + self.condition + " ORDER BY ci.release_date DESC", (canon, *self.params),
            ).fetchall()
        years = [int(r["release_date"][:4]) for r in films if r["release_date"][:4].isdigit()]
        actors = Counter(a for r in films for a in json.loads(r["actors_json"]) if a != canon)
        return {"ok": True, "canonical_name": canon if films else name, "film_count": len(films),
                "aliases": json.loads(actor[1]) if actor and films else [],
                "career_span": {"from_year": min(years), "to_year": max(years)} if years else None,
                "costars": [{"name": a, "shared_films": n} for a, n in actors.most_common(8)],
                "films": [dict(fields(r, CARD), tags=json.loads(r["tags_json"])[:6]) for r in films[:80]]}

    def tags(self, args):
        rows = Counter()
        probe = args.get("query", "").casefold()
        with self.db.catalog_db() as c:
            for r in c.execute("SELECT ci.tags_json FROM catalog_items ci WHERE ci.tags_json!='[]' AND " +
                               self.condition, self.params):
                rows.update(set(x for x in json.loads(r[0] or "[]") if isinstance(x, str) and probe in x.casefold()))
        return page([{"name": tag, "works": n} for tag, n in sorted(rows.items(), key=lambda p: (-p[1], p[0]))], args)

    def related(self, args):
        ck = self.item(args["canonical_key"])["canonical_key"]
        size = args.get("limit", 12)
        similar = self.ctx.discovery.get_item_similar(ck, limit=24, user_id=self.uid, allowed_library_keys=self.allowed)
        series = self.ctx.discovery.get_item_siblings(ck, limit=80, user_id=self.uid, allowed_library_keys=self.allowed)
        keys = self.visible([r["canonical_key"] for r in similar["items"] + series["items"]])
        def project(data):
            return [fields(r, CARD) for r in data["items"] if r["canonical_key"] in keys and r["canonical_key"] != ck][:size]
        return dict(ok=True, similar=project(similar), series=project(series))

    def updates(self, args):
        from server.domains.personal_updates import updates
        data = updates(self.ctx, self.uid, period=args.get("period", "unread"), before=args.get("before", 0),
                       offset_min=args.get("offset_min", 0), read_only=True,
                       visible_keys=lambda keys: self.visible(keys, allow_missing=True))
        return dict(ok=True, items=[fields(x, "id kind read at title number reason status") for x in data["items"]],
                    next_before=data["next_before"], unread=data["unread"], today=data["today"])

    def summary(self, args):
        import datetime as dt
        today = dt.date.today()
        first = today - dt.timedelta(days=args.get("days", 30) - 1)
        with self.db.user_db() as c:
            rows = c.execute(
                "SELECT canonical_key,date,secs,finished FROM stats_daily WHERE user_id=? AND scope='real' "
                "AND date BETWEEN ? AND ?", (self.uid, first.isoformat(), today.isoformat()),
            ).fetchall()
        visible = self.visible({r[0] for r in rows})
        days, finished = Counter(), set()
        for ck, day, seconds, done in rows:
            if ck in visible:
                days[day] += int(seconds)
                if done:
                    finished.add(ck)
        return dict(ok=True, start=first.isoformat(), end=today.isoformat(), works=len(visible), finished=len(finished),
                    seconds=sum(days.values()), days=[dict(date=day, seconds=days[day]) for day in sorted(days)])

    def personal(self, ck):
        with self.db.user_db() as c:
            args = (self.uid, ck)
            marks = {k: bool(c.execute(f"SELECT 1 FROM {tab} WHERE user_id=? AND canonical_key=?", args).fetchone())
                     for k, tab in (("favorite", "favorites"), ("later", "watch_later"))}
            score = c.execute("SELECT score FROM user_ratings WHERE user_id=? AND canonical_key=?", args).fetchone()
            progress = c.execute("SELECT position,duration,played_at,finished,plays FROM history "
                                 "WHERE user_id=? AND canonical_key=?", args).fetchone()
        return dict(ok=True, canonical_key=ck, **marks, score=score[0] if score else 0,
                    progress=dict(progress) if progress else None)

    def saved(self, args, *, history=False):
        kind = args.get("section", "favorites")
        query = {
            "favorites": "SELECT canonical_key,created_at FROM favorites WHERE user_id=? ORDER BY created_at DESC",
            "later": "SELECT canonical_key,created_at FROM watch_later WHERE user_id=? ORDER BY created_at DESC",
            "rated": "SELECT canonical_key,score,updated_at FROM user_ratings WHERE user_id=? ORDER BY updated_at DESC",
        }[kind]
        if history:
            query = ("SELECT canonical_key,position,duration,played_at,file_key,source_stamp FROM history "
                     "WHERE user_id=? AND finished=0 AND position>0 ORDER BY played_at DESC")
        with self.db.user_db() as c:
            entries = c.execute(query, (self.uid,)).fetchall()
        keys = self.visible([r[0] for r in entries])
        result = page([r for r in entries if r[0] in keys], args)
        with self.db.catalog_db() as c:
            titles = dict(c.execute("SELECT canonical_key,title FROM catalog_items WHERE canonical_key IN "
                                    "(SELECT value FROM json_each(?))", (json.dumps([r[0] for r in result["items"]]),)))
        versions = playback_history.sources_for(self.db, titles, self.allowed) if history else {}
        rows = []
        for r in result["items"]:
            out = fields(r, "canonical_key position duration played_at score created_at updated_at")
            out["title"] = titles.get(r[0], "")
            if history:
                out["resume_status"] = playback_history.resume_fields(r, versions[r[0]])["resume_status"]
            rows.append(out)
        return dict(result, items=rows)

    def pool(self, args):
        clauses, params = ["user_id=?"], [self.uid]
        state = args.get("state")
        if state == "new":
            clauses.append("decision IN ('new','pending')")
        elif state:
            clauses.append("decision=?")
            params.append(state)
        else:
            clauses.append("decision!='tombstoned'")
        if args.get("query"):
            clauses.append("(instr(lower(canonical_key),lower(?)) OR instr(lower(title),lower(?)))")
            params.extend([args["query"]] * 2)
        # The normal pool view reconciles the inventory. Reading from an assistant
        # must not change decisions, invoke plugins or emit arrival notifications.
        with self.db.user_db() as c:
            items = c.execute(
                "SELECT id,canonical_key,decision AS state,updated_at,CASE WHEN json_valid(meta_json) THEN "
                "json_extract(meta_json,'$.title') END AS title FROM subscription_pool_items WHERE " +
                " AND ".join(clauses) + " ORDER BY updated_at DESC,id DESC", params,
            ).fetchall()
        keys = self.visible([r["canonical_key"] for r in items], allow_missing=True)
        return page([dict(r) for r in items if r["canonical_key"] in keys], args)

    def subscriptions(self, args):
        data = self.ctx.search_curate.list_radar_subscriptions(user_id=self.uid)
        return page([fields(r, "id kind target_value mode last_sync last_status last_fetched last_added")
                     for r in data["items"]], args)

    def playlists(self):
        s = self.ctx.search_curate
        with self.db.user_db() as c:
            own = c.execute("SELECT id,name,kind FROM collections WHERE user_id=? ORDER BY id DESC LIMIT 100",
                            (self.uid,)).fetchall()
        return dict(ok=True, saved=[dict(r) for r in own],
                    smart=[fields(r, "id name updated_at") for r in s.list_smart_collections(user_id=self.uid)],
                    moments=[fields(r, "id name updated_at") for r in s.list_moment_playlists(
                        user_id=self.uid, allowed_library_keys=self.allowed,
                        private_hidden_ids=self.ctx.smart_groups.get_hidden_item_ids(user_id=self.uid))])

    def dramas(self, args):
        rows = self.ctx.drama_tracker.read(self.me)["items"]
        out = [fields(r, "key title source_name following disabled status reported complete checked_at new_numbers revision")
               for r in rows if r["following"] and (not args.get("unread_only") or r.get("new_numbers"))]
        return page(out, args)

    def downloads(self, args):
        with self.db.user_db() as c:
            queue.check_user(c, self.uid, write=False)
            if args.get("task_id"):
                task = queue.get_task(c, self.uid, args["task_id"])
                if task["canonical_key"] not in self.visible([task["canonical_key"]], allow_missing=True):
                    raise PermissionError("当前账号看不到这项任务。")
                receipts = c.execute(
                    "SELECT revision,state,event,occurred_at FROM download_receipts "
                    "WHERE user_id=? AND task_id=? ORDER BY revision DESC LIMIT ? OFFSET ?",
                    (self.uid, task["task_id"], args.get("limit", 20), args.get("offset", 0)),
                ).fetchall()
                return {"ok": True, "state": task["state"], "items": [dict(r) for r in receipts]}
            groups = {"active": queue.WAIT | queue.SUBMITTED, "completed": {"completed"}, "review": queue.REVIEW}
            states = groups.get(args.get("tab", "active"))
            # Do not SELECT links, account, directory, remote ID or login state.
            rows = c.execute(
                "SELECT task_id,canonical_key,title,state,issue,priority,paused,migration_hold,progress,updated_at,revision "
                "FROM download_tasks WHERE user_id=? ORDER BY priority DESC,legacy_order IS NULL,legacy_order,id",
                (self.uid,),
            ).fetchall()
        keys = self.visible([r["canonical_key"] for r in rows], allow_missing=True)
        items, counts = [], Counter()
        for r in rows:
            if r["canonical_key"] not in keys:
                continue
            counts[r["state"]] += 1
            if states and r["state"] not in states:
                continue
            item = dict(r)
            item["reason"] = queue.REASONS.get(item.pop("issue"), queue.REASONS[r["state"]])
            items.append(item)
        return dict(page(items, args), counts=dict(counts), dispatch_enabled=self.ctx.downloads.dispatch.enabled)

    def jobs(self):
        with self.db.user_db() as c:
            rows = c.execute(
                "SELECT job_id,category,enabled,state,last_run_at,last_ok_at,schedule_mode,consecutive_failures "
                "FROM caretaker_jobs WHERE category='builtin' OR ? ORDER BY category,job_id", (self.me.is_admin,),
            ).fetchall()
            incidents = c.execute(
                "SELECT id,job_id,severity,status,created_at FROM caretaker_incidents WHERE status='open' "
                "AND job_id IN (SELECT job_id FROM caretaker_jobs WHERE category='builtin' OR ?) ORDER BY id DESC LIMIT 20",
                (self.me.is_admin,),
            ).fetchall()
        return dict(ok=True, jobs=[dict(r) for r in rows], incidents=[dict(r) for r in incidents],
                    next="在管理页查看本次影响，按原任务的处理建议核对。")

    def incident(self, args):
        with self.db.user_db() as c:
            row = c.execute(
                "SELECT id,job_id,severity,status,created_at FROM caretaker_incidents WHERE id=? "
                "AND job_id IN (SELECT job_id FROM caretaker_jobs WHERE category='builtin' OR ?)",
                (int(args.get("incident_id", 0)), self.me.is_admin),
            ).fetchone()
        if not row:
            raise PermissionError("找不到可见的提醒。")
        return dict(ok=True, incident=dict(row), next="请在管理页查看对应任务。外部任务由原执行器核对。")

    def triage(self, tid):
        condition = "status IN ('red','yellow')"
        params = []
        if tid is not None:
            condition, params = "id=?", [int(tid)]
        if self.allowed is not None:
            condition += " AND library_key IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(sorted(self.allowed)))
        with self.db.catalog_db() as c:
            rows = c.execute("SELECT id,status,reason_code,updated_at FROM scrape_triage_inbox WHERE " + condition +
                             " ORDER BY updated_at DESC LIMIT 20", params).fetchall()
        if tid is not None and not rows:
            raise PermissionError("找不到可见的诊断。")
        health = self.ctx.scraper.breaker.snapshot_all()
        entries = health.values() if isinstance(health, dict) else health
        return dict(ok=True, open_triage=[dict(r) for r in rows],
                    source_health=[fields(r, "source_id state consecutive_failures last_success_at last_fail_at")
                                   for r in entries if isinstance(r, dict)],
                    next="根据来源的上次成功时间排查，需更换地址时请在站点设置中核对。")

    def duplicates(self, limit):
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT ci.canonical_key,cs.id,cs.library_key,cs.file_size,cs.disc_part FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id=ci.id WHERE cs.is_online=1 AND " + self.condition, self.params,
            ).fetchall()
            known, versions = {}, {}
            for r in rows:
                if self.allowed is None or r["library_key"] in self.allowed:
                    known[r["id"]] = r["canonical_key"]
                    versions.setdefault((r["canonical_key"], r["disc_part"]), []).append(r["file_size"])
            same = [{"canonical_key": key, "version_count": len(sizes), "largest_bytes": max(sizes)}
                    for (key, _), sizes in versions.items() if len(sizes) > 1]
            matches = []
            for d in c.execute("SELECT source_a_id,source_b_id,match_kind,confidence FROM duplicate_candidates "
                               "WHERE status='open' ORDER BY confidence DESC"):
                if d[0] in known and d[1] in known:
                    matches.append(dict(first=known[d[0]], second=known[d[1]], match_kind=d[2], confidence=d[3]))
        return dict(ok=True, upgrade_groups=same[:limit], perceptual_duplicates=matches[:limit],
                    perceptual_duplicate_total=len(matches), note="仅列候选。同一作品可能有多段或不同剪辑，需在主站核对。")

    def run(self, name, args):
        capabilities.validate_extension(name, args)
        if name == "get_access_guide":
            return dict(ok=True, **capabilities.catalog(self.scope), scope=self.scope,
                        issue_fields=["用户要完成的事", "缺少哪一项", "最少读取的内容", "如何撤销", "如何验证"])
        if name == "get_related_items":
            return self.related(args)
        if name == "list_catalog_tags":
            return self.tags(args)
        if name == "get_viewing_summary":
            return self.summary(args)
        if name == "list_personal_updates":
            return self.updates(args)
        if name == "search_library":
            return self.search(args)
        if name in ("list_my_saved", "list_continue_watching"):
            return self.saved(args, history=name == "list_continue_watching")
        if name == "inspect_item_features":
            item = self.detail(args["canonical_key"])["item"]
            return dict(ok=True, canonical_key=item["canonical_key"], has_cover=item["has_cover"],
                        online=sum(bool(s["is_online"]) for s in item["sources"]), sources=len(item["sources"]),
                        subtitles=item["subtitles"], chapters=len((item["chapters"] or {}).get("chapters", [])))
        if name in ("get_my_progress", "set_my_mark", "set_my_rating"):
            key = self.item(args["canonical_key"])["canonical_key"]
            if name == "get_my_progress":
                return self.personal(key)
            return history.change(self, key, args)
        if name == "browse_creators":
            return self.creators(args)
        if name == "list_my_collections":
            return self.playlists()
        if name == "list_subscription_pool":
            return self.pool(args)
        if name == "read_subscriptions":
            return self.subscriptions(args)
        if name == "list_drama_updates":
            return self.dramas(args)
        if name == "mark_drama_seen":
            message = self.ctx.drama_tracker.seen(self.me, args["key"], args["revision"])
            return dict(ok=message.startswith("已标记"), detail=message)
        if name in ("get_download_queue", "get_download_receipts"):
            return self.downloads(args)
        if name == "pause_download":
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                task = queue.get_task(c, self.uid, args["task_id"])
                if task["canonical_key"] not in self.visible([task["canonical_key"]], allow_missing=True):
                    raise PermissionError("当前账号看不到这项任务。")
                row = queue.mutate(c, user_id=self.uid, task_id=args["task_id"], action="pause", revision=args["revision"])
            return dict(ok=True, **fields(row, "task_id paused state revision"))
        if name == "inspect_offline_catalog":
            return dict(ok=True, **fields(self.ctx.scraper.r18.state(), "ready version total stage percent running checked_at"))
        if name == "list_background_jobs":
            return self.jobs()
        if name == "check_library_health":
            return self.health()
        raise ValueError("暂时不支持该工具。")
