"""Public directories, plus private, explicitly requested episode checks."""
from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import wraps

from server.db.connection import utc_now_iso
from server.ingest import drama_catalog as catalog
from server.ingest.drama_art import DramaArt
from server.ingest.short_dramas import DramaError
from server.plugins.site_adapters import sites

BOARD_INTERVAL = 3600
FOLLOW_INTERVAL = 4 * 3600
RETRY_INTERVAL = 15 * 60
MANUAL_INTERVAL = 30
MAX_FOLLOWS = 120
MAX_PREVIEWS = 32
MAX_JOBS = 12
RECEIPT_TTL = 90
_SETTING = "public_drama_boards"
log = logging.getLogger(__name__)


def _stamp(value):
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat() if value else ""


def _encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _setting(conn):
    row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (_SETTING,)).fetchone()
    return row[0] == "true" if row else None


def _due(row, *, now, interval, force=False):
    if not row or not row["attempted_at"]:
        return True
    minimum = MANUAL_INTERVAL if force else RETRY_INTERVAL if row["warning"] else interval
    return now - row["attempted_at"] >= minimum


def _entries(row):
    return json.loads(row["items_json"]) + json.loads(row["older_json"])


def _current(conn):
    rows = {row["source"]: row for row in conn.execute("SELECT * FROM drama_boards")}
    return rows, {item["key"]: catalog.relocate(item) for src in catalog.boards() if src in rows
                  for item in _entries(rows[src])}


def _personal(conn, uid, key):
    return conn.execute("SELECT * FROM drama_tracking WHERE user_id=? AND series_key=?", (uid, key)).fetchone()


def _available(series):
    return bool(series and catalog.detail_board(series))


def _selected(row, current, boards):
    """Prefer the last verified detail link to an older cached index, including after restart."""
    saved = catalog.relocate(json.loads(row["series_json"]))
    latest = current.get(row["series_key"])
    if not latest or (row["following"] and not _available(latest)):
        return saved
    board = boards.get(latest["source"])
    if (board and row["checked_at"] and row["checked_at"] >= board["checked_at"]
            and saved["source"] == latest["source"] and _available(saved)):
        return dict(latest, path=saved["path"], locator=saved.get("locator"))
    return latest


def _retry_kind(state):
    if state:
        if state["warning"]:
            return "board"
        if state["older_warning"] and state["next_page"] > 0:
            return "more"
    return ""


def _episode_status(series, episodes):
    n = series["reported"]
    reported = f"全 {n} 集" if series["complete"] and n else f"更新至 {n} 集" if n else "集数待核对"
    if not episodes:
        return "来源标注 · " + reported if _available(series) else reported
    last = episodes[-1]["number"]
    if len(episodes) != last:
        available = {ep["number"] for ep in episodes}
        gaps = [n for n in range(1, last) if n not in available]
        label = "、".join(map(str, gaps[:4]))
        head = f"来源标注 {n} 集 · " if n > last else ""
        return head + f"列到第 {last} 集 · 来源缺第 {label} 集" + ("等" if len(gaps) > 4 else "")
    if n > last:
        return f"列出 {len(episodes)} 集 · 来源标注 {n} 集"
    return f"已列出 {last} 集" + (" · 已完结" if series["complete"] and last == n else "")


def _merge(previous, incoming):
    """Never drop a known episode or turn a rollback + reappearance into an update."""
    older = {x["number"] for x in previous}
    newer = {x["number"] for x in incoming}
    if not older.issubset(newer):
        raise catalog.Unavailable("来源这次列出的集数变少了，已保留上次记录。稍后可重新核对。")
    return newer - older


def _consistent(fn):
    @wraps(fn)
    def call(self, *args, **kwargs):
        # No I/O in this critical section except the local catalogue transaction.
        with self._lock, catalog.using(sites(self.router).overrides):
            return fn(self, *args, **kwargs)
    return call


