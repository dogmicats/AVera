"""Build a bounded, read-only R18.dev index from a public PostgreSQL text dump.

Only whitelisted COPY streams are data. No SQL from a download ever reaches SQLite.
Partitioning the join by content ID keeps the working set independent of the size
of the cloud library. The result is a derived index, separate from the catalog.
"""
from __future__ import annotations

import gzip
import re
import sqlite3
import tempfile
import zlib
from contextlib import ExitStack, closing
from pathlib import Path

FORMAT = 1
MAX_COMPRESSED = 512 << 20
MAX_UNPACKED = 3 << 30
_MAX_LINE = 4 << 20
_BUCKETS = 128
_MAX_PART = 48 << 20
_COPY = re.compile(rb"COPY (?:public\.)?derived_([a-z_]+) \(([^)]+)\) FROM stdin;")
_CODE = re.compile(rb"[A-Za-z0-9][A-Za-z0-9_.-]{1,63}")
_VIDEO = ("content_id", "dvd_id", "title_ja", "title_en", "comment_ja", "runtime_mins", "release_date",
          "maker_id", "label_id", "series_id", "jacket_full_url", "jacket_thumb_url", "gallery_full_first",
          "gallery_full_last", "service_code", "site_id")
_DIMS = {"actress": "name_kanji", "category": "name_ja", "maker": "name_ja",
         "series": "name_ja", "director": "name_kanji", "label": "name_ja", "site": "name"}
_ROLES = {"video_actress": b"A", "video_category": b"C", "video_director": b"D"}
_REQUIRED = {"video": _VIDEO, **{key: ("id", label) for key, label in _DIMS.items()},
             **{k: ("content_id", k[6:] + "_id") for k in _ROLES}}
_ESC = re.compile(r"\\([tnr\\])")
_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}


class InvalidDump(ValueError):
    """A download that cannot safely replace the last usable index."""


def _text(raw: bytes) -> str:
    return "" if raw in (b"\\N", b"") else _ESC.sub(
        lambda m: _ESCAPES[m[1]], raw.decode("utf-8", "replace")).strip()


def _code(raw: bytes) -> str:
    return raw.upper().decode("ascii") if _CODE.fullmatch(raw) else ""


def _split(dump, tmp, conn, progress):
    """Use bounded partitions, not millions of Python objects or an uncompressed SQL file."""
    with ExitStack() as stack:
        parts = [stack.enter_context((tmp / str(i)).open("xb", buffering=32768)) for i in range(_BUCKETS)]
        sizes = [0] * _BUCKETS
        stream = stack.enter_context(gzip.open(dump, "rb"))
        seen = set()
        total = count = 0
        table = None
        columns = ()
        for raw in iter(lambda: stream.readline(_MAX_LINE + 1), b""):
            total += len(raw)
            count += 1
            if total > MAX_UNPACKED or len(raw) > _MAX_LINE:
                raise InvalidDump("数据包超过安全大小，已停止读取。")
            if count % 32768 == 0:
                progress("reading", total)
            if table is None:
                if not raw.startswith(b"COPY "):
                    continue
                match = _COPY.fullmatch(raw.rstrip(b"\r\n"))
                table = match[1].decode() if match else ""
                required = _REQUIRED.get(table)
                if required:
                    names = [v.strip().strip('"') for v in match[2].decode("ascii").split(",")]
                    if table in seen or not set(required).issubset(names) or len(set(names)) != len(names):
                        raise InvalidDump("公开资料的字段已改变，请保留当前版本并检查更新。")
                    columns = tuple(names.index(key) for key in required)
                    seen.add(table)
                continue
            if raw in (b"\\.\n", b"\\.\r\n", b"\\."):
                table = None
                continue
            if table not in _REQUIRED:
                continue
            fields = raw.rstrip(b"\r\n").split(b"\t")
            if len(fields) != len(names):
                raise InvalidDump("资料行不完整，请重新获取数据包。")
            if table in _DIMS:
                idx, name = (_text(fields[i]) for i in columns)
                if len(name) <= 512 and idx.isdecimal() and len(idx) < 16:
                    if not name and "name_romaji" in names:
                        name = _text(fields[names.index("name_romaji")])[:512]
                    conn.execute("INSERT INTO names VALUES (?,?,?)", (table, int(idx), name))
                continue
            content = fields[columns[0]]
            if not content or len(content) > 128 or content == b"\\N":
                continue
            if table == "video":
                # The public bundle includes e-books and entries without a DVD
                # number. They are not matches for AVera's DVD number lookup.
                if not _CODE.fullmatch(fields[columns[1]]) or fields[columns[-2]] not in (b"digital", b"mono", b"rental"):
                    continue
                if fields[columns[2]] in (b"", b"\\N") and fields[columns[3]] in (b"", b"\\N"):
                    continue
                record = b"V" + b"\t".join(fields[i] for i in columns) + b"\n"
            else:
                key = fields[columns[1]]
                if not key.isdigit() or len(key) >= 16:
                    continue
                rank = fields[names.index("ordinality")] if "ordinality" in names else b"0"
                record = _ROLES[table] + content + b"\t" + key + b"\t" + rank + b"\n"
            bucket = zlib.crc32(content) % _BUCKETS
            sizes[bucket] += len(record)
            if sizes[bucket] > _MAX_PART:
                raise InvalidDump("数据分布异常，已停止导入。")
            parts[bucket].write(record)
        if table is not None or seen != set(_REQUIRED):
            raise InvalidDump("数据包不完整或格式不受支持，请重新获取。")


