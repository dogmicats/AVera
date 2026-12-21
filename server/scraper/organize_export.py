"""Portable files from public catalog fields. Never include user history or preferences."""
from __future__ import annotations

import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .organize_guard import require, safe, stamp

OPTIONS = {"metadata_dir": "", "update_mode": "missing", "thumb": False, "stills": False,
           "avatars": False, "subtitle_copy": False}
VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".ts", ".m2ts", ".flv", ".m4v",
         ".mpg", ".mpeg", ".webm", ".iso", ".rmvb", ".asf", ".vob", ".divx", ".3gp"}
IMAGE = {".jpg", ".jpeg", ".webp", ".png", ".avif"}


def values(raw):
    data = json.loads(raw or "[]")
    require(isinstance(data, list), "资料格式异常，请先核对。")
    return [s.strip() for s in data if isinstance(s, str) and s.strip()]


def kodi(item, previous=None):
    if previous is not None:
        require(len(previous) <= 2**20, "已有 NFO 过大，请先人工核对。")
        text = previous.decode("utf-8-sig")
        require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I), "旧 NFO 含扩展声明，已保留。")
        try:
            root = ET.fromstring(text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        except ET.ParseError as exc:
            raise ValueError("旧 NFO 无法解析，已保留。") from exc
        require(root.tag == "movie", "旧文件不是影片 NFO，已保留。")
    else:
        root = ET.Element("movie")
    changed = False
    fields = dict(num=item["number"] or item["canonical_key"], title=item["title"],
                  originaltitle=item["original_title"], plot=item["plot"], premiered=item["release_date"],
                  studio=item["studio"], director=item["director"], set=item["series"])
    if item["runtime_sec"]:
        fields["runtime"] = str(max(1, int(item["runtime_sec"]) // 60))
    for field, value in fields.items():
        if value and root.find(field) is None:
            ET.SubElement(root, field).text = value
            changed = True
    for field, key in (("actor", "actors_json"), ("tag", "tags_json")):
        if root.find(field) is not None:
            continue
        for value in values(item[key]):
            node = ET.SubElement(root, field)
            if field == "actor":
                node = ET.SubElement(node, "name")
            node.text = value
            changed = True
    if previous is not None and not changed:
        return previous
    if previous is None:
        ET.indent(root, space="  ")
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    try:
        ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("资料含 NFO 不支持的字符，请先修正。") from exc
    require(len(data) <= 2**20, "生成的 NFO 过大。")
    return data


def jpg(path):
    from PIL import Image
    with Image.open(path, formats=["JPEG", "PNG", "WEBP", "AVIF"]) as image:
        require(0 < image.width * image.height <= 32_000_000, "图片尺寸超出限制。")
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=94)
        return output.getvalue()


def file_data(op, item, dst):
    if op["kind"] == "nfo":
        return kodi(item, dst.read_bytes() if op.get("merge") else None)
    return jpg(Path(op["asset"]))


def managed(service, key, target, current):
    with service.db.user_db() as conn:
        rows = conn.execute("SELECT created_files_json FROM organize_ledger "
                            "WHERE canonical_key=? AND status='applied' ORDER BY id DESC", (key,))
        for row in rows:
            journal = json.loads(row[0])
            if not isinstance(journal, dict):
                continue
            for op in journal.get("files", []):
                if op["dst"] == str(target) and op["kind"] in ("nfo", "image"):
                    return not op.get("merge") and current == op["after"]
    return False


def exports(scope, item, dst, policy, operations, notes):
    from .organizer import sanitize_segment
    if not any(policy[k] for k in ("write_nfo", "write_images", "thumb", "stills", "avatars")):
        return
    root = scope.root
    service = scope.service
    if policy["metadata_dir"]:
        folder = scope.path(root / policy["metadata_dir"] / sanitize_segment(item["number"] or item["canonical_key"]))
    else:
        folder = dst.parent
    many = item.get("variants", 1) > 1 or (policy["mode"] == "keep" and not policy["metadata_dir"]) or (
        folder.exists() and any(p.suffix.lower() in VIDEO and p != dst for p in folder.iterdir()))
    prefix = dst.stem + "-" if many else ""
    update = policy["update_mode"]

    def add(target, asset=None):
        target = scope.path(target)
        if any(Path(op["dst"]) == target for op in operations):
            notes.append(f"沿用原有 {target.name}")
            return
        current = stamp(target, content=True)
        if current and (update == "missing" or (update == "merge" and asset)
                        or (update == "managed" and not managed(service, item["canonical_key"], target, current))):
            notes.append(f"保留已有 {target.name}")
            return
        op = dict(kind="image" if asset else "nfo", dst=str(target), before=current)
        if asset:
            raw = Path(asset)
            if (not service.assets or not raw.is_absolute() or not raw.is_relative_to(service.assets)
                    or raw.suffix.lower() not in IMAGE):
                notes.append(f"{target.name} 无本地缓存")
                return
            safe(service.assets, raw)
            proof = stamp(raw, content=True)
            if not proof:
                notes.append(f"{target.name} 缓存缺失")
                return
            op.update(asset=str(raw), proof=proof)
            if current and current[-1] == hashlib.sha256(jpg(raw)).hexdigest():
                return
        else:
            op["merge"] = bool(current and update == "merge")
            op["output"] = hashlib.sha256(file_data(op, item, target)).hexdigest()
            if current and current[-1] == op["output"]:
                return
        operations.append(op)

    if policy["write_nfo"]:
        add(folder / (dst.stem + ".nfo"))
    if policy["write_images"]:
        for name, key in (("poster", "poster_path"), ("fanart", "fanart_path")):
            if item[key]:
                add(folder / f"{prefix}{name}.jpg", item[key])
            else:
                notes.append(f"暂无 {name} 图片")
    stills = values(item["extrafanart_json"]) if policy["thumb"] or policy["stills"] else []
    if policy["thumb"]:
        thumb = next(iter(stills), "") or item["fanart_path"] or item["poster_path"]
        if thumb:
            add(folder / f"{prefix}thumb.jpg", thumb)
        else:
            notes.append("暂无缩略图")
    if policy["stills"]:
        if len(stills) > 60:
            notes.append("单片仅导出前 60 张剧照")
        if not stills:
            notes.append("暂无剧照")
        for i, raw in enumerate(stills[:60], 1):
            add(folder / f"{prefix}extrafanart" / f"fanart{i}.jpg", raw)
    if policy["avatars"]:
        with service.db.catalog_db() as db:
            for name in values(item["actors_json"])[:30]:
                row = db.execute("SELECT avatar_path FROM actors WHERE canonical_name=?", (name,)).fetchone()
                if row and row[0]:
                    add(folder / ".actors" / (sanitize_segment(name) + ".jpg"), row[0])
                else:
                    notes.append(f"{name} 暂无头像")
