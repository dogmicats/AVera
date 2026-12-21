"""Opt-in per-owner gallery maintenance. No HTTP, video, mounts or remote jobs."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException
from PIL import Image

from server.ai import siglip_engine, still_index
from server.ai.vision import _extract_visual_features
from server.auth import AuthPrincipal
from server.media.cloud_guard import get_cloud_mount_scope
from server.media.scene_art import still_refs
from . import archive as spaces, history, library, similarity, tagger

SLICE = 16
DAILY = 384
MAX_NEW = 32
MAX_ROWS = 25000
MAX_SECONDS = 900
log = logging.getLogger(__name__)


def _admin(db, uid):
    return db.execute("SELECT username FROM users WHERE id=? AND role='admin' AND is_disabled=0 "
                      "AND can_use_ai=1", (uid,)).fetchone()


def _busy(ctx):
    if ctx.ingest_pipeline.playback_active() or os.environ.get("AVERA_GALLERY_HOLD") == "1":
        return True
    if os.name == "posix" and Path("/proc/self/fd").is_dir():
        for fd in Path("/proc/self/fd").iterdir():
            try:
                if os.readlink(fd).endswith(".avera_transfer.part"):
                    return True
            except FileNotFoundError:
                continue
    with ctx.db.user_db() as c:
        return bool(c.execute("SELECT 1 FROM local_copy_jobs WHERE state IN "
                              "('planned','queued','copying','checking','indexing','pausing') LIMIT 1").fetchone()
                    or c.execute("SELECT 1 FROM download_tasks WHERE state IN "
                                 "('running','copying','sending','submitted','transferring') LIMIT 1").fetchone()
                    or c.execute("SELECT 1 FROM pool_deliveries WHERE state='sending' LIMIT 1").fetchone()
                    or c.execute("SELECT 1 FROM cast_tokens WHERE julianday(expires_at)>julianday('now') "
                                 "LIMIT 1").fetchone())


def _catalog(ctx, scope):
    uid, allowed, hidden = scope
    where = ["ci.extrafanart_json NOT IN ('[]','')"]
    args = []
    if allowed is not None:
        clause, params = library.owned_condition(allowed)
        where.append(clause)
        args.extend(params)
    with ctx.db.catalog_for_user(uid) as c:
        return {key: (iid, mid) for iid, key, mid in c.execute(
            "SELECT ci.id,ci.canonical_key,ci.legacy_metadata_id FROM catalog_items ci WHERE "
            + " AND ".join(where), args) if iid not in hidden}


def _trusted(attr, model, blob):
    checked = spaces.recorded("", "", model, blob, attr)
    return bool(checked and checked.usable and checked.vector_sha256 == sha256(blob).hexdigest())


def _baseline(ctx, scope, engine, model, keys, saved):
    sample = []
    marker = sha256(json.dumps([scope[0], model, tagger.POLICY]).encode())
    with ctx.db.catalog_for_user(scope[0]) as c:
        for key, ref, blob, raw, album in c.execute(
            "SELECT e.canonical_key,e.still_ref,e.vector_blob,a.attrs_json,ci.extrafanart_json "
            "FROM personal.still_embeddings e JOIN personal.still_attrs a USING(canonical_key,still_ref) "
            "JOIN catalog_items ci ON ci.canonical_key=e.canonical_key WHERE e.model=? "
            "ORDER BY e.canonical_key,e.still_ref LIMIT 4096", (model,)):
            if key not in keys or ref not in still_refs(album):
                continue
            try:
                attr = json.loads(raw)
                vec = tagger.reference_vector(model, blob, attr)
                if vec is not None:
                    marker.update(json.dumps([key, keys[key], ref, sha256(blob).hexdigest()]).encode())
                    sample.append(vec)
            except (ValueError, TypeError, AttributeError):
                continue
            if len(sample) >= 1536:
                break
    # The work list alone cannot tell us whether an album member, permission
    # or vector changed while the user was away. Store no reference paths.
    fingerprint = marker.hexdigest()
    if isinstance(saved, dict) and saved.get("key") == fingerprint and saved.get("values"):
        return saved
    return dict(key=fingerprint, values=tagger.baseline(engine, model, sample))


def _source(c, key, photos, ref):
    matches = []
    for original, raw, model, blob, when in c.execute(
            "SELECT a.still_ref,a.attrs_json,e.model,e.vector_blob,e.updated_at "
            "FROM personal.still_attrs a LEFT JOIN personal.still_embeddings e USING(canonical_key,still_ref) "
            "WHERE a.canonical_key=?", (key,)):
        if still_index.resolve(original, raw, photos) != ref:
            continue
        attr = json.loads(raw)
        if not still_index.usable(attr):
            raise ValueError("excluded")
        matches.append((original, attr, model, blob, when))
    if len(matches) > 1:
        raise ValueError("ambiguous")
    return matches[0] if matches else (None, {}, None, None, None)


def _candidates(ctx, uid, work, space):
    with ctx.db.catalog_for_user(uid) as c:
        done = {}
        for item, key, ref, stamp, model, source, checked, digest in c.execute(
                "SELECT item,work,ref,stamp,model,source,checked,digest FROM personal.gallery_links WHERE owner=?",
                (uid,)):
            if key in work and item == work[key][0] and model == space:
                done.setdefault(key, {})[ref] = (stamp, source, checked, digest)
        native = {k for k, in c.execute("SELECT DISTINCT canonical_key FROM personal.still_embeddings "
                                       "WHERE model=?", (space,))}
        themed = {k for k, in c.execute("SELECT DISTINCT canonical_key FROM personal.still_attrs "
                                        "WHERE json_valid(attrs_json) AND (json_array_length(attrs_json,"
                                        "'$.gallery_v1.labels')>0 OR json_array_length(attrs_json,"
                                        "'$.gallery_v1.subjects')>0)")}
    return deque((key, *work[key], done.get(key, {})) for key in
                 sorted(work, key=lambda k: (k in themed, len(done.get(k, {})), k not in native, k)))


def _pick(ctx, uid, entry, roots, model, allow_new, now, archive):
    key, item, mid, done = entry
    root, clouds, dirs = roots
    with ctx.db.catalog_for_user(uid) as c:
        row = c.execute("SELECT extrafanart_json FROM catalog_items WHERE id=? AND canonical_key=? "
                        "AND legacy_metadata_id IS ?", (item, key, mid)).fetchone()
        if not row:
            return
        refs = still_refs(row[0])
        indexed = c.execute("SELECT 1 FROM personal.still_embeddings WHERE canonical_key=? UNION ALL "
                            "SELECT 1 FROM personal.still_attrs WHERE canonical_key=? LIMIT 1", (key,key)).fetchone()
        if not indexed and any(v[1] == 'new' for v in done.values()):
            return
        native = {v[0] for v in c.execute("SELECT still_ref FROM personal.still_embeddings "
                                         "WHERE canonical_key=? AND model=?", (key,model))}
        # Only NULL denotes a new work. A malformed legacy ID is not consent
        # to re-encode it. Other model grids still count as existing indexes.
        fresh = bool(allow_new and not indexed and mid is None and not c.execute(
            "SELECT 1 FROM personal.gallery_links WHERE owner=? AND item=? AND work=? "
            "AND data IS NOT NULL LIMIT 1", (uid, item, key)).fetchone())
        if mid and c.execute("SELECT 1 FROM main.catalog_items WHERE legacy_metadata_id=? AND id<>? LIMIT 1",
                             (mid, item)).fetchone():
            mid = None
        # Rank by actual archive membership before opening an image. An album
        # can contain many stills with only a single recoverable vector.
        historical = archive.candidates(mid)
        if not fresh and not historical and not indexed:
            return
        # One candidate per work and pass. A bad first picture cannot starve later works.
        for ref in sorted(refs, key=lambda r: (r not in native, Path(r).stem not in historical, r))[:12]:
            location = library._picture(root, ref, clouds, dirs)
            if location is None:
                continue
            path, stamp = location
            prior = done.get(ref)
            if prior and prior[0] == json.dumps(stamp):
                if prior[1] == "new" or (prior[1] not in ("miss","bad","history_miss") and prior[3]):
                    return
                if prior[1] != "bad" or now - prior[2] < 7*86400:
                    continue
            if len(done) >= 3 and not prior:
                continue
            try:
                ref0, old, grid, blob, when = _source(c, key, set(refs), ref)
            except (ValueError, TypeError, AttributeError):
                continue
            if not fresh and path.stem not in historical and spaces.space(grid) != model:
                continue
            return dict(key=key, item=item, mid=mid, ref=ref, path=path, stamp=stamp, old=old,
                        native=ref0, grid=grid, blob=blob, when=when, fresh=fresh)


def _analyze(job, archive, model, engine, reserve_image):
    path, stamp, attr = job["path"], job["stamp"], job["old"]
    if stamp[3] > history.LIMIT:
        return
    dims = library._dimensions(path, stamp)
    if not dims or dims[0]*dims[1] > 8_000_000:
        return
    raw = history._read(path, archive.clouds)
    if not raw:
        return
    digest = sha256(raw).hexdigest()
    if attr.get("content_sha256", digest) != digest:
        return
    previous = attr.get("gallery_v1")
    if previous is not None and (not isinstance(previous, dict) or previous.get("sha256") != digest
            or previous.get("method") != "verified_still" or previous.get("ver") not in (2,3)
            or previous.get("policy", 0) >= tagger.POLICY):
        return
    _, quality, _, cues = _extract_visual_features(raw)
    if quality < .42 or "placeholder" in cues:
        return
    proof = {}
    if (job["grid"] and spaces.space(job["grid"]) == model
            and _trusted(attr, job["grid"], job["blob"]) and library._current_at(stamp, job["when"])):
        source, blob = "native", job["blob"]
    else:
        hit = archive.find(job["mid"], path, raw)
        if hit:
            source = "history"
            blob, proof = hit
        elif job["fresh"] and not job["mid"]:
            reserve_image()
            values = engine.encode_images_bytes([raw])
            if not values or values[0] is None:
                return
            source, blob = "new", siglip_engine.pack_sem_vec(values[0])
        else:
            return
    vec = similarity._vector(model, blob)
    if vec is None:
        return
    evidence = dict(_index_time=datetime.now(timezone.utc).isoformat(), w=dims[0], h=dims[1], clean_score=quality, rule=tagger.POLICY,
                    content_sha256=digest, semantic_proof=dict(model=model,image=digest,
                    digest=sha256(blob).hexdigest(), **proof))
    return source, blob, vec, evidence


def _record(job, result, terms, uid, space, now):
    source, blob, info, digest = "bad", None, {}, ""
    if result:
        source, blob, _, info = result
        digest = info["content_sha256"]
        people = [t for t in terms if tagger.TERMS[t].person]
        info["gallery_v1"] = dict(method="verified_still", sha256=digest, model=space,
            first_verified=tagger._first_verified(job["old"].get("gallery_v1")),
            ver=tagger.TAGGER_VER, policy=tagger.POLICY,
            labels=[t for t in terms if not tagger.TERMS[t].person],
            subjects=[people] if people else [], subject_scope="frame")
        if not terms and source != "new":
            source = "history_miss" if source == "history" else "miss"
    return (uid, job["item"], job["key"], job["ref"], json.dumps(job["stamp"]),
            source, space, digest, blob, json.dumps(info), now)


class Maintenance:
    def __init__(self, ctx):
        self.ctx = ctx
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.pending = {}
        self.lock = threading.Lock()

    def start(self):
        self.thread = threading.Thread(target=self._run, name="gallery-maintenance", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join()

    def _run(self):
        while not self.stop.is_set():
            self.wake.wait(12)
            self.wake.clear()
            if self.stop.is_set():
                break
            try:
                with self.ctx.db.user_db() as db:
                    active = db.execute("SELECT owner FROM gallery_runs WHERE mode='on' "
                                        "AND due<=? ORDER BY due LIMIT 1", (int(time.time()),)).fetchone()
                if active:
                    self.tick(active[0])
            except Exception as exc:
                log.warning("Gallery maintenance postponed (%s)", type(exc).__name__)

    def action(self, user, op, allow_new=False):
        uid = user.user_id
        if user.role != "admin":
            raise HTTPException(403, "请使用管理员账号。")
        with self.ctx.db.user_db() as db:
            if op != "status":
                db.execute("BEGIN IMMEDIATE")
            if not _admin(db, uid):
                raise HTTPException(403, "当前账号不能维护画廊。")
            if op == "start":
                db.execute("INSERT INTO gallery_runs(owner,mode,allow_new) VALUES(?,'on',?) "
                           "ON CONFLICT(owner) DO UPDATE SET mode='on',allow_new=excluded.allow_new,"
                           "generation=generation+1,due=0,reason=''", (uid, int(allow_new)))
            elif op in ("pause", "resume", "cancel", "undo"):
                mode = dict(pause="paused", resume="on", cancel="stopped", undo="off")[op]
                db.execute("UPDATE gallery_runs SET mode=?,generation=generation+1,reason='',due=0 "
                           "WHERE owner=? AND (?!='on' OR mode='paused')", (mode,uid,mode))
                if op == "undo":
                    db.execute("DELETE FROM gallery_links WHERE owner=?", (uid,))
                    db.execute("UPDATE gallery_runs SET stats='{}',allow_new=0 WHERE owner=?", (uid,))
            row = db.execute("SELECT mode,allow_new,reason,due FROM gallery_runs WHERE owner=?", (uid,)).fetchone()
            count, covered, reused, skipped = db.execute(
                "SELECT count(*),count(DISTINCT CASE WHEN json_array_length(evidence,'$.gallery_v1.labels')>0 "
                "OR json_array_length(evidence,'$.gallery_v1.subjects')>0 THEN work END),"
                "sum(source IN ('history','history_miss')),sum(source='bad') FROM gallery_links WHERE owner=?", (uid,)).fetchone()
        if op != "status":
            self.wake.set()
        return dict(mode=row[0] if row else "off", allow_new=bool(row and row[1]),
                    reason=row[2] if row else "", checked=count, covered=covered, reused=reused or 0,
                    skipped=skipped or 0)

    def _defer(self, uid, generation, reason, seconds=60):
        with self.ctx.db.user_db() as c:
            c.execute("UPDATE gallery_runs SET reason=?,due=? WHERE owner=? AND generation=?",
                      (reason, int(time.time())+seconds, uid, generation))

    def tick(self, uid):
        if self.stop.is_set() or not self.lock.acquire(False):
            return
        try:
            with self.ctx.db.user_db() as db:
                row = db.execute("SELECT * FROM gallery_runs WHERE owner=? AND mode='on'", (uid,)).fetchone()
                if not row:
                    return
                identity = _admin(db, uid)
                if not identity:
                    db.execute("UPDATE gallery_runs SET mode='paused',reason='账号权限已变更',generation=generation+1 "
                               "WHERE owner=?", (uid,))
                    self.pending.pop(uid, None)
                    return
            generation = row["generation"]
            if _busy(self.ctx):
                return self._defer(uid, generation, "正在为播放或传输让路")
            with self.ctx.vision.gallery_review_slot() as granted:
                if not granted:
                    return self._defer(uid, generation, "等待其他画廊操作结束")
                self._step(AuthPrincipal(uid, identity[0], "admin", "bearer"), row)
        except Exception as exc:
            self.pending.pop(uid, None)
            import traceback
            location = traceback.extract_tb(exc.__traceback__)[-1]
            log.warning("Gallery slice interrupted (%s in %s:%d)", type(exc).__name__, location.name, location.lineno)
            if "generation" in locals():
                self._defer(uid, generation, "本批未写入，稍后自动核对")
        finally:
            self.lock.release()

    def _step(self, user, row):
        ctx, uid, generation = self.ctx, user.user_id, row["generation"]
        start, now = time.monotonic(), int(time.time())
        day = now // 86400
        if day < row["epoch"]:
            return self._defer(uid, generation, "请检查系统时间，暂缓自动补齐", 3600)
        if day > row["epoch"]:
            with ctx.db.user_db() as c:
                if not c.execute("UPDATE gallery_runs SET epoch=?,spent=0,work_seconds=0,analyzed=0 "
                                 "WHERE owner=? AND generation=? AND mode='on' AND epoch<?",
                                 (day, uid, generation, day)).rowcount:
                    return
                row = c.execute("SELECT * FROM gallery_runs WHERE owner=?", (uid,)).fetchone()
        if row["spent"] >= DAILY or row["work_seconds"] >= MAX_SECONDS:
            return self._defer(uid, generation, "已到本日上限，次日继续", 86400-now%86400)
        try:
            self._slice(user, row, start, now)
        finally:
            # A cancelled operation consumed CPU too. Its evidence is discarded
            # by the generation check, but cancellation cannot reset the limits.
            with ctx.db.user_db() as c:
                c.execute("UPDATE gallery_runs SET work_seconds=work_seconds+? WHERE owner=? AND epoch=?",
                          (time.monotonic() - start, uid, day))

    def _slice(self, user, row, start, now):
        ctx, uid, generation = self.ctx, user.user_id, row["generation"]
        day, analyzed = row["epoch"], row["analyzed"]

        def reserve(*, image=False):
            nonlocal analyzed
            # Commit before opening the model. A timeout, an empty encoding,
            # a late stop or a restart must not grant another free attempt.
            if image:
                library.check_access(ctx, user, membership)
                if self.stop.is_set() or _busy(ctx) or tagger._active_engine(ctx.vision)[1] != model:
                    raise RuntimeError("gallery work deferred")
            if int(time.time()) // 86400 != day or row["work_seconds"] + time.monotonic() - start >= MAX_SECONDS:
                raise RuntimeError("gallery time budget")
            with ctx.db.user_db() as c:
                if not c.execute(
                        "UPDATE gallery_runs SET spent=spent+?,analyzed=analyzed+? "
                        "WHERE owner=? AND generation=? AND mode='on' AND epoch=? AND due=? "
                        "AND spent+?<=? AND analyzed+?<=? AND (?=0 OR allow_new=1) AND EXISTS "
                        "(SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0 AND can_use_ai=1)",
                        (int(not image), int(image), uid, generation, day, row["due"],
                         int(not image), DAILY, int(image), MAX_NEW, int(image), uid)).rowcount:
                    raise RuntimeError("gallery budget or permission changed")
            analyzed += int(image)

        engine, model = tagger._active_engine(ctx.vision)
        if (not model or tagger.np is None or (isinstance(engine, siglip_engine.SiglipEngine)
                and not engine.store.locate(verify=True))):
            return self._defer(uid, generation, "本地视觉模型未就绪", 600)
        membership = library._scope(ctx, user), ctx.db.version(*library._MEMBERSHIP)
        root = ctx.settings.assets_dir.absolute()
        _, clouds = get_cloud_mount_scope(ctx.db)
        if not history._safe(root, clouds):
            return self._defer(uid, generation, "本地图片目录不可用")
        signature = (generation, membership, model, ctx.db.version("still_attrs","still_embeddings"))
        cache = self.pending.get(uid)
        if not cache or cache[0] != signature:
            work = _catalog(ctx, membership[0])
            frozen = _baseline(ctx, membership[0], engine, model, work, json.loads(row["stats"]))
            queue = _candidates(ctx, uid, work, model)
            self.pending[uid] = signature, queue, frozen
        else:
            _, queue, frozen = cache
        with ctx.db.user_db() as db:
            room = MAX_ROWS-db.execute("SELECT count(*) FROM gallery_links WHERE owner=?", (uid,)).fetchone()[0]
        if room <= 0:
            return self._defer(uid, generation, "已到维护容量上限", 86400)
        take = min(SLICE, DAILY-row["spent"], room)
        batch, vectors, positions = [], [], []
        roots = root, clouds, set()
        visited = 0
        with history.History(ctx.settings, clouds, engine) as archive:
            while queue and len(batch) < take and visited < 96:
                if self.stop.is_set():
                    return
                if ((visited and time.monotonic()-start > 8)
                        or row["work_seconds"] + time.monotonic()-start >= MAX_SECONDS):
                    break
                with ctx.db.user_db() as c:
                    if not c.execute("SELECT 1 FROM gallery_runs WHERE owner=? AND generation=? AND mode='on'",
                                     (uid, generation)).fetchone():
                        return
                if _busy(ctx):
                    self.pending.pop(uid, None)
                    return self._defer(uid, generation, "正在为播放或传输让路")
                entry = queue.popleft()
                visited += 1
                job = _pick(ctx, uid, entry, roots, model, row["allow_new"] and analyzed < MAX_NEW, now, archive)
                if job is None:
                    continue
                reserve()
                try:
                    result = _analyze(job, archive, model, engine, lambda: reserve(image=True))
                except (ValueError, TypeError, SyntaxError, OSError, Image.DecompressionBombError):
                    result = None
                if result:
                    positions.append(len(batch))
                    vectors.append(result[2])
                batch.append((job, result))
            archive_ready = archive.ready
        if self.stop.is_set():
            return
        if _busy(ctx):
            self.pending.pop(uid, None)
            return self._defer(uid, generation, "正在为播放或传输让路")
        scores = tagger._score(engine, model, vectors, frozen["values"])
        if scores is None or len(scores) != len(vectors) or tagger._active_engine(ctx.vision)[1] != model:
            self.pending.pop(uid, None)
            return self._defer(uid, generation, "本地模型正在切换或尚未就绪")
        lookup = dict(zip(positions, scores))
        records = []
        for i, (job, result) in enumerate(batch):
            try:
                if (job["path"].resolve(strict=True) != job["path"]
                        or library._stamp(job["path"].lstat()) != job["stamp"]):
                    continue
            except OSError:
                continue
            records.append(_record(job, result, lookup.get(i, []), uid, model, now))
        library.check_access(ctx, user, membership)
        if (_busy(ctx) or self.stop.is_set() or ctx.db.version("still_attrs","still_embeddings") != signature[-1]):
            self.pending.pop(uid, None)
            return self._defer(uid, generation, "环境有变化，稍后继续")
        reason = "" if queue else "本轮核对完毕，自动留意新增作品"
        if not archive_ready:
            reason = "未接通旧索引或匹配模型，已跳过历史库。请核对旧库只读目录和本机模型"
        with ctx.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not _admin(c, uid):
                self.pending.pop(uid, None)
                return
            changed = c.execute(
                "UPDATE gallery_runs SET due=?,reason=?,stats=? "
                "WHERE owner=? AND generation=? AND mode='on' AND due=? AND epoch=?",
                (now+(10 if queue else 3600), reason, json.dumps(frozen), uid, generation, row["due"], day)).rowcount
            if not changed:
                self.pending.pop(uid, None)
                return
            c.executemany("INSERT OR REPLACE INTO gallery_links "
                          "(owner,item,work,ref,stamp,source,model,digest,data,evidence,checked) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?)", records)
        if not queue:
            self.pending.pop(uid, None)
