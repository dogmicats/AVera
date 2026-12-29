"""Scoped retrieval over the catalog, original chapters and verified stills.

Amane's Stage 0 and chapter/visual evidence rules, adapted for canonical_key
and the existing AVera snapshots. No media access or prompt expansion on the
ordinary search path.
"""
from __future__ import annotations

import json
import re
import threading
from collections import defaultdict

from server.ai import still_index
from server.ai.chapter_scope import CHOICE_TABLES, chapter_ids, probe_batch
from server.ai.intent import Planner, build_index
from server.ai.natural_query import _COMPILATION_KEYWORDS
from server.ai.palette import classify_palette_mood
from server.cache import TTLCache
from server.db.text_norm import norm_query
from server.domains import file_facts
from server.domains.query_builder import _age_at_release
from server.domains.keyword import spellings
from server.media.scene_art import still_refs
from server.providers.base import compute_marks


def _decode(blob, default):
    try:
        result = json.loads(blob or "")
        if isinstance(result, type(default)):
            return result
    except (ValueError, TypeError):
        pass
    return default


def _positive(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError, OverflowError):
        return 0


def _fits_person(row, snapshot, cast, wanted, cons):
    # Attributes of a co-star cannot stand in for a named performer.
    for aid in cast.intersection(wanted) if wanted else cast:
        info = snapshot["actor_by_id"].get(aid)
        if not info or str(info["gender"]).lower() == "male":
            continue
        if "age_min" in cons or "age_max" in cons:
            age = _age_at_release(row["release_date"] or "", info["birthday"] or "")
            if not cons.get("age_min", 18) <= age <= cons.get("age_max", 90):
                continue
        data = info.get("_phys")
        if data is None:
            data = info.setdefault("_phys", _decode(info.get("bio_json"), {}))
        if "height_min" in cons or "height_max" in cons:
            height = _positive(str(data.get("height") or "").lower().split("cm")[0].strip())
            if not cons.get("height_min", 120) <= height <= cons.get("height_max", 240):
                continue
        if "cup_min" in cons or "cup_max" in cons:
            cup = str(data.get("cup") or "").upper()
            if len(cup) != 1 or not cons.get("cup_min", "A") <= cup <= cons.get("cup_max", "Z"):
                continue
        return True
    return False


def eligible(db, index, snapshot, spec, user_id):
    """Exact actor groups, exclusions, account state and per-file requirements first."""
    cons, exc = spec["constraints"], spec["exclude"]
    excluded = set(exc.get("actor_ids", ()))
    groups = spec.get("actor_groups") or [[ao["id"]] for ao in spec["actor_objs"]]
    wanted = set().union(*groups)
    terms = tuple(norm_query(t) for t in exc.get("tags", ()) if t)
    compilation = tuple(norm_query(t) for t in _COMPILATION_KEYWORDS) + ("best", "総集編")
    marks = set(cons.get("marks", []))
    sub = "confirmed_absent" if cons.get("has_subtitle") is False else ""
    if cons.get("has_zh_subtitle") is False:
        sub = "zh_absent"
    need_person = any(k.startswith(("age_", "height_", "cup_")) for k in cons)
    watched, fav = set(), set()
    with db.user_db() as conn:
        if cons.get("unwatched") or cons.get("watched"):
            watched = {r[0] for r in conn.execute("SELECT canonical_key FROM history WHERE user_id=?", (user_id,))}
        if cons.get("favorite"):
            fav = {r[0] for r in conn.execute("SELECT canonical_key FROM favorites WHERE user_id=?", (user_id,))}
    code = re.sub(r"[-_ ]", "", spec["code_query"]).upper()
    out = {}
    for ck, r in index.works.items():
        iid = r["id"]
        if code and code != re.sub(r"[-_ ]", "", r["number"] or ck).upper():
            continue
        cast = index.cast[iid]
        if excluded.intersection(cast) or any(cast.isdisjoint(g) for g in groups):
            continue
        if cons.get("favorite") and ck not in fav:
            continue
        if (cons.get("unwatched") and ck in watched) or (cons.get("watched") and ck not in watched):
            continue
        if "year_min" in cons or "year_max" in cons:
            yr = _positive((r["release_date"] or "")[:4])
            if not cons.get("year_min", 1800) <= yr <= cons.get("year_max", 9999):
                continue
        if r["_score"] < cons.get("score_min", 0):
            continue
        src = snapshot["src_info"].get(iid) or {}
        if cons.get("available") and not src.get("online"):
            continue
        if (marks or sub) and not file_facts.choose(src, {}, "", marks=marks, sub=sub,
                                                   online=bool(cons.get("available"))):
            continue
        if exc["uncensored"] and (src.get("mosaics") or set()).intersection({"UNCENSORED", "LEAKED", "CRACKED"}):
            continue
        if terms or exc["compilations"] or exc["uncensored"]:
            hay = norm_query(" ".join([r["title"] or "", r["original_title"] or "", r["series"] or "", *r["_tags"]]))
            if exc["compilations"] and any(w in hay for w in compilation):
                continue
            if exc["uncensored"] and any(w in hay for w in ("无码", "破解", "流出")):
                continue
            if any(w in hay for w in terms):
                continue
        if "runtime_min" in cons or "runtime_max" in cons:
            runtime = int(r["runtime_sec"] or src.get("max_duration") or 0)
            if not cons.get("runtime_min", 0) * 60 <= runtime <= cons.get("runtime_max", 10000) * 60 or not runtime:
                continue
        if cons.get("single_cast") and len(cast) - r["_male"] != 1:
            continue
        if cons.get("multi_cast") and len(cast) - r["_male"] < 2:
            continue
        if need_person and not _fits_person(r, snapshot, cast, wanted, cons):
            continue
        out[ck] = r
    return out


