"""Per-mounted-folder grants. Never accept a grant through generic library config."""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from server.media.cloud_guard import configured_cloud_mount
from server.providers.fs_probe import is_mount_read_only
from server.providers.source_facts import fingerprint, scope
from server.scraper.organize_guard import require, safe

Mode = Literal["off", "manual", "auto"]
MIB = 1024 * 1024
# Same catalog privacy rule as the legacy cover worker. No unlock is implied by
# a folder grant. Correlate by source so this also works in the organizer.
PUBLIC_SOURCE = """NOT EXISTS (SELECT 1 FROM group_members gm JOIN smart_groups sg
                   ON sg.id=gm.group_id WHERE gm.item_id=s.item_id AND sg.visibility_mode='private')"""


def visible(c, item):
    return not c.execute("""SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id
                         WHERE gm.item_id=? AND sg.visibility_mode='private' LIMIT 1""", (item,)).fetchone()


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    probe: Mode = "off"
    cover: Mode = "off"
    subtitle: Mode = "off"
    nfo: bool = False
    images: bool = False
    move: bool = False
    interval: int = Field(45, ge=0, le=86400)
    per_mib: int = Field(8, ge=1, le=1024)
    daily_mib: int = Field(256, ge=1, le=1048576)
    daily_files: int = Field(30, ge=1, le=10000)
    group: str = Field("", pattern=r"^[a-zA-Z0-9_-]{0,32}$")
    wash: Literal["off", "preview", "auto"] = "off"
    old: Literal["keep", "prefer", "archive", "recycle"] = "keep"

    @property
    def writing(self):
        return self.nfo or self.images or self.move or self.wash != "off" or self.old != "keep"

    @property
    def reading(self):
        return any(getattr(self, a) != "off" for a in ("probe", "cover", "subtitle"))

    @property
    def active(self):
        return self.writing or self.reading


def eligible(lib):
    return bool(lib and lib["provider"] == "local" and lib["root_path"] and
                configured_cloud_mount("local", lib["name"], lib["root_path"], json.loads(lib["config_json"])))


def identity(lib):
    return fingerprint(lib["id"], lib["created_at"], lib["library_key"], scope(lib),
                       lib["read_only"], lib["writeback_enabled"])


def writable(lib):
    return bool(not lib["read_only"] and lib["writeback_enabled"] and not is_mount_read_only(lib["root_path"]))


def install(db):
    # One transaction, including the one-time snapshot of pre-upgrade drip eligibility.
    with db.catalog_db() as c:
        c.execute("BEGIN IMMEDIATE")
        first = not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cloud_grants'").fetchone()
        c.execute("""CREATE TABLE IF NOT EXISTS cloud_grants(
            library INTEGER PRIMARY KEY REFERENCES libraries(id) ON DELETE CASCADE,
            binding TEXT NOT NULL, nonce TEXT NOT NULL, policy TEXT, owner INTEGER NOT NULL,
            first_source INTEGER NOT NULL, mount TEXT NOT NULL, status TEXT NOT NULL DEFAULT '')""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS cloud_invalidate AFTER UPDATE OF
            root_path,provider,library_key,read_only,writeback_enabled,config_json ON libraries
            WHEN OLD.root_path!=NEW.root_path OR OLD.provider!=NEW.provider OR OLD.library_key!=NEW.library_key
            OR OLD.read_only!=NEW.read_only OR OLD.writeback_enabled!=NEW.writeback_enabled
            OR OLD.config_json IS NOT NEW.config_json
            BEGIN DELETE FROM cloud_grants WHERE library=OLD.id; END""")
        if first:
            for lib in c.execute("SELECT * FROM libraries WHERE provider='local'").fetchall():
                if eligible(lib):
                    c.execute("INSERT INTO cloud_grants VALUES(?,?,?,NULL,0,0,'','')",
                              (lib["id"], identity(lib), secrets.token_hex(16)))
        c.execute("""CREATE TABLE IF NOT EXISTS cloud_usage(
            ticket TEXT PRIMARY KEY, pool TEXT NOT NULL, library INTEGER NOT NULL, started REAL NOT NULL,
            reserved INTEGER NOT NULL, used INTEGER NOT NULL, failure INTEGER NOT NULL DEFAULT 0)""")
        c.execute("CREATE INDEX IF NOT EXISTS cloud_usage_pool ON cloud_usage(pool,started)")
        c.execute("CREATE INDEX IF NOT EXISTS cloud_usage_started ON cloud_usage(started)")
        c.execute("""CREATE TABLE IF NOT EXISTS cloud_activity(
            source INTEGER NOT NULL REFERENCES catalog_sources(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, revision TEXT NOT NULL, message TEXT NOT NULL, PRIMARY KEY(source,kind))""")
        c.execute("""CREATE TABLE IF NOT EXISTS cloud_wash(
            id INTEGER PRIMARY KEY, library INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
            newer INTEGER NOT NULL UNIQUE, older INTEGER NOT NULL, grant_id TEXT NOT NULL,
            state TEXT NOT NULL, version TEXT NOT NULL, data TEXT NOT NULL, detail TEXT NOT NULL)""")


