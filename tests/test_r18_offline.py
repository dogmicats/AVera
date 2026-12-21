"""An offline pack is untrusted data, never an SQL script or a replacement for the user's DB."""
import gzip
import io
import secrets
import ssl
import threading
import time

import httpx
import pytest

from server.scraper import r18_index as idx
from server.scraper.r18_offline import OfflineR18, newest_package
from test_subscription_inventory import _login, api

API = "/api/v1/scraper/r18-offline"
DAY = "2026-12-15"


def pack(*, duplicate=False, bad=False):
    rows = {
        "site": [(2, "FANZA")],
        "maker": [(11, "晴天")],
        "label": [(12, "云朵")],
        "series": [(10, "风筝")],
        "actress": [(14, "甲"), (15, "乙")],
        "category": [(16, "旅行")],
        "director": [(17, "丙")],
        "video": [("sky00012", "SKY-012", "海岸", "shore", r"第一行\n第二行", 89, "2026-02-04",
                   11, 12, 10, "digital/video/sky00012/sky00012pl", "//outside.invalid/path",
                   "digital/video/sky00012/sky00012-1", "https://example.invalid/", "digital", 2)],
        "video_actress": [("sky00012", 14), ("sky00012", 15)],
        "video_category": [("sky00012", 16)],
        "video_director": [("sky00012", 17)],
    }
    if duplicate:
        rows["video"].append(("sea00017", "SKY-012", "另一部", "", "", 12, "2020-02-04",
                              22, 24, 25, "", "", "", "", "mono", 2))
    lines = ["DROP TABLE movies;", "CREATE TABLE should_never_execute (a TEXT);"]
    for table, cols in reversed(list(idx._REQUIRED.items())):
        if bad and table == "category":
            continue
        lines.append(f"COPY public.derived_{table} ({', '.join(cols)}) FROM stdin;")
        for values in rows[table]:
            lines.append("\t".join(map(str, values)))
        lines.append("\\.")
    return gzip.compress(("\n".join(lines) + "\n").encode())


def wait(index):
    end = time.monotonic() + 10
    while index.state()["running"] and time.monotonic() < end:
        time.sleep(.02)
    assert not index.state()["running"]
    return index.state()


def install(client, index, data, day=DAY):
    res = client.post(API + "/file", files={"file": (f"r18dotdev_dump_{day}.sql.gz", data)})
    assert res.is_success
    return wait(index)


def test_first_install_no_network_offline_both_readers_and_reversible_removal(api, monkeypatch):
    client, ctx = api
    index = ctx.scraper.r18
    assert not client.get(API).json()["ready"]
    index.minimum = 1
    status = install(client, index, pack())
    assert status["ready"] and status["total"] == 1 and not status["auto_update"]
    hit = index.lookup("sky-012")
    # N43 applies to offline data too. Only the short suffix can vary.
    assert index.lookup("SKY-12") == hit and hit["dvd_id"] == "SKY-012"
    assert not index.lookup("SKY-0012") and not index.lookup("OTHER-12")
    assert hit["comment_ja"] == "第一行\n第二行"
    assert hit["jacket_thumb_url"] == "" and "outside.invalid" not in str(hit)
    assert len(hit["gallery"]) == 1
    assert [a["name_kanji"] for a in hit["actresses"]] == ["甲", "乙"]
    with ctx.db.catalog_db() as conn:
        assert not conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
    def fail(*args, **kwargs):
        pytest.fail("An offline match must not contact the network.")
    monkeypatch.setattr(ctx.scraper._adapters["r18dev"], "fetch", fail)
    monkeypatch.setattr(ctx.search_curate, "_http_fetch", fail)
    monkeypatch.setattr(ctx.search_curate, "_provider_ok", lambda name: False)
    ctx.scraper.breaker.record_failure("r18dev", "example", immediate_trip=True)
    results, errors, trace = ctx.scraper.fetch_sources_with_telemetry("SKY-012", only_sources=["r18dev"])
    record = results["r18dev"]
    assert not errors and trace[0]["status"] == "offline_hit"
    assert record.title == "海岸" and record.runtime_sec == 89*60 and record.studio == "晴天"
    assert record.series == "风筝" and record.director == "丙"
    assert not ctx.scraper.breaker.is_available("r18dev")
    card = {"number": "SKY-012"}
    ctx.search_curate._enrich_r18dev(card)
    assert card["runtime"] == 89 and card["tags"] == ["旅行"]
    assert client.post(API, json={"action": "auto_on"}).json()["auto_update"]
    assert OfflineR18(ctx.db, None).state()["auto_update"]
    assert not client.post(API, json={"action": "remove"}).json()["ready"]
    assert not index.lookup("SKY-012") and not index.state()["auto_update"]


