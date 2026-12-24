"""Scoped, expiring previews. A preview cannot accept replacement data from the browser."""
import base64
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import time

from fastapi import HTTPException
from PIL import Image

from server.db.connection import utc_now_iso
from server.db.number_alias import sibling
from server.providers.base import refresh_item_index
from server.scraper.source_checks import portrait_asset, risky_plot

FIELDS = {name: name for name in ("title", "original_title", "plot", "studio", "series",
                                  "publisher", "director", "release_date", "runtime_sec")}
FIELDS.update(actors="actors_json", tags="tags_json", extrafanart="extrafanart_json", trailer_urls="trailer_urls_json",
              poster="poster_path", fanart="fanart_path")
IMAGES = {"poster": "output_path", "fanart": "raw_fanart_path"}
ALIASES = {"release": "release_date", "runtime": "runtime_sec", "cover": "poster",
           "wide": "fanart", "stills": "extrafanart", "trailers": "trailer_urls", "poster_url": "poster", "fanart_url": "fanart",
           **{v: k for k, v in FIELDS.items()}}
_lock = threading.Lock()


def _read(conn, iid):
    row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
    if not row:
        raise HTTPException(404, "影片已移除，请返回片库。")
    return dict(row)


def _protected(ctx, uid, row):
    with ctx.db.user_db() as conn:
        key = row["canonical_key"]
        meta = conn.execute("SELECT fields_json,cover,wide FROM meta_override WHERE user_id=? AND canonical_key=?",
                            (uid, key)).fetchone()
        art = conn.execute("SELECT 1 FROM cover_override WHERE user_id=? AND kind IN ('film','item') AND key=?",
                           (uid, key)).fetchone()
    try:
        fields = json.loads(row["locked_fields_json"] or "[]")
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise ValueError
        locks = set(fields)
        if meta:
            overrides = json.loads(meta[0] or "{}")
            if not isinstance(overrides, dict):
                raise ValueError
            locks.update(overrides)
            if meta[1]:
                locks.add("poster")
            if meta[2]:
                locks.add("fanart")
        if art:
            locks.update(IMAGES)
        return {ALIASES.get(k, k) for k in locks}
    except (TypeError, ValueError):
        raise HTTPException(409, "无法确认人工锁定状态，请先核对影片资料。")


def _cache(ctx):
    if not hasattr(ctx, "_field_previews"):
        ctx._field_previews = {}
    store = ctx._field_previews
    for token, entry in list(store.items()):
        if entry[0] <= time.monotonic():
            del store[token]
    return store


def _current(ctx, row, field):
    value = row[FIELDS[field]]
    if field in IMAGES:
        return ctx.public_image_url(value) if value else ""
    if FIELDS[field].endswith("_json"):
        try:
            value = json.loads(value or "[]")
        except ValueError:
            return "原资料格式异常"
        return (f"{len(value)} 张" if field == "extrafanart" else "、".join(map(str, value)))
    return str(value or "")


def _preview_images(engine, key, merged, records, selected):
    with tempfile.TemporaryDirectory() as work:
        result = engine._download_and_crop_cover(
            key, merged.fanart_url, merged.poster_url, output_dir=Path(work),
            backup_urls=engine._collect_cover_candidates(merged, records))
        if not result:
            return {}, ""
        source = next((s for s, r in records.items()
                       if result.get("source_url") in (r.fanart_url, r.poster_url)), "封面来源")
        return {k: Path(result[v]).read_bytes() for k, v in IMAGES.items() if k in selected}, source


def select_source(engine, key, source, detail_url):
    # A pasted URL identifies a registered provider. Never fetch browser supplied URLs.
    if not source and not detail_url:
        return {}
    matches = []
    for sid, adapter in engine._adapters.items():
        if source and sid != source:
            continue
        if not adapter.is_enabled() or not adapter.applies_to(key):
            continue
        if detail_url:
            slug = key.lower().replace("-", "")
            if not sid.startswith("official_") or not any(
                    detail_url.rstrip("/") == domain.rstrip("/") + "/works/detail/" + slug
                    for domain in adapter.source_config().get("domains", []) if domain.startswith("https://")):
                continue
        matches.append(sid)
    if len(matches) != 1:
        raise HTTPException(422, "请核对来源和番号。网址仅支持已启用片商的本片详情页。")
    return {"only_sources": matches}


