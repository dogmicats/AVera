"""Site ad prefix/suffix self-learning parser (DESIGN_DATA_SCRAPER.md §4.1)."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from server.db.canonical import ParsedMediaIdentity, normalize_number, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso


class AffixLearner:
    """Learns site-specific ad prefixes & suffixes from user corrections and reapplies them automatically."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def list_rules(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, pattern, kind, sample_filename, hit_count, created_at "
                "FROM learned_affix_rules ORDER BY hit_count DESC, id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def add_rule(self, pattern: str, kind: str = "prefix", sample_filename: str = "") -> dict[str, Any]:
        pat = (pattern or "").strip()
        if len(pat) < 2:
            raise ValueError("前后缀模式长度至少为 2 个字符")
        if kind not in ("prefix", "suffix"):
            kind = "prefix"
        now = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT INTO learned_affix_rules(pattern, kind, sample_filename, hit_count, created_at) "
                "VALUES(?,?,?,0,?) ON CONFLICT(pattern) DO NOTHING",
                (pat, kind, sample_filename[:180], now),
            )
            row = conn.execute("SELECT * FROM learned_affix_rules WHERE pattern = ?", (pat,)).fetchone()
        return dict(row)

    def delete_rule(self, rule_id: int) -> bool:
        with self.db.catalog_db() as conn:
            cur = conn.execute("DELETE FROM learned_affix_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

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
                    matched_patterns.append(pat)
                    c.execute("UPDATE learned_affix_rules SET hit_count = hit_count + 1 WHERE id = ?", (r["id"],))
                elif kind == "suffix" and cleaned.lower().endswith(pat.lower()):
                    cleaned = cleaned[: -len(pat)].rstrip(" -_@.")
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
        synthetic_path = p.with_name(f"{cleaned_stem}{p.suffix}")
        identity = parse_media_identity(synthetic_path, explicit_number=explicit_number)
        return identity, hits

    def learn_from_correction(self, filename: str, true_number: str) -> list[dict[str, Any]]:
        """Automatically extract ad prefix/suffix around `true_number` in `filename` and persist them."""
        stem = Path(filename).stem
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
        if len(prefix_part) >= 3:
            learned.append(self.add_rule(prefix_part, kind="prefix", sample_filename=filename))
        # Avoid learning standard version tags like -C / -UC / -CD1 as ad suffixes
        if len(suffix_part) >= 4 and not re.fullmatch(r"[-_\s]*(?:c|uc|u|cd\d|4k|1080p|720p|中字|破解)+", suffix_part, re.I):
            learned.append(self.add_rule(suffix_part, kind="suffix", sample_filename=filename))
        return learned
