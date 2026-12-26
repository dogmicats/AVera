"""Read-only reconciliation of old still IDs with the stills currently visible on that film."""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import urllib.parse
from functools import lru_cache

from server.ai.siglip_engine import DIM, LEGACY, LIGHT, MODEL, MODEL_256, np
from server.media.image_proxy import b64url_decode

_OLD_KEY = re.compile(r"([0-9]+)_([0-9a-f]{12})")
_RESOURCE = re.compile(r"(?:^|/)resources/[0-9a-f]{2}/([0-9a-f]{16})\.(?:webp|jpe?g|png|avif)$", re.I)
_TAGS = {"warm": "暖色调", "cool": "冷色调", "neon": "霓虹夜景", "dark": "暗调", "bright": "明亮", "vivid": "高饱和"}
_MAX_ALBUM_CACHE_BYTES = 192 * 1024**2


def picture_labels(data: dict) -> list[str]:
    tags = data.get("visual_tags")
    return [_TAGS[t] for t in tags if isinstance(t, str) and t in _TAGS] if isinstance(tags, list) else []


def picture_outfits(data: dict) -> list[str]:
    """Wardrobe also accepts strong title hints. They are not proof for a still search."""
    if "picture_outfits" in data:
        tags = data["picture_outfits"]
    elif "cues" in data:
        # Earlier mixed classifications did not record if the image corroborated the cue.
        return []
    else:
        tags = data.get("outfit_tags") or data.get("outfit_tags_json")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            return []
    return [t.strip() for t in tags if isinstance(t, str) and t.strip()] if isinstance(tags, list) else []


@lru_cache(maxsize=24576)
def _legacy_images(key: str, raw: str) -> tuple[str, frozenset[str]]:
    """Old _still_key(mid,url). Never fetch a derived address or return it to a client."""
    match = _OLD_KEY.fullmatch(key)
    if not match or not raw or len(raw) > 8192 or (
        hashlib.md5(f"{match[1]}:{raw}".encode("utf-8", errors="ignore")).hexdigest()[:12] != match[2]
    ):
        return "", frozenset()
    if m := re.fullmatch(r"/api/user/res/([0-9a-f]{16})(?:\?.*)?", raw):
        return "", frozenset((m[1],))
    try:
        if raw.startswith("/img?"):
            raw = b64url_decode(urllib.parse.parse_qs(raw.partition("?")[2], max_num_fields=32)["b"][0])
        if not raw.startswith(("https://", "http://")):
            return "", frozenset()
    except (ValueError, IndexError, KeyError, UnicodeError):
        return "", frozenset()
    # The resource store upgraded plain HTTP references before hashing.
    choices = {raw, "https://" + raw.partition("://")[2]}
    return raw, frozenset(hashlib.sha256(value.encode()).hexdigest()[:16] for value in choices)


def resolve(ref: str, attrs: str | dict | None, current) -> str:
    if not ref or not current:
        return ""
    if ref in current:
        return ref
    if not _OLD_KEY.fullmatch(ref):
        return ""
    try:
        data = json.loads(attrs) if isinstance(attrs, str) else attrs
        old = data.get("url") if isinstance(data, dict) else ""
        if not isinstance(old, str):
            return ""
        raw, hashes = _legacy_images(ref, old)
    except (TypeError, ValueError):
        return ""
    if raw and raw in current:
        return raw
    hits = {path for path in current if isinstance(path, str)
            and (match := _RESOURCE.search(path.replace("\\", "/"))) and match[1] in hashes}
    return hits.pop() if len(hits) == 1 else ""


def usable(data: dict, *, minimum=.42) -> bool:
    if not isinstance(data, dict) or data.get("dup_of") or data.get("is_placeholder") or data.get("placeholder"):
        return False
    try:
        return ("placeholder" not in (data.get("visual_tags") or [])
                and minimum <= float(data.get("clean_score", .7)) <= 1)
    except (TypeError, ValueError, OverflowError):
        return False


def _checked(ref, raw, current):
    try:
        attrs = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return ""
    return resolve(ref, attrs, current) if usable(attrs) else ""


def external_name(name: str) -> str:
    # The external provider sends full floats even if it calls itself SigLIP.
    return "external/" + name if name in {LIGHT, MODEL, MODEL_256, LEGACY, "legacy_vec", "avera-lite-v1"} else name


def family(model: str) -> str:
    # Only the pinned SigLIP 2 B/16 sibling grids share this projection.
    # Persist their distinct names. Never alias arbitrary external 768d vectors.
    return MODEL if model in (LEGACY, MODEL_256) else model


def decode(model: str, blob) -> list[float]:
    """Never infer the encoder from the byte length alone (e.g. 768 half vs. 384 full floats)."""
    if not isinstance(blob, (bytes, bytearray, memoryview)) or not blob:
        return []
    half = family(model) == MODEL
    if half and len(blob) != DIM * 2:
        return []
    if len(blob) % (2 if half else 4):
        return []
    if len(blob) > 65536:
        return []
    values = struct.unpack(f"<{DIM}e" if half else f"<{len(blob)//4}f", blob)
    if not all(math.isfinite(x) for x in values):
        return []
    return list(values)


