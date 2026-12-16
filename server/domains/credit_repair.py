"""Offline correction of demonstrably spurious domain credits from past imports.

The catalog does not have provenance per item_actors link. Be deliberately more
conservative than the forward parser. Never delete a person, profile or asset.
The caller owns the write transaction and can compare the plan with a rehearsal.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import PurePosixPath

from server.domains.local_metadata import refresh_local_fts
from server.media.metadata_common import without_domains

_SUFFIXES = ("com", "net", "org", "xyz", "icu", "vip", "club", "info", "site")


@dataclass(frozen=True)
class AddressCredit:
    item_id: int
    actor_id: int
    before: str
    after: str


def _domain_only(name: str, value: str) -> bool:
    part = PurePosixPath(value.replace("\\", "/"))
    text = " / ".join([*part.parts[-3:-1], part.stem])
    word = re.escape(name)
    return bool(
        re.search(rf"[a-z0-9][.．｡。]{word}(?![a-z0-9])", text, flags=re.I)
        and not re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", without_domains(text), flags=re.I)
    )


def address_credits(conn: sqlite3.Connection, library_key: str = "") -> tuple[AddressCredit, ...]:
    """Only local, single-source imports with an untouched parser-created suffix."""
    rows = conn.execute(
        "SELECT ia.item_id,ia.actor_id,a.canonical_name,ci.actors_json,s.rel_path,ci.title "
        "FROM actors a JOIN item_actors ia ON ia.actor_id=a.id "
        "JOIN catalog_items ci ON ci.id=ia.item_id JOIN catalog_sources s ON s.item_id=ci.id "
        f"WHERE lower(a.canonical_name) IN ({','.join('?' for _ in _SUFFIXES)}) "
        "AND a.profile_source='local_parser' AND a.auto_match_enabled=1 "
        "AND a.creator_kind IN ('western_star','cn_selfie','twitter_creator') "
        "AND a.avatar_path='' AND a.bio_json='{}' AND a.social_handle='' "
        "AND a.external_ids_json='{}' AND a.tags_json='[]' AND a.aliases_json='[]' "
        "AND a.locked_fields_json='[]' AND ci.locked_fields_json='[]' "
        "AND ci.external_ids_json='{}' AND (?='' OR s.library_key=?) "
        "AND ci.legacy_metadata_id IS NULL AND ci.content_type IN ('cn_selfie','western') "
        "AND s.provider='local' AND s.is_strm=0 AND s.rel_path!='' "
        "AND NOT EXISTS (SELECT 1 FROM catalog_sources s2 WHERE s2.item_id=s.item_id AND s2.id!=s.id) "
        "ORDER BY ia.item_id,ia.actor_id", (*_SUFFIXES, library_key, library_key),
    )
    plan = []
    for item, actor, name, raw, path, title in rows:
        try:
            names = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            continue
        # Old path matching appended the suspect as a credit. A separately
        # entered name or an inconsistent index is left for its owner.
        if not names or names[-1] != name or sum(n.casefold() == name.casefold() for n in names) != 1:
            continue
        if not _domain_only(name, path) or re.search(
            rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", without_domains(title or ""), flags=re.I,
        ):
            continue
        plan.append(AddressCredit(item, actor, raw, json.dumps(names[:-1], ensure_ascii=False)))
    return tuple(plan)


def correct_address_credits(
    conn: sqlite3.Connection, expected: tuple[AddressCredit, ...], library_key: str = "",
) -> int:
    """Fail closed if any candidate, linkage or lock changed after review."""
    if not conn.in_transaction:
        raise ValueError("需要事务保护，未改动片库。")
    if expected != address_credits(conn, library_key):
        raise ValueError("片库已变化，未套用旧的关联预览。")
    for pair in expected:
        count = conn.execute(
            "UPDATE catalog_items SET actors_json=? WHERE id=? AND actors_json=?",
            (pair.after, pair.item_id, pair.before),
        ).rowcount
        linked = conn.execute(
            "DELETE FROM item_actors WHERE item_id=? AND actor_id=?", (pair.item_id, pair.actor_id),
        ).rowcount
        if count != 1 or linked != 1:
            raise ValueError("关联已变化，无法按原预览修正。")
        refresh_local_fts(conn, pair.item_id)
    return len(expected)
