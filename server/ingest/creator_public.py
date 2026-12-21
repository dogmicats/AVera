"""Public releases only. No user history, trackers, cookies or push side effects."""
import json
import re
import time

from server.db.connection import utc_now_iso

PROVIDERS = {
    "csv_index": "https://torrents-csv.com/service/search?q={query}",
    "bay_index": "https://apibay.org/q.php?q={query}",
}
CACHE = "creator_public_releases_v1"


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{40}", value) and value.strip("0")


def parse(source, text):
    rows = json.loads(text)
    if source == "csv_index":
        rows = rows["torrents"]
    if not isinstance(rows, list):
        raise ValueError("来源格式变化")
    for row in rows[:150]:
        digest = row.get("infohash") if source == "csv_index" else row.get("info_hash")
        if not valid_hash(digest) or not isinstance(row.get("name"), str):
            if len(rows) == 1 and str(row.get("id")) != "0":
                raise ValueError("缺少作品标识")
            continue
        size = str(row.get("size_bytes", row.get("size", "")))
        if size.isdecimal() and 0 < int(size) < 2**63:
            yield dict(title=row["name"][:512], uri="magnet:?xt=urn:btih:" + digest.lower(), file_size=int(size))


def recent(conn):
    raw = conn.execute("SELECT value_json FROM app_settings WHERE key=? AND is_secret=0", (CACHE,)).fetchone()
    if not raw:
        return
    cutoff = int(time.time()) - 30 * 86400
    try:
        values = json.loads(raw[0])
    except (ValueError, TypeError):
        return
    for row in values[:600] if isinstance(values, list) else ():
        if (isinstance(row, dict) and valid_hash(row.get("hash")) and isinstance(row.get("at"), int)
                and row["at"] >= cutoff and isinstance(row.get("title"), str)):
            yield row


def remember(db, rows):
    now = int(time.time())
    found = {}
    for row in rows:
        if valid_hash(row.get("hash")):
            key = row["hash"].lower()
            try:
                heat = int(row.get("seeders") or 0)
            except (TypeError, ValueError, OverflowError):
                heat = 0
            found[key] = dict(hash=key, title=row["title"][:512], at=now, size=row["size_text"][:40],
                              published=row["pub_date"][:60], heat=min(1000000, max(0, heat)))
    if not found:
        return
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in recent(conn):
            found.setdefault(row["hash"], row)
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at "
                     "WHERE app_settings.is_secret=0", (CACHE, json.dumps(list(found.values())[:600],
                                                                         ensure_ascii=False), utc_now_iso()))


def cached(db, terms):
    from server.ingest.discovery_search import matches
    with db.user_db() as conn:
        return [dict(title=r["title"], uri="magnet:?xt=urn:btih:" + r["hash"], size=r["size"])
                for r in recent(conn) if matches(terms, r["title"])]