def legacy_keys(db):
    with db.catalog_db() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='cloud_grants'").fetchone():
            return None  # Standalone legacy workers without an application context.
        roots = {r[0]: Path(r[1]) for r in c.execute(
            "SELECT library_key,root_path FROM libraries WHERE root_path!=''")}
        return {r["library_key"]: (roots[r["library_key"]], tuple(
                    root for key,root in roots.items() if key != r["library_key"]
                    and root.is_relative_to(roots[r["library_key"]])))
                for r in c.execute(
                    "SELECT l.*,g.binding FROM libraries l JOIN cloud_grants g ON g.library=l.id WHERE g.policy IS NULL")
                if eligible(r) and identity(r) == r["binding"]}


def legacy_path(legacy, key, path, *, opening=False):
    if legacy is None:
        return True
    if key not in legacy:
        return False
    target = Path(path)
    root, nested = legacy[key]
    if not target.is_relative_to(root) or ".." in target.parts or any(target.is_relative_to(p) for p in nested):
        return False
    if opening:
        try:
            safe(root, target)
        except (ValueError, OSError):
            return False
    return True


def load(c, key):
    lib = c.execute("SELECT * FROM libraries WHERE library_key=?", (key,)).fetchone()
    require(eligible(lib), "仅限已保存的真实网盘挂载文件夹，不支持 STRM 或远程媒体服务。")
    grant = c.execute("SELECT * FROM cloud_grants WHERE library=?", (lib["id"],)).fetchone()
    if grant and grant["binding"] != identity(lib):
        grant = None
    p = Policy.model_validate_json(grant["policy"]) if grant and grant["policy"] else Policy()
    return lib, grant, p, fingerprint(identity(lib), grant["nonce"] if grant else "")


def mounted(lib, path=None):
    root = Path(lib["root_path"])
    safe(root, root)
    st = root.stat()
    require(root.is_dir() and st.st_ino, "挂载不可用或无法确认目录身份，请检查后重试。")
    if path is not None:
        safe(root, Path(path))
    return fingerprint(st.st_dev, st.st_ino)


def verify(c, key, revision=None, path=None):
    lib, g, policy, rev = load(c, key)
    require(g and g["policy"] and (not revision or rev == revision), "权限已变更或关闭，请刷新。")
    if path is not None:
        target = Path(path)
        root = Path(lib["root_path"])
        for row in c.execute("SELECT root_path FROM libraries WHERE id!=? AND root_path!=''", (lib["id"],)):
            other = Path(row[0])
            require(not (other.is_relative_to(root) and target.is_relative_to(other)),
                    "此路径属于另一个片库，请检查嵌套授权。")
    require(mounted(lib, path) == g["mount"], "挂载身份已变化，请重新核对并授权。")
    return lib, g, policy, rev


