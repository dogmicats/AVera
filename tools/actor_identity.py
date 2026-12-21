"""Offline performer reconciliation. Defaults to a read-only simulation, never contacts a source."""
from __future__ import annotations

import argparse
from contextlib import closing
import datetime as dt
import json
from pathlib import Path
import shutil
import sqlite3
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.db.connection import _configure_connection
from server.db.schema import CATALOG_SCHEMA_V14
from server.db.actor_identity import available
from server.domains.actor_merge import AccountCheck, sweep, undo


def _backup(source, dest):
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    files = list(dest.glob("actor-before-*.db"))
    needed = source.execute("PRAGMA page_count").fetchone()[0] * source.execute("PRAGMA page_size").fetchone()[0]
    if (len(files) >= 6 or sum(f.stat().st_size for f in files) + needed > 4 * 1024**3
            or shutil.disk_usage(dest).free < needed + 2 * 1024**3):
        raise ValueError("备份位置空间或保留额度不足，未修改片库。请选择有余量的存储位置。")
    name = "actor-before-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".db"
    out = dest / name
    out.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(out)) as dst:
        source.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("无法验证备份，未修改片库。")


def check(db_dir, *, apply=False, backup_dir=None, undo_id=None, replay=True, assets_dir=None):
    """Only a stopped, explicitly selected library may be committed."""
    catalog = db_dir / "catalog.db"
    user = db_dir / "user.db"
    if not all(p.is_file() and not p.is_symlink() for p in (catalog, user)):
        raise ValueError("请选择同时包含作品和用户数据库的目录。")
    if apply and not backup_dir:
        raise ValueError("写入前需要提供备份位置。")
    uri = catalog.resolve().as_uri()
    with closing(sqlite3.connect(uri+"?mode=ro", uri=True, timeout=1)) as original:
        original.execute("PRAGMA query_only=ON")
        with (AccountCheck(user, assets=assets_dir, readonly=not apply) as account,
              closing(sqlite3.connect(uri+"?mode=rw" if apply else ":memory:", uri=True, timeout=.5)) as c):
            if not apply:
                original.backup(c)
            _configure_connection(c)
            c.execute("PRAGMA busy_timeout=500")
            if not available(c):
                if apply or c.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] < 5:
                    raise ValueError("请先用支持演员归一的版本升级该副本。")
                c.executescript(CATALOG_SCHEMA_V14)
            else:
                c.execute("BEGIN IMMEDIATE")
            if apply:
                _backup(original, backup_dir)
            try:
                if undo_id is None:
                    result = sweep(c, account, replay=replay)
                else:
                    undo(c, undo_id)
                    result = {"restored": 1}
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("片库关联检查未通过，已撤销本次变更。")
                if apply:
                    c.commit()
                return {"applied": apply, **result}
            finally:
                if c.in_transaction:
                    c.rollback()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="演员归一核对。默认只在内存副本推演。执行写入时请使用停服副本。")
    p.add_argument("--db-dir", type=Path, required=True)
    p.add_argument("--assets-dir", type=Path, help="自定义的资产目录，默认与数据库目录同级的 assets")
    p.add_argument("--backup-dir", type=Path)
    p.add_argument("--apply", action="store_true", help="明确写入指定的离线库，先备份并核验")
    p.add_argument("--undo", type=int, metavar="OLD_ID", help="按原编号还原未发生后续变化的合并")
    p.add_argument("--no-replay", action="store_true", help="不重放已存多来源署名")
    opts = p.parse_args()
    try:
        print(json.dumps(check(opts.db_dir, apply=opts.apply, backup_dir=opts.backup_dir,
                               undo_id=opts.undo, replay=not opts.no_replay, assets_dir=opts.assets_dir), ensure_ascii=False))
    except (ValueError, sqlite3.Error, OSError) as exc:
        p.error(str(exc) if isinstance(exc, ValueError) else "请检查目录、数据库占用和备份空间，未提交本次更改。")
