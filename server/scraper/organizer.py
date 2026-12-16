"""Post-Scrape Local File Organizer, Renamer, Sidecar Relocator & Undo Ledger (DESIGN_DATA_SCRAPER.md §12).

Safety Master Switch:
  - Per-library `organize.enabled` defaults strictly to FALSE (read-only托管 by default).
  - Never executes on `:ro` read-only mounts, `.strm`/remote libraries, or `MOUNT_UNAVAILABLE` paths.
  - Mandatory version (`-UC`, `-C`, `-4K`) & disc-part (`-CD1`, `-CD2`) preservation — NEVER overwrites existing files.
  - Cross-platform path sanitization + UTF-8 byte-length segment truncation (<= 180 bytes).
  - Atomic same-volume `os.replace()`, verified cross-volume copy+swap, strict same-volume `hardlink` (no silent downgrade).
  - Lockstep companion subtitle migration, safe empty/junk-only dir cleanup, atomic DB path sync, and batch rollback.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import is_library_cloud_mount
from server.providers.base import canonical_source_path
from server.providers.fs_probe import PathState, probe_path

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
AD_JUNK_EXTS = {".url", ".lnk", ".txt", ".html", ".htm"}
AD_JUNK_MAX_BYTES = 16 * 1024
AD_JUNK_NAME_RE = re.compile(r"(宣传|广告|推广|免责|说明|readme|visit|www\.|\.com|最新地址|永久地址|核工厂|草榴|sis001|1024)", re.I)

PRESET_TEMPLATES: dict[str, str] = {
    "flat_number": "{number}/{number}{version_suffix}{disc_part}",
    "actor_hierarchy": "{actor_dir}/{number}/{number}{version_suffix}{disc_part}",
}

VALID_MODES = ("move", "hardlink", "copy", "symlink")
VALID_CONFLICT_POLICIES = ("skip", "dedupe_suffix", "quality_compare")

_FORBIDDEN_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WS_RE = re.compile(r"\s+")
_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_DISC_RE = re.compile(r"(?:^|[-_.\s])(?:cd|disc|part|pt)[-_.\s]*(\d{1,2})(?:$|[-_.\s])", re.I)
# Only -A/-B are single-letter multi-part suffixes; NEVER mistake -C (Chinese subtitle) for CD3!
_PART_LETTER_RE = re.compile(r"(?:[-_])([AB])$")


def truncate_utf8_bytes(text: str, max_bytes: int = 180) -> str:
    """Truncate string strictly by UTF-8 byte length without splitting multibyte characters."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8").rstrip(" ._-")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def sanitize_segment(raw: str, *, max_bytes: int = 180, fallback: str = "UNKNOWN") -> str:
    """Cross-platform Windows/macOS/Linux/SMB safe single path segment (<= 180 UTF-8 bytes)."""
    cleaned = _FORBIDDEN_CHARS_RE.sub(" ", str(raw or ""))
    cleaned = _WS_RE.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = fallback
    if cleaned.upper() in _WIN_RESERVED:
        cleaned = f"{cleaned}_"
    cleaned = truncate_utf8_bytes(cleaned, max_bytes=max_bytes).strip(" .")
    return cleaned or fallback


def format_actor_dir(actors: list[str]) -> str:
    """Actor folder rule (§12.1): 0 -> 未知演员, 1 -> main, 2-3 -> joined, >=4 -> 多人合演."""
    clean = [sanitize_segment(a, max_bytes=48, fallback="") for a in actors if str(a).strip()]
    clean = [a for a in clean if a]
    if not clean:
        return "未知演员"
    if len(clean) == 1:
        return clean[0]
    if len(clean) <= 3:
        return sanitize_segment("、".join(clean), max_bytes=120, fallback=clean[0])
    return "多人合演"