def usage(c, lib, p, now):
    # Changing groups cannot reset the current library's own usage.
    row = c.execute("""SELECT COUNT(*),coalesce(sum(used),0),coalesce(sum(reserved),0),max(started)
                       FROM cloud_usage WHERE (pool=? OR library=?) AND started>?""",
                    (p.group.lower(), lib["id"], now-86400)).fetchone()
    return dict(bytes=row[1], attempts=row[0], remaining=max(0, p.daily_mib*MIB-row[2])), row[3]


def snapshot(db, key):
    with db.catalog_db() as c:
        lib, grant, p, rev = load(c, key)
        return dict(revision=rev, policy=p.model_dump(), writable=writable(lib),
                    legacy_cover=bool(grant and grant["policy"] is None),
                    usage=usage(c, lib, p, time.time())[0], status=grant["status"] if grant else "")


def save(db, key, revision, policy, acknowledge, owner):
    require(not policy.active or acknowledge, "请先确认流量、网盘风控和写入风险。")
    require(policy.wash != "off" or policy.old == "keep", "请先选择新版整理方式。")
    require(policy.old not in {"archive", "recycle"} or policy.move, "处理旧版需要授权移动文件。")
    with db.catalog_db() as c:
        c.execute("BEGIN IMMEDIATE")
        lib, old, previous, rev = load(c, key)
        require(revision == rev, "文件夹或授权已变化，请刷新。")
        require(not policy.writing or writable(lib), "只读或未启用写回，请先核对文件夹设置。")
        mount = mounted(lib) if policy.active else ""
        if policy.reading:
            for other in c.execute("SELECT policy FROM cloud_grants WHERE library!=? AND policy IS NOT NULL", (lib["id"],)):
                peer = Policy.model_validate_json(other["policy"])
                if peer.reading and peer.group.lower() == policy.group.lower():
                    require((peer.daily_files, peer.daily_mib, peer.interval)
                            == (policy.daily_files, policy.daily_mib, policy.interval),
                            "同一共享组的日限和间隔必须一致，请与该组其他片库核对。")
        high = c.execute("SELECT coalesce(max(id),0) FROM catalog_sources").fetchone()[0]
        if old and previous.wash == policy.wash and previous.old == policy.old and old["mount"] == mount:
            high = old["first_source"]
        c.execute("""INSERT OR REPLACE INTO cloud_grants VALUES(?,?,?,?,?,?,?,'')""",
                  (lib["id"], identity(lib), secrets.token_hex(16), policy.model_dump_json(), owner, high, mount))
    return snapshot(db, key)


def source_revision(row, rev):
    return fingerprint(rev, row["source_id"], row["item_id"], row["file_path"], row["consent"],
                       row["file_size"], row["updated_at"], row["external_id"], row["scanned_ns"])


def sources(c, key, *, sid=None, q="", limit=20):
    return [dict(r) for r in c.execute(f"""
        SELECT s.id source_id,s.file_path,s.library_key,s.file_size,s.updated_at,s.external_id,
               CASE WHEN json_valid(s.media_info_json) THEN json_extract(s.media_info_json,'$.mount_stamp_ns') END scanned_ns,
               (SELECT revision FROM cloud_activity WHERE source=s.id AND kind='full') consent,
               i.id item_id,i.title,i.canonical_key,i.content_type,i.locked_fields_json,i.poster_path,i.fanart_path
        FROM catalog_sources s JOIN catalog_items i ON s.item_id=i.id
        WHERE {PUBLIC_SOURCE} AND s.library_key=? AND s.provider='local' AND s.is_online=1 AND s.is_strm=0
            AND s.file_size>0 AND s.file_path!='' AND (? IS NULL OR s.id=?)
            AND (instr(lower(s.file_path),lower(?)) OR instr(lower(i.title),lower(?)))
        ORDER BY s.id DESC LIMIT ?""", (key, sid, sid, q, q, limit))]


def listing(db, key, q):
    with db.catalog_db() as c:
        _, _, p, rev = load(c, key)
        actions = [a for a in ("probe", "cover", "subtitle") if getattr(p, a) != "off"]
        return [dict(id=r["source_id"], name=Path(r["file_path"]).name, size=r["file_size"],
                     revision=source_revision(r, rev), actions=actions) for r in sources(c, key, q=q)]
