"""One decision per site. A signed recommendation never grants permission to send data."""
from __future__ import annotations

import copy
import json
import re
import secrets
import threading
import time
from types import MappingProxyType
from urllib.parse import urlsplit

from server.db.connection import utc_now_iso
from server.plugins import site_covers, site_updates as packages
from server.plugins.site_adapters import (
    DEFAULTS, EMPTY, SITE_ID, SiteError, SiteSnapshot, bounded, builtin, expect, origin_allowed,
)

_SETTING = "site_adapters.v1"
MAX_FEEDS = 4
MAX_PENDING = 64
MAX_ADDITIONS = 16
CHECK_INTERVAL = 12 * 3600


def _valid_version(site, record):
    if record is None:
        return DEFAULTS.get(site)
    data = packages.verify(record)
    expect(data["id"] == site)
    return data


def _version(record, site):
    return record["plugin"]["version"] if record else int(site in DEFAULTS)


def _stored_version(site, item, name, address):
    record = item[name]
    _valid_version(site, record)
    if record is not None:
        expect(packages.fingerprint(record) == item.get("owner"))
    if item.get(address) is not None:
        expect((record or site in DEFAULTS) and origin_allowed(item[address]))


def _usable_page(row, source):
    """A damaged optional directory cache must never block a local version change."""
    if not isinstance(row, dict) or row.get("source") != source:
        return False
    for field in ("next_page", "checked_at"):
        if type(row.get(field)) is not int or not 0 <= row[field] < 2**63:
            return False
    for field in ("items_json", "older_json"):
        try:
            entries = json.loads(row.get(field))
        except (ValueError, TypeError, RecursionError):
            return False
        if not isinstance(entries, list) or any(not isinstance(it, dict) for it in entries):
            return False
    return True


def _scope(site, data):
    if site in DEFAULTS:
        return DEFAULTS[site]["uses"]
    return ["短剧追更" if "grid" in (data or {}).get("board", {}) else "短剧榜单"]


def _entry(site, state):
    active = state.get("active")
    spec = active["plugin"] if active else DEFAULTS.get(site)
    prev = state.get("previous")
    prior = prev["plugin"] if prev else DEFAULTS.get(site)
    return dict(**site_covers.description(site, state),
                id=site, name=(spec or prior or {}).get("name", state.get("name", site)), uses=_scope(site, spec or prior),
                origin=state.get("address") or (spec or {}).get("origin", ""), version=_version(active, site),
                declared_origin=(spec or {}).get("origin", ""), custom_origin=bool(state.get("address")),
                bundled=site in DEFAULTS, builtin_origin=DEFAULTS.get(site, {}).get("origin", ""),
                can_unpin=bool(not active and state.get("owner")),
                installed=active is not None, paused=bool(state.get("paused")),
                note=active["plugin"]["note"] if active else ("随 AVera 提供" if spec else "已移除，记录仍保留"),
                author=active["author"] if active else ("AVera" if spec else ""),
                fingerprint=packages.fingerprint(active) if active else "",
                base=state.get("base", "builtin"), changed_at=state.get("changed_at", ""),
                can_rollback="previous" in state,
                previous_version=_version(prev, site), previous_origin=state.get("previous_address") or (prior or {}).get("origin", ""))