def build_version_suffix(version_tags: list[str]) -> str:
    """Deterministic structured version suffix so -UC / -C / -4K / -LEAK never collide."""
    tags = {str(t).strip().upper() for t in version_tags if str(t).strip()}
    parts: list[str] = []
    has_u = any(t in tags for t in ("破解", "无码破解", "无码流出", "无码", "UNCENSORED", "U", "UC"))
    has_c = any(t in tags for t in ("中字", "中文字幕", "字幕", "C", "UC", "CH"))
    if "LTX" in tags:
        parts.append("LTX")
    if has_u and has_c:
        parts.append("UC")
    elif has_u:
        parts.append("U")
    elif has_c:
        parts.append("C")
    if any(t in tags for t in ("4K", "2160P", "UHD")):
        parts.append("4K")
    if any(t in tags for t in ("流出", "LEAK", "LEAKED")):
        parts.append("LEAK")
    if not parts:
        return ""
    return "-" + "-".join(parts)


def extract_disc_part(file_path: str, version_tags: list[str] | None = None) -> str:
    """Extract canonical disc/part suffix (e.g. -CD1, -CD2) to guarantee multi-part videos never overwrite."""
    stem = Path(file_path).stem
    m = _DISC_RE.search(stem)
    if m:
        return f"-CD{int(m.group(1))}"
    for t in (version_tags or []):
        m2 = re.match(r"^(?:CD|PART)(\d{1,2})$", str(t).strip(), re.I)
        if m2:
            return f"-CD{int(m2.group(1))}"
    m3 = _PART_LETTER_RE.search(stem)
    if m3 and len(stem) >= 6:
        idx = ord(m3.group(1).upper()) - ord("A") + 1
        return f"-CD{idx}"
    return ""


def render_target_relpath(
    template: str,
    *,
    number: str,
    title: str = "",
    actors: list[str] | None = None,
    studio: str = "",
    release_date: str = "",
    version_tags: list[str] | None = None,
    src_path: str = "",
) -> Path:
    """Render sanitized relative path (without video extension), enforcing version/disc tail preservation."""
    tpl = (template or PRESET_TEMPLATES["flat_number"]).strip() or PRESET_TEMPLATES["flat_number"]
    num_seg = sanitize_segment(number, max_bytes=64, fallback="UNKNOWN")
    year = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else "未知年份"
    ver_suf = build_version_suffix(version_tags or [])
    disc = extract_disc_part(src_path, version_tags)

    ctx = {
        "number": num_seg,
        "title": sanitize_segment(title or num_seg, max_bytes=120, fallback=num_seg),
        "actor_dir": format_actor_dir(actors or []),
        "studio": sanitize_segment(studio or "未知片商", max_bytes=64, fallback="未知片商"),
        "year": sanitize_segment(year, max_bytes=16, fallback="未知年份"),
        "release_date": sanitize_segment(release_date or "未知日期", max_bytes=20, fallback="未知日期"),
        "version_suffix": ver_suf,
        "disc_part": disc,
    }

    # Replace placeholders safely without eval
    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        return ctx.get(key, "")

    rendered = re.sub(r"\{([a-z_]+)\}", _sub, tpl)
    raw_parts = [p for p in re.split(r"[\\/]+", rendered) if p.strip()]
    if not raw_parts:
        raw_parts = [num_seg, num_seg]

    # Reserve room for mandatory suffix + extension in the final filename segment
    tail_required = ""
    if ver_suf and "{version_suffix}" not in tpl:
        tail_required += ver_suf
    if disc and "{disc_part}" not in tpl:
        tail_required += disc

    safe_parts: list[str] = []
    for i, part in enumerate(raw_parts):
        if i == len(raw_parts) - 1:
            base = sanitize_segment(part, max_bytes=max(32, 180 - len(tail_required.encode("utf-8"))), fallback=num_seg)
            safe_parts.append(f"{base}{tail_required}")
        else:
            safe_parts.append(sanitize_segment(part, max_bytes=180, fallback=num_seg))
    return Path(*safe_parts)


def find_companion_subtitles(video_path: Path) -> list[tuple[Path, str]]:
    """Find external subtitle files in the same directory matching video stem, preserving language suffix."""
    if not video_path.parent.is_dir():
        return []
    vstem_low = video_path.stem.lower()
    out: list[tuple[Path, str]] = []
    try:
        with os.scandir(video_path.parent) as it:
            for entry in it:
                if not entry.is_file(follow_symlinks=False):
                    continue
                p = Path(entry.path)
                ext = p.suffix.lower()
                if ext not in SUBTITLE_EXTS:
                    continue
                if p.stem.lower() == vstem_low:
                    out.append((p, ext))
                elif p.stem.lower().startswith(vstem_low + ".") or p.stem.lower().startswith(vstem_low + "_"):
                    lang_tail = p.name[len(video_path.stem):]  # preserves e.g. ".zh.srt", ".chs.ass"
                    out.append((p, lang_tail))
    except OSError:
        return []
    return sorted(out, key=lambda pair: pair[0].name.lower())


