"""Post-import organization. Only a fresh, unambiguous, stable pair can enter this queue."""
from __future__ import annotations

import datetime
import json
import logging
from pathlib import Path
import secrets
import time

from server.db.connection import utc_now_iso
from server.media.cloud_permissions import load, verify, writable, visible, PUBLIC_SOURCE
from server.media.cloud_guard import active_transfer_or_cast
from . import organize_journal as journal
from .cloud_move import move_new
from .organize_guard import Scope, digest, exclusive, require, stamp
from .organize_export import VIDEO
from .recycle_state import signature

log = logging.getLogger(__name__)
STABLE_SECONDS = 30
ACTIONS = {"approve", "archive", "recycle", "restore", "recheck"}


def _editions(c, key, newer, older):
    return [dict(r) for r in c.execute(
        """SELECT s.id,s.library_key,s.file_path,s.file_size,s.disc_part,s.version_tags_json,s.item_id,
                  i.canonical_key,s.external_id,s.created_at,s.is_online FROM catalog_sources s
           JOIN catalog_items i ON i.id=s.item_id WHERE s.library_key=? AND s.id IN (?,?)
           AND s.provider='local' AND s.is_strm=0 ORDER BY s.id DESC""",(key,newer,older))]


def _rows(c, key, newer, older):
    rows = _editions(c, key, newer, older)
    require(len(rows)==2 and rows[0]["item_id"]==rows[1]["item_id"]
            and all(not r["disc_part"] for r in rows), "片源对应关系已变化，已停止。")
    require(visible(c, rows[0]["item_id"]), "作品可见范围已变化，已停止。")
    return rows


def _old(c, key, row, data):
    # Restoring the original must remain possible after the replacement is lost.
    found = _editions(c, key, row["older"], row["older"])
    require(len(found) == 1 and found[0]["created_at"] == data["created"]
            and found[0]["item_id"] == data["item"] and found[0]["canonical_key"] == data["canonical"]
            and found[0]["file_path"] == data["original"], "旧版记录已变化，已停止。")
    return found[0]


def _check(scope, row):
    path = scope.path(row["file_path"])
    proof = stamp(path)
    require(row["is_online"] and proof and proof[1] and proof[2] == row["file_size"] > 0
            and path.suffix.lower() in VIDEO, "文件不完整、离线或已被替换。")
    scope.idle(row)
    return proof


def _plan(ctx, key, new):
    plan = ctx.organizer.preview_batch(key, canonical_keys=[new["canonical_key"]],
                                      _source_path=new["file_path"], limit=1)
    require(not plan["block_reasons"], " · ".join(plan["block_reasons"]))
    require(not plan["more"] and len(plan["_raw_items"])==1,"新版片源不唯一，已停止。")
    entry = plan["_raw_items"][0]
    require(entry["source_id"] == new["id"] and "_ops" in entry, entry["reason"] or "无法整理新版。")
    require(not any(op["before"] for op in entry["_ops"]), "保留已有资料，请手动核对。")
    return entry, plan["policy"], digest([entry,plan["policy"]])


def _state(db, row, state, data, detail):
    version = secrets.token_hex(16)
    with db.catalog_db() as c:
        require(c.execute("UPDATE cloud_wash SET state=?,data=?,detail=?,version=? WHERE id=? AND version=?",
                          (state,json.dumps(data,ensure_ascii=False),detail,version,row["id"],row["version"])).rowcount,
                "待办已变化，请刷新。")
    row.update(state=state, version=version, detail=detail)


def _pair(ctx, key, row, data, *, restoring=False):
    scope = Scope(ctx.organizer,key)
    scope.assert_write()
    with ctx.db.catalog_db() as c:
        lib,g,p,rev = verify(c,key)
        require(writable(lib) and scope.revision == rev and g["mount"] == data["mount"],"挂载或权限已变化。")
        require(restoring or rev==row["grant_id"], "授权已变化，请重新预览。")
        if restoring:
            new,old = None,_old(c,key,row,data)
        else:
            new,old = _rows(c,key,row["newer"],row["older"])
            count = c.execute("SELECT count(*) FROM catalog_sources WHERE library_key=? AND item_id=? AND is_online=1",
                              (key, new["item_id"])).fetchone()[0]
            require(count == 2, "版本数量已变化，请重新核对。")
    require(old["file_path"]==data["original"] and old["created_at"]==data["created"], "旧版位置已变化。")
    if not restoring:
        require(_check(scope,new)==data["new"] and _check(scope,old)==data["old"]
                and data["new"][:2]!=data["old"][:2], "新旧文件已变化，请重新核对。")
    return scope,g,p,new,old


