"""Neighbour retrieval. Similarity orders pictures, it never proves any tag."""
from __future__ import annotations

from collections import defaultdict
import math
import threading

from server.ai import still_index
from . import archive, library
from .terms import ACTIVE_ONLY, FIXED

_LOCK = threading.RLock()


def _vector(model, blob):
    np = still_index.np
    if np is None:
        values = archive.decode(model, blob)
        return values or None
    if not isinstance(blob, bytes) or len(blob) != still_index.DIM * 2:
        return
    v = np.frombuffer(blob, dtype="<f2").astype("float32")
    if np.isfinite(v).all() and .95 <= float(v @ v) <= 1.05:
        return v / np.sqrt(v @ v)


def _index(ctx, photos):
    # Permission filtering, deduplication and grid checks precede any matching.
    # Reuse only the exact object produced by the scoped library cache.
    with _LOCK:
        index = getattr(ctx.vision, "_picture_neighbours", None)
        if index is not None and index[0] is photos:
            return index[1:]
        rows = defaultdict(dict)
        lookup = {}
        for pid, model, blob in library.vectors(ctx, photos):
            vector = _vector(model, blob)
            if vector is not None:
                lookup[pid] = model
                rows[model][pid] = vector
        grids = {}
        for space, vectors in rows.items():
            ids = tuple(vectors)
            matrix = list(vectors.values())
            if still_index.np is not None:
                matrix = still_index.np.asarray(matrix, dtype="float32")
            grids[space] = (ids, {k: i for i, k in enumerate(ids)}, matrix)
        ctx.vision._picture_neighbours = (photos, lookup, grids)
        return lookup, grids


class Neighbours:
    def __init__(self, ctx, photos, hits):
        self.ctx = ctx
        self.photos = photos
        self.hits = hits
        self._labels = None
        self._scores = {}

    def _observed(self, refs):
        if self._labels is None:
            self._labels = {
                h.id: frozenset().union(*h.tags.bundles()) - ACTIVE_ONLY - FIXED for h in self.hits
            }
        if not all(self._labels[pid] for pid in refs):
            return {pid: 1. for pid in refs}, "只有参考图可用。可以先给画面添加标记，再按共同特征查找。"
        result = {}
        for pid, tags in self._labels.items():
            if not tags:
                continue
            scores = [len(tags & self._labels[r]) / len(tags | self._labels[r]) for r in refs]
            if min(scores) > 0 or pid in refs:
                result[pid] = sum(scores) / len(scores)
        return result, "按已有标记找共同特征，未核实画中人相同。"

    def rank(self, refs):
        if not refs:
            return {}, ""
        if refs in self._scores:
            return self._scores[refs]
        if not all(pid in self.photos and self.photos[pid].current() for pid in refs):
            return {}, "参考图已移除或无权查看，请换一张。"
        lookup, grids = _index(self.ctx, self.photos)
        model = lookup.get(refs[0])
        if not model or any(lookup.get(pid) != model for pid in refs):
            return self._observed(refs)
        ids, index, matrix = grids[model]
        # Each reference contributes equally. Keep the grids disjoint and avoid
        # filling a sparse result with zero/negative similarities.
        np = still_index.np
        positions = [index[r] for r in refs]
        if np is None:
            values = still_index._scores(matrix, [matrix[i] for i in positions])
            ranked = [(pid, math.fsum(row) / len(refs)) for pid, row in zip(ids, values)
                      if min(row) > 0 or pid in refs]
        else:
            scores = np.einsum("ij,kj->ik", matrix, matrix[positions])
            avg = scores.mean(axis=1)
            ranked = [(pid, float(avg[i])) for i, pid in enumerate(ids)
                      if scores[i].min() > 0 or pid in refs]
        ranked.sort(key=lambda row: (-row[1], row[0]))
        result = dict(ranked[:180])
        result.update({pid: 1. for pid in refs})
        reply = result, "按参考图查找相似画面，仅比较已有的同类图像分析。"
        if len(self._scores) < 32:
            self._scores[refs] = reply
        return reply

    def starters(self):
        """Use existing neighbours when named, verified themes are sparse.

        These are reference-image queries. There is no claim about a person's
        clothing, identity or a scene. Never invoke a local or remote encoder.
        """
        if still_index.np is None or len(self.photos) < 3:
            return
        lookup, grids = _index(self.ctx, self.photos)
        if not lookup:
            return
        candidates = sorted((p for p in self.hits if p.id in lookup),
                            key=lambda h: (-h.quality, h.id))
        covered = set()
        proposed = 0
        tested = 0
        for hit in candidates:
            if hit.iid in covered:
                continue
            tested += 1
            if tested > 18 or proposed == 6:
                return
            covered.add(hit.iid)
            scores, _ = self.rank((hit.id,))
            nearest = sorted(scores, key=scores.get, reverse=True)[:12]
            other = {self.photos[pid].iid for pid in nearest if scores[pid] >= .5} - covered
            if len(other) >= 2:
                proposed += 1
                covered.update(other)
                yield hit.id

    def feedback(self, query, corrections):
        """Positive and negative examples affect only the named concept's ordering."""
        scores = defaultdict(float)
        for term in sorted(query.included & corrections.keys()):
            labels = dict(corrections[term])
            for pid, choose in labels.items():
                if pid in self.photos:
                    scores[pid] += 2. if choose else -2.
            for flag in (True, False):
                refs = tuple(p for p, yes in labels.items() if yes == flag and p in self.photos)[-5:]
                if refs:
                    nearby, _ = self.rank(refs)
                    for pid, affinity in nearby.items():
                        scores[pid] += affinity * (.25 if flag else -.25)
        return scores
