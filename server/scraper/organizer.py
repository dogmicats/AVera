"""Preview-first local organizer with an independent portable metadata mode."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from .organize_guard import Scope, digest, exclusive, require, stamp
from .organize_export import exports, OPTIONS, values, VIDEO
from . import organize_journal as journal
from server.providers.base import canonical_source_path


SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
PRESET_TEMPLATES: dict[str, str] = {
    "flat_number": "{number}/{number}{version_suffix}{disc_part}",
    "studio_year": "{studio}/{year}/{number} - {title}/{number}{version_suffix}{disc_part}",
    "by_month": "{year}/{month}/{number} - {actor_dir} - {title}{version_suffix}{disc_part}",
    "actor_hierarchy": "{actor_dir}/{number}/{number}{version_suffix}{disc_part}",
}

VALID_MODES = ("keep", "rename", "move", "hardlink", "copy", "symlink")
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
        "month": release_date[5:7] if re.match(r"^\d{4}-(0[1-9]|1[0-2])", release_date) else "未知月份",
        "year": sanitize_segment(year, max_bytes=16, fallback="未知年份"),
        "release_date": sanitize_segment(release_date or "未知日期", max_bytes=20, fallback="未知日期"),
        "version_suffix": ver_suf,
        "disc_part": disc,
    }

    # Replace placeholders safely without eval
    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        return ctx.get(key, "")

    # Reserve suffix bytes even if the template places placeholders in a folder.
    parts = tpl.replace("\\", "/").split("/")
    parts[-1] = parts[-1].replace("{version_suffix}", "").replace("{disc_part}", "").rstrip("-_. ")
    tpl = "/".join(parts)
    rendered = re.sub(r"\{([a-z_]+)\}", _sub, tpl)
    raw_parts = [p for p in re.split(r"[\\/]+", rendered) if p.strip()]
    if not raw_parts:
        raw_parts = [num_seg, num_seg]

    # Reserve room for mandatory suffix + extension in the final filename segment
    tail_required = ver_suf + disc
    safe_parts: list[str] = []
    for i, part in enumerate(raw_parts):
        if i == len(raw_parts) - 1:
            base = sanitize_segment(part, max_bytes=max(32, 180 - len(tail_required.encode("utf-8"))), fallback=num_seg)
            safe_parts.append(f"{base}{tail_required}")
        else:
            safe_parts.append(sanitize_segment(part, max_bytes=180, fallback=num_seg))
    return Path(*safe_parts)


def _directory(scope, parent):
    """Share one listing within a preview only. Execution always rebuilds it."""
    if parent not in scope.listings:
        videos, subtitles = {}, []
        with os.scandir(scope.path(parent)) as it:
            for entry in it:
                suffix = os.path.splitext(entry.name)[1].lower()
                if suffix in VIDEO:
                    videos.setdefault(Path(entry.name).stem.casefold(), []).append(Path(entry.path))
                elif suffix in SUBTITLE_EXTS and entry.is_file(follow_symlinks=False):
                    subtitles.append(Path(entry.path))
        scope.listings[parent] = videos, subtitles
    return scope.listings[parent]


def find_companion_subtitles(video_path: Path, *, listing=None) -> list[tuple[Path, str]]:
    """Find external subtitle files in the same directory matching video stem, preserving language suffix."""
    if not video_path.parent.is_dir():
        return []
    vstem_low = video_path.stem.lower()
    out: list[tuple[Path, str]] = []
    if listing is not None:
        videos, subtitles = listing
        for p in subtitles:
            stem = p.stem.casefold()
            name = video_path.stem.casefold()
            if not (stem == name or stem.startswith((name + ".", name + "_"))):
                continue
            # A longer sibling stem owns its own subtitles (A vs A.extended).
            if any(stem[:n] in videos for n in range(len(name) + 1, len(stem) + 1)
                   if n == len(stem) or stem[n] in "._"):
                continue
            out.append((p, p.name[len(video_path.stem):]))
        return sorted(out, key=lambda pair: pair[0].name.lower())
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
    except OSError as exc:
        raise ValueError("无法完整读取伴随字幕，请检查目录权限。") from exc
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


class FileOrganizerService:
    """Safe, preview-first, reversible local file organizer implementing DESIGN_DATA_SCRAPER.md §12."""

    def __init__(self, db: DatabaseManager, assets=None) -> None:
        self.db = db
        self.assets = Path(assets).absolute() if assets else None
        self.playback_active = lambda: False
        self._secret = secrets.token_bytes(32)

    def _options(self, key):
        with self.db.user_db() as db:
            row = db.execute("SELECT value_json FROM app_settings WHERE key=?", ("organizer.export." + key,)).fetchone()
        return {**OPTIONS, **(json.loads(row[0]) if row else {})}

    def get_policy(self, library_key: str) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT * FROM organize_policies WHERE library_key = ?", (library_key,)
            ).fetchone()
        return self._format_policy(library_key, row, self._options(library_key) if row else {})

    @staticmethod
    def _format_policy(library_key, row, options):
        if row:
            d = dict(row)
            for b in ("enabled", "write_nfo", "write_images", "auto_on_tier0", "cleanup_empty_dirs"):
                d[b] = bool(d[b])
            return {**d, **options}
        return {
            **OPTIONS,
            "library_key": library_key,
            "enabled": False,
            "preset": "flat_number",
            "template": PRESET_TEMPLATES["flat_number"],
            "mode": "move",
            "conflict_policy": "skip",
            "write_nfo": False,
            "write_images": False,
            "auto_on_tier0": False,
            "cleanup_empty_dirs": False,
            "target_root": "",
            "updated_at": "",
        }

    def list_policies(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            libs = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, created_at, library_key, name, provider, root_path, config_json, "
                    "read_only, writeback_enabled FROM libraries ORDER BY id ASC"
                ).fetchall()
            ]
            # Include the identity binding in the batched view. Execution
            # still reloads the exact grant and rechecks the mounted filesystem.
            from server.media.cloud_permissions import eligible, identity, Policy, writable
            clouds = {lib["library_key"] for lib in libs if eligible(lib)}
            grants = {r["library"]: r for r in cconn.execute(
                "SELECT library,binding,policy FROM cloud_grants WHERE policy IS NOT NULL"
            )} if clouds else {}
        if not libs:
            return []
        # Read only configuration belonging to a listed library. Keep the
        # individual policy read for guard and write paths uncached.
        with self.db.user_db() as conn:
            policies = {r["library_key"]: dict(r) for r in conn.execute(
                "SELECT p.*,s.value_json AS export_options FROM organize_policies p "
                "LEFT JOIN app_settings s ON s.key='organizer.export.'||p.library_key "
                "WHERE p.library_key IN (SELECT value FROM json_each(?))",
                (json.dumps([lib["library_key"] for lib in libs]),))}
        out: list[dict[str, Any]] = []
        for lib in libs:
            key = lib["library_key"]
            row = policies.get(key)
            raw = row.pop("export_options") if row else None
            options = {**OPTIONS, **(json.loads(raw) if raw is not None else {})}
            pol = self._format_policy(key, row, options)
            pol["library_name"] = lib["name"]
            pol["provider"] = lib["provider"]
            pol["root_path"] = lib["root_path"]
            pol["read_only"] = bool(lib["read_only"])
            pol["writeback_enabled"] = bool(lib["writeback_enabled"])
            pol["eligible"] = (lib["provider"] == "local" and not pol["read_only"]
                               and pol["writeback_enabled"] and lib["library_key"] not in clouds)
            if lib["library_key"] in clouds and lib["provider"] == "local":
                pol["cloud"] = True
                grant = grants.get(lib["id"])
                pol["eligible"] = bool(grant and grant["binding"] == identity(lib)
                                       and Policy.model_validate_json(grant["policy"]).writing
                                       and writable(lib))
            out.append(pol)
        return out

    def update_policy(self, library_key: str, patch: dict[str, Any]) -> dict[str, Any]:
        with exclusive(self.db):
            return self._save(library_key, patch)

    def _save(self, library_key, patch, *, draft=False):
        cur = self.get_policy(library_key)
        opts = {k: cur[k] if patch.get(k) is None else patch[k] for k in OPTIONS}
        require(opts["update_mode"] in ("missing", "managed", "merge", "force"), "请选择有效的元数据更新方式。")
        require(not (opts["update_mode"] == "force" and
                     (patch.get("auto_on_tier0") if patch.get("auto_on_tier0") is not None else cur["auto_on_tier0"])),
                "强制重新生成只允许手动确认。")
        preset = str(patch.get("preset") if patch.get("preset") is not None else cur["preset"])
        template = str(patch.get("template") if patch.get("template") is not None else cur["template"])
        if preset in PRESET_TEMPLATES:
            template = PRESET_TEMPLATES[preset]
        mode = str(patch.get("mode") if patch.get("mode") is not None else cur["mode"])
        if not cur["updated_at"] and patch.get("mode") is None:
            mode = "keep"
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
        require(preset in PRESET_TEMPLATES or preset == "custom", "未知命名预设。")
        if preset == "custom":
            require("{number}" in template and len(template) <= 360 and ".." not in template
                    and not re.search(r"[{}]", re.sub(r"\{(?:number|title|actor_dir|studio|year|month|release_date|version_suffix|disc_part)\}", "", template)),
                    "模板须包含 {number}，请核对字段与路径。")
        if opts["metadata_dir"]:
            require(not Path(opts["metadata_dir"]).is_absolute() and ".." not in Path(opts["metadata_dir"]).parts,
                    "元数据位置请使用本片库内的相对目录。")
        if draft:
            return {**cur, **opts, "mode": mode, "preset": preset, "template": template, "target_root": target_root,
                    "conflict_policy": conflict_policy, **{k: bool(_bool(k)) for k in
                    ("write_nfo", "write_images", "enabled", "auto_on_tier0", "cleanup_empty_dirs")}}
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
            uconn.execute(
                "INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                ("organizer.export." + library_key, json.dumps(opts), now))
        return self.get_policy(library_key)

    def _resolve_conflict_path(self, dst: Path, policy: str, planned_dsts: set[str]) -> tuple[str, Path, str]:
        norm = canonical_source_path(dst).lower()
        exists = os.path.lexists(dst) or norm in planned_dsts
        if not exists:
            return "plan", dst, ""
        if policy == "dedupe_suffix":
            for idx in range(2, 50):
                cand = dst.with_name(f"{dst.stem}-dup{idx}{dst.suffix}")
                cnorm = canonical_source_path(cand).lower()
                if not os.path.lexists(cand) and cnorm not in planned_dsts:
                    return "plan", cand, f"目标已存在，已自动追加防覆盖后缀 -dup{idx}"
        if policy == "quality_compare":
            return "conflict", dst, "目标文件已存在，已跳过并建议交由智能洗版管家对比画质"
        return "conflict", dst, "目标文件已存在，已按防覆盖铁律跳过"

    def _plan(self, scope, row, policy, planned):
        require(row["src_provider"] == "local" and row["is_online"] and not row["is_strm"],
                "非本地片源、离线或 STRM 引用。")
        src = scope.path(row["file_path"])
        require(src.suffix.lower() in VIDEO, "不支持此文件类型。")
        original = stamp(src)
        require(original and original[2], "源文件缺失或为空。")
        scope.idle(row)
        listing = _directory(scope, src.parent)
        require(listing[0].get(src.stem.casefold()) == [src], "同目录内影片重名，无法确定附件归属。")
        tags = values(row["version_tags_json"])
        if row["disc_part"]:
            tags.append(str(row["disc_part"]))
        rel = render_target_relpath(policy["template"], number=row["number"] or row["canonical_key"],
                                    title=row["title"], actors=values(row["actors_json"]),
                                    studio=row["studio"], release_date=row["release_date"],
                                    version_tags=tags, src_path=str(src))
        mode = policy["mode"]
        require(mode in VALID_MODES, "无效整理方式。")
        if scope.cloud:
            require(mode in {"keep", "rename", "move"} and not policy["subtitle_copy"],
                    "网盘只支持原地写回、同库改名或移动，不复制字幕。")
            require(mode == "keep" or scope.grant.move, "请先授权网盘文件移动。")
            require(not policy["write_nfo"] or scope.grant.nfo, "请先授权写入 NFO。")
            require(not any(policy[k] for k in ("write_images", "thumb", "stills", "avatars"))
                    or scope.grant.images, "请先授权写入图片。")
        root = (scope.root if mode in {"keep", "rename"} else scope.path(scope.root / policy["target_root"]))
        dst = root / rel.parent / f"{rel.name}{src.suffix}"
        if mode == "rename":
            dst = src.with_name(dst.name)
        if mode == "keep":
            dst = src
        scope.path(dst)
        ops, notes = [], []
        if src != dst:
            if mode in ("copy", "hardlink", "symlink"):
                with self.db.user_db() as db:
                    previous = db.execute(
                        "SELECT created_files_json FROM organize_ledger WHERE source_id=? AND library_key=? "
                        "AND mode=? AND status='applied' ORDER BY id DESC LIMIT 1",
                        (row["source_id"], scope.key, mode)).fetchone()
                if previous:
                    history = json.loads(previous[0])
                    if isinstance(history, dict) and history.get("source") == original:
                        prior = Path(history["dst"])
                        if prior == dst or (prior.parent == dst.parent and prior.stem.startswith(dst.stem + "-dup")):
                            require(not os.path.lexists(prior), "此处已有本批次的归档副本，不重复创建。")
            act, dst, note = self._resolve_conflict_path(dst, policy["conflict_policy"], planned)
            require(act == "plan", note)
            if note:
                notes.append(note)
            if mode in ("hardlink", "move", "rename"):
                require(_same_device(src, dst), "移动和硬链必须在同一文件系统内。")
            if dst.parent.exists():
                peers = _directory(scope, dst.parent)[0].get(dst.stem.casefold(), [])
                require(not peers, "目标有不同格式的重名影片，已保留整组。")
            ops.append(dict(kind="video", src=str(src), dst=str(dst), proof=original, before=None, mode=mode))
        folder = scope.path(scope.root / policy["metadata_dir"] / sanitize_segment(
            row["number"] or row["canonical_key"])) if policy["metadata_dir"] else dst.parent
        if src != dst or policy["subtitle_copy"]:
            for old, suffix in find_companion_subtitles(src, listing=listing):
                scope.path(old)
                targets = []
                if src != dst:
                    targets.append((dst.parent, mode))
                if policy["subtitle_copy"] and folder != dst.parent:
                    targets.append((folder, "copy"))
                for parent, operation in targets:
                    target = scope.path(parent / (dst.stem + suffix))
                    if target == old:
                        continue
                    if operation == "copy" and target.is_file() and parent != dst.parent:
                        notes.append(f"保留已有字幕 {target.name}")
                        continue
                    require(not os.path.lexists(target), "字幕重名，整组保留。")
                    ops.append(dict(kind="subtitle", src=str(old), dst=str(target), mode=operation,
                                    proof=stamp(old, content=True), before=None))
        # Stage copies before moves, including an optional independent subtitle export.
        ops.sort(key=lambda op: op["mode"] != "copy")
        if src != dst:
            for suffix in (".nfo", "-poster.jpg", "-fanart.jpg", "-thumb.jpg"):
                old = scope.path(src.with_name(src.stem + suffix))
                if not old.is_file():
                    continue
                target = scope.path(dst.with_name(dst.stem + suffix))
                require(not os.path.lexists(target), "伴随资料重名，整组保留。")
                ops.append(dict(kind="companion", src=str(old), dst=str(target), mode=mode,
                                proof=stamp(old, content=True), before=None))
        exports(scope, row, dst, policy, ops, notes)
        scope.validate_cloud(ops)
        destinations = [canonical_source_path(op["dst"]).lower() for op in ops]
        exclusive_dsts = [d for d in destinations if Path(d).parent.name != ".actors"]
        require(len(set(destinations)) == len(destinations) and planned.isdisjoint(exclusive_dsts),
                "多个文件会使用同一路径，请调整模板或分开整理。")
        # An empty directory can appear, disappear, or be replaced without any change
        # to the source or destination leaf. Bind the preview to the nearest parent.
        parents = {}
        for parent in {src.parent, *(Path(op["dst"]).parent for op in ops)}:
            folder = parent
            while folder != scope.root and not folder.exists():
                folder = folder.parent
            identity = scope.path(folder).stat()
            parents[str(parent)] = [str(folder), identity.st_dev, identity.st_ino]
        planned.update(exclusive_dsts)
        return dict(dst_path=str(dst), action=mode if dst != src else ("metadata" if ops else "already_organized"),
                    reason=" · ".join(notes) or ("等待确认" if ops else "目录和资料均无需修改"),
                    sidecars=[{"src": op["src"], "dst": op["dst"]} for op in ops if op["kind"] == "subtitle"],
                    files=[{"path": op["dst"], "kind": op["kind"], "replace": bool(op["before"])} for op in ops],
                    _ops=ops, _source=original, _row=row, _parents=parents)

    def preview_batch(self, library_key, *, canonical_keys=None, limit=200, offset=0, owner=0,
                      metadata_only=False, folder="", _until=None, draft=None, _source_path=""):
        scope = Scope(self, library_key)
        policy = self._save(library_key, draft, draft=True) if draft else self.get_policy(library_key)
        if metadata_only:
            policy.update(mode="keep")
            if not scope.cloud:
                policy["write_nfo"] = True
        reasons = list(scope.block)
        if draft:
            reasons.append("这是未保存策略的预览。保存后请重新核对再执行。")
        if not policy["enabled"]:
            reasons.append("此库尚未启用整理策略。")
        params = [library_key]
        sql = ("SELECT s.id AS source_id,s.file_path,s.provider AS src_provider,s.version_tags_json,"
               "s.disc_part,s.is_online,s.is_strm,s.external_id,s.item_id,c.canonical_key,c.number,c.title,"
               "c.original_title,c.plot,c.actors_json,c.tags_json,c.studio,c.release_date,c.poster_path,"
               "c.fanart_path,c.extrafanart_json,c.director,c.series,c.runtime_sec,"
               "(SELECT COUNT(*) FROM catalog_sources v WHERE v.item_id=s.item_id AND v.library_key=s.library_key) AS variants "
               "FROM catalog_sources s JOIN catalog_items c ON c.id=s.item_id WHERE s.library_key=?")
        if scope.cloud:
            from server.media.cloud_permissions import PUBLIC_SOURCE
            sql += " AND " + PUBLIC_SOURCE
        if canonical_keys:
            sql += " AND c.canonical_key IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(canonical_keys))
        if _source_path:
            sql += " AND replace(s.file_path,char(92),'/')=?"
            params.append(canonical_source_path(_source_path))
        if folder and scope.identity:
            base = canonical_source_path(scope.path(scope.root / folder)) + "/"
            sql += " AND instr(replace(s.file_path,char(92),'/'),?)=1"
            params.append(base)
        sql += " ORDER BY s.id LIMIT ? OFFSET ?"
        with self.db.catalog_db() as db:
            rows = [dict(r) for r in db.execute(sql, (*params, limit+1, offset))] if scope.identity else []
        items, planned = [], set()
        prior = set()
        if rows:
            with self.db.user_db() as db:
                prior = {r[0] for r in db.execute(
                    "SELECT DISTINCT source_id FROM organize_ledger WHERE library_key=? AND "
                    "status IN ('pending','restoring')", (library_key,))}
        counts = dict(ready=0, already_organized=0, conflict=0, skipped=0, sidecars=0, missing=0)
        for row in rows[:limit]:
            entry = dict(canonical_key=row["canonical_key"], source_id=row["source_id"],
                         src_path=row["file_path"], dst_path="", files=[], sidecars=[])
            try:
                require(row["source_id"] not in prior, "该片源还有待恢复的批次，请先核对历史。")
                entry.update(self._plan(scope, row, policy, planned))
            except (OSError, ValueError, TypeError) as exc:
                msg = str(exc) if isinstance(exc, ValueError) else "文件或资料无法读取，请检查权限及格式。"
                entry.update(action="conflict" if "重名" in msg or "同一" in msg or "已存在" in msg else "skipped",
                             reason=msg)
            counts[entry["action"] if entry["action"] in counts else "ready"] += 1
            counts["sidecars"] += len(entry["sidecars"])
            counts["missing"] += int(any(f["kind"] in ("image", "nfo") and not f["replace"]
                                         for f in entry["files"]))
            items.append(entry)
        until = int(time.time()) + 600 if _until is None else _until
        revision = digest([library_key, owner, until, scope.identity, scope.revision, scope.lib["updated_at"], reasons, policy,
                           items, metadata_only, folder, offset, limit])
        signature = hmac.new(self._secret, revision.encode(), hashlib.sha256).hexdigest()
        return dict(ok=True, dry_run=True, library_key=library_key, library_name=scope.lib["name"],
                    policy=policy, can_execute=not reasons and counts["ready"] > 0, block_reasons=reasons,
                    summary=counts, more=len(rows) > limit, token="" if draft else f"{until}.{signature}",
                    items=[{k: v for k, v in entry.items() if not k.startswith("_")} for entry in items],
                    _raw_items=items)

    def execute_batch(self, library_key, *, token="", source_ids=None, confirm_replace=False,
                      automatic=False, source_path="", **filters):
        with exclusive(self.db):
            scope = Scope(self, library_key)
            scope.assert_write()
            if automatic:
                require(not scope.cloud, "网盘仅允许按洗版授权自动整理新文件。")
                policy = self.get_policy(library_key)
                require(policy["auto_on_tier0"] and policy["update_mode"] != "force"
                        and len(filters.get("canonical_keys", [])) == 1 and source_path,
                        "自动整理需要已授权的单个新片源。")
                filters.update(_source_path=source_path, limit=1, offset=0)
            else:
                expiry = token.partition(".")[0]
                require(expiry.isdecimal() and len(expiry) <= 12 and int(expiry) >= int(time.time()),
                        "预览缺失或已过期，请重新预览。")
                filters["_until"] = int(expiry)
            plan = self.preview_batch(library_key, **filters)
            if not automatic:
                require(token.isascii() and hmac.compare_digest(token, plan["token"]), "文件、资料或策略已变化，请重新预览。")
            entries = [e for e in plan["_raw_items"] if e.get("_ops")]
            if source_ids is not None:
                ids = set(source_ids)
                entries = [e for e in entries if e["source_id"] in ids]
                require(ids and len(ids) == len(entries), "所选文件不在当前可执行清单中。")
            require(plan["can_execute"] and entries, "此批暂无可执行项，请检查预览。")
            if automatic:
                require(not plan["more"] and len(entries) == 1 and
                        Path(entries[0]["src_path"]) == Path(source_path), "新片源归属不唯一，已停止自动整理。")
                with self.db.user_db() as db:
                    previous = {r[0] for r in db.execute(
                        "SELECT source_id FROM organize_ledger WHERE library_key=? AND status IN ('applied','rolled_back')",
                        (library_key,))}
                entries = [e for e in entries if e["source_id"] not in previous]
                require(entries, "已处理过的片源不重复自动整理。")
                require(not any(op["before"] for e in entries for op in e["_ops"]), "更新旧资料需要人工预览。")
            if plan["policy"]["update_mode"] == "force" and any(op["before"] for e in entries for op in e["_ops"]):
                require(confirm_replace, "请再次确认覆盖已有资料。")
            shared = {}
            for entry in entries:
                unique = []
                for op in entry["_ops"]:
                    if op["kind"] == "image" and Path(op["dst"]).parent.name == ".actors":
                        if op["dst"] in shared:
                            require(shared[op["dst"]] == op, "同名演员头像存在冲突，请分别导出。")
                            continue
                        shared[op["dst"]] = op
                    unique.append(op)
                entry["_ops"] = unique
            return journal.run(scope, [e for e in entries if e["_ops"]], plan["policy"])

    def list_batches(self, limit=20):
        with self.db.user_db() as db:
            return [dict(r) for r in db.execute(
                "SELECT batch_id,library_key,mode,SUM(status='applied') AS applied_n,"
                "SUM(status='rolled_back') AS rolled_back_n,SUM(status='failed') AS failed_n,"
                "SUM(status IN ('pending','restoring')) AS pending_n,MAX(executed_at) AS executed_at,"
                "MAX(rolled_back_at) AS rolled_back_at FROM organize_ledger GROUP BY batch_id ORDER BY MAX(id) DESC LIMIT ?",
                (limit,))]

    def rollback_batch(self, batch_id):
        with exclusive(self.db):
            return journal.rollback(self, batch_id)
