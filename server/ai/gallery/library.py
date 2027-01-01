"""Permission-scoped gallery of local, managed stills.

No player, remote fetcher, frame extractor or image encoder runs here. The
database supplies candidate references. A local image is required as well.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import lru_cache
from datetime import datetime
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time

from fastapi import HTTPException

from server.ai import still_index
from server.ingest.inventory import owned_condition
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.scene_art import still_refs
from server.auth import parse_allowed_library_ids
from server.rbac import resolve_allowed_library_keys, library_keys_for_ids

from . import archive, generations, manifest
from .match import Hit, Observation
from .terms import ALL_PICTURES

ART_VERSION = 1
WALL = re.compile(r"^/api/v1/gallery/images/([1-9]\d{0,15})/([0-9a-f]{32})\?v=1$")
_MEMBERSHIP = ("catalog_items", "catalog_sources", "libraries", "personal_works")
_OBSERVATIONS = _MEMBERSHIP + ("gallery_links", "users", "still_attrs")
_ALBUM = _OBSERVATIONS + ("still_embeddings",)
_LOCK = threading.RLock()
_INODE_CHANGE_TIME = os.name == "posix"
_EXT = {".png", ".jpg", ".jpeg", ".webp", ".avif"}


# Retain no raw JSON LRU. A sequential scan larger than the LRU evicted its
# own hits on every pass while retaining both full JSON and decoded objects.
_PICTURE_FIELDS = ("gallery_v1", "semantic_proof", "content_sha256", "clean_score", "w", "h")


@lru_cache(maxsize=512)
def _album_refs(raw):
    # Only parse immutable source data here. Access and file checks stay live.
    return frozenset(still_refs(raw))


def _stamp(info):
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 32 * 1024 * 1024:
        raise OSError("invalid image")
    # Windows path stat reports creation time in st_ctime on some Python
    # versions while fstat reports the change time. Use the explicit birth time.
    generation = getattr(info, "st_birthtime_ns", 0) if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size, generation


def _picture(root, raw, clouds, folders):
    from server.load_metrics import mark
    mark(7)
    if not isinstance(raw, str) or "\0" in raw or len(raw) > 4096 or "://" in raw:
        return
    batch = folders if isinstance(folders, manifest.Batch) else None
    if batch:
        folders = batch.folders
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
            if batch:
                batch.directory(parent)  # Observe changes before probing either name.
            folders.add(parent)
        try:
            try:
                info = path.lstat()
            except FileNotFoundError as missing:
                if missing.errno != errno.ENOENT or path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                    raise
                path = path.with_suffix(".webp")
                info = path.lstat()
        except FileNotFoundError as missing:
            if batch and missing.errno == errno.ENOENT:
                batch.absent(raw, path.parent)
            return
        return path, _stamp(info)
    except (OSError, ValueError, RuntimeError):
        return


_cover_read = ContextVar("gallery_cover_read", default=None)


class CoverRead:
    """Lend one descriptor to two sequential checks, only on cache misses."""

    def __init__(self, path, stamp):
        self.path, self.stamp = path, stamp
        self.stream = None

    def run(self, check):
        token = _cover_read.set(self)
        try:
            return check(self.path, self.stamp)
        finally:
            _cover_read.reset(token)

    def close(self, _future):
        if self.stream is not None:
            self.stream.close()


def _open_still(path, stamp):
    read = _cover_read.get()
    if (read is None or read.path != path or read.stamp != stamp
            or not _INODE_CHANGE_TIME or stamp[4] <= 0):
        return path.open("rb")
    if read.stream is None:
        read.stream = path.open("rb")
    else:
        # A rename can leave the checked inode alive on the old descriptor.
        if _stamp(path.lstat()) != stamp:
            raise OSError("changed since header")
        read.stream.seek(0)
    return nullcontext(read.stream)


@lru_cache(maxsize=65536)
def _sha(p, stamp):
    from server.load_metrics import mark
    mark(8)
    with _open_still(p, stamp) as source:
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
    location: Path | str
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

    @property
    def path(self):
        # Materialize validated native paths when the picture is actually used.
        return Path(self.location) if isinstance(self.location, str) else self.location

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


def count_review(data, indexed_at):
    """Compact proof for counting only. Older and ambiguous records use exact bytes."""
    proof = data["gallery_v1"]
    if (not _INODE_CHANGE_TIME or proof.get("method") != "verified_still"
            or proof.get("ver") not in (2, 3) or type(proof.get("first_verified")) is not int
            or not isinstance(proof.get("model"), str)
            or proof.get("sha256") != data.get("content_sha256")):
        return None
    return proof["ver"], proof["model"], proof["first_verified"], indexed_at


class StillChecks:
    """Recheck managed local bytes independently of the lifetime of a DB snapshot."""

    def __init__(self, db):
        self.db = db
        self.hints = None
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

    def receipt_hint(self, proof):
        """Ranking only. Winners must pass valid() with a live managed location."""
        from .verified import contains
        ref, digest = proof
        if not self.root or ref in self.locations or not re.fullmatch("[0-9a-f]{64}", digest):
            return False
        if self.hints is None:
            self.hints = manifest.Batch(manifest.locations(self.db, self.root), self.clouds)
        location = self.hints.hint(ref, summary=True)
        return bool(location and contains(self.db, location, digest))

    def current_review(self, proof, review, *, summary=False):
        # A review may count a term, never approve a result, cover or image.
        ref, digest = proof
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return False
        location = None
        if self.root and summary and ref not in self.locations:
            if self.hints is None:
                self.hints = manifest.Batch(manifest.locations(self.db, self.root), self.clouds)
            location = self.hints.hint(ref, summary=True)
        # Never put a summary hint in the live-location cache used by valid().
        location = location or self.locate(ref)
        if not location or ref != str(location[0]):
            return False
        version, model, first, indexed_at = review
        return _indexed_proof({"_index_time": indexed_at, "content_sha256": digest},
                              {"ver": version, "model": model, "first_verified": first,
                               "sha256": digest}, location[1])

    def valid(self, proof):
        if proof is None:
            return True
        ref, digest = proof
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return False
        location = self.locate(ref)
        try:
            from .verified import contains
            return bool(location) and (contains(self.db, location, digest) or _sha(*location) == digest)
        except OSError:
            return False


def _evidence(data, path, stamp, *, direct, reviewed=False):
    # Older cues can combine film metadata and pixel colour. They do not
    # establish an outfit, a setting, a person, an identity or a camera motion.
    labels, subjects = [ALL_PICTURES], []
    proof = data.get("gallery_v1")
    pending = ""
    observed = 0
    stale = False
    if (isinstance(proof, dict) and proof.get("method") == "verified_still"
            and isinstance(proof.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", proof["sha256"])):
        if direct and (reviewed or _indexed_proof(data, proof, stamp)):
            # The successful proof already established that mtime predates
            # first_verified and therefore the index timestamp.
            reviewed = True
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
            (reviewed or _current_at(stamp, data.get("_index_time")))):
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
        with _open_still(path, stamp) as f:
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


@dataclass
class _AlbumInputs:
    """Skip attribute decoding on an unrelated catalogue revision only.

    Re-run the actual owner-scoped query whenever any input to its projection
    may have changed. Linked supplements also depend on *other* works' legacy
    IDs, so they never use this shortcut.
    """
    dependencies: tuple
    previous: tuple | None = None
    current: tuple | None = None
    same_catalog: bool = False
    prior_works: dict = field(default_factory=dict)
    works: dict = field(default_factory=dict)
    reused: set = field(default_factory=set)
    indexed: set = field(default_factory=set)

    # On expiry, re-read the actual authorized catalogue and compare source
    # transaction tokens even for writes outside the process. A missing token,
    # lost watch, or a changed directory falls through to the live resolver.
    tokens: dict = field(default_factory=dict)
    prior_tokens: dict = field(default_factory=dict)
    recheck: object = None
    restore: object = None

    def unchanged(self, db, uid, albums):
        if db.execute("SELECT 1 FROM personal.gallery_links WHERE owner=? LIMIT 1", (uid,)).fetchone():
            return False
        # Successful scans update libraries even when no files changed. The
        # outer key and access checks still observe every write. For reuse
        # inside this owner snapshot compare every input to library_keys_for_ids
        # and get_cloud_mount_scope, without retaining the configuration.
        boundary = hashlib.sha256()
        for row in db.execute("SELECT id,library_key,name,provider,root_path,config_json "
                              "FROM main.libraries ORDER BY id"):
            boundary.update(repr(tuple(row)).encode())
        versions, revision = self.dependencies
        stamps = (boundary.digest(), *versions)
        if albums is None:
            if self.same_catalog and self.previous and self.previous[0] == (stamps, revision):
                self.current = self.previous
                return True
            return False
        digest = hashlib.sha256()
        for key, value in albums.items():
            entry = repr((key, value)).encode()
            digest.update(entry)
            self.works[key] = hashlib.sha256(entry).digest()
        self.current = (stamps, revision), digest.digest()
        if self.current == self.previous and not self.recheck:
            return True
        self.tokens = generations.read(db, albums)
        # Only plain indexed albums have independent per-work inputs. Likes
        # can introduce otherwise absent photos and affect their global order.
        if (len({v[0] for v in albums.values()}) != len(albums)
                or db.execute("SELECT 1 FROM personal.still_likes WHERE user_id=? LIMIT 1", (uid,)).fetchone()):
            self.works.clear()
        elif self.recheck and self.previous:
            old, last_event = self.previous[0]
            if (revision == last_event and old[0] == stamps[0] and old[2:] == stamps[2:]
                    and self.tokens and self.prior_tokens):
                candidates = {k for k, value in self.works.items()
                              if self.prior_works.get(k) == value and self.tokens.get(k)
                              and self.tokens[k] == self.prior_tokens.get(k)}
                self.reused = self.recheck(candidates)
        elif self.previous and self.current[0] == self.previous[0]:
            self.reused = {k for k, value in self.works.items() if self.prior_works.get(k) == value}
        return False


def _candidate_guard(root):
    """Reject only impossible spellings. The live resolver still owns all access checks."""
    prefix = os.path.normcase(str(root)).rstrip(os.sep) + os.sep
    parent = os.sep + ".." + os.sep
    dot, doubled = os.sep + "." + os.sep, os.sep * 2

    def possible(raw):
        if not isinstance(raw, str) or len(raw) > 4096 or "\0" in raw or "://" in raw:
            return False
        local = raw if os.name == "posix" else os.path.normcase(raw)
        # pathlib collapses repeated separators and "." components, so leave
        # non-canonical forms to the authoritative resolver.
        return parent not in local and (local.startswith(prefix) or dot in local or doubled in local)

    return possible


def _rows(ctx, scope, iid=None, *, inputs=None, image_only=False):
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
    with ctx.db.catalog_for_user(uid, item_ids=(iid,) if iid is not None else None) as db:
        db.execute("BEGIN")
        if inputs and inputs.same_catalog and inputs.unchanged(db, uid, None):
            return
        # The image endpoint serves bytes only. The likes overlay also
        # requests one work, but still needs its full, scoped solo credit.
        male_names = set()
        if not image_only:
            male_names = {str(name).strip() for name, gender in db.execute(
                "SELECT canonical_name,gender FROM actors")
                if str(gender or "").strip().lower() in ("male", "m", "\u7537")}
        credits = "NULL" if image_only else "ci.actors_json"
        cur = db.execute("SELECT ci.id,ci.canonical_key,ci.title,ci.number,ci.extrafanart_json,"
                         + credits + " FROM catalog_items ci WHERE " + " AND ".join(where), args)
        albums = {key: (mid, title, number, photos, "" if image_only else _solo_actor(actors, male_names))
                  for mid, key, title, number, photos, actors in cur}
        if iid is not None and not albums:
            return
        if inputs is not None and inputs.unchanged(db, uid, albums):
            return

        if inputs and inputs.restore and inputs.works:
            inputs.restore(db, albums)

        def refs(key):
            # The cursor groups each work contiguously. The bounded parser
            # cache is sufficient even when a later overlay revisits a work.
            return _album_refs(albums[key][3])

        pending = defaultdict(dict)
        reused = inputs.reused if inputs else set()
        possible = _candidate_guard(ctx.settings.assets_dir.absolute())
        ignored = set()
        for key, ref, raw, when in db.execute(
                "SELECT canonical_key,still_ref,attrs_json,updated_at FROM personal.still_attrs "
                "WHERE canonical_key IN (SELECT value FROM json_each(?)) ORDER BY canonical_key,still_ref",
                (json.dumps([k for k in albums if k not in reused]),)):
            try:
                # Resolve direct references and reject obsolete paths before
                # decoding model metadata. Only historical aliases need JSON.
                original = still_index.resolve(ref, raw if isinstance(raw, str) else json.loads(raw), refs(key))
                if not original:
                    continue
                # A usable but unavailable index entry still suppresses the
                # unindexed fallback, including its original three-slot limit.
                # Once that work has an index entry, decoding further impossible
                # references cannot change its eligible images, aliases or order.
                local = possible(original)
                if not local and key in pending:
                    continue
                data = json.loads(raw)
                if not isinstance(data, dict):
                    continue
                if not still_index.usable(data):
                    ignored.add((key, original))
                    continue
                if not local:
                    pending[key][original] = (ref, {})
                    continue
                previous = pending[key].get(original)
                if previous is None or ref == original:
                    # Keep only fields consumed by the gallery. Never import an
                    # owner-specific overlay or retain unbounded model diagnostics.
                    packed = {k: data[k] for k in _PICTURE_FIELDS if k in data}
                    packed["_index_time"] = when
                    packed["_source"] = hashlib.sha256(raw.encode() if isinstance(raw, str) else raw).digest()
                    pending[key][original] = (ref, packed)
            except (TypeError, ValueError):
                continue
        # Reversible, owner-scoped overlay. Never resurrect an absent album member.
        indexed = bool(pending or reused)
        if inputs:
            inputs.indexed = pending.keys() | reused
            inputs.works = {k: v for k, v in inputs.works.items() if k in inputs.indexed}
        legacy_owners = None
        links = db.execute(
            "SELECT l.item,l.work,l.ref,l.stamp,l.evidence,l.digest,l.model,l.source "
            "FROM personal.gallery_links l JOIN personal.gallery_runs r ON r.owner=l.owner "
            "JOIN personal.users u ON u.id=l.owner AND u.role='admin' AND u.is_disabled=0 AND u.can_use_ai=1 "
            "WHERE l.owner=? AND l.data IS NOT NULL AND r.mode!='off'"
            + (" AND l.item=?" if iid is not None else ""),
            (uid, iid) if iid is not None else (uid,))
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
                        # Restrict the ID *before* grouping, not the owners.
                        # A second work with the same legacy ID still disqualifies it.
                        target = (" AND legacy_metadata_id=(SELECT legacy_metadata_id FROM main.catalog_items "
                                  "WHERE id=?)" if iid is not None else "")
                        legacy_owners = dict(db.execute(
                            "SELECT legacy_metadata_id,min(id) FROM main.catalog_items "
                            "WHERE legacy_metadata_id>0" + target + " GROUP BY legacy_metadata_id HAVING count(*)=1",
                            (iid,) if iid is not None else ()))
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
                "SELECT canonical_key,url FROM personal.still_likes WHERE user_id=?"
                + (" AND canonical_key=?" if iid is not None else ""),
                (uid, next(iter(albums))) if iid is not None else (uid,)):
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
            for key in sorted(albums.keys() - pending.keys() - reused):
                for url in sorted(refs(key)):
                    if ((key, url) not in ignored and isinstance(url, str) and "://" not in url
                            and (url.startswith("/") if os.name == "posix" else Path(url).is_absolute())):
                        pending[key][url] = (url, {"_sample": True})
                        if len(pending[key]) == 3:
                            break
    # All selected values are now detached. Release the SQLite snapshot
    # before any path validation, digest reads or per-image processing.
    for key in tuple(pending):
        entries = pending.pop(key)
        mid, title, number, _, solo_actor = albums.pop(key)
        for raw, (ref, info) in entries.items():
            if (key, raw) not in ignored:
                yield mid, key, title, number, raw, ref, info, solo_actor


def _revalidate(batch, photos, candidates):
    """Check the entire generation chain once per managed directory.

    Reusing an observation never grants file access. The header and selected
    digest, live owner and concrete picture are still checked when served.
    """
    if not candidates or batch.cache.changes.fd < 0 or batch.cache.changes.album is None:
        return set()
    checked = {}
    for photo in photos.values():
        if photo.key not in candidates:
            continue
        directory = os.path.dirname(photo.original)
        if directory not in checked:
            parent = photo.path.parent
            checked[directory] = (batch.directory(parent)
                                  if parent in batch.cache.changes.bound and
                                  not batch._cloud(str(parent)) else None)
        valid = checked[directory]
        if not valid or not valid[1] or not batch.matches(photo, valid[0]):
            candidates.discard(photo.key)
    return candidates


def _load(ctx, scope, iid=None, *, image_only=False):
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
    batch = manifest.Batch(manifest.locations(ctx.db, root), clouds, album=True) if iid is None else None
    inputs = None
    if batch:
        # Dependencies of both owner-scoped views in personal_catalog.install.
        # Only a restricted reader's predicate joins catalog_sources. Library
        # boundaries and linked supplements are checked in the live transaction.
        tables = ("catalog_items", "personal_works", "actors", "personal_cast", "users")
        if scope[1] is not None:
            tables += ("catalog_sources",)
        projection = ctx.db.version(*tables)
        inputs = _AlbumInputs((ctx.db.version("still_attrs", "gallery_links", "still_likes"),
                               batch.cache.changes.album_revision))
        if (prior_signatures and previous[0][0] == scope and saved_signatures[3] is batch.cache.changes):
            inputs.previous = saved_signatures[2]
            inputs.prior_works = saved_signatures[4]
            inputs.prior_tokens = saved_signatures[6]
            if (time.monotonic() >= previous[1] or
                    (len(inputs.prior_works) >= 128 and inputs.previous and
                     inputs.previous[0][0][1] != inputs.dependencies[0][0])):
                inputs.recheck = lambda keys: _revalidate(batch, old_photos, keys)
            else:
                inputs.same_catalog = projection == saved_signatures[5]
        elif previous is None and sys.platform == 'linux':
            from . import frames
            inputs.restore = lambda db, albums: frames.restore(
                db, inputs, albums, batch, scope[0], photos, signatures)
    folders, seen, photos, represented = batch or set(), set(), {}, set()
    possible = _candidate_guard(root)
    rows = _rows(ctx, scope, iid, inputs=inputs, image_only=image_only)
    for mid, key, title, number, raw, ref, attr, solo_actor in _paced(ctx.vision, rows):
        if (attr.get("_sample") and mid in represented) or not possible(raw):
            continue
        location = batch.hint(raw) if batch else None
        if location is manifest.MISSING:
            inputs.works.pop(key, None)
            continue
        # Ambiguous evidence and overlays can require opening an image here.
        # Only the live resolver may authorize such a read.
        reviewed = False
        if location:
            proof = attr.get("gallery_v1")
            if "_overlay" in attr:
                location = None
            elif isinstance(proof, dict) and proof.get("method") == "verified_still":
                reviewed = bool(proof.get("sha256") and ref == raw == str(location[0])
                                and _indexed_proof(attr, proof, location[1]))
                if not reviewed:
                    location = None
                    inputs.works.pop(key, None)
        if not location:
            location = _picture(root, raw, clouds, folders)
            if batch:
                batch.record(raw, location)
        if not location or (mid, location) in seen:
            if inputs:
                inputs.works.pop(key, None)
            continue
        path, stamp = location
        if inputs and key in inputs.works:
            directory = batch.by_name.get(os.path.dirname(raw)) or batch.directory(path.parent)
            proof = attr.get("gallery_v1")
            if (not reviewed and isinstance(proof, dict) and proof.get("method") == "verified_still"
                    and proof.get("sha256") and ref == raw == str(path)):
                reviewed = _indexed_proof(attr, proof, stamp)
            if (not directory or not directory[1] or
                    (isinstance(proof, dict) and proof.get("method") == "verified_still" and not reviewed)):
                inputs.works.pop(key, None)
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
        # PID already binds owner, key, original and file generation. Do not
        # retain the full parsed JSON tree for every picture across requests.
        evidence = (attr["_source"], attr["_index_time"]) if "_source" in attr and "_overlay" not in attr else attr
        stored_path = raw if os.name == "posix" and str(path) == raw else path
        signature = (mid, title, number, ref, evidence, solo_actor, stored_path, supplement)
        if prior_signatures.get(pid) == signature and pid in old_photos:
            photos[pid] = old_photos[pid]
            signatures[pid] = signature
            seen.add((mid, location))
            represented.add(mid)
            continue
        try:
            # Never open every image to count a shelf. Use indexed geometry
            # when current and validate headers only when serving a real picture.
            flags, observed, pending, stale = _evidence(
                attr, path, stamp, direct=ref == raw == str(path), reviewed=reviewed)
            quality = float(attr.get("clean_score", .65))
        except (ValueError, OSError, TypeError, ArithmeticError):
            if inputs:
                inputs.works.pop(key, None)
            continue
        photos[pid] = Photo(pid, mid, key, str(title or ""), str(number or key), raw, stored_path, stamp,
                            flags, quality, str(attr.get("content_sha256") or ""), ref,
                            attr.get("semantic_proof") if isinstance(attr.get("semantic_proof"), dict) else {},
                            observed, solo_actor, pending,
                            attr["gallery_v1"]["sha256"] if observed > 0 else "", "_index_time" in attr or bool(supplement), stale, supplement)
        signatures[pid] = signature
        seen.add((mid, location))
        represented.add(mid)
    if iid is None:
        from server.load_metrics import album_cause
        album_cause(_rebuild_reason(previous, prior_signatures, inputs, scope))
        if inputs.previous is not None and inputs.current == inputs.previous and not inputs.recheck:
            ctx.vision._picture_signatures = (*saved_signatures[:5], projection, inputs.prior_tokens)
            return old_photos
        if inputs.reused:
            # Every reused key is still present in this reader's live album.
            # Re-register its original and alias event keys before publication.
            for pid, photo in old_photos.items():
                if photo.key in inputs.reused:
                    batch.remember(photo.original)
                    photos[pid] = photo
                    signatures[pid] = prior_signatures[pid]
            # Indexed works precede missing-work representatives. Stable
            # sorting also retains per-work direct/legacy reference order.
            photos = dict(sorted(photos.items(), key=lambda item: (
                item[1].key not in inputs.indexed, item[1].key)))
        batch.save()
        # Reuse derived indexes only if every authorized object AND order survived.
        if (old_photos and len(photos) == len(old_photos)
                and all(a is b for a, b in zip(photos.values(), old_photos.values()))):
            photos = old_photos
        ctx.vision._picture_signatures = (photos, signatures, inputs.current, batch.cache.changes,
                                          inputs.works, projection, inputs.tokens)
        if sys.platform == "linux" and len(photos) >= 128 and photos is not old_photos:
            ctx.vision._pending_frames = id(photos)
    return photos


def _rebuild_reason(previous, prior_signatures, inputs, scope):
    """Distinguish cache misses without exporting any identity or image path."""
    if previous is None:
        return 1
    if previous[0][0] != scope:
        return 2
    if not prior_signatures:
        return 4
    if time.monotonic() >= previous[1]:
        return 8
    if inputs.current is None or inputs.previous is None:
        return 16
    if inputs.same_catalog and inputs.current is inputs.previous:
        return 4096  # Projection skipped. 2048 means re-read, then proven identical.
    (before, old_stamp), old_digest = inputs.previous
    (after, stamp), digest = inputs.current
    flags = sum(32 << pos for pos, (a, b) in enumerate(zip(before, after)) if a != b)
    return flags | (512 if old_stamp != stamp else 0) | (1024 if old_digest != digest else 0) or 2048


def check_access(ctx, user, original):
    if original != (_scope(ctx, user), ctx.db.version(*_MEMBERSHIP)):
        raise HTTPException(409, "可见画面有变化，请刷新画廊。")


def _album_key(ctx, scope):
    cache = manifest.locations(ctx.db, ctx.settings.assets_dir.absolute())
    return scope, ctx.db.version(*_OBSERVATIONS), cache.changes.album_revision


def _foreground(vision):
    publishing = getattr(vision, "_publishing_frames", None)
    if publishing:
        publishing.set()
    warm = getattr(vision, "_gallery_prewarming", None)
    if warm and warm[0] is not threading.current_thread():
        warm[1].set()


def _paced(vision, rows):
    # Only the startup thread yields the GIL, and only after the DB snapshot
    # has closed. A foreground request wakes it before waiting for the build.
    warm = getattr(vision, "_gallery_prewarming", None)
    if not warm or warm[0] is not threading.current_thread() or warm[1].is_set():
        return rows

    def chunks():
        remaining = iter(rows)
        for i, row in enumerate(remaining, 1):
            yield row
            if i % 128 == 0 and warm[1].wait(.0002):
                yield from remaining
                return
    return chunks()


def _builder(vision):
    # Serialize writers to this context's one observation slot only. Never
    # keep the publication lock across a catalogue scan or filesystem I/O.
    with _LOCK:
        gate = getattr(vision, "_gallery_build_gate", None)
        if gate is None:
            gate = vision._gallery_build_gate = threading.RLock()
        return gate


def prewarm(ctx, owner):
    """Best effort: a foreground gallery request always owns the initial build."""
    if owner is None:
        return False
    _allowed(owner)
    gate = _builder(ctx.vision)
    if not gate.acquire(blocking=False):
        return False
    gallery = None
    try:
        if (getattr(ctx.vision, "_gallery_requested", False)
                or getattr(ctx.vision, "_picture_observations", None)):
            return False
        _scope(ctx, owner)
        with ctx.db.user_db() as db:
            enough = db.execute("SELECT count(*) FROM (SELECT 1 FROM still_attrs LIMIT 101)").fetchone()[0] > 100
        # Windows can round sub-millisecond event waits up to a full tick.
        if enough and sys.platform == "linux":
            ctx.vision._gallery_prewarming = (threading.current_thread(), threading.Event())
        if getattr(ctx.vision, "_gallery_requested", False):
            return False
        if enough:
            from .explorer import Gallery
            gallery = Gallery(ctx, owner, incognito=False)
        else:
            visible(ctx, owner)
    finally:
        # Do not hold the album writer gate across header or digest reads.
        gate.release()
        if gallery is None:
            ctx.vision._gallery_prewarming = None
    if gallery is not None:
        try:
            warm = getattr(ctx.vision, "_gallery_prewarming", None)
            if warm and not warm[1].is_set():
                gallery.warm_featured(warm[1])
        finally:
            ctx.vision._gallery_prewarming = None
    return True


def visible(ctx, user, *, membership=None):
    """Use an exact snapshot per user. Concurrent indexing invalidates the *next*
    read but cannot revoke an unrelated authorized page halfway through loading.
    """
    ctx.vision._gallery_requested = True
    _foreground(ctx.vision)
    scope, version = membership or (_scope(ctx, user), ctx.db.version(*_MEMBERSHIP))
    key = _album_key(ctx, scope)
    index = getattr(ctx.vision, "_picture_observations", None)
    if not index or index[0] != key or time.monotonic() >= index[1]:
        with _builder(ctx.vision):
            # A waiter may have observed an earlier DB or filesystem revision.
            # Never publish work under the stale key captured before waiting.
            key = _album_key(ctx, scope)
            index = getattr(ctx.vision, "_picture_observations", None)
            if not index or index[0] != key or time.monotonic() >= index[1]:
                photos = _load(ctx, scope)
                check_access(ctx, user, (scope, version))
                index = (key, time.monotonic()+1800, photos)
                with _LOCK:
                    ctx.vision._picture_observations = index
    # Likes can introduce an unindexed picture into an otherwise indexed album.
    # Refresh just those works instead of invalidating the entire observation cache.
    like_key = (key, ctx.db.version("still_likes"), id(index[2]))
    overlay = getattr(ctx.vision, "_picture_likes_overlay", None)
    if not overlay or overlay[0] != like_key:
        with _builder(ctx.vision):
            overlay = getattr(ctx.vision, "_picture_likes_overlay", None)
            if not overlay or overlay[0] != like_key:
                with ctx.db.user_db() as conn:
                    likes = {(k, u) for k, u in conn.execute(
                        "SELECT canonical_key,url FROM still_likes WHERE user_id=?", (user.user_id,))}
                missing = likes
                if missing:
                    for p in index[2].values():
                        missing.discard((p.key, p.original))
                        if not missing:
                            break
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
                        manifest.include(ctx.db, extra.values())
                        photos = {**photos, **extra}
                        with _LOCK:
                            if ctx.vision._picture_observations is index:
                                index = (*index[:2], photos)
                                ctx.vision._picture_observations = index
                                like_key = (key, like_key[1], id(photos))
                overlay = (like_key, photos)
                ctx.vision._picture_likes_overlay = overlay
    return overlay[1]


def invalidate_cache(ctx):
    """Discard the current snapshot after an explicit change."""
    _foreground(ctx.vision)
    with _builder(ctx.vision), _LOCK:
        ctx.vision._picture_observations = None


def confirm(ctx, photos, p, *, pending=None):
    """Verify bytes before a cover, search hit or reference leaves the server."""
    if not p.pending_digest:
        return True
    digest = pending.result() if pending is not None else _sha(p.path, p.stamp)
    if pending is not None and _stamp(p.path.lstat()) != p.stamp:
        raise OSError("changed while queued")
    if digest == p.pending_digest:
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
    key = _album_key(ctx, membership[0])
    p = index[2].get(pid) if index and index[0] == key and time.monotonic() < index[1] else None
    if not p or p.iid != iid:
        p = _load(ctx, membership[0], iid, image_only=True).get(pid)
    check_access(ctx, user, membership)
    if p and not p.current():
        manifest.discard(ctx.db, p.original)
        p = None
    if not p:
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