def _summary(candidate, state):
    record = candidate["record"]
    p = record["plugin"]
    site = p["id"]
    current = _entry(site, state)
    old = state["active"]["plugin"] if state.get("active") else DEFAULTS.get(site, {})
    changed = []
    if current["origin"] != p["origin"]:
        changed.append("更换域名" if current["origin"] else "新增站点")
    for k, label in [("path", "目录"), ("detail", "详情"), ("episode", "分集"), ("next", "翻页")]:
        if p.get("board", {}).get(k) != old.get("board", {}).get(k):
            changed.append(label)
    covers = p.get("board", {}).get("cover_origins", [])
    if covers != old.get("board", {}).get("cover_origins", []):
        changed.append("封面来源 " + ("、".join(v[8:] for v in covers) or "仅本站"))
    if p.get("board") != old.get("board"):
        changed.append("页面识别")
    if p.get("routes", {}) != old.get("routes", {}):
        changed.append("访问路径")
    if p.get("markers", {}) != old.get("markers", {}):
        changed.append("页面标记")
    return dict(id=site, name=p["name"], origin=p["origin"], uses=_scope(site, p),
                author=record["author"], fingerprint=packages.fingerprint(record), note=p["note"],
                version=p["version"], from_version=current["version"], from_origin=current["origin"],
                digest=packages.digest(record), base=current["base"], changes=changed or ["规则修订"],
                known=bool(state.get("owner")), via=candidate["via"], message=candidate.get("message", ""),
                checked=candidate.get("checked", False), busy=bool(candidate.get("busy")),
                routes=p.get("routes", {}), markers=p.get("markers", {}), probe=p.get("probe", {}).get("path", p.get("board", {}).get("path", "")))


def _probe_public(router, plugin):
    from server.ai.vision import public_fetch
    probe = plugin["probe"]
    target = plugin["origin"] + probe["path"]
    code, _, data = public_fetch(router, target, limit=2_000_000, timeout=7.0, follow_redirects=False,
                                 headers={"Accept": "text/html,application/json,application/xml,text/plain"})
    expect(code == 200 and probe["contains"].casefold() in data.decode("utf-8", errors="replace").casefold(),
           "站点没有返回约定的公开内容。请稍后重试或联系维护者，原版仍在使用。")
    return "公开页面与规则中的识别文字相符。未发送片名、账号或密钥。", None


def _probe_drama(db, router, plugin):
    from server.ingest import drama_catalog as catalogue
    site = plugin["id"]
    source = site[6:]
    with catalogue.using({site: plugin}):
        page = catalogue.fetch_board(router, source)
        expect(page, "没有可核对的目录，已保留原版。")
        with db.user_db() as conn:
            existing = conn.execute("SELECT items_json,older_json FROM drama_boards WHERE source=?", (source,)).fetchone()
        # Compare only public, already cached data. Never send the user's follows to an untested site.
        known = {}
        if existing:
            for name in ("items_json", "older_json"):
                for x in json.loads(existing[name]):
                    match = x.get("locator") or catalogue.remember(catalogue.relocate(x)).get("locator")
                    if match:
                        known[match["id"]] = x["key"]
        for x in page:
            identifier = (x.get("locator") or {}).get("id")
            expect(identifier not in known or known[identifier] == x["key"],
                   "同一站内编号对应了不同剧名。请核对版本，原站点未变。")
        detail = ""
        if "detail" in plugin["board"]:
            episodes = catalogue.fetch_episodes(router, page[0])
            expect(episodes, "未读到可核对的分集，暂不更新。")
            # Regressions in a known public title are a reason to reject a migration.
            sample = page[0]
            with db.user_db() as conn:
                previous = conn.execute("SELECT episodes_json FROM drama_tracking WHERE series_key=?", (sample["key"],)).fetchall()
            got = {ep["number"] for ep in episodes}
            expect(all({x["number"] for x in json.loads(row[0])} <= got for row in previous),
                   "试读时发现旧集数缺失，已保留原版。请维护者核对选集规则。")
            detail = f" · 样本 {len(episodes)} 集"
        if getattr(page, "next_page", 0):
            older = catalogue.fetch_older(router, source, page.next_page)
            expect({x["key"] for x in older} - {x["key"] for x in page}, "分页内容与首页重复，已保留原版。")
            detail += " · 翻页正常"
        return f"目录 {len(page)} 条{detail}。未验证视频播放。", page