def _same_device(p1: Path, p2: Path) -> bool:
    try:
        d1 = p1.stat().st_dev
        target = p2 if p2.exists() else p2.parent
        while not target.exists() and target != target.parent:
            target = target.parent
        d2 = target.stat().st_dev
        return d1 == d2
    except OSError:
        return False


def _is_writable_dir(root: Path) -> tuple[bool, str]:
    probe = probe_path(root)
    if probe.state == PathState.MOUNT_UNAVAILABLE:
        return False, f"存储挂载不可用（{probe.detail}），已禁止写入整理。"
    if probe.state != PathState.PRESENT_DIR:
        return False, f"目录不存在或未挂载：{root}"
    probe_file = root / f".avera_write_probe_{uuid.uuid4().hex[:8]}"
    try:
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            return False, f"目录 {root} 为只读挂载（:ro）或无写权限，严格禁止文件整理。"
        return False, f"目录 {root} 写入探测失败：{exc}"


def _stream_copy_verified(src: Path, dst: Path) -> None:
    """Cross-volume safe copy: write to .avera_tmp, verify exact byte size, then atomically replace dst."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.avera_tmp_{uuid.uuid4().hex[:6]}")
    src_size = src.stat().st_size
    try:
        with src.open("rb") as fin, tmp.open("wb") as fout:
            shutil.copyfileobj(fin, fout, length=4 * 1024 * 1024)
            fout.flush()
            os.fsync(fout.fileno())
        if tmp.stat().st_size != src_size:
            raise IOError(f"跨盘复制字节数校验不一致：源文件 {src_size}B != 目标 {tmp.stat().st_size}B")
        os.replace(tmp, dst)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _physical_transfer(src: Path, dst: Path, mode: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise FileExistsError(f"拒绝覆盖已存在的目标文件：{dst}")
    if mode == "move":
        if _same_device(src, dst):
            os.replace(src, dst)
        else:
            _stream_copy_verified(src, dst)
            src.unlink()
        return
    if mode == "hardlink":
        if not _same_device(src, dst):
            raise OSError(
                errno.EXDEV,
                f"硬链接仅支持同盘/同文件系统（{src} -> {dst} 跨盘），已按规范拒绝自动降级。",
            )
        try:
            os.link(src, dst)
        except OSError as exc:
            raise OSError(
                exc.errno or errno.EXDEV,
                f"创建硬链接失败（可能跨盘或文件系统不支持硬链），已拒绝降级：{exc}",
            ) from exc
        return
    if mode == "copy":
        _stream_copy_verified(src, dst)
        return
    if mode == "symlink":
        os.symlink(src, dst)
        return
    raise ValueError(f"不支持的整理模式：{mode}")


def _safe_cleanup_empty_dir(old_dir: Path, stop_root: Path) -> bool:
    """Remove old_dir ONLY if strictly under stop_root and empty or containing only tiny whitelisted ad junk."""
    try:
        cur = old_dir.resolve()
        root = stop_root.resolve()
    except OSError:
        return False
    if cur == root or root not in cur.parents or not cur.is_dir():
        return False

    try:
        entries = list(os.scandir(cur))
    except OSError:
        return False

    junk_files: list[Path] = []
    for e in entries:
        if e.is_dir(follow_symlinks=False):
            return False
        p = Path(e.path)
        try:
            sz = e.stat(follow_symlinks=False).st_size
        except OSError:
            return False
        if p.suffix.lower() in AD_JUNK_EXTS and sz <= AD_JUNK_MAX_BYTES and AD_JUNK_NAME_RE.search(p.name):
            junk_files.append(p)
        else:
            # Unknown file or large file -> NEVER delete this directory!
            return False

    for jf in junk_files:
        try:
            jf.unlink(missing_ok=True)
        except OSError:
            return False
    try:
        cur.rmdir()
        return True
    except OSError:
        return False


def _write_kodi_nfo(dst_video: Path, item: dict[str, Any]) -> Path:
    nfo_path = dst_video.with_suffix(".nfo")
    root = ET.Element("movie")
    ET.SubElement(root, "num").text = str(item.get("number") or item.get("canonical_key") or "")
    ET.SubElement(root, "title").text = str(item.get("title") or "")
    ET.SubElement(root, "originaltitle").text = str(item.get("original_title") or "")
    ET.SubElement(root, "plot").text = str(item.get("plot") or "")
    ET.SubElement(root, "premiered").text = str(item.get("release_date") or "")
    ET.SubElement(root, "studio").text = str(item.get("studio") or "")
    for a in json.loads(item.get("actors_json") or "[]"):
        act = ET.SubElement(root, "actor")
        ET.SubElement(act, "name").text = str(a)
    for t in json.loads(item.get("tags_json") or "[]"):
        ET.SubElement(root, "tag").text = str(t)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(nfo_path, encoding="utf-8", xml_declaration=True)
    return nfo_path


class FileOrganizerService:
    """Safe, preview-first, reversible local file organizer implementing DESIGN_DATA_SCRAPER.md §12."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get_policy(self, library_key: str) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT * FROM organize_policies WHERE library_key = ?", (library_key,)
            ).fetchone()
        if row:
            d = dict(row)
            for b in ("enabled", "write_nfo", "write_images", "auto_on_tier0", "cleanup_empty_dirs"):
                d[b] = bool(d[b])
            return d
        return {
            "library_key": library_key,
            "enabled": False,
            "preset": "flat_number",
            "template": PRESET_TEMPLATES["flat_number"],
            "mode": "move",
            "conflict_policy": "skip",
            "write_nfo": False,
            "write_images": False,
            "auto_on_tier0": False,
            "cleanup_empty_dirs": True,
            "target_root": "",
            "updated_at": "",
        }

    def list_policies(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            libs = [
                dict(r)
                for r in cconn.execute(
                    "SELECT library_key, name, provider, root_path, read_only, writeback_enabled FROM libraries ORDER BY id ASC"
                ).fetchall()
            ]
        out: list[dict[str, Any]] = []
        for lib in libs:
            pol = self.get_policy(lib["library_key"])
            pol["library_name"] = lib["name"]
            pol["provider"] = lib["provider"]
            pol["root_path"] = lib["root_path"]
            pol["read_only"] = bool(lib["read_only"])
            pol["eligible"] = lib["provider"] == "local"
            out.append(pol)
        return out

    def update_policy(self, library_key: str, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_policy(library_key)
        preset = str(patch.get("preset") if patch.get("preset") is not None else cur["preset"])
        template = str(patch.get("template") if patch.get("template") is not None else cur["template"])
        if preset in PRESET_TEMPLATES and patch.get("template") is None:
            template = PRESET_TEMPLATES[preset]
        mode = str(patch.get("mode") if patch.get("mode") is not None else cur["mode"])
        if mode not in VALID_MODES:
            raise ValueError(f"不支持的物理模式：{mode}（仅支持 {VALID_MODES}）")
        conflict_policy = str(
            patch.get("conflict_policy") if patch.get("conflict_policy") is not None else cur["conflict_policy"]
        )
        if conflict_policy not in VALID_CONFLICT_POLICIES:
            raise ValueError(f"不支持的冲突策略：{conflict_policy}")

        def _bool(key: str) -> int:
            val = patch.get(key)
            return 1 if (cur[key] if val is None else bool(val)) else 0

        target_root = str(patch.get("target_root") if patch.get("target_root") is not None else cur["target_root"]).strip()
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO organize_policies("
                "library_key, enabled, preset, template, mode, conflict_policy, "
                "write_nfo, write_images, auto_on_tier0, cleanup_empty_dirs, target_root, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(library_key) DO UPDATE SET "
                "enabled=excluded.enabled, preset=excluded.preset, template=excluded.template, "
                "mode=excluded.mode, conflict_policy=excluded.conflict_policy, "
                "write_nfo=excluded.write_nfo, write_images=excluded.write_images, "
                "auto_on_tier0=excluded.auto_on_tier0, cleanup_empty_dirs=excluded.cleanup_empty_dirs, "
                "target_root=excluded.target_root, updated_at=excluded.updated_at",
                (
                    library_key,
                    _bool("enabled"),
                    preset,
                    template,
                    mode,
                    conflict_policy,
                    _bool("write_nfo"),
                    _bool("write_images"),
                    _bool("auto_on_tier0"),
                    _bool("cleanup_empty_dirs"),
                    target_root,
                    now,
                ),
            )
        return self.get_policy(library_key)

    def _resolve_conflict_path(self, dst: Path, policy: str, planned_dsts: set[str]) -> tuple[str, Path, str]:
        norm = canonical_source_path(dst).lower()
        exists = dst.exists() or norm in planned_dsts
        if not exists:
            return "plan", dst, ""
        if policy == "dedupe_suffix":
            for idx in range(2, 50):
                cand = dst.with_name(f"{dst.stem}-dup{idx}{dst.suffix}")
                cnorm = canonical_source_path(cand).lower()
                if not cand.exists() and cnorm not in planned_dsts:
                    return "plan", cand, f"目标已存在，已自动追加防覆盖后缀 -dup{idx}"
        if policy == "quality_compare":
            return "conflict", dst, "目标文件已存在，已跳过并建议交由智能洗版管家对比画质"
        return "conflict", dst, "目标文件已存在，已按防覆盖铁律跳过"

    def preview_batch(
        self,
        library_key: str,
        *,
        canonical_keys: list[str] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Dry-Run preview: ZERO disk writes. Returns exact before->after plan + sidecar count + safety status."""
        with self.db.catalog_db() as cconn:
            lib = cconn.execute(
                "SELECT library_key, name, provider, root_path FROM libraries WHERE library_key = ?",
                (library_key,),
            ).fetchone()
            if not lib:
                raise FileNotFoundError(f"媒体库 {library_key} 不存在")
            lib_dict = dict(lib)

            sql = (
                "SELECT s.id AS source_id, s.file_path, s.provider AS src_provider, s.version_tags_json, "
                "s.disc_part, s.is_online, c.canonical_key, c.number, c.title, c.original_title, c.plot, "
                "c.actors_json, c.tags_json, c.studio, c.release_date, c.poster_path, c.fanart_path "
                "FROM catalog_sources s JOIN catalog_items c ON c.id = s.item_id "
                "WHERE s.library_key = ?"
            )
            params: list[Any] = [library_key]
            if canonical_keys:
                placeholders = ",".join("?" for _ in canonical_keys)
                sql += f" AND c.canonical_key IN ({placeholders})"
                params.extend(canonical_keys)
            sql += " ORDER BY c.canonical_key ASC, s.id ASC LIMIT ?"
            params.append(limit)
            rows = [dict(r) for r in cconn.execute(sql, tuple(params)).fetchall()]

        policy = self.get_policy(library_key)
        block_reasons: list[str] = []
        if lib_dict["provider"] != "local":
            block_reasons.append(f"媒体库类型为 {lib_dict['provider']}（仅本地 local 库允许文件整理，严禁操作 .strm/远端库）。")
        if is_library_cloud_mount(self.db, library_key):
            block_reasons.append("该媒体库已标记为「网盘挂载防风控模式（CD2/Rclone）」，禁止批量整理搬迁以防触发网盘风控。")
        root = Path(policy["target_root"] or lib_dict["root_path"])
        writable, w_err = _is_writable_dir(root)
        if not writable:
            block_reasons.append(w_err)
        if not policy["enabled"]:
            block_reasons.append("该媒体库尚未开启本地整理总闸（默认关闭），确认预览无误后请先开启开关。")

        items_plan: list[dict[str, Any]] = []
        planned_dsts: set[str] = set()
        counts = {"ready": 0, "already_organized": 0, "conflict": 0, "skipped": 0, "sidecars": 0}

        for r in rows:
            src_str = str(r.get("file_path") or "")
            if not src_str or str(r.get("src_provider") or "") != "local" or src_str.lower().endswith(".strm"):
                counts["skipped"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": src_str,
                    "dst_path": "",
                    "action": "skipped",
                    "reason": "非本地视频文件或 .strm 占位文件",
                    "sidecars": [],
                })
                continue

            src = Path(src_str)
            src_probe = probe_path(src)
            if src_probe.state == PathState.MOUNT_UNAVAILABLE:
                counts["skipped"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": src_str,
                    "dst_path": "",
                    "action": "skipped",
                    "reason": f"存储挂载通道暂不可用（{src_probe.detail}），已跳过保护",
                    "sidecars": [],
                })
                continue
            if src_probe.state != PathState.PRESENT_FILE:
                counts["skipped"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": src_str,
                    "dst_path": "",
                    "action": "skipped",
                    "reason": "源文件确认不存在（ENOENT）或离线",
                    "sidecars": [],
                })
                continue

            vtags = json.loads(r.get("version_tags_json") or "[]")
            if r.get("disc_part") and str(r["disc_part"]) not in vtags:
                vtags.append(str(r["disc_part"]))
            actors = json.loads(r.get("actors_json") or "[]")
            rel = render_target_relpath(
                policy["template"],
                number=r["number"] or r["canonical_key"],
                title=r["title"] or "",
                actors=actors,
                studio=r["studio"] or "",
                release_date=r["release_date"] or "",
                version_tags=vtags,
                src_path=src_str,
            )
            dst = root / rel.parent / f"{rel.name}{src.suffix}"

            # Anti-churn: already at target path -> never re-move!
            if canonical_source_path(src).lower() == canonical_source_path(dst).lower():
                counts["already_organized"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": str(src),
                    "dst_path": str(dst),
                    "action": "already_organized",
                    "reason": "已符合目标命名规范，免重复搬家",
                    "sidecars": [],
                })
                continue

            # Hardlink cross-device guard check in preview
            if policy["mode"] == "hardlink" and not _same_device(src, dst):
                counts["conflict"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": str(src),
                    "dst_path": str(dst),
                    "action": "conflict",
                    "reason": "硬链接模式禁止跨盘执行（拒绝自动降级复制）",
                    "sidecars": [],
                })
                continue

            act, resolved_dst, note = self._resolve_conflict_path(dst, policy["conflict_policy"], planned_dsts)
            sidecars_found = find_companion_subtitles(src)
            sidecar_plan = [
                {"src": str(sp), "dst": str(resolved_dst.with_name(f"{resolved_dst.stem}{lang_tail}"))}
                for sp, lang_tail in sidecars_found
            ]

            if act == "conflict":
                counts["conflict"] += 1
                items_plan.append({
                    "canonical_key": r["canonical_key"],
                    "source_id": r["source_id"],
                    "src_path": str(src),
                    "dst_path": str(resolved_dst),
                    "action": "conflict",
                    "reason": note,
                    "sidecars": sidecar_plan,
                })
                continue

            planned_dsts.add(canonical_source_path(resolved_dst).lower())
            counts["ready"] += 1
            counts["sidecars"] += len(sidecar_plan)
            items_plan.append({
                "canonical_key": r["canonical_key"],
                "source_id": r["source_id"],
                "src_path": str(src),
                "dst_path": str(resolved_dst),
                "action": policy["mode"],
                "reason": note or f"准备执行 {policy['mode']}",
                "sidecars": sidecar_plan,
                "_item_meta": r,
            })

        return {
            "ok": True,
            "dry_run": True,
            "library_key": library_key,
            "library_name": lib_dict["name"],
            "policy": policy,
            "can_execute": len(block_reasons) == 0,
            "block_reasons": block_reasons,
            "summary": counts,
            "items": [{k: v for k, v in it.items() if k != "_item_meta"} for it in items_plan],
            "_raw_items": items_plan,
        }

    def execute_batch(
        self,
        library_key: str,
        *,
        canonical_keys: list[str] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Execute confirmed batch organization with atomic DB sync and full undo ledger."""
        plan = self.preview_batch(library_key, canonical_keys=canonical_keys, limit=limit)
        if not plan["can_execute"]:
            raise PermissionError("；".join(plan["block_reasons"]))

        policy = plan["policy"]
        mode = policy["mode"]
        with self.db.catalog_db() as cconn:
            lib_row = cconn.execute("SELECT root_path FROM libraries WHERE library_key = ?", (library_key,)).fetchone()
        stop_root = Path(lib_row["root_path"]) if lib_row else Path(policy["target_root"])

        batch_id = f"org_{utc_now_iso().replace(':', '').replace('-', '')[:15]}_{uuid.uuid4().hex[:6]}"
        executed_n = 0
        failed_n = 0
        sidecars_moved = 0
        cleaned_dirs = 0
        results: list[dict[str, Any]] = []
        now = utc_now_iso()

        for entry in plan["_raw_items"]:
            if entry["action"] not in VALID_MODES:
                continue
            src = Path(entry["src_path"])
            dst = Path(entry["dst_path"])
            old_parent = src.parent
            moved_sidecars: list[dict[str, str]] = []
            created_files: list[str] = []

            try:
                _physical_transfer(src, dst, mode)
                # Lockstep companion subtitles
                for sc in entry["sidecars"]:
                    sp, dp = Path(sc["src"]), Path(sc["dst"])
                    if sp.is_file() and not dp.exists():
                        _physical_transfer(sp, dp, mode)
                        moved_sidecars.append({"src": str(sp), "dst": str(dp)})
                        sidecars_moved += 1

                # Optional NFO & image writeback
                meta = entry.get("_item_meta") or {}
                if policy["write_nfo"]:
                    nfo_p = _write_kodi_nfo(dst, meta)
                    created_files.append(str(nfo_p))
                if policy["write_images"]:
                    for field, fname in (("poster_path", "poster.jpg"), ("fanart_path", "fanart.jpg")):
                        src_img = Path(str(meta.get(field) or ""))
                        if src_img.is_file():
                            out_img = dst.parent / fname
                            if not out_img.exists():
                                shutil.copy2(src_img, out_img)
                                created_files.append(str(out_img))

                # Atomic DB path update (catalog_sources + subtitle_tracks; keeps canonical_key/history/locks 100% intact!)
                norm_dst = canonical_source_path(dst)
                with self.db.catalog_db() as cconn:
                    cconn.execute(
                        "UPDATE catalog_sources SET file_path = ?, external_id = ?, updated_at = ? WHERE id = ?",
                        (norm_dst, norm_dst, now, int(entry["source_id"])),
                    )
                if moved_sidecars:
                    with self.db.user_db() as uconn:
                        for sc in moved_sidecars:
                            uconn.execute(
                                "UPDATE subtitle_choice SET subtitle_id = ?, updated_at = ? WHERE subtitle_id = ?",
                                (sc["dst"], now, sc["src"]),
                            )

                # Safe cleanup of emptied old directory (only for move mode!)
                if mode == "move" and policy["cleanup_empty_dirs"]:
                    if _safe_cleanup_empty_dir(old_parent, stop_root):
                        cleaned_dirs += 1

                with self.db.user_db() as uconn:
                    uconn.execute(
                        "INSERT INTO organize_ledger("
                        "batch_id, library_key, canonical_key, source_id, src_path, dst_path, "
                        "sidecars_json, created_files_json, mode, status, executed_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,'applied',?)",
                        (
                            batch_id,
                            library_key,
                            entry["canonical_key"],
                            int(entry["source_id"]),
                            str(src),
                            str(dst),
                            json.dumps(moved_sidecars, ensure_ascii=False),
                            json.dumps(created_files, ensure_ascii=False),
                            mode,
                            now,
                        ),
                    )
                executed_n += 1
                results.append({"canonical_key": entry["canonical_key"], "status": "applied", "src": str(src), "dst": str(dst), "sidecars": len(moved_sidecars)})
            except Exception as exc:
                failed_n += 1
                with self.db.user_db() as uconn:
                    uconn.execute(
                        "INSERT INTO organize_ledger("
                        "batch_id, library_key, canonical_key, source_id, src_path, dst_path, "
                        "sidecars_json, created_files_json, mode, status, error, executed_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,'failed',?,?)",
                        (
                            batch_id,
                            library_key,
                            entry["canonical_key"],
                            int(entry["source_id"]),
                            str(src),
                            str(dst),
                            json.dumps(moved_sidecars, ensure_ascii=False),
                            json.dumps(created_files, ensure_ascii=False),
                            mode,
                            str(exc),
                            now,
                        ),
                    )
                results.append({"canonical_key": entry["canonical_key"], "status": "failed", "error": str(exc)})

        return {
            "ok": failed_n == 0,
            "batch_id": batch_id,
            "library_key": library_key,
            "mode": mode,
            "executed": executed_n,
            "failed": failed_n,
            "sidecars_moved": sidecars_moved,
            "cleaned_dirs": cleaned_dirs,
            "skipped": plan["summary"]["skipped"],
            "already_organized": plan["summary"]["already_organized"],
            "conflicts": plan["summary"]["conflict"],
            "results": results,
        }

    def list_batches(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT batch_id, library_key, mode, "
                "SUM(CASE WHEN status='applied' THEN 1 ELSE 0 END) AS applied_n, "
                "SUM(CASE WHEN status='rolled_back' THEN 1 ELSE 0 END) AS rolled_back_n, "
                "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_n, "
                "MAX(executed_at) AS executed_at, MAX(rolled_back_at) AS rolled_back_at "
                "FROM organize_ledger GROUP BY batch_id ORDER BY MAX(id) DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def rollback_batch(self, batch_id: str) -> dict[str, Any]:
        """One-click undo of an entire organize batch: restores files, sidecars, and DB paths."""
        with self.db.user_db() as uconn:
            rows = [
                dict(r)
                for r in uconn.execute(
                    "SELECT * FROM organize_ledger WHERE batch_id = ? AND status = 'applied' ORDER BY id DESC",
                    (batch_id,),
                ).fetchall()
            ]
        if not rows:
            raise FileNotFoundError(f"未找到可撤销的整理批次 {batch_id}")

        restored_n = 0
        errors: list[str] = []
        now = utc_now_iso()

        for r in rows:
            src = Path(r["src_path"])
            dst = Path(r["dst_path"])
            mode = r["mode"]
            sidecars = json.loads(r.get("sidecars_json") or "[]")
            created_files = json.loads(r.get("created_files_json") or "[]")

            try:
                if mode == "move":
                    if dst.is_file():
                        src.parent.mkdir(parents=True, exist_ok=True)
                        _physical_transfer(dst, src, "move")
                    for sc in sidecars:
                        sp, dp = Path(sc["src"]), Path(sc["dst"])
                        if dp.is_file():
                            sp.parent.mkdir(parents=True, exist_ok=True)
                            _physical_transfer(dp, sp, "move")
                else:
                    # hardlink / copy / symlink: original src still exists; remove created dst & sidecars
                    if dst.exists() or dst.is_symlink():
                        dst.unlink()
                    for sc in sidecars:
                        dp = Path(sc["dst"])
                        if dp.exists() or dp.is_symlink():
                            dp.unlink()

                for cf in created_files:
                    p = Path(cf)
                    if p.exists():
                        p.unlink(missing_ok=True)

                # Try removing now-empty dst directory (never throws)
                try:
                    if dst.parent.is_dir() and not any(dst.parent.iterdir()):
                        dst.parent.rmdir()
                except OSError:
                    pass

                # Restore DB paths atomically
                norm_src = canonical_source_path(src)
                with self.db.catalog_db() as cconn:
                    cconn.execute(
                        "UPDATE catalog_sources SET file_path = ?, external_id = ?, updated_at = ? WHERE id = ?",
                        (norm_src, norm_src, now, int(r["source_id"])),
                    )
                with self.db.user_db() as uconn:
                    for sc in sidecars:
                        uconn.execute(
                            "UPDATE subtitle_choice SET subtitle_id = ?, updated_at = ? WHERE subtitle_id = ?",
                            (sc["src"], now, sc["dst"]),
                        )
                    uconn.execute(
                        "UPDATE organize_ledger SET status = 'rolled_back', rolled_back_at = ? WHERE id = ?",
                        (now, int(r["id"])),
                    )
                restored_n += 1
            except Exception as exc:
                errors.append(f"{r['canonical_key']}: {exc}")

        return {
            "ok": len(errors) == 0,
            "batch_id": batch_id,
            "restored": restored_n,
            "errors": errors,
        }
