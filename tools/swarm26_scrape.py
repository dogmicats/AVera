"""Offline filename gold set. Run from the repository root with python -m tools.swarm26_scrape."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from server.db.canonical import parse_media_identity


@dataclass(frozen=True)
class Case:
    path: str
    key: str | None  # None means that the filename supplies no reliable catalogue number.
    disc: str = ""
    tags: tuple[str, ...] = ()
    nfo: str = ""


# Synthetic files with hand-assigned identities, independent of scanner output.
# The first group is also scanned through the libraries API on two temporary volumes.
VOLUMES = (
    Case("diskA/SSIS-406.mkv", "SSIS-406"),
    Case("diskA/SSIS-406_4K_HDR10_CD01.mkv", "SSIS-406", "CD1", ("4K", "HDR")),
    Case("diskA/SSIS-406_4K_HDR10_CD02.mkv", "SSIS-406", "CD2", ("4K", "HDR")),
    Case("diskA/【SSIS-406】归途 HDR10 4K.mp4", "SSIS-406", tags=("4K", "HDR")),
    Case("diskA/[SSIS-407]归途 HDR10 4K.mp4", "SSIS-407", tags=("4K", "HDR")),
    Case("diskA/SSIS-407-C.mkv", "SSIS-407", tags=("中字",)),
    Case("diskB/SSIS-408/HDR10-CD1.mkv", "SSIS-408", "CD1", ("HDR",)),
    Case("diskB/SSIS-408/HDR10-CD2.mkv", "SSIS-408", "CD2", ("HDR",)),
    Case("diskB/【SSIS-408】归途.mp4", "SSIS-408"),
    Case("diskB/[site.cc][SSIS-406] 归途 UC.mp4", "SSIS-406", tags=("中字", "破解")),
    Case("diskB/SSIS-407_UC_1080P.mp4", "SSIS-407", tags=("中字", "破解", "1080P")),
    Case("diskB/HDR-010.mp4", "HDR-010"),
)
CASES = VOLUMES + (
    Case("same/SSIS-410 归途.mp4", "SSIS-410"),
    Case("same/SSIS-411 归途.mp4", "SSIS-411"),
    Case("same/ssIs410-UC-CD1.mkv", "SSIS-410", "CD1", ("中字", "破解")),
    Case("same/SSIS_410-UC-CD2.mkv", "SSIS-410", "CD2", ("中字", "破解")),
    Case("same/SSIS-410-A.mp4", "SSIS-410", "CD1"),
    Case("same/SSIS-410-B.mp4", "SSIS-410", "CD2"),
    Case("same/SSIS-410-C.mp4", "SSIS-410", tags=("中字",)),
    Case(r"X:\same\SSIS-410-LTX-C-4K.mp4", "SSIS-410", tags=("LTX", "中字", "4K")),
    Case("same/SSIS-410-Disc.01.mkv", "SSIS-410", "CD1"),
    Case("same/SSIS-410.part02.2160p.mp4", "SSIS-410", "CD2", ("4K",)),
    Case("same/SSIS-410_720p_60fps.mp4", "SSIS-410", tags=("720P", "60FPS")),
    Case("same/SSIS-410-CD10-C.mkv", "SSIS-410", "CD10", ("中字",)),
    Case("same/SSIS-410-CD00.mkv", "SSIS-410"),
    Case("same/SSIS-410-CD101.mkv", "SSIS-410"),
    Case("same/SSIS-410/Sample 1080p.mkv", "SSIS-410", tags=("1080P",)),
    Case("same/SSIS-410/SSIS-411.mkv", "SSIS-411"),
    Case("same/SSIS-410/SSIS-411-UC.mkv", "SSIS-412", tags=("中字", "破解"), nfo="SSIS-412"),
    Case("same/[SSIS-410] SSIS-411.mp4", "SSIS-411"),
    Case("same/[SSIS-410] 归途.mkv", "SSIS-410"),
    Case("same/[site.cc]SSIS-410.mkv", "SSIS-410"),
    Case("same/HDR10-SSIS-410.mkv", "SSIS-410", tags=("HDR",)),
    Case("same/HDR-100.mkv", "HDR-100"),
    Case("same/GHMT-36.mkv", "GHMT-036"),
    Case("same/GHMT-036.mkv", "GHMT-036"),
    Case("same/GHMT-360.mkv", "GHMT-360"),
    Case("same/1PON_010123_001.mp4", "1PONDO-010123-001"),
    Case("same/1PONDO-010123-001.mp4", "1PONDO-010123-001"),
    Case("same/CARIBBEANCOM-010123-001.mp4", "CARIB-010123-001"),
    Case("same/CARIB-010123-001.mp4", "CARIB-010123-001"),
    Case("same/FC2-PPV-1234567-C.mp4", "FC2-PPV-1234567", tags=("中字",)),
    Case("same/FC2_1234567-4K.mp4", "FC2-PPV-1234567", tags=("4K",)),
    Case("same/FC2_12345678.mp4", "FC2-PPV-12345678"),
    Case("same/HEYZO-123.mp4", "HEYZO-0123"),
    Case("same/T28-09.mp4", "T28-09"),
    Case("same/259LUXU-1700.mp4", "259LUXU-1700"),
    Case("same/hhd800.com@SSIS-410.mp4", "SSIS-410"),
    Case("same/www.98T.laSSIS-410.mp4", "SSIS-410"),
    Case("same/归途 HDR10 4K.mp4", None, tags=("4K", "HDR")),
    Case("same/新年 HDR10+.mkv", None, tags=("HDR",)),
    Case("same/归途 2020 1080p.mp4", None, tags=("1080P",)),
    Case("same/归途 2025 4K.mp4", None, tags=("4K",)),
    Case("same/IMG_1234.mp4", None),
    Case("same/Disc 02.mkv", None, "CD2"),
    Case("same/[site123.com] 归途.mp4", None),
    Case("same/【中字】归途.mp4", None, tags=("中字",)),
    Case("same/[ACJDP-0076] 归途 第2話.mp4", None),
    Case("anime/[SSIS-410] 归途.mkv", None),
)


def score() -> dict:
    counts = Counter()
    errors = []
    observations = []
    for case in CASES:
        result = parse_media_identity(case.path, explicit_number=case.nfo)
        key = None if result.is_non_standard else result.canonical_key
        if case.key is None:
            outcome = "rejected" if key is None else "false_positive"
        elif key is None:
            outcome = "miss"
        else:
            outcome = "hit" if key == case.key else "wrong_key"
        counts[outcome] += 1
        disc_ok = result.disc_part == case.disc
        tags_ok = sorted(result.version_tags) == sorted(case.tags)
        counts["disc_ok"] += disc_ok
        counts["tags_ok"] += tags_ok
        if outcome not in ("hit", "rejected") or not disc_ok or not tags_ok:
            errors.append(dict(path=case.path, expected=[case.key, case.disc, sorted(case.tags)],
                               actual=[key, result.disc_part, sorted(result.version_tags)]))
        # Unknown files have no verified ground truth about work equivalence.
        if case.key:
            observations.append((case.key, result.canonical_key))
    for (a, x), (b, y) in combinations(observations, 2):
        if a == b:
            counts["same_pairs"] += 1
            counts["split_pairs"] += x != y
        else:
            counts["different_pairs"] += 1
            counts["merged_pairs"] += x == y
    return dict(files=len(CASES), positives=len(observations), negatives=len(CASES) - len(observations),
                **{k: counts[k] for k in ("hit", "miss", "wrong_key", "rejected", "false_positive",
                                          "disc_ok", "tags_ok", "same_pairs", "split_pairs",
                                          "different_pairs", "merged_pairs")}, errors=errors)


if __name__ == "__main__":
    report = score()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(int(bool(report["errors"])))
