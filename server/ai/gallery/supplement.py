"""Explicit, bounded first-picture analysis. Never re-encode an indexed work."""
from datetime import datetime, timezone
import hashlib
import json
import time

from server.ai import siglip_engine
from server.ai.gallery import library, tagger, similarity
from server.ai.gallery.terms import TERMS
from server.ai.vision import _extract_visual_features

MAX_WORKS = 16


def _analyze(ctx, user):
    engine, space = tagger._active_engine(ctx.vision)
    if engine is None or not space or tagger.np is None:
        return tagger._result(False, space, reason=tagger._NOT_READY)
    membership = library._scope(ctx, user), ctx.db.version(*library._MEMBERSHIP)
    photos = library.visible(ctx, user, membership=membership)
    with ctx.db.user_db() as conn:
        # Old keys, incompatible grids and unverified records still count as
        # existing work. Do not replace them with a second set of encodings.
        used = {k for k, in conn.execute(
            "SELECT canonical_key FROM still_embeddings UNION SELECT canonical_key FROM still_attrs "
            "UNION SELECT work FROM gallery_links WHERE owner=? AND data IS NOT NULL", (user.user_id,))}
    pending = {}
    for photo in photos.values():
        if photo.key not in used and not photo.indexed:
            pending.setdefault(photo.key, photo)
    # A page of broken files cannot prevent later eligible works from
    # ever getting a turn. The cursor carries no path or image content.
    choices = sorted(pending.values(), key=lambda p:p.id)
    owner, after = getattr(ctx.vision, "_first_picture_cursor", (None, ""))
    if owner == user.user_id and after:
        choices = [p for p in choices if p.id > after] + [p for p in choices if p.id <= after]
    selected = choices[:MAX_WORKS]
    if not selected:
        return tagger._result(True, space)
    rows = []
    seen = set()
    total = 0
    for photo in selected:
        if photo.stamp[3] > 8 << 20 or total + photo.stamp[3] > 48 << 20:
            continue
        dims = library._dimensions(photo.path, photo.stamp)
        if not dims:
            continue
        try:
            data = photo.read()
        except OSError:
            continue
        total += len(data)
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            continue
        _, clean, _, cues = _extract_visual_features(data)
        if clean < .42 or "placeholder" in cues:
            continue
        seen.add(digest)
        rows.append((photo, digest, dims, clean, data))
    if not rows:
        ctx.vision._first_picture_cursor = user.user_id, selected[-1].id
        return tagger._result(False, space, reason="这批剧照未通过尺寸或质量检查，未更新。"
                              + ("可继续下一批。" if len(choices)>len(selected) else ""))
    library.check_access(ctx, user, membership)
    vectors = []
    for start in range(0, len(rows), 4):
        part = rows[start:start+4]
        result = engine.encode_images_bytes([r[4] for r in part])
        if not result or len(result) != len(part) or tagger._active_engine(ctx.vision)[1] != space:
            return tagger._result(False, space, reason=tagger._NOT_READY)
        for vector in result:
            if vector is None:
                return tagger._result(False, space, reason=tagger._NOT_READY)
            blob = siglip_engine.pack_sem_vec(vector)
            if similarity._vector(space, blob) is None:
                return tagger._result(False, space, reason=tagger._NOT_READY)
            vectors.append(blob)
    scored = tagger.review_scores(ctx.db, engine, space, [similarity._vector(space, v) for v in vectors], photos)
    if not scored or len(scored) != len(rows) or tagger._active_engine(ctx.vision)[1] != space:
        return tagger._result(False, space, reason=tagger._NOT_READY)
    library.check_access(ctx, user, membership)
    now = datetime.now(timezone.utc).isoformat()
    changed = labeled = 0
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0",
                            (user.user_id,)).fetchone():
            return tagger._result(False, space, reason="请用管理员账号重新打开。")
        for (photo, digest, dims, clean, _), blob, terms in zip(rows, vectors, scored):
            if not photo.current() or conn.execute(
                    "SELECT 1 FROM still_attrs WHERE canonical_key=? UNION ALL "
                    "SELECT 1 FROM still_embeddings WHERE canonical_key=? LIMIT 1",
                    (photo.key, photo.key)).fetchone():
                continue
            people = sorted(t for t in terms if TERMS[t].person)
            attr = dict(w=dims[0], h=dims[1], clean_score=clean, content_sha256=digest,
                        semantic_proof=dict(image=digest, model=space, digest=hashlib.sha256(blob).hexdigest()),
                        gallery_v1=dict(method="verified_still", model=space, sha256=digest,
                                        labels=sorted(t for t in terms if not TERMS[t].person),
                                        subjects=[people] if people else [], subject_scope="frame",
                                        first_verified=int(time.time()), ver=tagger.TAGGER_VER,
                                        policy=tagger.POLICY))
            conn.execute("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,?)",
                         (photo.key, photo.original, json.dumps(attr), now))
            conn.execute("INSERT INTO still_embeddings(canonical_key,still_ref,model,vector_blob,updated_at)"
                         " VALUES(?,?,?,?,?)", (photo.key, photo.original, space, blob, now))
            changed += 1
            labeled += int(bool(terms))
    ctx.vision._first_picture_cursor = user.user_id, selected[-1].id
    if changed:
        ctx.vision._picture_observations = None
        ctx.vision._picture_neighbours = None
    return tagger._result(True, space, scanned=len(selected), tagged=changed, labeled=labeled,
                          skipped=len(selected)-changed, remaining=len(pending)-changed)


def first_pictures(ctx, user):
    with ctx.vision.gallery_review_slot() as granted:
        if not granted:
            return tagger._result(False, "", reason="已有一批正在核对或预热，请稍后再看。")
        return _analyze(ctx, user)