def preview(ctx, uid, iid, fields, source="", detail_url=""):
    fields = [ALIASES.get(field, field) for field in fields]
    if not fields or set(fields) - FIELDS.keys():
        raise HTTPException(422, "请重新选择要更新的资料。")
    with ctx.db.catalog_db() as conn:
        row = _read(conn, iid)
    key = row["canonical_key"]
    if not key or row["is_non_standard"] or not row["number"] or key != row["number"] or row["episode_no"]:
        raise HTTPException(409, "请先核对作品番号和分集，当前档案无法安全地按字段更新。")
    locked = _protected(ctx, uid, row)
    selected = set(fields) - locked
    engine = ctx.scraper
    records, errors = engine.fetch_sources(
        key, use_cache=False, cache_results=False, learn_prefix=False,
        **select_source(engine, key, source, detail_url)) if selected else ({}, {})
    valid = {s: r for s, r in records.items()
             if r.source_id == s and r.canonical_key == key and r.number in ("", key)}
    if "plot" in selected:
        from dataclasses import replace
        valid = {s: replace(r, plot="") if risky_plot(r.plot, r.title, key) else r for s,r in valid.items()}
    merged = engine.normalizer.merge_records(key, valid) if valid else None
    pictures, origin = {}, ""
    if merged and selected.intersection(IMAGES):
        pictures, origin = _preview_images(engine, key, merged, valid, selected)
    still_values, still_origin = [], ""
    if merged and "extrafanart" in selected:
        for sid, urls in engine._collect_still_candidate_groups(merged, valid):
            if engine.assets_dir and engine._transport is None:
                usable = engine._localize_stills_webp(key, urls)
            else:
                usable = urls
            if usable:
                still_values, still_origin = usable, sid
                break
    changes, lines = {}, []
    for k in dict.fromkeys(fields):
        current = _current(ctx, row, k)
        line = dict(field=k, current=current, candidate="", source="", reason="")
        lines.append(line)
        if k in locked:
            line.update(reason="已锁定或手动修改，保留原值")
            continue
        image = k in IMAGES
        value = pictures.get(k) if image else (still_values if k == "extrafanart" else getattr(merged, k, None))
        if k in ("title", "plot") and value and ctx.translator:
            value = ctx.translator.lookup_cache(value, k) or value
        if k == "title" and value == key:
            value = ""
        if k == "plot" and value and risky_plot(value, merged.title, key):
            value = ""
        if not value:
            if not valid and errors:
                reason = "来源查询失败或受限，请检查来源状态后重试，保留原值"
            elif image:
                reason = "未找到可用的清晰图片，候选可能是占位图或无法访问，保留原图"
            elif k == "plot":
                reason = "来源没有可确认的本片简介，请尝试其他来源，保留原值"
            else:
                reason = "没有可信新资料，保留原值"
            if k == "plot" and errors:
                blocked = [sid for sid in ("airav", "avbase", "fanza", "mgstage") if sid in errors and errors[sid] != "\u672a\u547d\u4e2d\u8be5\u756a\u53f7"]
                if blocked:
                    reason += " (" + "/".join(blocked) + " \u53d7\u9650)"
            line.update(reason=reason)
            continue
        if image:
            if len(value) > 2000000:
                line.update(reason="候选图过大，保留原图")
                continue
            candidate = "data:image/webp;base64," + base64.b64encode(value).decode()
        elif isinstance(value, list):
            candidate = (f"{len(value)} 张" if k == "extrafanart" else "、".join(value))
            if k == "extrafanart":
                line["samples"] = [ctx.public_image_url(u) for u in value[:6]]
        else:
            candidate = str(value)
        source = origin if image else (still_origin if k == "extrafanart" else merged.field_sources.get(k, ""))
        if not source and not image:
            source = next((s for s, r in valid.items() if getattr(r, k, None) == value), "多来源整理")
        line.update(candidate=candidate, source=source)
        old = row[FIELDS[k]]
        if isinstance(value, list):
            value = json.dumps(value, ensure_ascii=False)
        if old == value or (image and hashlib.sha256(value).hexdigest() in str(old)):
            line.update(reason="与当前相同")
        else:
            changes[k] = value
    token = ""
    if changes:
        token = secrets.token_urlsafe(24)
        with _lock:
            store = _cache(ctx)
            while len(store) >= 12:
                del store[next(iter(store))]
            store[token] = (time.monotonic()+300, uid, iid, row, changes)
    return dict(preview_id=token, lines=lines, incomplete=bool(errors or len(valid) != len(records)))