def _organize(ctx,key,row,data):
    scope,g,p,new,old = _pair(ctx,key,row,data)
    entry,policy,proof = _plan(ctx,key,new)
    require(proof==data["plan"], "整理规则、文件或资料已改变，请重新预览。")
    _state(ctx.db,row,"working",data,"正在整理新版。若任务中断，请检查整理记录，不会自动重试。")
    if entry["_ops"]:
        result = journal.run(scope,[entry],policy)
        require(result["ok"], result["results"][0].get("reason","新版整理失败，请检查批次。"))
    with ctx.db.catalog_db() as c:
        verify(c,key,row["grant_id"])
        current,_ = _rows(c,key,new["id"],old["id"])
    require(Path(current["file_path"])==Path(entry["dst_path"]) and _check(scope,current)==data["new"],
            "新版整理结果未能确认，保留旧版。")
    data["new_path"] = current["file_path"]
    detail = f"新版已核对：{current['file_path']}\n旧版保留：{old['file_path']}"
    action = "done"
    if p.old == "prefer":
        # Never override a user's earlier explicit choice.
        with ctx.db.user_db() as u:
            changed = u.execute("INSERT OR IGNORE INTO stream_choice(user_id,canonical_key,file_key,updated_at)"
                                " VALUES(?,?,?,?)",(g["owner"],new["canonical_key"],f"f{new['id']}",utc_now_iso())).rowcount
        detail += "\n已优先选择新版。" if changed else "\n已有手选版本，保持原选择。"
    if p.old in ("archive","recycle"):
        action = p.old
        detail += "\n仅移动旧版视频，保留伴随文件。请再次核对新版是否完整。"
    _state(ctx.db,row,action,data,detail)


def _settle(c, key, scope, row, data, old):
    """Record only an unambiguous outcome. Reconciliation never repeats a filesystem operation."""
    verify(c, key, scope.revision, data["original"])
    verify(c, key, scope.revision, data["saved"])
    original = stamp(scope.path(data["original"]))
    saved = stamp(scope.path(data["saved"]))
    home = original == data["old"] and saved is None
    away = saved == data["old"] and original is None
    require(home or away, "两处位置无法唯一确认旧版，请人工核对，文件和记录均已保留。")
    now = utc_now_iso()
    if data["kind"] == "recycle":
        if home and "receipt" in data:
            require(c.execute("""UPDATE recycle_bin_records SET restored_at=?
                WHERE id=? AND reason='cloud_wash' AND original_path=? AND recycled_path=? AND restored_at=''""",
                (now, data["receipt"], data["original"], data["saved"])).rowcount, "回收记录已变化。")
        elif away and "receipt" not in data:
            data["receipt"] = c.execute("""INSERT INTO recycle_bin_records(canonical_key,original_path,recycled_path,
                file_size,version_tags_json,reason,deleted_at) VALUES(?,?,?,?,?,'cloud_wash',?)""",
                (old["canonical_key"], data["original"], data["saved"], old["file_size"],
                 old["version_tags_json"], now)).lastrowid
    c.execute("UPDATE catalog_sources SET is_online=?, updated_at=? WHERE id=?", (int(home), now, old["id"]))
    detail = "旧版位于原位置：" + data["original"] if home else "旧版已移至：" + data["saved"]
    require(c.execute("""UPDATE cloud_wash SET state=?,data=?,detail=?,version=?
                         WHERE id=? AND version=? AND state='recheck'""",
                      ("done" if home else "restore", json.dumps(data,ensure_ascii=False), detail,
                       secrets.token_hex(16), row["id"], row["version"])).rowcount, "待办记录已变化。")


def _move_old(ctx,key,row,data,action):
    restoring = action in ("restore", "recheck")
    scope,g,p,new,old = _pair(ctx,key,row,data,restoring=restoring)
    require(p.move and (restoring or p.old==action and new["file_path"]==data["new_path"]),
            "未授权该操作或新版路径已变化。")
    scope.idle(old)
    original = scope.path(old["file_path"])
    if action == "recheck":
        with ctx.db.catalog_db() as c:
            c.execute("BEGIN IMMEDIATE")
            require(_old(c,key,row,data) == old, "旧版记录已变化。")
            _settle(c,key,scope,row,data,old)
        return
    if restoring:
        require(not old["is_online"],"旧版已在线，请核对位置。")
        src,dst=scope.path(data["saved"]),original
    else:
        folder = ".avera_recycle" if action=="recycle" else ".avera_archive"
        when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        mark = signature(original,old["canonical_key"],old["id"],original,key)
        src,dst = original,scope.path(scope.root/folder/f"{when}-{mark}_{old['id']}_{original.name}")
        data["saved"] = str(dst)
        data["kind"] = action
    require(not dst.exists() and stamp(src)==data["old"],"旧版位置冲突或已变更，请核对。")
    _state(ctx.db,row,"recheck",data,f"移动结果待核对：{src} → {dst}。核对仅检查文件，不会重新移动。")
    with ctx.db.catalog_db() as c:
        c.execute("BEGIN IMMEDIATE")
        verify(c,key,scope.revision,src)
        verify(c,key,scope.revision,dst)
        if restoring:
            check_new,check_old=None,_old(c,key,row,data)
        else:
            check_new,check_old=_rows(c,key,row["newer"],row["older"])
        require(check_old==old and (restoring or check_new==new and stamp(scope.path(new["file_path"]))==data["new"]),
                "片源已变化，已停止。")
        scope.path(dst).parent.mkdir(parents=True, exist_ok=True)
        move_new(scope.path(src),scope.path(dst),data["old"])
        _settle(c,key,scope,row,data,old)