_NEG = re.compile(r"(?:并未|没有|没能|不曾|没在|不是|从未|没去|没见|并非|拒绝|毫无|不再)[^，。,.！？、；\n]{0,5}$")


def evidence(text, clauses, ordered=False, anti=()):
    text = norm_query(text)
    if not text or any(t in text for t in anti):
        return ()
    hits = []
    start = 0
    for g in clauses:
        choices = []
        for word in g.terms:
            pos = text.find(word, start)
            while pos >= 0 and _NEG.search(text[max(0, pos - 12):pos]):
                pos = text.find(word, pos + 1)
            if pos >= 0:
                choices.append((pos, word))
        if choices:
            pos, word = min(choices)
            hits.append((g.label, word))
            if ordered:
                start = pos + len(word)
    return tuple(hits)


def _blobs(conn, allowed, visual):
    """One current chapter version per title. Narrow lookups need no global pass."""
    cols = "canonical_key, still_ref, attrs_json" if visual else "canonical_key, summary, chapters_json"
    sql = ("SELECT " + cols + (" FROM still_attrs WHERE canonical_key!='_dims'" if visual else
                              " FROM media_chapters WHERE status='ok'"))
    args = ()
    if len(allowed) < 2000:
        sql += " AND canonical_key IN (SELECT value FROM json_each(?))"
        args = (json.dumps(list(allowed)),)
    if not visual:
        sql += " ORDER BY canonical_key, updated_at DESC, id DESC"
    last = None
    for ck, field, blob in conn.execute(sql, args):
        if ck not in allowed or (not visual and last == ck):
            continue
        last = ck
        yield ck, field or "", blob or ""


def _chapter_hit(ch, hits):
    quote = ch.get("quote_text") or ""
    jump = _positive(ch.get("start_ms"))
    if any(term in norm_query(quote) for _, term in hits):
        t = _positive(ch.get("quote_ms"))
        if t >= jump and (not ch.get("end_ms") or t < _positive(ch.get("end_ms"))):
            jump = t
    return {
        "idx": ch.get("idx"), "title": str(ch.get("title") or "")[:140],
        "jump_ms": jump, "start_ms": jump, "quote_text": str(quote or ch.get("detail") or "")[:180],
    }


