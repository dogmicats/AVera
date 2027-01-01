"""Meter the bytes read from the mount, never hand its path to ffmpeg."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from server.domains.file_facts import record
from server.media.cloud_guard import active_transfer_or_cast
from server.media.preview_budget import Deferred
from server.media.cloud_permissions import MIB, PUBLIC_SOURCE, load, require, source_revision, sources, usage, verify
from server.media.cloud_sample import LIMIT, read_sample
from server.scraper.organize_export import VIDEO
from server.providers.source_facts import fingerprint

FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,flv,asf,rm"


@contextmanager
def lease(db, group):
    # Survives multiple server processes. OS releases the lease even after a crash.
    from hashlib import sha256
    slot = sha256(group.lower().encode()).digest()[0]
    with (db.db_dir / f".mount-reader-{slot}").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("同组已有读取任务，请稍后再试。") from exc
        yield


def reserve(c, lib, p, amount, ticket):
    now = time.time()
    c.execute("DELETE FROM cloud_usage WHERE started<=?", (now-86400,))
    stats, last = usage(c, lib, p, now)
    require(not last or now-last >= p.interval, "尚在读取间隔内，请稍后再试。")
    require(stats["attempts"] < p.daily_files and stats["remaining"] >= amount,
            "已达到近 24 小时的次数或读取额度。")
    failures = c.execute("SELECT failure FROM cloud_usage WHERE pool=? AND started>? "
                         "ORDER BY started DESC LIMIT 2", (p.group.lower(), now-21600)).fetchall()
    require(len(failures) < 2 or not all(r[0] for r in failures), "挂载连续异常，已暂停本组读取 6 小时。")
    c.execute("INSERT INTO cloud_usage VALUES(?,?,?,?,?,0,0)",
              (ticket, p.group.lower(), lib["id"], now, amount))


class Meter:
    def __init__(self, stream, check, cap):
        self.stream, self.check, self.cap = stream, check, cap
        self.used = 0

    def __getattr__(self, name):
        # Preserve the bounded preview adapter's response headers.
        return getattr(self.stream, name)

    def seek(self, offset):
        self.check()
        return self.stream.seek(offset)

    def read(self, size):
        self.check()
        chunk = self.stream.read(min(size, self.cap-self.used))
        self.used += len(chunk)
        return chunk


def read_preview(db, key, reader, store, frame, limits, permitted):
    """Keep independent provider consent. Reserve shared capacity before the
    provider budget so a local refusal can never count as a provider failure.
    """
    from contextlib import ExitStack
    from server.media.cloud_permissions import eligible
    with db.catalog_db() as c:
        lib = c.execute("SELECT * FROM libraries WHERE library_key=?", (key,)).fetchone()
        policy = None
        if eligible(lib):
            _, _, policy, rev = load(c, key)
    if not policy or not policy.reading:
        return store.read(frame, limits, permitted=permitted, reader=reader)

    def check():
        with db.catalog_db() as c:
            if load(c, key)[3] != rev:
                raise Deferred("withdrawn")

    class BudgetedReader:
        enforces_bounds = getattr(reader, "enforces_bounds", False)
        started = False
        meter = None

        @contextmanager
        def once(self, frame, deadline):
            check()
            self.started = True
            with reader.once(frame, deadline) as response:
                self.meter = Meter(response, check, frame.length)
                yield self.meter
            check()

    wrapped = BudgetedReader()
    ticket = secrets.token_hex(16)
    with ExitStack() as stack:
        try:
            stack.enter_context(lease(db, policy.group))
            with db.catalog_db() as c:
                c.execute("BEGIN IMMEDIATE")
                require(load(c, key)[3] == rev and frame.length <= policy.per_mib*MIB, "quota")
                reserve(c, lib, policy, frame.length, ticket)
        except (OSError, ValueError):
            raise Deferred("quota") from None
        try:
            return store.read(frame, limits, permitted=permitted, reader=wrapped)
        finally:
            with db.catalog_db() as c:
                if not wrapped.started:
                    c.execute("DELETE FROM cloud_usage WHERE ticket=?", (ticket,))
                else:
                    used = wrapped.meter.used if wrapped.meter else 0
                    c.execute("UPDATE cloud_usage SET reserved=?,used=? WHERE ticket=?", (used, used, ticket))


def inspect_video(path):
    proc = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                           "-format_whitelist", FORMATS,
                           "-show_entries", "stream=codec_type,codec_name,width,height,duration:format=duration",
                           "-of", "json", str(path)], capture_output=True, timeout=15)
    require(not proc.returncode, "当前样本无法识别视频，可手动增加本次读取量。")
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    require(video.get("width") and video.get("height"), "未识别视频轨，未保存结果。")
    seconds = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    return dict(width=video["width"], height=video["height"], codec=video.get("codec_name", ""),
                duration_sec=round(seconds), tracks=sum(s.get("codec_type") == "subtitle" for s in streams))


def decode(ctx, meter, row, action, full, directory):
    size = row["file_size"]
    if action == "cover" and not full:
        sample = read_sample(meter, lambda: False)
    else:
        sample = directory / "input.bin"
        if full or action == "subtitle":
            require(shutil.disk_usage(directory).free >= size + 64*MIB, "临时空间不足，未读取视频。")
            with sample.open("xb") as out:
                while meter.used < size:
                    chunk = meter.read(min(size-meter.used, 2*MIB))
                    require(chunk, "视频读取不完整，已停止。")
                    out.write(chunk)
        else:
            sample.write_bytes(read_sample(meter, lambda: False))
    meter.check()
    if action == "probe":
        meta = inspect_video(sample)
        return meta, f"{meta['width']}×{meta['height']} · {meta['codec']} · {meta['duration_sec']} 秒 · {meta['tracks']} 条字幕轨"
    if action == "subtitle":
        # A successful ffmpeg exit on a partial Matroska stream can silently drop later cues.
        require(meter.used == size, "未完整读取视频，未保存残缺字幕。")
        from server.media.ffmpeg_guard import run_ffmpeg_guarded
        result = run_ffmpeg_guarded(
            ["ffmpeg", "-v", "error", "-xerror", "-protocol_whitelist", "file",
             "-format_whitelist", FORMATS,
             "-i", str(sample), "-map", "0:s:0", "-f", "srt", "-fs", str(6*MIB), "pipe:1"],
            mode="snap", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, wait_timeout=3)
        require(result.returncode == 0 and b"-->" in result.stdout and len(result.stdout) <= 5*MIB,
                "未获得完整文字字幕，可能没有内封软字幕或首条为图形字幕。")
        return result.stdout, "内封字幕已保存到 AVera，未改动原目录。"
    image = directory / "preview.jpg"
    if full:
        # A complete input must not be interpreted as a playlist or a network URL.
        from server.media.ffmpeg_guard import run_ffmpeg_guarded
        result = run_ffmpeg_guarded(
            ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
             "-format_whitelist", FORMATS, "-i", str(sample), "-map", "0:V:0", "-frames:v", "1",
             "-an", "-sn", "-dn", "-vf", "scale=720:720:force_original_aspect_ratio=decrease",
             "-q:v", "3", str(image)], mode="snap", timeout=25, wait_timeout=2, stderr=subprocess.DEVNULL)
        ok = result.returncode == 0
    else:
        ok = ctx.media_exp._extract_frame(sample, 0, image, width=720)
    require(ok and image.is_file() and image.stat().st_size > 0,
            "未能从样本中提取封面，原图已保留。")
    return image, "封面已保存到 AVera。"


def _identity(row):
    path = Path(row["file_path"])
    before = path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_ino and before.st_size == row["file_size"]
            and (not row["scanned_ns"] or row["scanned_ns"] == before.st_mtime_ns),
            "文件已变化或标识不可靠，请重新扫描。")
    return before


def _consent(revision, action, before):
    return fingerprint(revision, action, before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)


def prepare(db, key, sid, revision, action):
    """Only the single selected file is stat'ed before asking for full-read consent."""
    with db.catalog_db() as c:
        rows = sources(c, key, sid=sid)
        require(rows, "片源已变化，请刷新。")
        _, _, p, rev = verify(c, key, path=rows[0]["file_path"])
        require(getattr(p, action) != "off" and source_revision(rows[0], rev) == revision,
                "片源或权限已变化，请刷新。")
        return {"consent": _consent(revision, action, _identity(rows[0]))}