def pending(ctx,key,cursor=""):
    with ctx.db.catalog_db() as c:
        lib,g,p,rev = load(c,key)
        result=[]
        level, before = map(int, cursor.split("-")) if cursor else (-1, 0)
        rows = c.execute("""WITH tasks AS (
              SELECT *, CASE WHEN state IN ('restore','recheck') THEN 0
                             WHEN state IN ('approve','archive','recycle') THEN 1
                             WHEN state='done' THEN 3 ELSE 2 END priority
              FROM cloud_wash WHERE library=? AND detail!='')
            SELECT * FROM tasks WHERE priority>? OR (priority=? AND id<?)
            ORDER BY priority, id DESC LIMIT 101""", (lib["id"],level,level,before)).fetchall()
        can_write = bool(g and writable(lib))
        for row in rows[:100]:
            state = row["state"]
            data = json.loads(row["data"])
            if not visible(c, data["item"]):
                # Permit an explicit recovery without showing filenames or details.
                if state not in ("restore", "recheck"):
                    continue
                if can_write and p.move and g["mount"] == data["mount"]:
                    result.append(dict(id=row["id"],version=row["version"],label="私密作品",
                                       detail="可核对或恢复旧版，文件详情已隐藏。",action=state))
                continue
            valid = bool(can_write and g["mount"]==data["mount"] and
                         (rev==row["grant_id"] or state in ("restore","recheck") and p.move))
            result.append(dict(id=row["id"],version=row["version"],label=data["label"],
                               detail=row["detail"] if valid else "权限或目录已变化，任务已停止。",
                               action=state if valid and state in ACTIONS else "none"))
        next_cursor = f"{rows[99]['priority']}-{rows[99]['id']}" if len(rows) > 100 else ""
        return dict(items=result, next_cursor=next_cursor)


def decide(ctx,key,decision,owner):
    require(decision.confirm, "请核对预览并再次确认。")
    with exclusive(ctx.db):
        with ctx.db.catalog_db() as c:
            lib,g,p,rev = verify(c,key)
            item=c.execute("SELECT * FROM cloud_wash WHERE id=? AND library=? AND version=? AND state=?",
                           (decision.id,lib["id"],decision.version,decision.action)).fetchone()
            require(item and g["owner"]==owner,"待办已处理或授权已变更。")
            row=dict(item)
        data=json.loads(row["data"])
        if decision.action=="approve":
            _organize(ctx,key,row,data)
        else:
            _move_old(ctx,key,row,data,decision.action)
    return {"message":"操作已核对，请查看最新状态。"}