def _still_words(data):
    if not still_index.usable(data):
        return ""
    # "tags" and "mood" are inherited movie metadata on older records.
    words = still_index.picture_labels(data)
    words.extend(still_index.picture_outfits(data))
    for key in ("picture_description", "visual_description", "caption"):
        if isinstance(data.get(key), str):
            words.append(data[key])
    for k in ("style_tags", "visual_tags"):
        tags = data.get(k)
        if isinstance(tags, str):
            tags = _decode(tags, [])
        if isinstance(tags, list):
            words.extend(x for x in tags if isinstance(x, str))
    return " ".join(words)


def _reasons(where, hits):
    return [f"{where} · {label}" + (f"（{found}）" if norm_query(label) != found else "") for label, found in hits]


def _references(db, keys):
    if not keys:
        return {}
    with db.catalog_db() as conn:
        return {key: set(still_refs(refs)) for key, refs in conn.execute(
            "SELECT canonical_key, extrafanart_json FROM catalog_items WHERE canonical_key IN "
            "(SELECT value FROM json_each(?))", (json.dumps(list(keys)),)
        )}


class Retrieval:
    def __init__(self, db):
        self.db = db
        self.planner = Planner(db)
        self._index = TTLCache(300, 3)
        self._hits = TTLCache(120, 36)
        self._evidence = TTLCache(300, 2)
        self._evidence_revision_ready = False
        self._evidence_revision_lock = threading.Lock()

    def _cached_blobs(self, allowed, visual, user_id=1, probes=(), groups=(), ordered=False, anti=()):
        table = "still_attrs" if visual else "media_chapters"
        if not self._evidence_revision_ready:
            with self._evidence_revision_lock:
                if not self._evidence_revision_ready:
                    with self.db.user_db() as conn:
                        conn.execute("CREATE TABLE IF NOT EXISTS _evidence_revisions "
                                     "(table_name TEXT PRIMARY KEY, rev INTEGER NOT NULL DEFAULT 0)")
                        for name in ("still_attrs", "media_chapters"):
                            conn.execute("INSERT OR IGNORE INTO _evidence_revisions(table_name) VALUES (?)", (name,))
                            for operation in ("INSERT", "UPDATE", "DELETE"):
                                conn.execute(
                                    f"CREATE TRIGGER IF NOT EXISTS _evidence_rev_{name}_{operation.lower()} "
                                    f"AFTER {operation} ON {name} BEGIN "
                                    f"UPDATE _evidence_revisions SET rev=rev+1 WHERE table_name='{name}'; END"
                                )
                    self._evidence_revision_ready = True
        with self.db.user_db() as conn:
            version = conn.execute("SELECT rev FROM _evidence_revisions WHERE table_name = ?", (table,)).fetchone()[0]

        def load():
            with self.db.user_db() as conn:
                # _blobs chooses a full scan for this deliberately broad scope.
                if visual:
                    rows = conn.execute("SELECT canonical_key, still_ref, attrs_json, 0 FROM still_attrs WHERE canonical_key!='_dims'")
                else:
                    rows = conn.execute("SELECT canonical_key, summary, chapters_json, id FROM media_chapters WHERE status='ok' ORDER BY canonical_key, updated_at DESC, id DESC")
                result = []
                for ck, field, raw, rid in rows:
                    data = _decode(raw, {} if visual else [])
                    if visual:
                        flat = norm_query(_still_words(data))
                    else:
                        flat = norm_query(" ".join(str(ch.get(k) or "") for ch in data if isinstance(ch, dict) for k in ("title", "detail", "quote_text")))
                    result.append((ck, field or "", flat, data, rid))
                return result
        rows = self._evidence.get_or_create((table,), load, version=version, shared=True)
        if visual:
            return (row[:4] for row in rows if row[0] in allowed)

        def matching_drafts(missing):
            scores = {}
            for ck, summary, flat, data, _ in rows:
                if ck not in missing or not probes or not (_possible(flat, probes) or _possible(summary, probes)):
                    continue
                # Prefer complete dialogue over a partial keyword in a summary.
                score = len(evidence(summary, groups, ordered, anti)), 0
                for ch in data:
                    if isinstance(ch, dict):
                        text = " ".join(str(ch.get(k) or "") for k in ("title", "detail", "quote_text"))
                        hits = evidence(text, groups, ordered, anti)
                        quote = evidence(ch.get("quote_text") or "", groups, ordered, anti)
                        score = max(score, (len(hits), len(quote)))
                if score[0]:
                    scores[ck] = max(score, scores.get(ck, (0, 0)))
            # Do not store an incomplete miss for two minutes. Keep existing entries.
            return probe_batch(self.db, user_id, scores, pending=lambda: self._hits.clear(lambda _: False))

        with self.db.user_db() as conn:
            ids, _ = chapter_ids(self.db, conn, {r[0] for r in rows if r[0] in allowed}, user_id,
                                 recovery=matching_drafts)
        return (row[:4] for row in rows if ids.get(row[0]) == row[4])

    def scope(self, builder, user_id, allowed):
        # Stamp before reading the snapshot: a concurrent catalog write must
        # never label an older snapshot with the newer catalog version.
        version = self.db.version("catalog_items", "catalog_sources", "libraries", "actors", "item_actors",
                                  "smart_groups", "group_members", "name_variant", "search_alias",
                                  "source_observations", "catalog_metadata_changes", "local_copy_proofs",
                                  "personal_works", "personal_cast", "users")
        snap = builder._catalog_snapshot(allowed=allowed)
        hidden = builder.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user_id) if builder.smart_groups else set()
        key = user_id, None if allowed is None else tuple(sorted(allowed)), frozenset(hidden)
        idx = self._index.get_or_create(key, lambda: build_index(snap, hidden, allowed, self.db, user_id),
                                        version=version, shared=True)
        return snap, idx, key, version

    def run(self, engine, raw, *, limit, user_id, drops, allowed, llm=None, vision=None):
        query = (raw or "").strip()
        if not query or allowed == set():
            return {"ok": True, "q": query, "query": {}, "parsed_chips": [], "films": [], "movies": [],
                    "stills": [], "scenes": [], "total": 0, "strict_hits": 0}
        snap, index, scope, stamp = self.scope(engine.query_builder, user_id, allowed)
        spec, groups, ordered, anti = self.planner.plan(query, index, user_id, drops, llm=llm)
        if not spec["chip_objs"] and not drops:
            # A filler-only request must not return the entire catalog.
            spec["notice"] = "请加上想看的演员、情节或一个具体条件。"
            found, total, partial = [], 0, 0
        else:
            key = (scope, query, tuple(sorted(drops or ())), tuple(groups), anti, ordered, limit, bool(vision), llm is None)
            version = stamp + self.db.version("favorites", "history", "media_chapters", "still_attrs",
                                            "media_palettes", "plot_tags", "still_embeddings", "app_settings", *CHOICE_TABLES)
            found, total, partial = self._hits.get_or_create(
                key, lambda: self._find(snap, index, spec, groups, ordered, anti, limit, user_id, vision, True),
                version=version,
            )

        films, stills, scenes = [], [], []
        for ck, why, chapter, ref, rrf in found:
            row = index.works[ck]
            iid = row["id"]
            src = snap["src_info"].get(iid, {})
            number = row["number"] or ck
            film = {
                "id": iid, "canonical_key": ck, "number": number, "title": row["title"],
                "actors": list(row["_actors"][:3]), "tags": list(row["_tags"][:6]),
                "marks": compute_marks(src.get("vtags", ()), bool(src.get("has_sub"))),
                "release_date": row["release_date"], "score": row["_score"], "versions": src.get("count", 0),
                "mood": spec.get("mood") or "rose", "matched_chapter": chapter,
                "match_reasons": why, "reasons": why,
                "match_tier": "cross_evidence" if any(r.startswith("剧照 ·") for r in why) else "exact", "rrf_score": rrf,
            }
            films.append(film)
            if chapter:
                scenes.append({
                    "metadata_id": iid, "number": number, "title": row["title"], "chapter_idx": chapter["idx"],
                    "chapter_title": chapter["title"], "start_ms": chapter["jump_ms"],
                    "quote_text": chapter["quote_text"],
                })
            if ref:
                from server.ai.vision import _still_key
                stills.append({
                    "still_key": _still_key(iid, ref),
                    "metadata_id": iid, "canonical_key": ck, "number": number, "title": row["title"],
                    "url": engine._pub_url(ref), "rrf_score": rrf,
                })
        public = {k: v for k, v in spec.items() if k not in ("actor_objs", "terms")}
        return {"ok": True, "q": query, "query": public, "parsed": public, "parsed_chips": spec["chip_objs"],
                "films": films, "movies": films, "stills": stills, "scenes": scenes,
                "total": total, "strict_hits": total, "partial_count": partial, "notice": spec["notice"]}

    def _find(self, snap, idx, spec, groups, ordered, anti, limit, user_id, vision, local_only):
        works = eligible(self.db, idx, snap, spec, user_id)
        if not works:
            return [], 0, 0
        # Only a complete match at one location earns a jump or a frame.
        meta, chapters, stills, fused = {}, {}, {}, {}
        partial = set()
        if groups:
            strict_scene = any(term in spec.get("raw", "") for term in ("剧情", "场景", "那段", "片段", "那一幕", "同一幕"))
            self._collect(works, groups, ordered, anti, meta, chapters, stills, partial, vision, local_only, fused, strict_scene, user_id)
        exact = (set(meta) | set(chapters) | set(stills) | set(fused)) if groups else works.keys()
        if not exact:
            return [], 0, len(partial)
        # Reciprocal rank fusion across independent evidence sources.
        scores = defaultdict(float)
        for source in (meta, chapters, stills):
            for i, ck in enumerate(sorted(source, key=lambda k: (-source[k][0], k))):
                scores[ck] += 1 / (60 + i + 1)
        for ck in chapters:
            scores[ck] += .02
        rank_score = spec["constraints"].get("sort_by_score")
        ordered_keys = sorted(exact, key=lambda k: (k not in fused or k in meta or k in chapters or k in stills,
                                                   works[k]["_score"] if rank_score else 0, scores.get(k, 0),
                                                   works[k]["release_date"] or "", works[k]["id"]), reverse=True)
        result = []
        for ck in ordered_keys[:limit]:
            reasons = []
            if groups:
                reasons.extend((chapters.get(ck) or stills.get(ck) or meta.get(ck) or fused[ck])[1])
            else:
                reasons.extend(c["label"] for c in spec["chip_objs"] if c["kind"] != "exclude")
            result.append((ck, reasons[:5], chapters.get(ck, (0, (), None))[2],
                           stills.get(ck, (0, (), ""))[2], round(scores[ck], 5)))
        return result, len(ordered_keys), len(partial.difference(exact))

    def _collect(self, works, groups, ordered, anti, meta, chapters, stills, partial, vision, local_only, fused, strict_scene, user_id):
        want_frame = any(g.scope == "frame" for g in groups)
        want_scene = any(g.scope == "scene" for g in groups) and (strict_scene or len(groups) == 1)
        moods = [g for g in groups if g.scope == "mood"]
        count = len(groups)
        textual = defaultdict(dict)
        visual = defaultdict(list)
        words = tuple(dict.fromkeys(t for g in groups for t in g.terms))
        forms = spellings(words)
        probes = forms or words
        if not (want_frame or want_scene):
            palettes = {}
            if moods:
                with self.db.user_db() as conn:
                    palettes = {ck: classify_palette_mood(color) for ck, color in conn.execute(
                        "SELECT canonical_key, dominant FROM media_palettes") if ck in works}
            for ck, row in works.items():
                summary = " ".join([row["title"] or "", row["original_title"] or "", row["series"] or "",
                                    row["studio"] or "", row["director"] or "", *row["_tags"], palettes.get(ck, "")])
                hits = evidence(summary, groups, ordered, anti) if not forms or _possible(summary, forms) else ()
                place = "影片资料"
                if hits and len(hits) < count:
                    textual[ck].update({label: (place, term) for label, term in hits})
                if len(hits) != count and row.get("plot") and (not forms or _possible(row["plot"], forms)):
                    plot = evidence(row["plot"], groups, ordered, anti)
                    if plot and len(plot) < count:
                        textual[ck].update({label: ("剧情简介", term) for label, term in plot})
                    if len(plot) > len(hits):
                        hits = plot
                        place = "剧情简介"
                if len(hits) == count:
                    meta[ck] = (sum(t == norm_query(label) for label, t in hits), _reasons(place, hits))
                elif hits:
                    partial.add(ck)
                    textual[ck].update({label: (place, term) for label, term in hits})

        # No chapter can prove that several attributes occur in the same
        # picture. No photograph can establish dialogue or sequence.
        if not want_frame and not moods:
            for ck, summary, flat, data in self._cached_blobs(works, False, user_id, probes, groups, ordered, anti):
                if (summary and not want_scene and ck not in meta
                        and (not forms or _possible(summary, forms))):
                    hits = evidence(summary, groups, ordered, anti)
                    if len(hits) == count:
                        meta[ck] = (0, _reasons("剧情概述", hits))
                    elif hits:
                        partial.add(ck)
                        textual[ck].update({label: ("剧情概述", term) for label, term in hits})
                if not _possible(flat, probes):
                    continue
                for ch in data:
                    if not isinstance(ch, dict):
                        continue
                    text = " ".join(str(ch.get(k) or "") for k in ("title", "detail", "quote_text"))
                    hits = evidence(text, groups, ordered, anti)
                    if len(hits) == count:
                        chapters[ck] = (sum(t == norm_query(label) for label, t in hits),
                                        _reasons("同一章节", hits), _chapter_hit(ch, hits))
                        break
                    if hits:
                        partial.add(ck)
                        textual[ck].update({label: ("剧情章节", term) for label, term in hits})

        if not want_scene and not ordered:
            choices = {}
            pending = defaultdict(list)
            colors = any(c in t for t in words for c in ("暖", "冷", "霓虹", "暗", "亮", "饱和"))
            for ck, ref, flat, data in self._cached_blobs(works, True):
                if not ref or (not colors and not _possible(flat, probes)):
                    continue
                hits = evidence(_still_words(data), groups, False, anti)
                if len(hits) == count:
                    try:
                        score = float(data.get("clean_score", .7))
                    except (ValueError, TypeError):
                        continue
                    pending[ck].append((score, _reasons("同一张剧照", hits), ref, data.get("url")))
                elif hits:
                    partial.add(ck)
                    visual[ck].append((hits, ref, data.get("url")))
            refs = _references(self.db, pending)
            for ck, hits in pending.items():
                for score, reasons, ref, legacy in sorted(hits, key=lambda m: -m[0]):
                    actual = still_index.resolve(ref, {"url": legacy}, refs.get(ck))
                    if actual:
                        choices[ck] = (score, reasons, actual)
                        break
            if vision and (want_frame or (not meta and not chapters)) and not choices and not anti:
                _match_vectors(vision, works, groups, choices, local_only=local_only or not want_frame)
            stills.update(choices)
            if not want_frame and not want_scene and not moods and not ordered:
                refs = _references(self.db, visual)
                for ck, pictures in visual.items():
                    for hits, ref, legacy in pictures:
                        actual = still_index.resolve(ref, {"url": legacy}, refs.get(ck))
                        combined = set(textual[ck]) | {label for label, _ in hits}
                        if actual and len(combined) == count and textual[ck]:
                            written = [f"{where} · {label}" for label, (where, _) in textual[ck].items()]
                            pictured = _reasons("剧照", hits)
                            reasons = written[:1] + pictured[:1] + written[1:] + pictured[1:]
                            fused[ck] = (0, reasons, actual)
                            break


def _possible(blob, terms):
    if any(t.isascii() for t in terms):
        blob = blob.lower()
    return any(t in blob for t in terms)


def _match_vectors(vision, works, groups, choices, *, local_only=False):
    """Optional local vision extension. Score each required concept on the very same still."""
    if len(groups) > 3 or not works:
        return
    labels = [g.label for g in groups]
    model, vectors = (vision.text_embeddings(labels, local_only=True) if local_only
                      else vision.text_embeddings(labels))
    if not vectors:
        return
    refs = _references(vision.db, works)
    for score, key, ref in still_index.scores(vision.db, refs, model, vectors, text=True):
        if score > choices.get(key, (0,))[0]:
            choices[key] = (score, ["画面相似 · " + g.label for g in groups], ref)