class DramaTracker:
    """A single server owns the shared board cache. Reading it never starts a network request."""

    def __init__(self, db, proxy_router, *, assets_dir=None, discovery_enabled=True):
        self.db = db
        self.discovery_enabled = discovery_enabled
        self.router = proxy_router
        self.art = DramaArt(assets_dir, proxy_router) if assets_dir is not None else None
        self._art_checked = set()
        plugins = getattr(proxy_router, "site_rules", None)
        self._lock = plugins.lock if plugins else threading.RLock()
        self._sources = {}
        if plugins:
            plugins.on_change = self.rules_changed
        self._workers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="drama-check")
        self._jobs = {}
        # A short-lived receipt is enough for the existing polling clients. No viewing data here.
        self._repairs = {}
        self._closed = False

    def rules_changed(self, site):
        if not site.startswith("drama."):
            return
        source = site[6:]
        # Revocation also covers an A -> B -> A transition during a single fetch.
        with self._lock:
            self._art_checked.discard(source)
            if self.art:
                self.art.revoke(source)
            for key in [k for k, v in self._sources.items() if v == source]:
                self._jobs.pop(key, None)
                self._repairs.pop(key, None)
                self._sources.pop(key, None)

    def close(self):
        with self._lock:
            self._closed = True
            self._jobs.clear()
        if self.art:
            self.art.close()
        self._workers.shutdown(wait=True, cancel_futures=True)

    def _manual_check(self, key):
        now = time.monotonic()
        self._repairs = {k: v for k, v in self._repairs.items() if now - v[0] < RECEIPT_TTL}
        if key in self._jobs:
            return "正在核对这一项，请稍候。"
        if key in self._repairs:
            remaining = MANUAL_INTERVAL - int(now - self._repairs[key][0])
            if remaining > 0:
                return f"刚刚重试过，{remaining} 秒后可以再试。"
        if self._closed or len(self._jobs) >= MAX_JOBS or len(self._repairs) >= 512:
            return "正在核对其他短剧，请稍后重试。"
        return ""

    def _enqueue(self, key, fetch, store, *, repair=False, ticket=None, source=None):
        """Caller owns the lock. A revoked job's result must not update any timestamp."""
        if not self.discovery_enabled or self._closed or key in self._jobs or len(self._jobs) >= MAX_JOBS:
            return False
        ticket = self._jobs[key] = ticket or object()
        self._sources = {k: v for k, v in self._sources.items() if k in self._jobs or k in self._repairs}
        self._sources[key] = source or key[1]
        if repair:
            self._repairs[key] = (time.monotonic(), "")

        def run():
            try:
                with self._lock:
                    if self._jobs.get(key) is not ticket:
                        return
                try:
                    rows, warning = fetch(), ""
                except catalog.Unavailable as exc:
                    rows, warning = None, str(exc)
                except Exception:
                    rows, warning = None, "暂时连不上来源，稍后可再查。"
                with self._lock:
                    if self._jobs.get(key) is ticket:
                        with self.db.user_db() as conn:
                            conn.execute("BEGIN IMMEDIATE")
                            if _setting(conn):
                                receipt = store(conn, rows, warning, int(time.time()))
                            else:
                                return
                        # Only acknowledge committed results while this request still owns the slot.
                        if self.art and key[0] == "board" and receipt:
                            covers = getattr(rows, "covers", None)
                            if covers is not None:
                                # A repair can target just one series. Do not touch siblings,
                                # including their pending state and previous receipts.
                                expected = getattr(rows, "repair_keys", None)
                                if expected is None:
                                    expected = {x["key"] for x in rows}
                                here = {x["key"] for x in rows}
                                self.art.note(expected - here, "moved")
                                self.art.note((expected & here) - covers.keys(), "absent")
                                self.art.queue(key[1], catalog.boards().get(key[1]), covers,
                                               alternates=getattr(rows, "alternates", None))
                        if repair:
                            self._repairs[key] = (time.monotonic(), receipt or "")
                        elif key in self._repairs:
                            self._repairs[key] = (self._repairs[key][0], "")
            except Exception as exc:
                # Do not log titles, URLs, headers or provider error bodies.
                log.warning("Could not record short series check (%s)", type(exc).__name__)
                with self._lock:
                    if repair and self._jobs.get(key) is ticket:
                        self._repairs[key] = (time.monotonic(), "本次结果未能保存，原记录不变。")
            finally:
                with self._lock:
                    if self._jobs.get(key) is ticket:
                        self._jobs.pop(key, None)

        self._workers.submit(copy_context().run, run)
        return True

    def _board(self, source, *, repair=False):
        def save(conn, rows, warning, now):
            conn.execute("INSERT OR IGNORE INTO drama_boards(source) VALUES(?)", (source,))
            if warning:
                conn.execute("UPDATE drama_boards SET attempted_at=?,warning=? WHERE source=?",
                             (now, warning, source))
                return
            old = conn.execute("SELECT * FROM drama_boards WHERE source=?", (source,)).fetchone()
            same = ([it["key"] for it in json.loads(old["items_json"])] == [it["key"] for it in rows])
            # A moving first page invalidates old offsets. Tracked titles have their own snapshots.
            if not same or old["older_json"] == "[]":
                conn.execute("UPDATE drama_boards SET older_json='[]',next_page=?,older_warning='',"
                             "older_retry_at=0 WHERE source=?", (getattr(rows, "next_page", 0), source))
            conn.execute("UPDATE drama_boards SET items_json=?,checked_at=?,attempted_at=?,warning='' "
                         "WHERE source=?", (_encode(rows), now, now, source))

            return f"已重新读到 {len(rows)} 条目录。"

        return self._enqueue(("board", source), lambda: catalog.fetch_board(self.router, source), save,
                             repair=repair)

    @_consistent
    def more(self, user):
        if not user.is_admin:
            raise PermissionError
        with self._lock, self.db.user_db() as conn:
            if not _setting(conn):
                raise DramaError("站外更新已暂停，请管理员恢复后再查。")
            # Keep each source's own position. A provider in backoff must not block its neighbours.
            rows = [row for row in conn.execute(
                "SELECT * FROM drama_boards WHERE next_page > 0 ORDER BY next_page,source"
            ) if row["source"] in catalog.boards() and catalog.boards()[row["source"]].next_path]
            if not rows:
                return "目前可核对的页面都已列出。"
            ready = [row for row in rows if row["older_retry_at"] <= time.time()]
            if not ready:
                return "上次没有读到更早的剧目，请稍后再试。"
            row = next((r for r in ready if ("board", r["source"]) not in self._jobs), None)
            if row is None:
                return "正在查询其他剧目，请稍后再试。"
            src, page = row["source"], row["next_page"]

            if not self._older(src, page):
                return "正在查询其他剧目，请稍后再试。"
        return ""

    @staticmethod
    def _cover_pages(state):
        """Only a page number previously observed by this server may be revisited."""
        pages = {x["key"]: 1 for x in json.loads(state["items_json"])}
        for x in json.loads(state["older_json"]):
            page = x.get("cover_page")
            if type(page) is int and 2 <= page <= catalog.MAX_PAGES:
                pages.setdefault(x["key"], page)
        return pages

    def _repair_covers(self, source, state, cover_key=""):
        if not self.art:
            return False
        pages = self._cover_pages(state)
        if cover_key and cover_key not in pages:
            raise DramaError("这部剧已不在该来源的当前目录中，请先刷新。")
        wanted = [cover_key] if cover_key else pages
        keys = [k for k in wanted if self.art.state(k)[2]]
        if not keys:
            return False
        # One action reads one public directory page, even after deep pagination.
        page = pages[keys[0]]
        requested = {k for k in keys if pages[k] == page}

        def save(conn, rows, warning, now):
            if warning or not rows:
                return "暂时取不到图片地址，原来的目录与封面都保留。"
            if not hasattr(rows, "covers"):
                return "来源暂时没有可补的图片。"
            rows.repair_keys = requested
            rows.covers = {k: v for k, v in rows.covers.items() if k in requested and not self.art.path(k)}
            return "已重新读取封面地址。" if rows.covers else "来源暂时没有可补的图片。"

        def fetch():
            if page == 1:
                return catalog.fetch_board(self.router, source)
            return catalog.fetch_older(self.router, source, page)

        return self._enqueue(("board", source), fetch, save, repair=True)

    def _older(self, src, page, *, repair=False):
        def save(db, rows, warning, now):
            state = db.execute("SELECT * FROM drama_boards WHERE source=?", (src,)).fetchone()
            if not state or page != state["next_page"]:
                return
            if warning:
                db.execute("UPDATE drama_boards SET older_warning=?,older_retry_at=? WHERE source=?",
                           ("更早的剧目暂时查不到，已保留当前列表，稍后可重试。", now + MANUAL_INTERVAL, src))
                return
            keys = {it["key"] for it in _entries(state)}
            new = [dict(it, cover_page=page) for it in rows if it["key"] not in keys]
            older = json.loads(state["older_json"]) + new
            db.execute("UPDATE drama_boards SET older_json=?,next_page=?,older_warning=?,"
                       "older_retry_at=0 WHERE source=?",
                       (_encode(older), rows.next_page if new else 0,
                        "" if new else "来源返回了重复页面，已停止翻页。", src))
            return f"已补回 {len(new)} 条更早的剧目。" if new else ""

        return self._enqueue(("board", src), lambda: catalog.fetch_older(self.router, src, page), save,
                             repair=repair)

    @_consistent
    def retry(self, user, source, *, covers_only=False, cover_key=""):
        """Retry exactly the requested resource. Never activate a source or select a host."""
        if not user.is_admin:
            raise PermissionError
        if cover_key and not covers_only:
            raise DramaError("补封面请从剧目卡片进入。")
        with self._lock, self.db.user_db() as conn:
            if not _setting(conn):
                raise DramaError("站外更新已暂停，请管理员恢复后再查。")
            board = catalog.boards().get(source)
            if not board:
                raise DramaError("这个来源已停用，其他来源仍可使用。")
            state = conn.execute("SELECT * FROM drama_boards WHERE source=?", (source,)).fetchone()
            if message := self._manual_check(("board", source)):
                return message
            if covers_only:
                if state and self._repair_covers(source, state, cover_key):
                    return "正在补封面，剧目和追更不变。"
                return "目前没有可重试的封面，剧目和追更不变。"
            kind = _retry_kind(state)
            if kind == "more" and board.next_path:
                queued = self._older(source, state["next_page"], repair=True)
            elif kind == "board":
                queued = self._board(source, repair=True)
            else:
                return "该来源目前没有需要重试的页面。"
            return "" if queued else "正在核对其他短剧，请稍后重试。"

    def _episodes(self, row, series, *, repair=False):
        uid, key = row["user_id"], row["series_key"]

        def fetch():
            target = catalog.refreshed_series(self.router, series) if repair else series
            if repair:
                # The extra index read may have outlived a pause, cancel or shutdown.
                with self._lock:
                    if self._jobs.get(job) is not ticket:
                        return None
            return target, catalog.fetch_episodes(self.router, target)

        def save(conn, result, warning, now):
            state = _personal(conn, uid, key)
            if not state or state["id"] != row["id"]:
                return
            previous = json.loads(state["episodes_json"])
            if result:
                target, episodes = result
                try:
                    additions = _merge(previous, episodes)
                except catalog.Unavailable as exc:
                    warning = str(exc)
            if warning:
                conn.execute("UPDATE drama_tracking SET attempted_at=?,warning=? WHERE id=?",
                             (now, warning, state["id"]))
                return
            unread = set(json.loads(state["unread_json"]))
            if state["following"] and state["armed"]:
                unread.update(additions)
            conn.execute(
                "UPDATE drama_tracking SET series_json=?,episodes_json=?,unread_json=?,checked_at=?,"
                "attempted_at=?,warning='',armed=following,revision=? WHERE id=?",
                (_encode(catalog.remember(target, episodes)), _encode(episodes), _encode(sorted(unread)), now, now,
                 secrets.randbits(50) + 1, state["id"]),
            )

            if repair:
                old = {ep["number"]: ep["page_url"] for ep in previous}
                changed = sum(ep["number"] in old and ep["page_url"] != old[ep["number"]] for ep in episodes)
                if changed:
                    return f"已更新 {changed} 个分集的资料。"
                if additions:
                    return f"已找到 {len(additions)} 个分集的资料。"
                return "已核对，分集资料链接未变。"

        job = ("show", uid, key)
        ticket = object()
        return self._enqueue(job, fetch, save, repair=repair, ticket=ticket, source=series["source"])

    def _queue_boards(self, conn, force=False):
        rows, _ = _current(conn)
        now = int(time.time())
        queued = 0
        for source in catalog.boards():
            state = rows.get(source)
            # Upgrade cold directories on a deliberate admin visit, never on a GET or server start.
            cold = (self.art and state and not state["warning"] and source not in self._art_checked
                    and any(not self.art.path(x["key"]) for x in json.loads(state["items_json"])))
            if (_due(state, now=now, interval=BOARD_INTERVAL, force=force or cold)
                    and self._board(source)):
                self._art_checked.add(source)
                queued += 1
        return queued

    @_consistent
    def visit(self, user, *, refresh=False, enabled=None):
        if not user.is_admin:
            raise PermissionError
        # Activation is an explicit POST from this feature, never a side effect of starting AVera.
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = _setting(conn)
            if enabled is not None or active is None:
                active = enabled is not False
                conn.execute(
                    "INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                    (_SETTING, _encode(active), utc_now_iso()),
                )
            if not active:
                self._jobs.clear()
                if self.art:
                    self.art.revoke()
                self._repairs.clear()
                return "站外更新已暂停，保留上次结果和个人追更。" if enabled is False else ""
            queued = self._queue_boards(conn, force=refresh or enabled is True)
            if refresh:
                queued += self._queue_follows(conn, uid=user.user_id, force=True)
                # Keep manual fan-out bounded too. Queue remaining due titles durably so that
                # a refresh of a longer list does not silently stop at the first four.
                boards, current = _current(conn)
                later = [row for row in conn.execute(
                    "SELECT * FROM drama_tracking WHERE user_id=? AND following=1",
                    (user.user_id,),
                ) if ("show", user.user_id, row["series_key"]) not in self._jobs and
                    _due(row, now=int(time.time()), interval=FOLLOW_INTERVAL, force=True)
                    and _available(_selected(row, current, boards))]
                if later:
                    conn.executemany("UPDATE drama_tracking SET attempted_at=0 WHERE id=?",
                                     [(row["id"],) for row in later])
                    return f"还有 {len(later)} 部已排队，关掉页面后服务器会继续核对。"
                if not queued:
                    return "刚刚查过或正在查询，已有结果会保留。"
        return ""

    def _queue_follows(self, conn, uid=None, *, force=False):
        now = int(time.time())
        args = (uid,) if uid is not None else ()
        query = "SELECT * FROM drama_tracking WHERE following=1"
        if uid is not None:
            query += " AND user_id=?"
        query += " ORDER BY attempted_at,id"
        count = 0
        boards, current = _current(conn)
        for row in conn.execute(query, args):
            if count >= 4 or len(self._jobs) >= MAX_JOBS:
                break
            if _due(row, now=now, interval=FOLLOW_INTERVAL, force=force):
                series = _selected(row, current, boards)
                if _available(series):
                    count += int(self._episodes(row, series))
        return count

    @_consistent
    def tick(self):
        """The daemon only contacts sites for a deliberate follow, including off-chart works."""
        with self._lock, self.db.user_db() as conn:
            if self._closed or not _setting(conn):
                return 0
            return self._queue_follows(conn)

    @_consistent
    def select(self, user, key, *, following=None, refresh=False, repair=False):
        uid = user.user_id
        if following is None and not user.is_admin:
            raise PermissionError
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = _personal(conn, uid, key)
            job = ("show", uid, key)
            if following is False:
                self._jobs.pop(job, None)
                self._repairs.pop(job, None)
                conn.execute("DELETE FROM drama_tracking WHERE user_id=? AND series_key=?", (uid, key))
                return "已取消追更，订阅池不受影响。"
            if not _setting(conn):
                raise DramaError("站外更新已暂停，请管理员恢复后再查。")
            boards, public = _current(conn)
            series = public.get(key)
            if state and (series or state["following"]):
                series = _selected(state, public, boards)
            if not _available(series):
                raise DramaError("这条记录没有可核对的剧目页，请刷新目录后再选。")
            if repair and (notice := self._manual_check(job)):
                return notice
            if following and state and state["following"]:
                return ""
            if following and conn.execute(
                "SELECT count(*) FROM drama_tracking WHERE user_id=? AND following=1", (uid,),
            ).fetchone()[0] >= MAX_FOLLOWS:
                raise DramaError("追更已满，请先取消不再追的短剧。")
            if not state:
                conn.execute(
                    "INSERT INTO drama_tracking(user_id,series_key,series_json,following) VALUES(?,?,?,?)",
                    (uid, key, _encode(catalog.remember(series)), int(bool(following))),
                )
                state = _personal(conn, uid, key)
                conn.execute(
                    "DELETE FROM drama_tracking WHERE id IN (SELECT id FROM drama_tracking WHERE user_id=? "
                    "AND following=0 ORDER BY id DESC LIMIT -1 OFFSET ?)", (uid, MAX_PREVIEWS),
                )
            elif following:
                # A recent preview is a baseline. Older data must be reconciled without a retroactive alert.
                armed = int(bool(state["checked_at"]) and not state["warning"] and
                            time.time() - state["checked_at"] < FOLLOW_INTERVAL)
                conn.execute("UPDATE drama_tracking SET following=1,armed=? WHERE id=?", (armed, state["id"]))
            if user.is_admin and job not in self._jobs:
                if repair or _due(state, now=int(time.time()), interval=FOLLOW_INTERVAL, force=refresh):
                    if not self._episodes(state, series, repair=repair):
                        if not following:
                            raise DramaError("正在核对其他短剧，请稍后重试。")
                elif refresh:
                    return "刚刚核对过，请稍后再试。"
        return "已追更，核对到新集时会出现在个人动态里。" if following else ""

    def seen(self, user, key, revision):
        with self.db.user_db() as conn:
            cur = conn.execute(
                "UPDATE drama_tracking SET unread_json='[]' WHERE user_id=? AND series_key=? "
                "AND following=1 AND revision=?", (user.user_id, key, revision),
            )
        return "已标记这次更新。" if cur.rowcount else "选集已变化，请先查看最新结果。"

    @_consistent
    def read(self, user, message=""):
        uid = user.user_id
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN")
            active = _setting(conn)
            rows, items = _current(conn)
            private = {}
            for row in conn.execute("SELECT * FROM drama_tracking WHERE user_id=?", (uid,)):
                key = row["series_key"]
                private[key] = row
                if row["following"] or key in items:
                    items[key] = _selected(row, items, rows)
            jobs = set(self._jobs)
            now = time.monotonic()
            receipts = {k: v[1] for k, v in self._repairs.items() if v[1] and now - v[0] < RECEIPT_TTL}
        boards, visible = [], []
        pending = 0
        cover_pages = {}
        for src, board in catalog.boards().items():
            state = rows.get(src)
            kind = _retry_kind(state)
            count = len(_entries(state)) if state else 0
            summary = ""
            if kind == "board":
                summary = f"保留上次 {count} 条" if count else "目录暂不可用"
            elif kind == "more":
                summary = "较早一页待补"
            pages = self._cover_pages(state) if state and self.art else {}
            cover_pages[src] = pages
            coverage = self.art.coverage(pages) if pages else {}
            boards.append(dict(source=src, name=board.name, reference=not board.detail, checking=("board", src) in jobs,
                               checked_at=_stamp(state["checked_at"]) if state else "",
                               warning=(state["warning"] or state["older_warning"]) if state else "",
                               retry=kind, issue=summary, notice=receipts.get(("board", src), ""), count=count, **coverage))
        for key, item in items.items():
            state = private.get(key)
            board = catalog.boards().get(item["source"])
            reference = bool(board and not board.detail and not item["path"])
            disabled = not reference and not _available(item)
            episodes = json.loads(state["episodes_json"]) if state else []
            warning = state["warning"] if state else ""
            if not disabled and state and episodes:
                episodes = catalog.verified_links(item, json.loads(state["series_json"]), episodes)
            if disabled:
                # Keep numbers and unread state. Never send an obsolete address to any client.
                episodes = [dict(number=ep["number"], page_url="") for ep in episodes]
                warning = "这个来源已停用，追更和上次记录仍保留。" if state and state["following"] else "原入口已停用。"
            if (active and not disabled and state and state["following"] and not state["attempted_at"]
                    and ("show", uid, key) not in jobs):
                pending += 1
            cover_state, cover_hint, retryable = self.art.state(key) if self.art else ("missing", "", False)
            visible.append(dict(
                **({"theme": item["theme"]} if item.get("theme") else {}),
                cover_state=cover_state, cover_hint=cover_hint,
                cover_retryable=bool(retryable and active and user.is_admin and not disabled
                                     and key in cover_pages.get(item["source"], {})),
                key=key, title=item["title"], source=item["source"], source_name=board.name if board else "原来源",
                reported=item["reported"], complete=item["complete"], rank=item["rank"],
                reference=reference, disabled=disabled, status=_episode_status(item, episodes),
                site_origin=board.origin if not disabled and not reference else "",
                page_url=board.origin + item["path"] if not disabled and not reference else "",
                episodes=episodes, following=bool(state and state["following"]),
                checking=("show", uid, key) in jobs,
                checked_at=_stamp(state["checked_at"]) if state else "",
                new_numbers=json.loads(state["unread_json"]) if state else [],
                warning=warning, notice="" if disabled else receipts.get(("show", uid, key), ""),
                revision=state["revision"] if state else 0,
            ))
        # Keep reminders, follows and reference charts in their existing order. Mix only the
        # ordinary directory so a single slow or broken source cannot occupy the first screen.
        offsets = {}

        def order(item):
            position = 0
            if not item["reference"] and not item["following"] and not item["new_numbers"]:
                source = item["source"]
                position = offsets.get(source, 0)
                offsets[source] = position + 1
            return (not bool(item["new_numbers"]), not item["following"], item["reference"], position)

        visible.sort(key=order)
        # A title match is navigation, never a substitute for a follow or an episode mapping.
        by_title = {}
        for it in visible:
            if it["page_url"]:
                by_title.setdefault(it["title"].casefold(), {}).setdefault(it["source"], it["key"])
        for it in visible:
            if not it["reference"]:
                it["same_title"] = [candidate for source, candidate in by_title.get(
                    it["title"].casefold(), {}).items() if source != it["source"]]
        return dict(items=visible, boards=boards, can_fetch=user.is_admin, active=active, supports_repair=True, supports_site_rules=True,
                    checking=any(x["checking"] for x in boards + visible),
                    covers_pending=bool(self.art and self.art.pending),
                    pending=pending, more=any(row["next_page"] > 0 and src in catalog.boards()
                                              and catalog.boards()[src].next_path for src, row in rows.items()),
                    unread=sum(bool(x["new_numbers"]) for x in visible), message=message)