def _join(part: Path, site: bytes):
    movies = {}
    with part.open("rb") as f:
        for line in f:
            kind = line[:1]
            if kind == b"V":
                content, rest = line[1:-1].split(b"\t", 1)
                if rest.rsplit(b"\t", 1)[-1] != site:
                    continue
                if len(movies) >= 60000:
                    raise InvalidDump("影片资料分布异常。")
                editions = movies.setdefault(content, [[], [], [], []])[0]
                if len(editions) >= 12:
                    raise InvalidDump("影片版本数量异常。")
                editions.append(rest)
    # COPY order is not part of the contract. Re-read only this local partition.
    with part.open("rb") as f:
        for line in f:
            if line[:1] == b"V":
                continue
            content, key, rank = line[1:-1].split(b"\t")
            if row := movies.get(content):
                slot = row[{65: 1, 67: 2, 68: 3}[line[0]]]
                if len(slot) < 96:
                    slot.append((int(rank) if rank.isdigit() and len(rank) < 8 else 0, key))
    for content, (editions, *groups) in movies.items():
        # Digital, retail and rental rows can use the same content ID. Only
        # attach credits keyed by that ID when they describe the same title.
        titles = {e.split(b"\t", 3)[1] for e in editions}
        ids = [b",".join(dict.fromkeys(key for _, key in sorted(entries, key=lambda e: e[0])))
               for entries in groups] if len(titles) == 1 else [b"", b"", b""]
        for rest in editions:
            yield _code(rest.split(b"\t", 1)[0]), b"\t".join((content, rest, *ids))