def _scores(samples, queries):
    if np is None:
        norms = lambda v: max(math.sqrt(sum(x*x for x in v)), 1e-12)
        return [[sum(a*b for a, b in zip(v, q)) / norms(v) / norms(q) for q in queries] for v in samples]
    matrix = np.asarray(samples, dtype=np.float32)
    q = np.asarray(queries, dtype=np.float32)
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    q /= np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)
    return np.einsum("ij,kj->ik", matrix, q).tolist()


def _blocks(db, references: dict, model: str, dim: int):
    aliases = [MODEL, MODEL_256, LEGACY] if model == MODEL else [model]
    with db.user_db() as conn:
        rows = conn.execute(
            "SELECT v.canonical_key,v.still_ref,v.model,v.vector_blob,"
            "a.attrs_json "
            "FROM still_embeddings v LEFT JOIN still_attrs a USING(canonical_key,still_ref) "
            "WHERE v.model IN (SELECT value FROM json_each(?)) "
            "AND v.canonical_key IN (SELECT value FROM json_each(?))",
            (json.dumps(aliases), json.dumps(list(references))),
        )
        while chunk := rows.fetchmany(256):
            keys, vectors = [], []
            for ck, ref, name, blob, attrs in chunk:
                actual = _checked(ref, attrs, references.get(ck))
                if not actual or not isinstance(blob, (bytes, bytearray, memoryview)) or not blob:
                    continue
                if np is not None:
                    dtype = "<f2" if model == MODEL else "<f4"
                    if (model == MODEL and dim != DIM) or len(blob) != np.dtype(dtype).itemsize * dim:
                        continue
                    vector = np.frombuffer(blob, dtype=dtype)
                    if not np.isfinite(vector).all():
                        continue
                else:
                    vector = decode(name, blob)
                    if len(vector) != dim:
                        continue
                vectors.append(vector)
                keys.append((ck, actual))
            if vectors:
                yield keys, vectors


def scores(db, references: dict, model: str, queries: list, *, text=False):
    """A text match must satisfy all terms on one frame, in its original encoder space."""
    if not references or not model or not queries or not all(queries):
        return []
    model = family(model)
    dim = len(queries[0])
    if any(len(q) != dim for q in queries):
        return []
    matches = []
    for keys, vectors in _blocks(db, references, model, dim):
        matches.extend(zip(keys, _scores(vectors, queries)))

    if not matches:
        return []
    # After upgrading an old key the same picture can have both a migrated row
    # and a row under the live URL. Count it only once in the reference set.
    if model == MODEL:
        matches = list(dict(matches).items())
    thresholds = [-1.0] * len(queries)
    if text:
        thresholds = [.22] * len(queries)
        if model == MODEL:
            # Original self/nl_search dynamic threshold, within the authorized set only.
            for j in range(len(queries)):
                vals = [scores[j] for _, scores in matches]
                mu = sum(vals) / len(vals)
                sd = math.sqrt(sum((s - mu)**2 for s in vals) / len(vals))
                thresholds[j] = max(0.100, min(0.155, mu + 1.55 * sd))
    return [(min(values), key, ref) for (key, ref), values in matches
            if all(score >= minimum for score, minimum in zip(values, thresholds))]


def lookup(db, ck: str, current, selected: str):
    """A supplied still is never replaced by a different frame of the same movie."""
    if not current or not ck:
        return "", []
    best = None
    with db.user_db() as conn:
        for ref, model, blob, attrs in conn.execute(
            "SELECT v.still_ref,v.model,v.vector_blob,a.attrs_json FROM still_embeddings v "
            "LEFT JOIN still_attrs a USING(canonical_key,still_ref) WHERE v.canonical_key=? "
            "ORDER BY v.updated_at DESC", (ck,),
        ):
            actual = _checked(ref, attrs, current)
            if not actual or (selected and selected != actual):
                continue
            vec = decode(model, blob)
            if not vec:
                continue
            if model not in (LIGHT, "legacy_vec", "avera-lite-v1"):
                return family(model), vec
            if not best:
                best = (model, vec)
    return best or ("", [])


def _unit(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=-1, keepdims=True), 1e-12)


def _common_directions(sample):
    """Shrink dominant directions in this library, only for image-to-image recall.

    A generic warm interior can otherwise outrank uncommon details present on both
    frames. One sample per work prevents large albums from determining the metric.
    Text/image alignment and the stored vectors are unchanged.
    """
    if np is None or len(sample) < 128:
        return None
    x = _unit(np.asarray(sample, dtype=np.float32))
    mean = x.mean(axis=0)
    d = x - mean
    try:
        values, basis = np.linalg.eigh(np.einsum("ij,kj->ik", d, d))
    except np.linalg.LinAlgError:
        return None
    if values[-32] < 1e-6:
        return None
    variance = values[-32:]
    directions = np.einsum("ij,ik->jk", basis[:, -32:], d) / np.sqrt(variance[:, None])
    weight = 1.0 - 1.0 / np.sqrt(1.0 + variance * (3 * DIM / len(sample)))
    return mean, directions, weight


