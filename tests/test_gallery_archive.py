from dataclasses import replace
import hashlib
import struct

import pytest

from server.ai.gallery import archive as a
from server.ai.siglip_engine import LEGACY, MODEL, MODEL_256, LIGHT
from server.ai.siglip_models import MODEL_FILES


def row(key="item-A", path="old/still.jpg"):
    blob = struct.pack("<768e", 1, *([0]*767))
    digest = hashlib.sha256(b"image contents").hexdigest()
    return (a.Picture(key, "new/still.webp", digest),
            a.Encoding(key, path, digest, LEGACY, MODEL_FILES[1][2],
                       hashlib.sha256(blob).hexdigest(), blob, verified_owner=True))


def test_revision_only_overlay_uses_the_original_vector_with_no_writes():
    pic, source = row()
    other = row(key="item-B")[0]
    native = {("item-C", "other"): object()}
    result = a.reconcile([pic, other], [source, replace(source, source="alt")], native)
    assert len(result.matches) == 1 and result.rejected == {"duplicate": 1}
    first = result.overlay([pic], native)
    assert len(first) == 2 and len(native) == 1
    assert first[(pic.key, pic.reference)].blob is source.blob
    assert result.overlay([pic], first) == first
    assert a.reconcile([pic], [source], first).rejected == {"covered": 1}
    # A late independent analysis, a changed revision or lost access invalidates a proposal.
    current = {(pic.key, pic.reference): object()}
    assert result.overlay([pic], current) == current
    for album in ([], [replace(pic, sha256="f"*64)], [replace(pic, current=False)],
                  [pic, replace(pic, sha256="f"*64)], [pic, replace(pic, reference="renamed")]):
        assert result.overlay(album, native) == native


@pytest.mark.parametrize("case", ["identity", "unmatched", "changed", "ambiguous", "offline", "quality",
                                  "weight", "light", "external", "digest", "nan", "conflict", "multi_grid"])
def test_archive_never_guesses(case):
    pic, src = row()
    album = [pic]
    if case == "identity":
        src = replace(src, verified_owner=False)
    if case == "unmatched":
        src = replace(src, key="item-B")
    if case == "changed":
        album = [replace(pic, sha256="e"*64)]
    if case == "ambiguous":
        album.append(replace(pic, reference="second"))
    if case == "offline":
        album = [replace(pic, current=False)]
    if case == "quality":
        src = replace(src, usable=False)
    if case == "weight":
        src = replace(src, weights="c"*64)
    if case in ("light", "external", "multi_grid"):
        src = replace(src, model={"light": LIGHT, "external": "unverified", "multi_grid": MODEL_256}[case])
    if case == "digest":
        src = replace(src, vector_sha256="e"*64)
    if case == "nan":
        blob = struct.pack("<768e", float("nan"), *([0]*767))
        src = replace(src, vector_sha256=hashlib.sha256(blob).hexdigest(), blob=blob)
    records = [src]
    if case == "conflict":
        blob = struct.pack("<768e", 0, 1, *([0]*766))
        records.append(replace(src, vector_sha256=hashlib.sha256(blob).hexdigest(), blob=blob))
    plan = a.reconcile(album, records, {})
    assert not plan.matches and sum(plan.rejected.values()) == len(records)
    assert a.space(MODEL) == a.space(LEGACY) != a.space(MODEL_256)
    assert not a.space("unverified") and not a.space(LIGHT)
