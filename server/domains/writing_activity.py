"""Bounded personal pointers to existing story editions. No model operations here."""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from server.ai import story_shelf
from server.db.connection import utc_now_iso
from server.rbac import resolve_allowed_library_keys


class WritingActivity:
    def __init__(self, db):
        self.db = db
        # The single writer thread is never resumed by opening the service.
        with db.user_db() as c:
            c.execute("UPDATE reading_jobs SET state='interrupted' WHERE state='writing'")

    def begin(self, job):
        key, style, chapter, revision = job.key, job.style, 0, ""
        try:
            if key.startswith("@voice/"):
                key = key[7:]
                owner, style, revision, pos, _, _ = job.style.split("/", 5)
                if int(owner) != job.owner:
                    return False
                chapter = int(pos)
            now = utc_now_iso()
            with self.db.user_db() as c:
                c.execute(
                    "INSERT INTO reading_jobs(ticket,user_id,canonical_key,style,chapter,revision,state,"
                    "started_at,updated_at) VALUES(?,?,?,?,?,?,'writing',?,?)",
                    (job.ticket, job.owner, key, style, chapter, revision, now, now),
                )
                c.execute(
                    "DELETE FROM reading_jobs WHERE ticket IN (SELECT ticket FROM reading_jobs WHERE user_id=? "
                    "AND state!='writing' ORDER BY updated_at DESC,rowid DESC LIMIT -1 OFFSET 32)", (job.owner,),
                )
            return True
        except (sqlite3.Error, ValueError):
            return False

    def progress(self, job):
        self._record(job, "writing", "")

    def finish(self, job, result):
        voice = job.key.startswith("@voice/")
        rev = result.get("active_revision", "")
        saved = result.get("ok") and not result.get("rewrite_failed") and (
            voice or (result.get("novelized") and rev))
        self._record(job, "ready" if saved else "failed", rev if saved and not voice else "")

    def _record(self, job, state, revision):
        try:
            with self.db.user_db() as c:
                c.execute(
                    "UPDATE reading_jobs SET state=?,written=?,total=?,updated_at=?,"
                    "revision=CASE WHEN ?='' THEN revision ELSE ? END "
                    "WHERE user_id=? AND ticket=? AND state='writing'",
                    (state, job.done, job.total, utc_now_iso(), revision, revision, job.owner, job.ticket),
                )
        except sqlite3.Error:
            # Never turn a progress-store outage into a second paid operation.
            pass

    def needs_confirmation(self, owner, key, style):
        with self.db.user_db() as c:
            row = c.execute(
                "SELECT state FROM reading_jobs WHERE user_id=? AND canonical_key=? AND style=? AND chapter=0 "
                "ORDER BY rowid DESC LIMIT 1", (owner, key, style),
            ).fetchone()
        return row and row[0] in ("failed", "interrupted", "ready")

    def list(self, ctx, user, ticket=None):
        if user.auth_mode in ("cast", "scoped_token"):
            raise HTTPException(403, "请登录本人账号查看写作记录。")
        with self.db.user_db() as c:
            rows = c.execute(
                "SELECT * FROM reading_jobs WHERE user_id=?" + (" AND ticket=?" if ticket else "") +
                " ORDER BY state='writing' DESC,seen,updated_at DESC,rowid DESC LIMIT 36",
                (user.user_id, ticket) if ticket else (user.user_id,),
            ).fetchall()
        if not rows:
            return []
        allowed = resolve_allowed_library_keys(ctx, user)
        if allowed == set():
            return []
        keys = [row["canonical_key"] for row in rows]
        where = "canonical_key IN (" + ",".join("?" for _ in keys) + ")"
        if allowed is not None:
            where += " AND EXISTS(SELECT 1 FROM catalog_sources s WHERE s.item_id=i.id AND s.library_key IN ("
            where += ",".join("?" for _ in allowed) + "))"
            keys.extend(sorted(allowed))
        hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user.user_id)
        with self.db.catalog_db() as c:
            works = {row["canonical_key"]: row for row in c.execute(
                "SELECT id,canonical_key,number,title FROM catalog_items i WHERE " + where, keys
            ) if row["id"] not in hidden}
        items = []
        for row in rows:
            work = works.get(row["canonical_key"])
            if work is None:
                continue
            item = {k: row[k] for k in (
                "ticket", "style", "chapter", "state", "written", "total", "started_at", "updated_at",
            )}
            item.update(item_id=work["id"], number=work["number"], title=work["title"][:160], seen=bool(row["seen"]))
            if ticket:
                item["revision"] = row["revision"]
            items.append(item)
        return items

    def find(self, ctx, user, ticket, item_id=None):
        rows = self.list(ctx, user, ticket)
        if not rows or (item_id is not None and rows[0]["item_id"] != item_id):
            raise HTTPException(404, "当前账号找不到这次写作，请返回写作记录。")
        return rows[0]

    def acknowledge(self, ctx, user, ticket):
        self.find(ctx, user, ticket)
        with self.db.user_db() as c:
            changed = c.execute(
                "UPDATE reading_jobs SET seen=1 WHERE user_id=? AND ticket=? AND state!='writing'",
                (user.user_id, ticket),
            ).rowcount
        return {"ok": bool(changed)}

    def acknowledge_all(self, ctx, user):
        if user.auth_mode in ("cast", "scoped_token"):
            raise HTTPException(403, "请登录本人账号清理写作未读记录。")
        with self.db.user_db() as c:
            changed = c.execute(
                "UPDATE reading_jobs SET seen=1 WHERE user_id=? AND seen=0 AND state!='writing'",
                (user.user_id,),
            ).rowcount
        return {"ok": True, "cleared": int(changed or 0)}

    def open(self, ctx, user, ticket, item_id, key, alongside):
        job = self.find(ctx, user, ticket, item_id)
        reader = ctx.subtitles
        if job["state"] == "writing":
            live = reader.story_jobs.poll(ticket, key, user.user_id)
            if live.get("pending"):
                return live
            return dict(ok=True, pending=True, job_id=ticket, style=job["style"], written=job["written"],
                        total=job["total"], pages=[])
        previous = False
        with self.db.user_db() as c:
            shelf = story_shelf.editions(c, key)
        if job["revision"]:
            active = shelf.get(job["style"])
            if not active or active.revision != job["revision"]:
                old = shelf.get(story_shelf.PRIOR + job["style"])
                if not old or old.revision != job["revision"]:
                    return dict(ok=False, detail="这一稿已不在当前稿或上一稿中，请从影片详情打开现有版本。")
                previous = True
        result = reader.read_story(key, style=job["style"], previous=previous, alongside=alongside, shelf=shelf)
        if job["state"] != "ready":
            note = "这次写作未完成，没有自动重试。"
            if result.get("ok"):
                result["warning"] = note + "下方仍是已保存的稿件。"
            else:
                result["detail"] = note + "再次生成会使用模型额度。"
        return {**result, "style": job["style"], "state": job["state"], "resume_chapter": job["chapter"]}