def build(dump: Path, output: Path, version: str, progress, *, minimum: int) -> int:
    if not 0 < dump.stat().st_size <= MAX_COMPRESSED or output.exists() or output.is_symlink():
        raise InvalidDump("文件大小或写入位置无效。")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="join-") as folder, \
            closing(sqlite3.connect(output)) as conn:
        # Disposable until validated and atomically swapped by the owner.
        conn.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA temp_store=FILE;
            PRAGMA cache_size=-16384;
            CREATE TABLE meta (version TEXT, total INTEGER, format INTEGER);
            CREATE TABLE movies (code TEXT, body BLOB);
            CREATE TABLE actress_movies (actress_id INTEGER, code TEXT);
            CREATE TABLE names (kind TEXT,id INTEGER,value TEXT,PRIMARY KEY(kind,id)) WITHOUT ROWID;
        """)
        tmp = Path(folder)
        _split(dump, tmp, conn, progress)
        site = conn.execute("SELECT id FROM names WHERE kind='site' AND upper(value)='FANZA'").fetchone()
        if not site:
            raise InvalidDump("未找到匹配的发行资料。")
        actress_col = len(_VIDEO)
        for i in range(_BUCKETS):
            progress("indexing", i * 100 // _BUCKETS)
            part = tmp / str(i)
            movie_batch = []
            actress_batch = []
            for code, body in _join(part, str(site[0]).encode()):
                movie_batch.append((code, body))
                fields = body.split(b"\t")
                if code and len(fields) > actress_col and fields[actress_col]:
                    for raw_aid in fields[actress_col].split(b","):
                        if raw_aid.isdigit():
                            actress_batch.append((int(raw_aid), code))
            if movie_batch:
                conn.executemany("INSERT INTO movies VALUES (?,?)", movie_batch)
            if actress_batch:
                conn.executemany("INSERT INTO actress_movies VALUES (?,?)", actress_batch)
            part.unlink()
        progress("checking", 0)
        conn.execute("CREATE INDEX by_code ON movies(code)")
        conn.execute("CREATE INDEX by_actress ON actress_movies(actress_id)")
        count = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        if count < minimum or not conn.execute("SELECT 1 FROM names WHERE kind='actress' LIMIT 1").fetchone():
            raise InvalidDump("离线资料数量异常，未替换上次可用版本。")
        conn.execute("INSERT INTO meta VALUES (?,?,?)", (version, count, FORMAT))
        conn.commit()
        if conn.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise InvalidDump("离线资料核对未通过，未替换上次可用版本。")
        return count


def open_index(path: Path) -> sqlite3.Connection:
    if not path.is_file() or path.is_symlink():
        raise InvalidDump("还没有离线资料。")
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)


def inspect(path: Path) -> tuple[str, int]:
    with closing(open_index(path)) as conn:
        row = conn.execute("SELECT version,total,format FROM meta").fetchone()
        if not row or row[2] != FORMAT or not row[1]:
            raise InvalidDump("离线资料版本无效，请重新获取。")
        return row[0], row[1]


def _image(value: str) -> str:
    # The dump stores DMM relative keys, never an arbitrary fetch address.
    if not re.fullmatch(r"(?:digital/video|mono/movie/adult|rental/[^/]+)/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", value):
        return ""
    return "https://pics.dmm.co.jp/" + value + ".jpg"


def _unpack(body: bytes) -> dict:
    fields = body.split(b"\t")
    data = {k: _text(v) for k, v in zip(_VIDEO, fields)}
    for group, raw in zip(("actress", "category", "director"), fields[len(_VIDEO):]):
        data[group] = [int(v) for v in raw.split(b",") if v.isdigit()]
    return data


def _same_title(a: dict, b: dict) -> bool:
    """A shared number alone is unsafe, especially across publishers."""
    ka = a["title_ja"] or a["title_en"]
    kb = b["title_ja"] or b["title_en"]
    if ka and kb and re.sub(r"\s+", "", ka) == re.sub(r"\s+", "", kb):
        return True
    return bool(a["maker_id"] and a["maker_id"] == b["maker_id"]
                and a["release_date"] and a["release_date"] == b["release_date"]
                and a["actress"] and set(a["actress"]) == set(b["actress"]))


def _hydrate(conn: sqlite3.Connection, key: str, matches: list[dict]) -> dict | None:
    if not matches or len(matches) > 12:
        return None
    best = max(matches, key=lambda m: (bool(m["title_ja"]), bool(m["actress"]),
                                      m["service_code"] == "digital", m["service_code"] == "mono",
                                      bool(m["comment_ja"]), m["content_id"]))
    if any(m is not best and not _same_title(best, m) for m in matches):
        return None

    def names(kind: str, ids: list[int]) -> list[str]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        found = dict(conn.execute(f"SELECT id,value FROM names WHERE kind=? AND id IN ({marks})",
                                  (kind, *ids)))
        return [found[i] for i in ids if found.get(i)]

    for kind in ("maker", "label", "series"):
        num = best.get(kind + "_id", "")
        best[kind + "_name_ja"] = next(iter(names(kind, [int(num)])), "") if num.isdigit() and len(num) < 16 else ""
    for kind, keyname in (("actress", "actresses"), ("category", "categories"), ("director", "directors")):
        best[keyname] = [{_DIMS[kind]: n} for n in names(kind, best.pop(kind, []))]
    for field in ("jacket_full_url", "jacket_thumb_url"):
        best[field] = _image(best[field])
    if not best["runtime_mins"].isdigit():
        best["runtime_mins"] = 0
    best["dvd_id"] = key
    # Only known images are offered. Don't invent an intermediate sequence.
    stills = dict.fromkeys(_image(best.pop(f"gallery_full_{edge}")) for edge in ("first", "last"))
    best["gallery"] = [{"image_full": ref} for ref in stills if ref]
    return best


def card_records(path: Path, keys) -> dict:
    """One read-only connection per view. No alias expansion or ambiguous fallback."""
    result = {}
    codes = sorted(set(keys))
    with closing(open_index(path)) as conn:
        for start in range(0, len(codes), 200):
            chunk = codes[start:start+200]
            by_code = {}
            marks = ",".join("?" for _ in chunk)
            for code, body in conn.execute(f"SELECT code,body FROM movies WHERE code IN ({marks})", chunk):
                values = by_code.setdefault(code, [])
                if len(values) <= 12:
                    values.append(_unpack(body))
            for code, values in by_code.items():
                if len(values) > 12:
                    continue
                best = max(values, key=lambda v: (bool(v["jacket_full_url"]), bool(v["title_ja"])))
                if any(v["dvd_id"].upper() != code or (v is not best and not _same_title(best, v))
                       for v in values):
                    continue
                result[code] = best
    return result


def lookup(path: Path, code: str) -> dict | None:
    key = str(code or "").strip().upper()
    if not key.isascii() or not _code(key.encode()):
        return None
    candidates = [key]
    m = re.match(r"^([A-Z]{2,6})-(\d{1,3})$", key)
    if m:
        pfx, num_s = m.group(1), m.group(2)
        num_i = int(num_s)
        if 1 <= num_i <= 99:
            for alt in (f"{pfx}-{num_i:02d}", f"{pfx}-{num_i:03d}"):
                if alt not in candidates:
                    candidates.append(alt)
    with closing(open_index(path)) as conn:
        for cand in candidates:
            rows = conn.execute("SELECT body FROM movies WHERE code=? LIMIT 13", (cand,)).fetchall()
            if len(rows) > 12:
                # Too many matches is an ambiguous hit, not a missing spelling.
                return None
            if rows:
                return _hydrate(conn, cand, [_unpack(r[0]) for r in rows])
        return None


def works_by_actress(path: Path, actress_names: list[str], *, limit: int | None = 1200,
                     evidence=None, unresolved=None) -> list[dict]:
    """Return all FANZA works in the local offline index matching any exact actress name/alias."""
    targets = {re.sub(r"\s+", "", str(n or "")).casefold() for n in actress_names if str(n or "").strip()}
    if not targets:
        return []
    with closing(open_index(path)) as conn:
        groups: dict[str, set[int]] = {}
        for aid, val in conn.execute("SELECT id, value FROM names WHERE kind='actress'"):
            key = re.sub(r"\s+", "", val or "").casefold()
            if key in targets:
                groups.setdefault(key, set()).add(int(aid))
        if not groups:
            return []

        has_idx = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='actress_movies'"
        ).fetchone() is not None

        actress_ids: set[int] = set()
        for group in groups.values():
            if len(group) == 1:
                actress_ids.update(group)
                continue
            # Several people can have the same display name. Trust one identity only
            # when two distinct works corroborate it and no competing ID matches.
            matches = {}
            if evidence and has_idx:
                for aid in group:
                    matching = {code for (code,) in conn.execute(
                        "SELECT code FROM actress_movies WHERE actress_id=?", (aid,)) if code in evidence}
                    if matching:
                        matches[aid] = matching
            if len(matches) == 1 and len(next(iter(matches.values()))) >= 2:
                actress_ids.update(matches)
            elif unresolved is not None:
                unresolved.append("identity")
        if not actress_ids:
            return []
        codes: list[str] = []
        if has_idx:
            marks = ",".join("?" * len(actress_ids))
            codes = [
                r[0]
                for r in conn.execute(
                    f"SELECT DISTINCT code FROM actress_movies WHERE actress_id IN ({marks})",
                    tuple(sorted(actress_ids)),
                ).fetchall()
                if r[0]
            ]
        else:
            wanted_bytes = {str(aid).encode("ascii") for aid in actress_ids}
            actress_col = len(_VIDEO)
            seen_codes: set[str] = set()
            for code, body in conn.execute("SELECT code, body FROM movies"):
                if not code or code in seen_codes:
                    continue
                fields = body.split(b"\t")
                if len(fields) > actress_col and fields[actress_col]:
                    if any(tok in wanted_bytes for tok in fields[actress_col].split(b",")):
                        seen_codes.add(code)
                        codes.append(code)

        results: list[dict] = []
        for code in codes:
            rows = conn.execute("SELECT body FROM movies WHERE code=? LIMIT 13", (code,)).fetchall()
            item = _hydrate(conn, code, [_unpack(r[0]) for r in rows]) if 0 < len(rows) <= 12 else None
            if item:
                results.append(item)
            elif unresolved is not None:
                unresolved.append(("number", code))
        results.sort(key=lambda x: (str(x.get("release_date") or ""), str(x.get("dvd_id") or "")), reverse=True)
        return results if limit is None else results[: max(1, int(limit))]
