"""Site ad prefix/suffix self-learning parser (DESIGN_DATA_SCRAPER.md §4.1)."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from server.db.canonical import (
    AD_MARKERS, AD_PREFIXES, AD_SUFFIXES, ParsedMediaIdentity, extract_disc_part,
    extract_version_tags, is_junk_ad_video, normalize_number, parse_media_identity,
)
from server.db.connection import DatabaseManager, utc_now_iso


BUILTIN_AFFIX_RULES = [
    (pattern, kind)
    for kind, patterns in (("prefix", AD_PREFIXES), ("suffix", AD_SUFFIXES), ("contains", AD_MARKERS))
    for pattern in patterns
]
_DOMAIN = r"(?:[a-z0-9-]+\.)+[a-z]{2,12}"
_DISCOVER_PREFIX = re.compile(
    rf"^({_DOMAIN}@|\[{_DOMAIN}\]|【[^】]{{2,40}}】|www\.{_DOMAIN}(?=[\s_.-])|www\.[a-z0-9-]+\.(?:com|net|org|cc|tv|me|la|io|to))"
    r"[\s_.-]*(?=(?:FC2[-_ ]*(?:PPV[-_ ]*)?\d{5,8}|(?:\d{3})?[a-z]{2,6}[-_ ]?\d{2,5})(?!\d))", re.I,
)
_DISCOVER_SUFFIX = re.compile(
    rf"(\bat\s+{_DOMAIN}|_restored|[(（]\s*有水印\s*[)）]|[-_](?:HD|FHD|whole|gg5|uncensored|cracked|leaked))$", re.I,
)
_VERSION = re.compile(r"[-_ .]*(?:c|uc|u|4k|1080p|720p|cd\d+|part\d+|中字|无码|破解)", re.I)


_SITE = re.compile(rf"(?:at\s+)?(?:https?://)?{_DOMAIN}", re.I | re.ASCII)
_PROSE = re.compile(r"[。！？!?]|第\s*[0-9０-９一二三四五六七八九十]+\s*[話话集回]")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
_WATERMARK = re.compile(r"【[^【】]+】|\[[^\[\]]+\]")


def _site_token(pattern: str) -> bool:
    return bool(_SITE.fullmatch(pattern.strip(" -_@.[]【】()（）")))


def _learnable(pattern: str) -> bool:
    if len(pattern) > 28 or _PROSE.search(pattern) or _VERSION.fullmatch(pattern):
        return False
    token = pattern.strip(" -_@.")
    if _site_token(pattern) or _WATERMARK.fullmatch(token):
        return True
    if len(_CJK.findall(token)) > 8 or not re.fullmatch(r"[\w.-]+", token):
        return False
    if re.search(r"[a-z]{2,}(?:[-_.][a-z]{2,}){2,}", token, re.I):
        return False
    return bool(pattern.startswith("@") or pattern.endswith("@") or _DISCOVER_SUFFIX.fullmatch(pattern)
                or token.upper() == "LTX" or re.search(r"广告|水印|网址|论坛|社区|下载|(?:site|_ad)\d*$", token, re.I)
                or (any(c.isdigit() for c in token) and any(c.isascii() and c.isalpha() for c in token)))


def cleanup_polluted_rules(conn: sqlite3.Connection) -> int:
    """Delete clear title fragments in the caller's transaction, without tombstones."""
    ids = []
    for rid, pattern in conn.execute("SELECT id, pattern FROM learned_affix_rules WHERE source != 'builtin'"):
        if _site_token(pattern):
            continue
        if len(pattern) > 28 or _PROSE.search(pattern) or (
            len(_CJK.findall(pattern)) > 10 and not _WATERMARK.fullmatch(pattern.strip(" -_@."))
        ):
            ids.append((rid,))
    return conn.executemany("DELETE FROM learned_affix_rules WHERE id=? AND source!='builtin'", ids).rowcount