def read(ctx, key, sid, revision, action, *, full=False, automatic=False, consent=""):
    db = ctx.db
    with db.catalog_db() as c:
        _, _, p, rev = load(c, key)
    mode = getattr(p, action)
    require(mode == "auto" or not automatic and mode == "manual", "该库未授权此次读取。")
    require(not (automatic and full), "后台不得解除读取上限。")
    if automatic and action == "cover":
        require(not ctx.cloud_cover_drip._paused(), "自动补图已暂停。")

    expected = revision

    def current(c):
        rows = sources(c, key, sid=sid)
        require(rows and source_revision(rows[0], rev) == expected, "片源或权限已变化，请刷新。")
        return rows[0]

    def check():
        require(not ctx.ingest_pipeline.playback_active() and not active_transfer_or_cast(db),
                "正在播放、投屏或传输，已暂停读取。")
        with db.catalog_db() as c:
            require(load(c, key)[3] == rev, "读取授权已撤回，未保存结果。")
            current(c)

    check()
    ticket = secrets.token_hex(16)
    with lease(db, p.group):
        with db.catalog_db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = current(c)
            path = Path(row["file_path"])
            require(path.suffix.lower() in VIDEO, "此格式不支持挂载读取。")
            lib, grant, _, _ = verify(c, key, rev, path)
            if action == "cover":
                require(not row["poster_path"] and not row["fanart_path"] and
                        not {"poster", "cover", "poster_path", "fanart", "fanart_path"}.intersection(
                            json.loads(row["locked_fields_json"])), "已存在封面或已锁定，保留原图。")
            size = row["file_size"]
            cap = size if full else min(size, p.per_mib*MIB)
            if action == "subtitle":
                require(cap == size, "提取完整字幕可能需要读取整片，超过单文件上限。可单次确认完整读取。")
            elif not full:
                cap = min(cap, LIMIT)
            before = _identity(row)
            if full:
                require(consent == _consent(revision, action, before), "文件或动作已改变，请重新确认本次完整读取。")
            reserve(c, lib, p, cap, ticket)
            if full:
                # Burn the displayed file's one-shot consent before opening it, even if decoding fails.
                c.execute("INSERT OR REPLACE INTO cloud_activity VALUES(?,'full',?,'')", (sid,ticket))
                row["consent"] = ticket
                expected = source_revision(row,rev)
        meter, failed, message = None, False, "已停止，未保存结果。"
        try:
            frames = ctx.media_exp.frames_dir / str(sid)
            frames.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=frames, prefix="cloud-") as tmp:
                with path.open("rb", buffering=0) as f:
                    require(os.path.samestat(before, os.fstat(f.fileno())), "源文件已更换。")
                    meter = Meter(f, check, cap)
                    result, message = decode(ctx, meter, row, action, full, Path(tmp))
                check()
                after = path.stat()
                require(os.path.samestat(before, after) and after.st_size == size
                        and after.st_mtime_ns == before.st_mtime_ns, "文件在读取期间发生变化，未保存。")
                with db.catalog_db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    verify(c, key, rev, path)
                    current(c)
                    if action == "probe":
                        record(c, sid, result, after.st_mtime_ns)
                if action == "subtitle":
                    ctx.subtitles._store_cached_subtitle(result, canonical_key=row["canonical_key"],
                        filename=f"embedded-{sid}.srt", source="local", provider="ffmpeg", check_active=check)
                elif action == "cover":
                    require(ctx.cloud_cover_drip._install(row, result, frames) == "extracted",
                            "已有封面或片源已变化，未覆盖。")
            return dict(message=message, bytes=meter.used)
        except OSError:
            failed, message = True, "读取失败，请检查挂载、权限、临时空间和 FFmpeg。"
            raise
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else "读取未完成，请检查挂载和媒体格式。"
            raise
        finally:
            used = meter.used if meter else 0
            with db.catalog_db() as c:
                c.execute("UPDATE cloud_usage SET reserved=?,used=?,failure=? WHERE ticket=?",
                          (used, used, int(failed), ticket))
                c.execute("UPDATE cloud_grants SET status=? WHERE library=? AND nonce=?",
                          (message[:220], lib["id"], grant["nonce"]))