class SiteRules:
    """Application-scoped state. Checking, trying and applying are distinct operations."""

    def __init__(self, db, router):
        self.db = db
        self.router = router
        self.lock = threading.RLock()
        self.on_change = None
        self._busy = False
        self._pending = {}
        self._offers = {}
        self._trials = {}
        self._cover_trials = {}
        self._next_check = 0.0
        self._issues = []
        self._checked_at = ""
        self._boot = []
        self._state = self._load()
        self.snapshot = EMPTY
        self._publish()

    def _load(self):
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (_SETTING,)).fetchone()
        fresh = {"sites": {}, "feeds": {}}
        if not row:
            return fresh
        try:
            old = json.loads(row[0])
            expect(isinstance(old, dict) and isinstance(old.get("sites"), dict) and isinstance(old.get("feeds"), dict))
        except (TypeError, ValueError, RecursionError):
            self._boot.append("站点配置无法读取，已使用内置版。请核对备份后重新检查。")
            return fresh
        for site, item in old["sites"].items():
            try:
                expect(isinstance(item, dict) and "active" in item)
                expect(re.fullmatch(SITE_ID, site) and (site in DEFAULTS or site.startswith("drama.")))
                expect(re.fullmatch(r"[0-9a-f]{24}", item["base"]))
                expect(type(item.get("highest", 0)) is int and 0 <= item.get("highest", 0) <= 2_147_483_647)
                expect(type(item.get("paused", False)) is bool)
                if "owner" in item:
                    expect(re.fullmatch(r"[0-9a-f]{64}", item["owner"]))
                if site not in DEFAULTS:
                    expect(bounded(item.get("name"), 48))
                _stored_version(site, item, "active", "address")
                site_covers.validate(site, item)
                # A broken backup must not take a verified live revision offline.
                if "previous" in item:
                    try:
                        _stored_version(site, item, "previous", "previous_address")
                    except (TypeError, KeyError, ValueError, RecursionError):
                        item.pop("previous")
                        item.pop("previous_address", None)
                        self._boot.append("一个站点的旧版无法核对，当前版本仍可用。需要旧版时请检查备份。")
                fresh["sites"][site] = item
            except (TypeError, KeyError, ValueError, RecursionError):
                self._boot.append("一份已装规则损坏，已隔离。其余站点仍可用，请重新获取该规则。")
        for fid, feed in old["feeds"].items():
            try:
                packages.channel_url(feed["address"])
                expect(re.fullmatch(r"[0-9a-f]{24}", fid) and re.fullmatch(r"[0-9a-f]{64}", feed["key"]))
                expect(bounded(feed["author"], 64))
                fresh["feeds"][fid] = feed
            except (KeyError, TypeError, ValueError):
                self._boot.append("一条更新订阅无法识别，已停止检查。请重新添加。")
        return fresh

    def _publish(self):
        overrides = {}
        for site, entry in self._state["sites"].items():
            if entry.get("paused") and site.startswith("drama."):
                overrides[site] = None
            elif entry.get("address"):
                data = entry["active"]["plugin"] if entry["active"] else builtin(site)
                overrides[site] = dict(data, origin=entry["address"])
            elif entry["active"]:
                overrides[site] = entry["active"]["plugin"]
            if not entry.get("paused") and entry.get("extra_images"):
                overrides[site] = site_covers.effective(site, entry)
        self.snapshot = SiteSnapshot(MappingProxyType(overrides), self.snapshot.generation + 1)

    def _commit(self, fresh, site=None, page=None, *, images_only=False):
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO app_settings(key,value_json,updated_at,is_secret) VALUES(?,?,?,1) "
                         "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
                         "updated_at=excluded.updated_at,is_secret=1",
                         (_SETTING, packages.canonical(fresh).decode(), utc_now_iso()))
            if site and site.startswith("drama.") and not images_only:
                self._catalogue(conn, site, self._state["sites"].get(site, {}), fresh["sites"][site], page)
        self._state = fresh
        if site:
            self._cover_trials = {k: v for k, v in self._cover_trials.items() if k[1] != site}
            self._publish()
            if self.on_change:
                self.on_change(site)

    @staticmethod
    def _catalogue(conn, site, old, new, page):
        # Cache only public lists. A restoration is local even when the old site is now offline.
        # Keep at most the addresses reachable via rollback, clear-address and reset.
        source = site[6:]
        cache = _SETTING + ".pages." + source

        def identity(record, override=None):
            spec = record["plugin"] if record else DEFAULTS.get(site)
            if spec:
                return packages.digest([_version(record, site), override or spec["origin"]])
            return ""

        before = identity(old.get("active"), old.get("address"))
        after = identity(new.get("active"), new.get("address"))
        if before == after:
            conn.execute("UPDATE drama_boards SET attempted_at=0 WHERE source=?", (source,))
            return
        row = conn.execute("SELECT * FROM drama_boards WHERE source=?", (source,)).fetchone()
        backup = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (cache,)).fetchone()
        try:
            history = json.loads(backup[0]) if backup else {}
            if not isinstance(history, dict):
                history = {}
        except (ValueError, TypeError, RecursionError):
            history = {}
        if row and before and row["items_json"] != "[]":
            history[before] = dict(row)
        last_good = history.pop(after, None)
        keep = {identity(None), identity(new["active"]), identity(new.get("previous")),
                identity(new.get("previous"), new.get("previous_address"))}
        history = {key: data for key, data in history.items() if key and key in keep}
        if history:
            conn.execute("INSERT INTO app_settings(key,value_json,updated_at,is_secret) VALUES(?,?,?,1) "
                         "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                         (cache, json.dumps(history, ensure_ascii=False), utc_now_iso()))
        elif backup:
            conn.execute("DELETE FROM app_settings WHERE key=?", (cache,))

        # Installing or previewing a rule is not consent to start lookups or fill a paused catalogue.
        pref = conn.execute("SELECT value_json FROM app_settings WHERE key='public_drama_boards'").fetchone()
        if page is not None and pref and pref[0] == "true":
            now = int(time.time())
            conn.execute("INSERT OR IGNORE INTO drama_boards(source) VALUES(?)", (source,))
            conn.execute("UPDATE drama_boards SET items_json=?,attempted_at=?,checked_at=?,warning='',"
                         "older_json='[]',older_warning='',older_retry_at=0,next_page=? WHERE source=?",
                         (json.dumps(page, ensure_ascii=False), now, now, getattr(page, "next_page", 0), source))
        elif _usable_page(last_good, source):
            conn.execute("INSERT OR IGNORE INTO drama_boards(source) VALUES(?)", (source,))
            conn.execute("UPDATE drama_boards SET items_json=?,older_json=?,checked_at=?,next_page=?,"
                         "attempted_at=0,warning='',older_warning='',older_retry_at=0 WHERE source=?",
                         (last_good["items_json"], last_good["older_json"], last_good["checked_at"],
                          last_good["next_page"], source))
        else:
            conn.execute("UPDATE drama_boards SET attempted_at=0 WHERE source=?", (source,))

    def read(self):
        with self.lock:
            installed = self._state["sites"]
            items = [_entry(site, installed.get(site, {})) for site in dict.fromkeys([*DEFAULTS, *installed])]
            pending = [_summary(c, installed.get(site, {})) for site, c in self._pending.items()]
            feeds = [dict(id=fid, host=urlsplit(feed["address"]).hostname, fingerprint=feed["key"],
                          author=feed["author"]) for fid, feed in self._state["feeds"].items()]
            offers = [dict(id=fid, host=urlsplit(f["address"]).hostname, fingerprint=f["key"], author=f["author"])
                      for fid, f in self._offers.items()]
            return dict(items=items, pending=pending, feeds=feeds, offers=offers, checking=self._busy,
                        checked_at=self._checked_at, issues=self._boot + self._issues)

    def _candidate(self, record, via, automatic):
        site = record["plugin"]["id"]
        entry = self._state["sites"].get(site, {})
        version = record["plugin"]["version"]
        identity = packages.digest(record)
        if entry.get("owner"):
            expect(entry["owner"] == packages.fingerprint(record),
                   "维护者签名不同。若确实换了维护者，请先恢复内置或撤回添加，再到该站点更换维护者。")
        if version < entry.get("highest", int(site in DEFAULTS)):
            raise SiteError("收到比已知版本更旧的规则。需要退回时请用「撤回更新」。")
        if version == entry.get("highest", 0):
            expect(identity == entry.get("last"), "同一版本的内容发生变化，请维护者发布新版本。")
        if version <= _version(entry.get("active"), site):
            return False
        if automatic and identity == entry.get("ignored"):
            return False
        if site.startswith("drama.") and entry.get("layout"):
            expect(record["plugin"]["board"]["layout"] == entry["layout"]
                   and record["plugin"]["name"] == entry["name"], "同一站点的名称或分集规则不匹配。")
        old = self._pending.get(site)
        if old:
            if packages.digest(old["record"]) == identity:
                return True
            expect(not old.get("busy"), "正在试读这个站点，请完成后再检查。")
            expect(packages.fingerprint(old["record"]) == packages.fingerprint(record),
                   "同一站点还有另一位维护者的修订，请先核对来源。")
            expect(version > old["record"]["plugin"]["version"], "有更新的候选版本，请先核对。")
        expect(old or len(self._pending) < MAX_PENDING, "待处理规则过多，请先处理已收到的更新。")
        self._pending[site] = dict(record=record, via=via)
        return True

    def check(self, *, address="", content="", automatic=False):
        expect(not (address and content))
        if address:
            packages.channel_url(address)
        with self.lock:
            expect(not self._busy, "正在检查更新，请稍后查看。")
            self._busy = True
            feeds = copy.deepcopy(self._state["feeds"])
        found, issues, read = 0, [], 0

        def accept(raw, via, pin="", feed_id=""):
            nonlocal found, read
            records, invalid = packages.decode_index(raw, pin)
            with self.lock:
                if feed_id and feeds[feed_id] != self._state["feeds"].get(feed_id):
                    return
                if address and not any(f["address"] == address for f in feeds.values()):
                    key = secrets.token_hex(12)
                    self._offers.clear()
                    self._offers[key] = dict(address=address, key=packages.fingerprint(records[0]),
                                             author=records[0]["author"])
                read += 1
                if invalid:
                    issues.append(f"跳过 {invalid} 份签名或格式不符的规则，其他站点仍可更新。")
                for record in records:
                    try:
                        found += int(self._candidate(record, via, automatic))
                    except SiteError as exc:
                        issues.append(f'{record["plugin"]["name"]} · {exc}')

        try:
            if content:
                accept(content.encode("utf-8"), "离线包")
            elif address:
                pinned = next((f["key"] for f in feeds.values() if f["address"] == address), "")
                accept(packages.download(self.router, address), urlsplit(address).hostname, pinned)
            else:
                try:
                    local = packages.local_index(self.db.db_dir)
                    if local:
                        accept(local, "服务器本地")
                except (SiteError, OSError) as exc:
                    issues.append(str(exc) if isinstance(exc, SiteError) else "未能读到本机规则，请检查文件权限。")
                for fid, f in feeds.items():
                    with self.lock:
                        if self._state["feeds"].get(fid) != f:
                            continue
                    host = urlsplit(f["address"]).hostname
                    try:
                        accept(packages.download(self.router, f["address"]), host, f["key"], fid)
                    except Exception as exc:
                        reason = str(exc) if isinstance(exc, SiteError) else "暂时无法检查，已有站点照常使用。"
                        issues.append(f"{host} · {reason}")
        except SiteError:
            raise
        except Exception as exc:
            raise SiteError("暂时无法读取规则，请检查地址或改用离线文件。原版仍在使用。") from exc
        finally:
            with self.lock:
                if read:
                    self._checked_at = utc_now_iso()
                if not address and not content:
                    self._issues = issues[:12]
                    self._next_check = time.monotonic() + (CHECK_INTERVAL if not issues else 3600)
                elif read:
                    self._issues = issues[:12]
                self._busy = False
        if found:
            return f"有 {found} 份规则可核对，尚未替换。"
        if issues:
            return issues[0]
        if not read:
            return "还没有连接更新目录。可以添加维护者的订阅，或打开签名规则包。"
        return "已检查，未发现更高版本。"

    def tick(self):
        if self._busy or time.monotonic() < self._next_check:
            return
        # A local directory check involves no third party. Network checks require an explicit subscription.
        self.check(automatic=True)

    def subscription(self, fid, follow, fingerprint):
        with self.lock:
            state = copy.deepcopy(self._state)
            if follow:
                offer = self._offers.get(fid)
                expect(offer and fingerprint == offer["key"], "订阅信息已变化，请重新检查。")
                expect(len(state["feeds"]) < MAX_FEEDS, "已订阅四个维护者，请先移除不用的订阅。")
                state["feeds"][fid] = offer
            else:
                expect(fid in state["feeds"] and state["feeds"][fid]["key"] == fingerprint,
                       "订阅已变化，请刷新。")
                del state["feeds"][fid]
            self._commit(state)
            self._offers.pop(fid, None)
            self._next_check = 0
            return "已订阅，只检查更新，应用前仍会请你确认。" if follow else "已停止检查该订阅。已装规则保留。"

    def _check_base(self, site, base):
        current = self._state["sites"].get(site, {})
        expect(base == current.get("base", "builtin"), "站点已经变更，请刷新后再确认。")
        return current

    def _save(self, site, entry, page=None):
        state = copy.deepcopy(self._state)
        entry.update(changed_at=utc_now_iso(), base=secrets.token_hex(12))
        site_covers.validate(site, entry)
        state["sites"][site] = entry
        expect(len(set(state["sites"]) - set(DEFAULTS)) <= MAX_ADDITIONS, "已达到可添加站点的上限。")
        self._commit(state, site, page)
        self._pending.pop(site, None)
        self._trials.pop(site, None)

    def covers(self, uid, site, base, action, origins, receipt):
        return site_covers.manage(self, uid, site, base, action, origins, receipt)

    def address(self, site, base, origin, receipt=""):
        """Repair a known address without giving an address edit the authority of a signed rule."""
        origin = origin.strip().rstrip("/")
        expect(origin_allowed(origin), "请填写公开 HTTPS 域名，不带账号、路径、参数或端口。")
        with self.lock:
            current = self._check_base(site, base)
            expect(not current.get("paused") and (site in DEFAULTS or current.get("active")),
                   "请先恢复原来源再核对地址。")
            entry = dict(current)
            entry.setdefault("active", None)
            data = entry["active"]["plugin"] if entry["active"] else builtin(site)
            expect(origin != (entry.get("address") or data["origin"]), "与当前地址相同，无需更换。")
            if receipt:
                offer = self._trials.get(site)
                expect(offer and offer["until"] > time.monotonic() and offer["origin"] == origin
                       and offer["base"] == base and secrets.compare_digest(receipt, offer["receipt"]),
                       "试读已过期或地址已变，请重新试读。")
                entry["address"] = origin
                self._save(site, entry, offer["page"])
                return "已换用试读地址，可随时恢复规则中的原地址。", None
        plugin = dict(data, origin=origin)
        if "board" not in data and "probe" not in data:
            # A human-readable site name is a conservative default. APIs without a public landing
            # page need a signed, provider-specific probe. Never use a library item for testing.
            plugin["probe"] = {"path": "/", "contains": data["name"] if len(data["name"]) >= 3 else data["origin"][8:]}
        try:
            if site.startswith("drama."):
                message, page = _probe_drama(self.db, self.router, plugin)
            else:
                message, page = _probe_public(self.router, plugin)
        except SiteError:
            raise
        except Exception as exc:
            raise SiteError("新地址未能通过试读。请核对原站公告或等待维护者的规则更新。") from exc
        with self.lock:
            self._check_base(site, base)
            token = secrets.token_hex(16)
            self._trials[site] = dict(base=base, origin=origin, receipt=token, until=time.monotonic()+300, page=page)
            return message, dict(id=site, base=base, origin=origin, receipt=token, message=message)

    def control(self, site, base, action):
        with self.lock:
            entry = copy.deepcopy(self._check_base(site, base))
            expect(site in DEFAULTS or entry, "没有找到这个站点。")
            entry.setdefault("active", None)
            if action in ("pause", "resume"):
                expect(site.startswith("drama.") and (entry["active"] or site in DEFAULTS))
                entry["paused"] = action == "pause"
                message = "已停用该来源。追更和未读保留。" if entry["paused"] else "已恢复来源。"
            elif action == "unpin":
                expect(not entry.get("active") and entry.get("owner"), "请先恢复内置或撤回添加。")
                for key in ("previous", "previous_address", "highest", "last", "owner", "ignored"):
                    entry.pop(key, None)
                message = "可以重新选择维护者。请再次检查更新并核对签名。"
            elif action == "clear-address":
                expect(entry.pop("address", None), "当前未使用临时地址。")
                message = "已恢复规则里的地址。"
            elif action == "rollback":
                expect("previous" in entry, "这里还没有可恢复的版本。")
                entry["active"], entry["previous"] = entry["previous"], entry["active"]
                entry["address"], entry["previous_address"] = entry.get("previous_address"), entry.get("address")
                _valid_version(site, entry["active"])
                entry["ignored"] = entry.get("last")
                version = _version(entry["active"], site)
                if not version:
                    message = "已撤回添加。追更和未读保留。"
                else:
                    verb = "重新使用" if version > _version(entry["previous"], site) else "退回"
                    status = "来源仍停用。" if entry.get("paused") else "其他来源和个人记录未改动。"
                    message = f"已{verb} v{version}。{status}"
            else:
                expect(action == "reset" and entry["active"], "当前已是内置状态。")
                entry["previous"], entry["active"] = entry["active"], None
                entry["previous_address"] = entry.pop("address", None)
                entry["ignored"] = entry.get("last")
                message = "已恢复内置规则。" if site in DEFAULTS else "已移除，追更和未读保留。"
            self._save(site, entry)
            return message

    def review(self, site, base, digest, fingerprint, action):
        with self.lock:
            self._check_base(site, base)
            candidate = self._pending.get(site)
            expect(candidate and packages.digest(candidate["record"]) == digest
                   and packages.fingerprint(candidate["record"]) == fingerprint, "这份修订已变化，请重新检查。")
            expect(not candidate.get("busy"), "正在试读这个站点。")
            if action == "dismiss":
                self._pending.pop(site, None)
                return "已略过这份修订，原版未变。"
            expect(action in ("test", "apply"))
            record = candidate["record"]
            plugin = packages.verify(record)
            candidate["busy"] = True
        try:
            if site.startswith("drama."):
                message, page = _probe_drama(self.db, self.router, plugin)
            else:
                message, page = _probe_public(self.router, plugin)
            with self.lock:
                current = self._check_base(site, base)
                expect(self._pending.get(site) is candidate, "修订已变，刚才的结果没有写入。")
                if action == "apply":
                    entry = dict(current, owner=fingerprint, previous=current.get("active"), active=record,
                                 previous_address=current.get("address"), address=None,
                                 highest=plugin["version"], last=digest, ignored="")
                    if site.startswith("drama."):
                        entry.update(layout=plugin["board"]["layout"], name=plugin["name"])
                    self._save(site, entry, page if not entry.get("paused") else None)
                    status = "已更新，来源仍停用。" if entry.get("paused") else "已更新，无需重启。"
                    return status + message
                candidate.update(checked=True, message=message)
                return message + " 尚未替换。"
        except Exception as exc:
            from server.ingest.drama_catalog import Unavailable
            reason = str(exc) if isinstance(exc, (SiteError, Unavailable)) else "试读暂时不可用，请稍后重试。"
            with self.lock:
                candidate.update(checked=False, message=reason)
            raise SiteError(reason) from exc
        finally:
            with self.lock:
                candidate["busy"] = False