def _relative(matrix, transform):
    x = _unit(np.asarray(matrix, dtype=np.float32))
    if transform is None:
        return x
    mean, directions, weight = transform
    d = x - mean
    proj = np.einsum("ij,kj->ik", d, directions)
    return _unit(d - np.einsum("ij,jk->ik", proj * weight, directions))


def _album(db, refs, model, dim):
    """Cache packed vectors up to the limit. A larger library is streamed, never truncated."""
    sample = {}
    blocks = []
    size = 0
    for keys, rows in _blocks(db, refs, model, dim):
        if model == MODEL and np is not None:
            for (key, _), vector in zip(keys, rows):
                if len(sample) >= 384:
                    break
                sample.setdefault(key, vector)
        if blocks is None:
            if len(sample) >= 384 or model != MODEL:
                break
            continue
        size += len(rows) * dim * (2 if model == MODEL else 4)
        if size > _MAX_ALBUM_CACHE_BYTES or np is None:
            blocks = None
            if np is None:
                break
        else:
            blocks.append((keys, np.asarray(rows)))
    transform = _common_directions(list(sample.values())) if sample else None
    if blocks and transform is not None:
        for i, (keys, matrix) in enumerate(blocks):
            blocks[i] = (keys, _relative(matrix, transform).astype(np.float16))
    return blocks, transform


def similar(db, refs: dict, model: str, vector: list, *, cache=None):
    if not vector or not refs or not model:
        return []
    model = family(model)
    dim = len(vector)

    def load():
        return _album(db, refs, model, dim)

    if cache is not None:
        # The exact visible image set is part of the key, even for two accounts
        # with the same count. Changing permissions cannot reuse a wider result.
        scope = frozenset((ck, frozenset(images)) for ck, images in refs.items() if images)
        blocks, transform = cache.get_or_create(
            (model, dim, scope), load,
            version=db.version("still_attrs", "still_embeddings"), shared=True,
        )
    else:
        blocks, transform = load()
    scores_by_key = {}
    q = _relative([vector], transform)[0] if np is not None else None
    for keys, rows in blocks if blocks is not None else _blocks(db, refs, model, dim):
        if np is None:
            values = [v[0] for v in _scores(rows, [vector])]
        else:
            matrix = (np.asarray(rows, np.float32) if blocks is not None and transform is not None
                      else _relative(rows, transform))
            values = np.einsum("ij,j->i", matrix, q)
        for key, value in zip(keys, values):
            scores_by_key[key] = float(value)
    if not scores_by_key:
        return []
    # Small collections have too little evidence to fit a distribution.
    low = .23 if transform is not None else (.80 if model in (LIGHT, "legacy_vec") else .6)
    if transform is None and len(scores_by_key) > 96:
        values = list(scores_by_key.values())
        mean = sum(values) / len(values)
        sd = math.sqrt(sum((v - mean)**2 for v in values) / len(values))
        low = max(low, min(.965, mean + 1.5 * sd))
    return [(min(1.0, value), key, url) for (key, url), value in scores_by_key.items() if value >= low]


def coverage(db, allowed: set[str] | None = None) -> dict[str, int]:
    """Count matching current frames once, regardless of migrated or native ID. Never open a still."""
    from server.ingest.inventory import owned_condition
    from server.media.scene_art import still_refs

    condition, values = owned_condition(allowed) if allowed is not None else ("1", ())
    with db.catalog_db() as conn:
        refs = {ck: set(still_refs(raw)) for ck, raw in conn.execute(
            "SELECT canonical_key, extrafanart_json FROM catalog_items ci "
            f"WHERE extrafanart_json NOT IN ('', '[]') AND {condition}", values,
        )}
    refs = {ck: group for ck, group in refs.items() if group}
    linked, vectors, semantic = set(), set(), set()
    attrs = 0
    size = 0
    with db.user_db() as conn:
        for ck, ref, raw, model, n in conn.execute(
            "SELECT canonical_key,still_ref,attrs_json,model,length(vector_blob) "
            "FROM still_attrs LEFT JOIN still_embeddings USING(canonical_key,still_ref) "
            "WHERE canonical_key!='_dims' UNION ALL "
            "SELECT canonical_key,still_ref,NULL,model,length(vector_blob) FROM still_embeddings e "
            "WHERE NOT EXISTS (SELECT 1 FROM still_attrs a WHERE a.canonical_key=e.canonical_key "
            "AND a.still_ref=e.still_ref)"
        ):
            if ck not in refs or not (current := _checked(ref, raw, refs[ck])):
                continue
            key = (ck, current)
            linked.add(key)
            if raw:
                attrs += 1
            if not n or (family(model) == MODEL and n != DIM * 2):
                continue
            vectors.add(key)
            size += n
            if model not in (LIGHT, 'legacy_vec', 'avera-lite-v1'):
                semantic.add(key)
    return dict(catalog_items_with_stills=len(refs), indexed_movies=len({k for k, _ in linked}),
                indexed_stills=len(linked), linked_sem_stills=len(semantic),
                linked_vectors=len(vectors), linked_attrs=attrs, linked_bytes=size)
