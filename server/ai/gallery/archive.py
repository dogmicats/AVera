"""Resolve an existing encoding to one current picture, without changing either index.

Repair plans are additive, local views. An archive is never a source of titles,
ownership, file access or tags. Removing the plan removes all of its matches.
"""
from __future__ import annotations

import collections
import hashlib
import math
import re
from dataclasses import dataclass, field

from server.ai import still_index
from server.ai.siglip_engine import LEGACY, MODEL, MODEL_256
from server.ai.siglip_models import LEGACY_FP16, MODEL_FILES

_GRIDS = {LEGACY: MODEL, MODEL: MODEL, MODEL_256: MODEL_256}
_WEIGHTS = {MODEL: MODEL_FILES[1][2], MODEL_256: LEGACY_FP16[1][2]}
_SHA = re.compile("[a-f0-9]{64}")


def space(model: str) -> str:
    """A compatible storage format alone never makes two encoders interchangeable."""
    return _GRIDS.get(model, "")


def decode(model: str, blob: bytes):
    if not space(model):
        return ()
    values = still_index.decode(model, blob)
    if not values or not .95 <= math.fsum(v*v for v in values) <= 1.05:
        return ()
    return values


def _sha(value):
    return bool(isinstance(value, str) and _SHA.fullmatch(value))


@dataclass(frozen=True, slots=True)
class Picture:
    key: str
    reference: str
    sha256: str
    current: bool = True
    usable: bool = True


@dataclass(frozen=True, slots=True)
class Encoding:
    key: str
    source: str
    sha256: str
    model: str
    weights: str
    vector_sha256: str
    blob: bytes = field(repr=False)
    verified_owner: bool = False
    usable: bool = True


def recorded(key, source, model, blob, attrs):
    """Read the encoder's original evidence. Never derive a digest from the new path."""
    if not isinstance(blob, bytes) or not space(model) or not isinstance(attrs, dict):
        return None
    proof = attrs.get("semantic_proof")
    image = attrs.get("content_sha256")
    if (not _sha(image) or not isinstance(proof, dict) or proof.get("image") != image
            or proof.get("model") != model or not _sha(proof.get("digest"))):
        return None
    # Versioned native model IDs pin their image weights. The generic migration
    # label alone carries no such guarantee for a new association.
    weights = proof.get("weights", _WEIGHTS.get(model))
    if not weights or weights != _WEIGHTS[space(model)]:
        return None
    return Encoding(key, source, image, model, weights, proof["digest"], blob,
                    verified_owner=True, usable=still_index.usable(attrs))


@dataclass(slots=True)
class Plan:
    matches: dict[Picture, Encoding] = field(default_factory=dict)
    rejected: collections.Counter = field(default_factory=collections.Counter)

    def overlay(self, current, native):
        """Recheck the complete picture revision after planning. Native evidence always wins."""
        seen, _ = _index(current)
        result = dict(native)
        for picture, source in self.matches.items():
            if seen.get((picture.key, picture.sha256)) == {picture}:
                result.setdefault((picture.key, picture.reference), source)
        return result


def _index(pictures):
    by_hash, by_path = collections.defaultdict(set), collections.defaultdict(set)
    for row in pictures:
        if row.key and row.reference and _sha(row.sha256):
            by_hash[(row.key, row.sha256)].add(row)
            by_path[(row.key, row.reference)].add(row.sha256)
    for members in by_hash.values():
        if any(len(by_path[(p.key, p.reference)]) != 1 for p in members):
            members.clear()
    return by_hash, by_path


def reconcile(pictures, archive, native) -> Plan:
    """The caller supplies verified original byte digests and the current visible scope.

    An old URL hash / basename, position in the album, or embedding similarity
    cannot substitute for the original image digest in a repair.
    """
    current, _ = _index(pictures)
    plan = Plan()
    proposals = collections.defaultdict(list)
    for row in archive:
        if not row.verified_owner or not row.key or not row.source:
            plan.rejected["identity"] += 1
        elif not _sha(row.sha256) or (row.key, row.sha256) not in current:
            plan.rejected["unmatched"] += 1
        elif len(current[(row.key, row.sha256)]) != 1:
            plan.rejected["ambiguous"] += 1
        else:
            pic, = current[(row.key, row.sha256)]
            if not pic.current:
                plan.rejected["offline"] += 1
            elif not row.usable or not pic.usable:
                plan.rejected["quality"] += 1
            elif (pic.key, pic.reference) in native:
                plan.rejected["covered"] += 1
            elif (not space(row.model) or row.weights != _WEIGHTS[space(row.model)]
                  or not _sha(row.vector_sha256)
                  or hashlib.sha256(row.blob).hexdigest() != row.vector_sha256
                  or not decode(row.model, row.blob)):
                plan.rejected["encoder"] += 1
            else:
                proposals[pic].append(row)
    for picture, rows in proposals.items():
        if len({(space(r.model), r.vector_sha256) for r in rows}) != 1:
            plan.rejected["conflict"] += len(rows)
            continue
        plan.matches[picture] = min(rows, key=lambda row: row.source)
        if len(rows) > 1:
            plan.rejected["duplicate"] += len(rows)-1
    return plan