class AffixLearner:
    """Learns site-specific ad prefixes & suffixes from user corrections and reapplies them automatically."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        with db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if "source" not in {r[1] for r in conn.execute("PRAGMA table_info(learned_affix_rules)")}:
                conn.execute("ALTER TABLE learned_affix_rules ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
            conn.execute("CREATE TABLE IF NOT EXISTS affix_rule_tombstones(pattern TEXT PRIMARY KEY COLLATE NOCASE)")
            cleanup_polluted_rules(conn)
            now = utc_now_iso()
            conn.executemany(
                "INSERT OR IGNORE INTO learned_affix_rules(pattern, kind, source, created_at) "
                "SELECT ?, ?, 'builtin', ? WHERE NOT EXISTS (SELECT 1 FROM affix_rule_tombstones WHERE pattern=?) "
                "AND NOT EXISTS (SELECT 1 FROM learned_affix_rules WHERE pattern=? COLLATE NOCASE)",
                [(pat, kind, now, pat, pat) for pat, kind in BUILTIN_AFFIX_RULES],
            )

    def list_rules(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, pattern, kind, source, sample_filename, hit_count, created_at "
                "FROM learned_affix_rules ORDER BY hit_count DESC, id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def add_rule(self, pattern: str, kind: str = "prefix", sample_filename: str = "") -> dict[str, Any]:
        pat = (pattern or "").strip()
        if len(pat) < 2:
            raise ValueError("前后缀模式长度至少为 2 个字符")
        if kind not in ("prefix", "suffix", "contains"):
            raise ValueError("规则类型必须为 prefix、suffix 或 contains")
        now = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute("DELETE FROM affix_rule_tombstones WHERE pattern=?", (pat,))
            conn.execute(
                "INSERT INTO learned_affix_rules(pattern, kind, sample_filename, hit_count, created_at) "
                "VALUES(?,?,?,0,?) ON CONFLICT(pattern) DO NOTHING",
                (pat, kind, Path(sample_filename.replace(chr(92), "/")).name[:180], now),
            )
            row = conn.execute("SELECT * FROM learned_affix_rules WHERE pattern = ?", (pat,)).fetchone()
        return dict(row)

    def delete_rule(self, rule_id: int) -> bool:
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO affix_rule_tombstones SELECT pattern FROM learned_affix_rules WHERE id=?",
                (rule_id,),
            )
            cur = conn.execute("DELETE FROM learned_affix_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    def auto_discover_affixes(self, filenames: list[str] | None = None) -> dict[str, Any]:
        if filenames is None:
            with self.db.catalog_db() as conn:
                filenames = [
                    str(r[0]) for table in ("scrape_triage_inbox", "catalog_sources")
                    for r in conn.execute(f"SELECT file_path FROM {table} WHERE file_path<>'' ORDER BY id DESC LIMIT 2000")
                ]
        counts: Counter[tuple[str, str]] = Counter()
        samples: dict[tuple[str, str], tuple[str, str]] = {}
        for filename in dict.fromkeys(filenames):
            name = Path(filename.replace("\\", "/")).name
            if not name or is_junk_ad_video(name):
                continue
            stem = Path(name).stem if re.search(r"\.(mp4|mkv|avi|mov|wmv|ts|m4v|strm|flv|webm)$", name, re.I) else name
            for kind, regex in (("prefix", _DISCOVER_PREFIX), ("suffix", _DISCOVER_SUFFIX)):
                match = regex.search(stem)
                if not match:
                    continue
                pat = match[1]
                if not _learnable(pat):
                    continue
                token = pat.strip("【】[]")
                if _VERSION.fullmatch(token) or re.fullmatch(r"(?:\d{3})?[a-z]{2,6}(?:[-_ ]?\d+)?|FC2.*", token, re.I):
                    continue
                if pat.startswith("【") and not parse_media_identity(token + ".mp4").is_non_standard:
                    continue
                rest = stem[match.end():] if kind == "prefix" else stem[:match.start()]
                if parse_media_identity(rest + ".mp4").is_non_standard:
                    continue
                key = (kind, pat.lower())
                counts[key] += 1
                samples.setdefault(key, (pat, name))
        added = []
        with self.db.catalog_db() as conn:
            for key, count in counts.items():
                if count < 2:
                    continue
                pat, name = samples[key]
                cur = conn.execute(
                    "INSERT OR IGNORE INTO learned_affix_rules(pattern,kind,sample_filename,source,created_at) "
                    "SELECT ?,?,?,'auto',? WHERE NOT EXISTS (SELECT 1 FROM affix_rule_tombstones WHERE pattern=?) "
                    "AND NOT EXISTS (SELECT 1 FROM learned_affix_rules WHERE pattern=? COLLATE NOCASE)",
                    (pat, key[0], name[:180], utc_now_iso(), pat, pat),
                )
                if cur.rowcount:
                    added.append(dict(conn.execute("SELECT * FROM learned_affix_rules WHERE id=?", (cur.lastrowid,)).fetchone()))
        return {"ok": True, "added": len(added), "total_scanned": len(filenames), "items": added}

    def strip_learned_affixes(
        self,
        stem: str,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> tuple[str, list[str]]:
        """Apply all learned prefix/suffix rules to a filename stem and increment hit counts."""
        cleaned = stem
        matched_patterns: list[str] = []

        def _apply(c: sqlite3.Connection) -> None:
            nonlocal cleaned
            rules = c.execute(
                "SELECT id, pattern, kind FROM learned_affix_rules ORDER BY LENGTH(pattern) DESC"
            ).fetchall()
            for r in rules:
                pat = str(r["pattern"])
                kind = str(r["kind"])
                if kind == "prefix" and cleaned.lower().startswith(pat.lower()):
                    cleaned = cleaned[len(pat):].lstrip(" -_@.")
                elif kind == "suffix" and cleaned.lower().endswith(pat.lower()):
                    cleaned = cleaned[:-len(pat)].rstrip(" -_@.")
                elif kind == "contains" and pat.lower() in cleaned.lower():
                    cleaned = re.sub(re.escape(pat), "", cleaned, flags=re.I)
                else:
                    continue
                matched_patterns.append(pat)
                c.execute("UPDATE learned_affix_rules SET hit_count = hit_count + 1 WHERE id = ?", (r["id"],))

        if conn is not None:
            _apply(conn)
        else:
            with self.db.catalog_db() as own_conn:
                _apply(own_conn)
        return cleaned, matched_patterns

    def parse_with_learned_rules(
        self,
        file_path: str | Path,
        explicit_number: str = "",
        *,
        conn: sqlite3.Connection | None = None,
    ) -> tuple[ParsedMediaIdentity, list[str]]:
        p = Path(str(file_path))
        cleaned_stem, hits = self.strip_learned_affixes(p.stem, conn=conn)
        synthetic_path = p.with_name(f"{cleaned_stem or p.stem}{p.suffix}")
        identity = parse_media_identity(synthetic_path, explicit_number=explicit_number)
        if hits:
            identity.version_tags = extract_version_tags(f"{p.parent.name} {p.stem}", filename=p.name)
            identity.disc_part = extract_disc_part(p.stem)
        return identity, hits

    def learn_from_correction(self, filename: str, true_number: str) -> list[dict[str, Any]]:
        """Automatically extract ad prefix/suffix around `true_number` in `filename` and persist them."""
        stem = Path(filename.replace("\\", "/")).stem
        norm_num = normalize_number(true_number)
        if not norm_num:
            return []
        # Match either hyphenated (SSIS-406) or compact (SSIS406) inside stem
        compact = norm_num.replace("-", "")
        pat = re.compile(rf"({re.escape(norm_num)}|{re.escape(compact)})", re.I)
        m = pat.search(stem)
        if not m:
            return []

        learned: list[dict[str, Any]] = []
        prefix_part = stem[: m.start()].strip()
        suffix_part = stem[m.end():].strip()

        # Ignore trivial 1-char separators; learn real ad/site tokens like "zz99site_" or "_[ad.vip]"
        if len(prefix_part) >= 3 and _learnable(prefix_part):
            learned.append(self.add_rule(prefix_part, kind="prefix", sample_filename=filename))
        # Avoid learning standard version tags like -C / -UC / -CD1 as ad suffixes
        if len(suffix_part) >= 4 and _learnable(suffix_part):
            learned.append(self.add_rule(suffix_part, kind="suffix", sample_filename=filename))
        return learned
