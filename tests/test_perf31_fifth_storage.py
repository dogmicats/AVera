"""Compare the display-only resource accounting with the protected filename rules."""
from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

from server.domains import storage_usage as storage
from server.domains.search_stats_tier import SearchStatsTierService


def test_report_stems_agree_with_native_path_rules():
    for folder in ("", "dir/", "dir//", "../", "//host/", "disk:/", "dir\\"):
        for leaf in ("", ".", "..", ".jpg", ".icon.png", "a.", "a.b.", "x..png",
                     "1", "x.y.Z", "红 影.图", "a:b", "İ.JPG", "x.jpg?q=1"):
            value = folder + leaf
            assert storage.report_stem(value) == Path(value).stem


def test_report_matches_fresh_cleanup_references_across_all_sources(tmp_path, monkeypatch):
    root = tmp_path / "resources"
    root.mkdir()
    table = {
        "catalog_items": [
            dict(poster_path=str(root / "One.JPG"), fanart_path="rEsOuRcEs/A/two.jpeg",
                 extrafanart_json=json.dumps(["/api/resources/B/three.jpg?v=2", "https://site.invalid/no.jpg",
                                              "/legacy/resources/c/four.webp", "/resources/.file"])),
            dict(poster_path="", fanart_path="", extrafanart_json="not json"),
        ],
        "actors": [dict(avatar_path=r"resources\D\Five.JpG")],
        "meta_override": [dict(cover="resources/six")],
        "cover_override": [dict(url="resources/seven.a.jpg")],
        "actor_gallery": [dict(url="resources/eight.png")],
        "still_likes": [dict(url="resources/九.webp")],
    }
    connection = SimpleNamespace(execute=lambda sql: table[sql.split(" FROM ")[1].split()[0]])
    service = object.__new__(SearchStatsTierService)
    service.db = SimpleNamespace(catalog_db=lambda: nullcontext(connection), user_db=lambda: nullcontext(connection))
    service.assets_dir = tmp_path
    expected = service._referenced_resource_keys()
    assert expected[1] == {"one", "two", "three", "four", ".file", "five", "six", "seven.a", "eight", "九"}
    assert service._referenced_resource_keys(summary_only=True) == expected
    for leaf in ("One.JPG", "two.webp", "Three.jpg", "unused.png"):
        (root / leaf).write_bytes(b"abc")
    assert service._scan_legacy_resources_split() == {
        "ref_bytes": 9, "ref_files": 3, "cache_bytes": 3, "cache_files": 1,
    }
    (root / "two.webp").write_bytes(b"longer")
    assert service._scan_legacy_resources_split()["ref_bytes"] == 12
    # A display optimization cannot decide which files a cleanup preserves.
    monkeypatch.setattr(storage, "report_stem", lambda _: "wrong")
    assert service._referenced_resource_keys() == expected


def test_size_errors_and_links_do_not_count_as_orphans(tmp_path, monkeypatch):
    class Entry:
        def __init__(self, name):
            self.name = name

        def inode(self):
            return 1

        def is_dir(self, *, follow_symlinks):
            assert not follow_symlinks
            return False

        def is_file(self, *, follow_symlinks):
            assert not follow_symlinks
            return self.name != "link.jpg"

        def stat(self, *, follow_symlinks):
            assert not follow_symlinks
            if self.name == "gone.jpg":
                raise FileNotFoundError
            if self.name == "private.jpg":
                raise PermissionError
            return SimpleNamespace(st_size=8)

    names = ("gone.jpg", "private.jpg", "link.jpg", "SAME.png", "other.jpg")
    monkeypatch.setattr(storage, "os", SimpleNamespace(
        name="posix", scandir=lambda _: nullcontext(map(Entry, names))))
    assert storage.resource_totals(tmp_path, set(), {"same"}) == {
        "ref_bytes": 8, "ref_files": 1, "cache_bytes": 8, "cache_files": 1,
    }
