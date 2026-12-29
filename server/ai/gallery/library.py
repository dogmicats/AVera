"""Permission-scoped gallery of local, managed stills.

No player, remote fetcher, frame extractor or image encoder runs here. The
database supplies candidate references. A local image is required as well.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import threading
import time

from fastapi import HTTPException

from server.ai import still_index
from server.ingest.inventory import owned_condition
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.scene_art import still_refs
from server.auth import parse_allowed_library_ids
from server.rbac import resolve_allowed_library_keys, library_keys_for_ids

from . import archive
from .match import Hit, Observation
from .terms import ALL_PICTURES

ART_VERSION = 1
WALL = re.compile(r"^/api/v1/gallery/images/([1-9]\d{0,15})/([0-9a-f]{32})\?v=1$")
_MEMBERSHIP = ("catalog_items", "catalog_sources", "libraries", "personal_works")
_ALBUM = _MEMBERSHIP + ("gallery_links", "users", "still_attrs", "still_embeddings")
_LOCK = threading.RLock()
_INODE_CHANGE_TIME = os.name == "posix"
_EXT = {".png", ".jpg", ".jpeg", ".webp", ".avif"}


@lru_cache(maxsize=65536)
def _parsed_still(raw):
    # The cached object is read-only; callers copy the top-level mapping before
    # adding their per-load metadata.
    return json.loads(raw)


def _stamp(info):
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 32 * 1024 * 1024:
        raise OSError("invalid image")
    # Windows path stat reports creation time in st_ctime on some Python
    # versions while fstat reports the change time. Use the explicit birth time.
    generation = getattr(info, "st_birthtime_ns", 0) if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size, generation


def _picture(root, raw, clouds, folders):
    if not isinstance(raw, str) or "\0" in raw or len(raw) > 4096 or "://" in raw:
        return
    path = Path(raw)
    if not path.is_absolute() or path.suffix.lower() not in _EXT or ".." in path.parts:
        return
    try:
        rel = path.relative_to(root)
        if not rel.parts or rel.parts[0] not in {"resources", "stills", "extrafanart", "gallery", "images"}:
            return
        if is_path_on_cloud_mount(path, clouds):
            return
        if path.parent not in folders:
            # Check each component before touching its children. Never follow a
            # link out of managed artwork, including to an offline mount.
            parent = root
            for component in rel.parts[:-1]:
                parent = parent / component
                if (component.startswith(".") or parent.is_symlink() or
                        getattr(parent, "is_junction", lambda: False)()):
                    return
            if parent.resolve(strict=True) != parent:
                return
            folders.add(parent)
        try:
            info = path.lstat()
        except FileNotFoundError:
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                return
            path = path.with_suffix(".webp")
            info = path.lstat()
        return path, _stamp(info)
    except (OSError, ValueError, RuntimeError):
        return


@lru_cache(maxsize=65536)
def _sha(p, stamp):
    with p.open("rb") as source:
        if _stamp(os.fstat(source.fileno())) != stamp:
            raise OSError("changed")
        result = hashlib.file_digest(source, "sha256").hexdigest()
        if _stamp(os.fstat(source.fileno())) != stamp:
            raise OSError("changed")
        return result


@dataclass(frozen=True, slots=True)
class Photo:
    id: str
    iid: int
    key: str
    title: str
    number: str
    original: str
    path: Path
    stamp: tuple
    derived: Observation
    quality: float
    attributes: str
    vector_ref: str
    semantic_proof: dict
    observed: int
    solo_actor: str = ""
    pending_digest: str = ""
    cover_digest: str = ""
    indexed: bool = False
    stale_vector: bool = False
    supplement: tuple = ()

    def current(self):
        try:
            return self.path.resolve(strict=True) == self.path and _stamp(self.path.lstat()) == self.stamp
        except (ValueError, RuntimeError, OSError):
            return False

    @property
    def url(self):
        return f"/api/v1/gallery/images/{self.iid}/{self.id}?v={ART_VERSION}"

    def read(self):
        if not self.current():
            raise FileNotFoundError
        with self.path.open("rb") as source:
            if _stamp(os.fstat(source.fileno())) != self.stamp:
                raise FileNotFoundError
            data = source.read(self.stamp[3] + 1)
            if _stamp(os.fstat(source.fileno())) != self.stamp or len(data) != self.stamp[3]:
                raise FileNotFoundError
        return data


def _indexed_proof(data, proof, stamp):
    """Use an existing local review to count candidates, never to serve a picture.

    A POSIX inode change (even a replacement with its mtime restored) must
    predate the *first* review, not just an unrelated later metadata edit.
    Windows creation time is not an inode change time. Ambiguous times,
    older imports and different file references keep exact byte checks.
    """
    first = proof.get("first_verified")
    model = proof.get("model")
    if (not _INODE_CHANGE_TIME or proof.get("ver") not in (2, 3) or not isinstance(model, str)
            or not archive.space(model) or type(first) is not int or first <= 0
            or not 0 < stamp[4] < first * 1_000_000_000 or stamp[2] >= first * 1_000_000_000
            or (data.get("content_sha256") and data["content_sha256"] != proof["sha256"])):
        return False
    try:
        measured = datetime.fromisoformat(data["_index_time"].replace("Z", "+00:00"))
        return measured.tzinfo is not None and first <= measured.timestamp() <= time.time()
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError):
        return False


def still_proof(ref, data):
    """Keep legacy metadata without a byte claim separate from verified stills."""
    proof = data.get("gallery_v1") or {}
    digest = proof.get("sha256", data.get("content_sha256"))
    if digest is None and proof.get("method") != "verified_still":
        return None
    if not isinstance(digest, str) or digest != data.get("content_sha256", digest):
        digest = ""
    return ref, digest


class StillChecks:
    """Recheck managed local bytes independently of the lifetime of a DB snapshot."""

    def __init__(self, db):
        self.locations = {}
        self.folders = set()
        self.root = db.backups_dir.parent.absolute()
        try:
            _, self.clouds = get_cloud_mount_scope(db)
            if (is_path_on_cloud_mount(self.root, self.clouds) or self.root.is_symlink()
                    or self.root.resolve() != self.root):
                self.root = None
        except (OSError, TypeError, ValueError, RuntimeError):
            self.root = None

    def locate(self, ref):
        if ref not in self.locations:
            self.locations[ref] = self.root and _picture(self.root, ref, self.clouds, self.folders)
        return self.locations[ref]

    def valid(self, proof):
        if proof is None:
            return True
        ref, digest = proof
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return False
        location = self.locate(ref)
        try:
            return bool(location) and _sha(*location) == digest
        except OSError:
            return False


def _evidence(data, path, stamp, *, direct):
    # Older cues can combine film metadata and pixel colour. They do not
    # establish an outfit, a setting, a person, an identity or a camera motion.
    labels, subjects = [ALL_PICTURES], []
    proof = data.get("gallery_v1")
    pending = ""
    observed = 0
    stale = False
    if (isinstance(proof, dict) and proof.get("method") == "verified_still"
            and isinstance(proof.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", proof["sha256"])):
        if direct and _indexed_proof(data, proof, stamp):
            pending = proof["sha256"]
        matched = bool(pending) or proof["sha256"] == _sha(path, stamp)
        stale = not matched or data.get("content_sha256", proof["sha256"]) != proof["sha256"]
        if matched:
            observed = proof.get("first_verified")
            if isinstance(proof.get("labels"), list):
                labels.extend(proof["labels"][:40])
            if isinstance(proof.get("subjects"), list):
                subjects = [s[:36] for s in proof["subjects"][:12] if isinstance(s, list)]
                # Whole-frame predictions locate no individual. Keep each
                # characteristic searchable without inventing a shared subject.
                if (proof.get("subject_scope") == "frame"
                        or (proof.get("ver") == 2 and isinstance(proof.get("model"), str)
                            and archive.space(proof["model"]))):
                    multiple = ("pair", "crowd", "group", "threesome", "women", "two-shot", "group-shot")
                    if "alone" not in labels or any(t in labels for t in multiple):
                        subjects = [[tag] for row in subjects for tag in row]
    elif (isinstance(data.get("semantic_proof"), dict) and isinstance(data.get("content_sha256"), str)
          and re.fullmatch("[a-f0-9]{64}", data["content_sha256"])):
        # An indexed image can predate theme review. Check its bytes only when
        # it is selected or shown, even if the replacement retained the mtime.
        pending = data["content_sha256"]
    width, height = data.get("w"), data.get("h")
    if (type(width) is int and type(height) is int and width != height and
            width >= 148 and height >= 100 and width*height <= 32_000_000 and
            _current_at(stamp, data.get("_index_time"))):
        labels.append("portrait" if height > width else "landscape")
    return Observation.checked(labels, subjects), observed if type(observed) is int else 0, pending, stale


def _current_at(stamp, when):
    try:
        measured = datetime.fromisoformat(when.replace("Z", "+00:00"))
        return measured.tzinfo is not None and stamp[2] // 1_000_000_000 <= int(measured.timestamp())
    except (TypeError, ValueError, OSError, AttributeError, OverflowError):
        return False


@lru_cache(maxsize=65536)
def _dimensions(path, stamp):
    """Read headers only, including WebP without invoking its whole-stream decoder."""
    from PIL import Image
    try:
        with path.open("rb") as f:
            if _stamp(os.fstat(f.fileno())) != stamp:
                return
            raw = f.read(32)
            if len(raw) < 25:
                return
            def uint(start, length):
                return int.from_bytes(raw[start:start + length], "little")
            if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
                if raw[12:16] == b"VP8 " and raw[23:26] == b"\x9d\x01\x2a":
                    w, h = uint(26, 2) & 16383, uint(28, 2) & 16383
                elif raw[12:16] == b"VP8L" and raw[20] == 47:
                    w, h = 1 + (uint(21, 2) & 16383), 1 + ((uint(21, 4) >> 14) & 16383)
                elif raw[12:16] == b"VP8X" and len(raw) >= 30:
                    w, h = uint(24, 3) + 1, uint(27, 3) + 1
                else:
                    return
            elif raw[:4] == b"\x89PNG" and raw[12:16] == b"IHDR":
                w, h = int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
            elif raw[:2] == b"\xff\xd8" or raw[4:8] == b"ftyp":
                with Image.open(io.BytesIO(raw + f.read(32736)), formats=['JPEG', 'AVIF']) as image:
                    w, h = image.size
            else:
                return
            if _stamp(os.fstat(f.fileno())) == stamp and w >= 148 and h >= 100 and w*h <= 32_000_000:
                return w, h
    except (OSError, KeyError, ValueError, SyntaxError, Image.DecompressionBombError):
        return


def _allowed(principal):
    if principal.auth_mode not in ("cookie", "bearer") or principal.user_id <= 0:
        raise HTTPException(403, "请用本人账号打开画廊。")


def _scope(ctx, user):
    _allowed(user)
    allowed = resolve_allowed_library_keys(ctx, user)
    # A slow catalogue read must not outlive an account restriction.
    with ctx.db.user_db() as c:
        profile = c.execute("SELECT role,allowed_library_ids_json,is_disabled FROM users WHERE id=?",
                            (user.user_id,)).fetchone()
    if not profile or profile["is_disabled"]:
        raise HTTPException(403, "当前账号暂时无法查看画廊。")
    grants = parse_allowed_library_ids(profile["allowed_library_ids_json"])
    if profile["role"] != "admin" and grants is not None:
        live = library_keys_for_ids(ctx.db, grants)
        allowed = live if allowed is None else live.intersection(allowed)
    hidden = ctx.vision.hidden_gallery_items(user.user_id)
    return user.user_id, None if allowed is None else frozenset(allowed), frozenset(hidden)


def _solo_actor(raw, male_names):
    """Only a work with exactly one non-male credit can name an actor."""
    try:
        actors = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return ""
    if not isinstance(actors, list):
        return ""
    names = list(dict.fromkeys(a.strip() for a in actors
                               if isinstance(a, str) and a.strip() and a.strip() not in male_names))
    return names[0] if len(names) == 1 else ""


def _rows(ctx, scope, iid=None):
    uid, allowed, hidden = scope
    if iid is not None and iid in hidden:
        return
    where, args = ["ci.extrafanart_json NOT IN ('[]','')"], []
    if iid is not None:
        where.append("ci.id=?")
        args.append(iid)
    if allowed is not None:
        condition, allow = owned_condition(allowed)
        where.append(condition)
        args.extend(allow)
    if hidden:
        where.append("ci.id NOT IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(sorted(hidden)))
    # Keep the album on the same side of the join as the work. Never join a
    # private subscription picture into another reader's visible catalogue.
    with ctx.db.catalog_for_user(uid) as db:
        db.execute("BEGIN")
        male_names = {str(name).strip() for name, gender in db.execute(
            "SELECT canonical_name,gender FROM actors")
            if str(gender or "").strip().lower() in ("male", "m", "\u7537")}
        cur = db.execute("SELECT ci.id,ci.canonical_key,ci.title,ci.number,ci.extrafanart_json,ci.actors_json "
                         "FROM catalog_items ci WHERE " + " AND ".join(where), args)
        albums = {key: (mid, title, number, photos, _solo_actor(actors, male_names))
                  for mid, key, title, number, photos, actors in cur}
        originals = {}
        def refs(key):
            if key not in originals:
                originals[key] = set(still_refs(albums[key][3]))
            return originals[key]

        pending = defaultdict(dict)
        ignored = set()
        for key, ref, raw, when in db.execute(
                "SELECT canonical_key,still_ref,attrs_json,updated_at FROM personal.still_attrs "
                "WHERE canonical_key IN (SELECT value FROM json_each(?)) ORDER BY canonical_key,still_ref",
                (json.dumps(list(albums)),)):
            try:
                data = _parsed_still(raw)
                if not isinstance(data, dict):
                    continue
                data = data.copy()
                # Imported attributes are not a trusted owner-specific overlay.
                data.pop("_overlay", None)
                original = still_index.resolve(ref, data, refs(key))
                if not original:
                    continue
                if not still_index.usable(data):
                    ignored.add((key, original))
                    continue
                previous = pending[key].get(original)
                if previous is None or ref == original:
                    data["_index_time"] = when
                    pending[key][original] = (ref, data)
            except (TypeError, ValueError):
                continue
        # Reversible, owner-scoped overlay. Never resurrect an absent album member.
        indexed = bool(pending)
        legacy_owners = None
        links = db.execute(
            "SELECT l.item,l.work,l.ref,l.stamp,l.evidence,l.digest,l.model,l.source "
            "FROM personal.gallery_links l JOIN personal.gallery_runs r ON r.owner=l.owner "
            "JOIN personal.users u ON u.id=l.owner AND u.role='admin' AND u.is_disabled=0 AND u.can_use_ai=1 "
            "WHERE l.owner=? AND l.data IS NOT NULL AND r.mode!='off'", (uid,))
        for item, key, original, stamp, evidence, digest, model, source in links:
            if (key not in albums or albums[key][0] != item or original not in refs(key)
                    or (key, original) in ignored):
                continue
            try:
                value = json.loads(evidence)
                if source in ("history", "history_miss"):
                    # The work may have been remapped since the previous slice.
                    # A stable picture address does not establish ownership.
                    if legacy_owners is None:
                        legacy_owners = dict(db.execute(
                            "SELECT legacy_metadata_id,min(id) FROM main.catalog_items "
                            "WHERE legacy_metadata_id>0 GROUP BY legacy_metadata_id HAVING count(*)=1"))
                    mid = value["semantic_proof"]["metadata"]
                    if type(mid) is not int or legacy_owners.get(mid) != item:
                        continue
                prior = pending[key].get(original)
                proof = value["gallery_v1"]
                if (not archive.space(model) or proof["model"] != model
                        or proof["policy"] != value["rule"] or proof["sha256"] != digest):
                    continue
                if prior:
                    old = prior[1].get("gallery_v1")
                    if old is not None and (not isinstance(old, dict) or old.get("method") != "verified_still"
                            or old.get("sha256") != digest or old.get("ver") not in (2, 3)
                            or old.get("policy", 0) >= value["rule"]):
                        continue
                    if prior[1].get("content_sha256", digest) != digest:
                        continue
                value["_overlay"] = (stamp, uid, model, source, prior)
                pending[key][original] = (original, value)
            except (KeyError, ValueError, TypeError):
                continue
        # Existing favourites and libraries without an index remain explorable.
        # When an index exists, avoid opening every unindexed still in the collection.
        for key, url in db.execute(
                "SELECT canonical_key,url FROM personal.still_likes WHERE user_id=?", (uid,)):
            if key in albums and url in refs(key):
                pending[key].setdefault(url, (url, {}))
        if not indexed or iid is not None:
            for key in albums:
                for url in sorted(refs(key)):
                    pending[key].setdefault(url, (url, {}))
        # A partially populated index must not hide every unindexed work.
        # Add one real local representative per missing work. No remote reads,
        # image decoding or guessed tags. Per-item queries still use the album.
        if indexed and iid is None:
            for key in sorted(albums.keys() - pending.keys()):
                for url in sorted(refs(key)):
                    if (key, url) not in ignored and isinstance(url, str) and "://" not in url and Path(url).is_absolute():
                        pending[key][url] = (url, {"_sample": True})
                        if len(pending[key]) == 3:
                            break
        for key, entries in pending.items():
            mid, title, number, _, solo_actor = albums[key]
            for raw, (ref, info) in entries.items():
                if (key, raw) not in ignored:
                    yield mid, key, title, number, raw, ref, info, solo_actor


def _load(ctx, scope, iid=None):
    root = ctx.settings.assets_dir.absolute()
    _, clouds = get_cloud_mount_scope(ctx.db)
    if is_path_on_cloud_mount(root, clouds) or root.is_symlink() or root.resolve() != root:
        return {}
    previous = getattr(ctx.vision, "_picture_observations", None) if iid is None else None
    saved_signatures = getattr(ctx.vision, "_picture_signatures", None)
    prior_signatures = (saved_signatures[1] if previous and saved_signatures and
                        previous[2] is saved_signatures[0] and previous[0][0][0] == scope[0] else {})
    old_photos = previous[2] if prior_signatures else {}
    signatures = {}
    folders, seen, photos, represented = set(), set(), {}, set()
    for mid, key, title, number, raw, ref, attr, solo_actor in _rows(ctx, scope, iid):
        if attr.get("_sample") and mid in represented:
            continue
        location = _picture(root, raw, clouds, folders)
        if not location or (mid, location) in seen:
            continue
        path, stamp = location
        supplement = ()
        if "_overlay" in attr:
            saved, uid, model, source, prior = attr["_overlay"]
            if saved != json.dumps(stamp):
                if not prior:
                    continue
                ref, attr = prior
            else:
                supplement = (uid, model, source)
        key_material = [scope[0], key, raw, stamp]
        pid = hashlib.sha256(json.dumps(key_material).encode()).hexdigest()[:32]
        signature = (mid, key, title, number, raw, ref, attr, solo_actor, path, stamp, supplement)
        if prior_signatures.get(pid) == signature and pid in old_photos:
            photos[pid] = old_photos[pid]
            signatures[pid] = signature
            seen.add((mid, location))
            represented.add(mid)
            continue
        try:
            # Never open every image to count a shelf. Use indexed geometry
            # when current and validate headers only when serving a real picture.
            flags, observed, pending, stale = _evidence(attr, path, stamp, direct=ref == raw == str(path))
            quality = float(attr.get("clean_score", .65))
        except (ValueError, OSError, TypeError, ArithmeticError):
            continue
        photos[pid] = Photo(pid, mid, key, str(title or ""), str(number or key), raw, path, stamp,
                            flags, quality, str(attr.get("content_sha256") or ""), ref,
                            attr.get("semantic_proof") if isinstance(attr.get("semantic_proof"), dict) else {},
                            observed, solo_actor, pending,
                            attr["gallery_v1"]["sha256"] if observed > 0 else "", "_index_time" in attr or bool(supplement), stale, supplement)
        signatures[pid] = signature
        seen.add((mid, location))
        represented.add(mid)
    if iid is None:
        ctx.vision._picture_signatures = (photos, signatures)
    return photos


def check_access(ctx, user, original):
    if original != (_scope(ctx, user), ctx.db.version(*_MEMBERSHIP)):
        raise HTTPException(409, "可见画面有变化，请刷新画廊。")


def visible(ctx, user, *, membership=None):
    """Use an exact snapshot per user. Concurrent indexing invalidates the *next*
    read but cannot revoke an unrelated authorized page halfway through loading.
    """
    scope, version = membership or (_scope(ctx, user), ctx.db.version(*_MEMBERSHIP))
    key = (scope, ctx.db.version(*_ALBUM))
    index = getattr(ctx.vision, "_picture_observations", None)
    if not index or index[0] != key or time.monotonic() >= index[1]:
        with _LOCK:
            index = getattr(ctx.vision, "_picture_observations", None)
            if not index or index[0] != key or time.monotonic() >= index[1]:
                photos = _load(ctx, scope)
                check_access(ctx, user, (scope, version))
                index = (key, time.monotonic()+1800, photos)
                ctx.vision._picture_observations = index
    # Likes can introduce an unindexed picture into an otherwise indexed album.
    # Refresh just those works instead of invalidating the entire observation cache.
    like_key = (key, ctx.db.version("still_likes"), id(index[2]))
    overlay = getattr(ctx.vision, "_picture_likes_overlay", None)
    if not overlay or overlay[0] != like_key:
        with _LOCK:
            overlay = getattr(ctx.vision, "_picture_likes_overlay", None)
            if not overlay or overlay[0] != like_key:
                with ctx.db.user_db() as conn:
                    likes = {(k, u) for k, u in conn.execute(
                        "SELECT canonical_key,url FROM still_likes WHERE user_id=?", (user.user_id,))}
                known = {(p.key, p.original) for p in index[2].values()}
                missing = likes - known
                photos = index[2]
                if missing:
                    with ctx.db.catalog_for_user(user.user_id) as conn:
                        keys = list({k for k, _ in missing})
                        rows = conn.execute("SELECT id FROM catalog_items WHERE canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(keys),)).fetchall()
                    extra = {}
                    for row in rows:
                        for pid, picture in _load(ctx, scope, int(row["id"])).items():
                            if ((picture.key, picture.original) in missing
                                    and _dimensions(picture.path, picture.stamp)):
                                extra[pid] = picture
                    if extra:
                        check_access(ctx, user, (scope, version))
                        photos = {**photos, **extra}
                        if ctx.vision._picture_observations is index:
                            index = (*index[:2], photos)
                            ctx.vision._picture_observations = index
                            like_key = (key, like_key[1], id(photos))
                overlay = (like_key, photos)
                ctx.vision._picture_likes_overlay = overlay
    return overlay[1]


def invalidate_cache(ctx):
    """Discard the current snapshot after an explicit change."""
    with _LOCK:
        ctx.vision._picture_observations = None


def confirm(ctx, photos, p):
    """Verify bytes before a cover, search hit or reference leaves the server."""
    if not p.pending_digest or _sha(p.path, p.stamp) == p.pending_digest:
        return True
    # Bad imported evidence must not keep resurfacing on every retry. Publish a
    # corrected immutable snapshot only if this is still the very same album.
    with _LOCK:
        index = getattr(ctx.vision, "_picture_observations", None)
        if index and index[2] is photos:
            clean = replace(p, derived=Observation.checked([ALL_PICTURES], []), observed=0,
                            pending_digest="", cover_digest="", stale_vector=True)
            ctx.vision._picture_observations = (*index[:2], {**photos, p.id: clean})
    return False


def exclude_unavailable(ctx, photos, bad):
    """Only adjust this snapshot, never remove a saved reference or an on-disk file."""
    with _LOCK:
        index = getattr(ctx.vision, "_picture_observations", None)
        if index and index[2] is photos:
            ctx.vision._picture_observations = (*index[:2], {k: p for k, p in photos.items() if k not in bad})


def allowed_picture(ctx, user, iid, pid):
    membership = _scope(ctx, user), ctx.db.version(*_MEMBERSHIP)
    index = getattr(ctx.vision, "_picture_observations", None)
    key = (membership[0], ctx.db.version(*_ALBUM))
    p = index[2].get(pid) if index and index[0] == key and time.monotonic() < index[1] else None
    if not p or p.iid != iid:
        p = _load(ctx, membership[0], iid).get(pid)
    check_access(ctx, user, membership)
    if not p or not p.current():
        raise HTTPException(404, "这张图已移除或不在当前可见范围。")
    if not _dimensions(p.path, p.stamp):
        # An unindexed collection's first listing is metadata-only. Remember a
        # rejected image once its owner actually asks to view it.
        index = getattr(ctx.vision, "_picture_observations", None)
        if index and index[0][0] == membership[0] and pid in index[2]:
            exclude_unavailable(ctx, index[2], {pid})
        raise HTTPException(404, "这张图已移除或不在当前可见范围。")
    return p


def hits(photos, marks, corrections):
    negative = defaultdict(set)
    for term, decisions in corrections.items():
        last = {pid: yes for pid, yes in decisions}
        for pid, yes in last.items():
            if not yes:
                negative[pid].add(term)
    return [Hit(p.id, p.iid, p.derived.amend(marks.get(p.id, {}), frozenset(negative.get(p.id, ()))), p.quality)
            for p in photos.values()]


def vectors(ctx, photos):
    """Keep model grids separate and ignore embeddings of superseded image contents."""
    by_ref = {(p.key, p.vector_ref): p for p in photos.values() if not p.supplement}
    extra = {(p.iid, p.key, p.original): p for p in photos.values() if p.supplement}
    if extra:
        owner = next(iter(extra.values())).supplement[0]
        with ctx.db.user_db() as c:
            for item, key, ref, model, data, digest in c.execute(
                    "SELECT item,work,ref,model,data,digest FROM gallery_links WHERE owner=? AND data IS NOT NULL",
                    (owner,)):
                p = extra.get((item, key, ref))
                if (p and p.supplement[:2] == (owner, model) and p.current() and not p.stale_vector
                        and digest == p.attributes and isinstance(data, bytes)
                        and p.semantic_proof.get("digest") == hashlib.sha256(data).hexdigest()):
                    yield p.id, model, data
    with ctx.db.user_db() as c:
        for key, ref, model, data, when in c.execute(
                "SELECT canonical_key,still_ref,model,vector_blob,updated_at FROM still_embeddings"):
            p = by_ref.get((key, ref))
            if not p or p.stale_vector or not archive.space(model):
                continue
            if p.attributes:
                proof = p.semantic_proof
                if (proof.get("model") != model or proof.get("image") != p.attributes
                        or not isinstance(data, bytes) or proof.get("digest") != hashlib.sha256(data).hexdigest()):
                    continue
                if not _current_at(p.stamp, when):
                    continue
            elif not _current_at(p.stamp, when):
                # A legacy vector may be used as a neighbour, never as proof
                # of an exact tag or a re-import of a more recently written file.
                continue
            yield p.id, archive.space(model), data


def recovered_reference(ctx, photos, picture):
    """Compare a selected, visible reference with that work's archived proofs.

    Only the selected photo may be opened. Do not search disk for a moved file,
    read a path from the archive or attach a tag to an unindexed picture.
    """
    if picture.stale_vector or photos.get(picture.id) is not picture:
        return None
    revision = ctx.db.version(*_ALBUM)
    with ctx.db.catalog_db() as c:
        row = c.execute("SELECT extrafanart_json FROM catalog_items WHERE id=? AND canonical_key=?",
                        (picture.iid, picture.key)).fetchone()
    album = set(still_refs(row[0])) if row else set()
    if picture.original not in album:
        return None
    sources = []
    with ctx.db.user_db() as c:
        for ref, model, blob, raw in c.execute(
            "SELECT e.still_ref,e.model,e.vector_blob,a.attrs_json FROM still_embeddings e "
            "LEFT JOIN still_attrs a USING(canonical_key,still_ref) WHERE e.canonical_key=?",
            (picture.key,),
        ):
            if ref in (picture.original, picture.vector_ref):
                return None  # even a native vector in another space takes priority
            if ref in album or not raw:
                continue
            try:
                attrs = json.loads(raw)
            except (TypeError, ValueError):
                continue
            entry = archive.recorded(picture.key, ref, model, blob, attrs)
            if entry:
                sources.append(entry)
    if not sources:
        return None
    # An incomplete album or a same-size sibling could hide a duplicate. Do
    # not widen the caller's scope or hash other files to resolve uncertainty.
    peers = [p for p in photos.values() if p.iid == picture.iid and p.key == picture.key]
    if (album != {p.original for p in peers}
            or any(p is not picture and p.stamp[3] == picture.stamp[3] for p in peers)
            or not all(p.current() for p in peers)):
        return None
    try:
        digest = _sha(picture.path, picture.stamp)
    except (OSError, ValueError):
        return None
    target = archive.Picture(picture.key, picture.original, digest)
    plan = archive.reconcile([target], sources, {})
    if ctx.db.version(*_ALBUM) != revision or not all(p.current() for p in peers):
        return None
    return plan.matches.get(target)