def test_bad_package_or_conflict_preserves_active_index_and_cleans_work(api):
    client, ctx = api
    index = ctx.scraper.r18
    index.minimum = 1
    assert install(client, index, pack())["ready"]
    for data in (b"bad data", pack()[:100], pack(bad=True)):
        status = install(client, index, data, "2026-12-16")
        assert status["stage"] == "failed" and status["version"] == DAY
        assert index.lookup("SKY-012")["title_ja"] == "海岸"
        assert {f.name for f in index.root.iterdir()} == {"index.db", "update.json"}
    assert install(client, index, pack(duplicate=True), "2026-12-16")["total"] == 2
    assert not index.lookup("SKY-012")
    assert not index.lookup("SKY-12")
    assert client.post(API + "/file", files={"file": ("other.sql.gz", pack())}).status_code == 409


def test_ambiguous_exact_number_does_not_fall_through_to_alternate_padding(api):
    import sqlite3
    from contextlib import closing
    client, ctx = api
    index = ctx.scraper.r18
    index.minimum = 1
    assert install(client, index, pack())["ready"]
    with closing(sqlite3.connect(index.index)) as db, db:
        body = db.execute("SELECT body FROM movies WHERE code='SKY-012'").fetchone()[0]
        db.executemany("INSERT INTO movies(code,body) VALUES('SKY-12',?)", [(body,)] * 13)
    assert not index.lookup("SKY-12")
    assert index.lookup("SKY-012")["dvd_id"] == "SKY-012"


def test_cancellation_no_race_and_no_privileged_actions_for_viewer(api, monkeypatch):
    client, ctx = api
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json=credentials).is_success
    viewer = _login(client, credentials)
    assert client.post(API, json={"action": "download"}, headers=viewer).status_code == 403
    assert client.get(API, headers=viewer).status_code == 403
    assert client.post(API+"/file", files={"file": ("x", b"bad")}, headers=viewer).status_code == 403
    index = ctx.scraper.r18
    index.minimum = 1
    installed = install(client, index, pack())
    assert installed["ready"]
    released = threading.Event()
    monkeypatch.setattr(index, "_latest", lambda: (released.wait(3), ("2026-12-16", 1, ""))[1])
    assert client.post(API, json={"action": "download"}).json()["running"]
    assert client.post(API, json={"action": "download"}).status_code == 409
    assert client.post(API, json={"action": "remove"}).status_code == 409
    assert index.lookup("SKY-012")["title_ja"] == "海岸"
    client.post(API, json={"action": "cancel"})
    released.set()
    assert wait(index)["stage"] == "cancelled"
    assert index.lookup("SKY-012")["title_ja"] == "海岸"


def test_directory_uses_only_known_names_and_latest_not_first():
    def row(date):
        return f"<Contents><Key>dumps/r18dotdev_dump_{date}.sql.gz</Key><Size>400</Size></Contents>"
    xml = f"<ListBucketResult xmlns='urn:test'>{row('2026-12-01')}{row(DAY)}{row('2026-12-08')}</ListBucketResult>"
    assert newest_package(xml.encode())[:2] == (DAY, 400)
    with pytest.raises(idx.InvalidDump):
        newest_package(xml.replace("dumps/", "https://other.invalid/dumps/").encode())


def test_radar_network_failures_are_distinct_and_private(api, monkeypatch):
    from server.ai import search_and_curate as service
    _, ctx = api
    for exc, reason in ((httpx.ConnectTimeout("secret"), "超时"),
                        (ssl.SSLCertVerificationError("secret"), "证书"),
                        (PermissionError("secret"), "地址"),
                        (httpx.ProxyError("secret"), "代理")):
        def fail(*a, **kw):
            raise exc
        monkeypatch.setattr(service, "public_fetch", fail)
        code, error = ctx.search_curate._http_fetch("https://sample.invalid/")
        assert code == 0 and reason in error and "secret" not in error