def _discover(ctx,key):
    with ctx.db.catalog_db() as c:
        lib,g,p,rev=load(c,key)
        if not g or p.wash=="off" or not writable(lib):
            return
        # Remember an unambiguous single edition observed in an earlier pass.
        # Two files appearing in the same initial scan do not establish an upgrade.
        c.execute(f"""INSERT OR IGNORE INTO cloud_activity(source,kind,revision,message)
            SELECT s.id,'wash_base',s.created_at,CAST(s.item_id AS TEXT)
            FROM catalog_sources s WHERE {PUBLIC_SOURCE} AND s.library_key=? AND s.id>? AND s.is_online=1
            AND s.provider='local' AND s.is_strm=0 AND s.disc_part='' AND s.file_size>0
            AND NOT EXISTS(SELECT 1 FROM cloud_activity a WHERE a.source=s.id AND a.kind='wash_base')
            AND NOT EXISTS(SELECT 1 FROM catalog_sources o WHERE o.item_id=s.item_id
                AND o.id!=s.id AND o.library_key=s.library_key AND o.is_online=1)""", (key,g["first_source"]))
        # No reprocessing of pre-grant inventory or ambiguous multipart sets.
        pair=c.execute(f"""SELECT n.id,o.id FROM catalog_sources n JOIN catalog_sources o ON
            n.item_id=o.item_id AND n.library_key=o.library_key AND n.id>o.id
            WHERE {PUBLIC_SOURCE.replace("s.item_id", "n.item_id")} AND n.library_key=? AND n.id>? AND n.is_online=1 AND o.is_online=1
            AND n.provider='local' AND o.provider='local' AND n.is_strm=0 AND o.is_strm=0
            AND n.disc_part='' AND o.disc_part='' AND n.file_size>0 AND o.file_size>0
            AND (o.id<=? OR EXISTS(SELECT 1 FROM cloud_activity a WHERE a.source=o.id AND a.kind='wash_base'
                AND a.revision=o.created_at AND a.message=CAST(o.item_id AS TEXT)))
            AND NOT EXISTS(SELECT 1 FROM cloud_wash w WHERE w.newer=n.id)
            AND (SELECT count(*) FROM catalog_sources x WHERE x.item_id=n.item_id
                AND x.library_key=n.library_key AND x.is_online=1)=2
            ORDER BY n.id LIMIT 1""",(key,g["first_source"],g["first_source"])).fetchone()
        if not pair:
            return
        new,old=_rows(c,key,*pair)
    scope=Scope(ctx.organizer,key)
    scope.assert_write()
    data=dict(mount=g["mount"],item=old["item_id"],canonical=old["canonical_key"],original=old["file_path"],created=old["created_at"],since=time.time(),
              label=f"{new['canonical_key']} · {Path(new['file_path']).name}")
    state, detail = "checking", "等待再次核对文件大小和身份。"
    try:
        from .organizer import extract_disc_part
        from server.domains.source_parts import part_fields
        require(not part_fields([new, old]) and not any(extract_disc_part(r["file_path"], json.loads(r["version_tags_json"])) for r in (new,old)),
                "可能为分段视频，请人工核对。")
        require(new["file_size"] != old["file_size"] or new["version_tags_json"] != old["version_tags_json"],
                "同大小、同版本标记的文件无法确认是洗版。")
        data.update(new=_check(scope,new),old=_check(scope,old))
        require(data["new"][:2]!=data["old"][:2],"同一文件的两个入口，保留。")
    except (ValueError, OSError) as exc:
        # A broken pair must not starve every later one in this library.
        state = "blocked"
        detail = (str(exc) if isinstance(exc, ValueError) else "文件或挂载异常。") + " 已跳过，旧版保留。"
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE cloud_wash SET data='{}',detail='' WHERE state='done' AND detail!='' AND id NOT IN "
                  "(SELECT id FROM cloud_wash WHERE state='done' ORDER BY id DESC LIMIT 500)")
        c.execute("INSERT OR IGNORE INTO cloud_wash(library,newer,older,grant_id,state,version,data,detail)"
                  " VALUES(?,?,?,?,?,?,?,?)",
                  (lib["id"],new["id"],old["id"],rev,state,secrets.token_hex(16),json.dumps(data,ensure_ascii=False),
                   detail))


def tick(ctx):
    with ctx.db.catalog_db() as c:
        keys = c.execute("""SELECT l.library_key,g.owner FROM cloud_grants g JOIN libraries l ON l.id=g.library
                            WHERE g.policy IS NOT NULL AND json_extract(g.policy,'$.wash') IN ('auto','preview')""").fetchall()
    if not keys or ctx.ingest_pipeline.playback_active() or active_transfer_or_cast(ctx.db):
        return
    for key,owner in keys:
        with ctx.db.user_db() as u:
            if not u.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0",(owner,)).fetchone():
                continue
        try:
            with exclusive(ctx.db):
                with ctx.db.catalog_db() as c:
                    waiting = c.execute("""SELECT w.* FROM cloud_wash w JOIN libraries l ON w.library=l.id
                        WHERE l.library_key=? AND w.state='checking' ORDER BY w.id LIMIT 5""",(key,)).fetchall()
                for entry in waiting:
                    row=dict(entry)
                    data=json.loads(row["data"])
                    if time.time()-data["since"] < STABLE_SECONDS:
                        continue
                    try:
                        scope,g,p,new,old=_pair(ctx,key,row,data)
                        plan,policy,data["plan"]=_plan(ctx,key,new)
                        detail="\n".join(f"{op.get('src','新增')} → {op['dst']}" for op in plan["_ops"])
                        _state(ctx.db,row,"approve",data,detail or "文件已符合规则，请确认新版。")
                        if p.wash=="auto":
                            _organize(ctx,key,row,data)
                    except (OSError,ValueError) as exc:
                        reason=str(exc) if isinstance(exc,ValueError) else "挂载异常，请先核对整理批次。"
                        _state(ctx.db,row,"blocked",data,reason+" 旧版保留。")
                _discover(ctx,key)
        except (OSError,ValueError) as exc:
            log.debug("Cloud organization deferred: %s",type(exc).__name__)