def tick(ctx):
    """One attempt per idle pass. Do not retry a failed or interrupted file automatically."""
    db = ctx.db
    with db.catalog_db() as c:
        grants = c.execute("""SELECT l.library_key,g.owner FROM cloud_grants g
                              JOIN libraries l ON g.library=l.id WHERE g.policy IS NOT NULL
                              AND 'auto' IN (json_extract(g.policy,'$.cover'),json_extract(g.policy,'$.probe'),
                                             json_extract(g.policy,'$.subtitle'))
                              ORDER BY (SELECT max(started) FROM cloud_usage WHERE library=l.id)""").fetchall()
    if not grants or ctx.cloud_cover_drip._is_user_busy():
        return
    for key, owner in grants:
        with db.user_db() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (owner,)).fetchone():
                continue
        with db.catalog_db() as c:
            lib, g, policy, rev = load(c, key)
            stats, last = usage(c, lib, policy, time.time())
            if (last and last + policy.interval > time.time() or not stats["remaining"]
                    or stats["attempts"] >= policy.daily_files):
                continue
            for kind in ("probe", "cover", "subtitle"):
                if getattr(policy, kind) != "auto" or kind == "cover" and ctx.cloud_cover_drip._paused():
                    continue
                cap = min(stats["remaining"], policy.per_mib*MIB)
                if kind != "subtitle" and cap < min(LIMIT, policy.per_mib*MIB):
                    continue
                found = c.execute(f"""SELECT s.id FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id
                    LEFT JOIN cloud_activity a ON a.source=s.id AND a.kind=?
                    WHERE {PUBLIC_SOURCE} AND s.library_key=? AND s.provider='local' AND s.is_online=1 AND s.is_strm=0 AND s.file_size>0
                    AND (a.source IS NULL OR a.revision!=s.updated_at)
                    AND (?!='cover' OR (i.poster_path='' AND i.fanart_path=''))
                    AND (?!='subtitle' OR s.file_size<=?) ORDER BY s.id DESC LIMIT 1""",
                    (kind,key,kind,kind,cap)).fetchone()
                if not found:
                    continue
                rows = sources(c,key,sid=found[0])
                if not rows:
                    continue
                row = rows[0]
                revision = source_revision(row,rev)
                claimed = c.execute("""INSERT INTO cloud_activity VALUES(?,?,?,'正在核对')
                    ON CONFLICT(source,kind) DO UPDATE SET revision=excluded.revision,message=excluded.message
                    WHERE cloud_activity.revision!=excluded.revision""",
                    (found[0],kind,row["updated_at"])).rowcount
                break
            else:
                continue
        if claimed:
            try:
                message = read(ctx,key,found[0],revision,kind,automatic=True)["message"]
            except (ValueError, OSError, subprocess.SubprocessError, RuntimeError, Deferred) as exc:
                message = str(exc) if isinstance(exc, ValueError) else "自动读取未完成，请检查挂载。"
            with db.catalog_db() as c:
                c.execute("UPDATE cloud_activity SET message=? WHERE source=? AND kind=?", (message[:220],found[0],kind))
            return