def commit(ctx, uid, iid, token, fields):
    fields = [ALIASES.get(field, field) for field in fields]
    with _lock:
        store = _cache(ctx)
        entry = store.get(token)
        if not entry or entry[1:3] != (uid, iid):
            raise HTTPException(409, "预览已失效，请重新预览。")
        _, _, _, before, changes = entry
        restoring = token.startswith("undo.")
        if not fields or not set(fields).issubset(changes):
            raise HTTPException(422, "仅可应用预览中可更新的资料。")
        del store[token]
    with ctx.db.user_db() as guard, ctx.db.catalog_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Keep per-account overrides stable until the catalogue commit. Never
        # wait behind a writer which may itself need the catalogue.
        guard.execute("PRAGMA busy_timeout=0")
        try:
            guard.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise HTTPException(409, "资料正在修改，请稍后重新预览。") from exc
        guard.execute("PRAGMA query_only=ON")
        row = _read(conn, iid)
        if row != before or _protected(ctx, uid, row).intersection(fields):
            raise HTTPException(409, "影片资料或锁定状态有变化，请重新预览。")
        updates = {}
        for k in fields:
            value = changes[k]
            if k in IMAGES and not restoring:
                root = ctx.scraper.assets_dir / "posters"
                root.mkdir(parents=True, exist_ok=True)
                dest = root / f"{k}_{hashlib.sha256(value).hexdigest()}.webp"
                with tempfile.TemporaryDirectory(dir=root) as folder:
                    staged = Path(folder) / dest.name
                    staged.write_bytes(value)
                    if not dest.exists():
                        staged.replace(dest)
                value = str(dest)
            updates[FIELDS[k]] = value
        now = utc_now_iso()
        updates["updated_at"] = now
        sql = ", ".join(f"{col}=?" for col in updates)
        conn.execute(f"UPDATE catalog_items SET {sql} WHERE id=?", (*updates.values(), iid))
        refresh_item_index(conn, iid, None, set(), now, sync_actors="actors" in fields)
        after = _read(conn, iid)
    undo_id = ""
    if not restoring:
        # The previous values never leave the server. The same account, revision,
        # item scope, expiry and lock checks apply to the inverse operation.
        undo_id = "undo." + secrets.token_urlsafe(24)
        prior = {k: before[FIELDS[k]] for k in fields}
        with _lock:
            store = _cache(ctx)
            while len(store) >= 12:
                del store[next(iter(store))]
            store[undo_id] = (time.monotonic()+300, uid, iid, after, prior)
    return dict(ok=True, canonical_key=row["canonical_key"], changed=sorted(set(fields)), undo_id=undo_id)


def health(ctx, uid, after):
    """One bounded read of catalog, personal pool and managed artwork. Never scan media roots."""
    with ctx.db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT i.id,i.canonical_key,i.number,i.title,i.plot,i.poster_path,i.fanart_path,i.locked_fields_json,"
            "r.payload_json FROM catalog_items i LEFT JOIN scrape_raw_cache r "
            "ON i.canonical_key=r.canonical_key AND r.source_id='jav321' WHERE i.id>? "
            "AND i.is_non_standard=0 AND i.episode_no='' AND i.canonical_key=i.number "
            "AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups gr ON gr.id=gm.group_id "
            "WHERE gm.item_id=i.id AND gr.visibility_mode='private') ORDER BY i.id LIMIT 101", (after,)).fetchall()
        alternatives = {other for row in rows[:100] if (other := sibling(row["canonical_key"]))}
        dual = {r[0] for r in conn.execute("SELECT canonical_key FROM catalog_items WHERE canonical_key IN "
                                          "(SELECT value FROM json_each(?))", (json.dumps(sorted(alternatives)),))}
    with ctx.db.user_db() as conn:
        pooled = {r[0] for r in conn.execute(
            "SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND canonical_key IN "
            "(SELECT value FROM json_each(?))", (uid, json.dumps(sorted(alternatives))))}
    items = []
    root = (ctx.scraper.assets_dir / "posters").resolve()
    for row in rows[:100]:
        issues = {}
        key = row["canonical_key"]
        other = sibling(key)
        if other in pooled:
            issues["number"] = (f"订阅另有 {other}，存在独立档案，请核对" if other in dual
                                else f"订阅另写为 {other}，保留原决定")
        for k in IMAGES:
            raw = row[FIELDS[k]] or ""
            if portrait_asset(raw):
                issues[k] = "疑似演员头像"
            elif raw and Path(raw).is_absolute() and Path(raw).parent == root:
                try:
                    path = Path(raw)
                    if not path.resolve().is_relative_to(root):
                        continue
                    with Image.open(path) as im:
                        if min(im.size) < 300 or im.height < 440:
                            issues[k] = f"分辨率低 {im.width}×{im.height}"
                except (OSError, ValueError, Image.DecompressionBombError):
                    issues[k] = "缓存图无法读取"
        try:
            old = json.loads(row["payload_json"] or "{}")
        except ValueError:
            old = {}
        legacy = old.get("plot") if isinstance(old, dict) and not old.get("verified_synopsis") else ""
        if (row["plot"] and legacy and isinstance(legacy, str) and
                row["plot"] in (legacy, ctx.translator.lookup_cache(legacy, "plot"))):
            issues["plot"] = "旧来源未核实正文，请对照原文"
        elif row["plot"] and risky_plot(row["plot"], row["title"], key):
            issues["plot"] = "版本、编号或正文不符，请核对原文"
        from server.scraper.source_checks import retail_title
        if row["title"] and retail_title(row["title"]) != row["title"]:
            issues["title"] = "疑似包含限定商品信息，请核对作品名"
        if issues:
            try:
                protected = _protected(ctx, uid, row)
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                protected = set(issues)
                issues = {k: v + "，锁定状态异常" for k, v in issues.items()}
            items.append(dict(id=row["id"], number=key, issues=issues,
                              locked=sorted(protected.intersection(issues))))
    return dict(checked=min(100,len(rows)), items=items, next=rows[99]["id"] if len(rows)>100 else 0)
