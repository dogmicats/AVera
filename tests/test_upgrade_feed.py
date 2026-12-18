"""Local, authenticated release fixtures only. No vendor server or real signing credentials."""
import http.client
import io
import json
from pathlib import Path
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.upgrade.feed import Repository, Deferred, location
from deploy.upgrade.installer import Installation, initialize, architecture
from deploy.upgrade.packages import read_release
from test_upgrade_installation import package


class FakeConnection:
    def __init__(self, data):
        self.data = data

    def request(self, method, path, headers):
        assert method == "GET" and path.startswith("/updates/") and "Authorization" not in headers
        assert set(headers) <= {"Accept-Encoding", "Connection", "Range"}
        self.name = path.split("/")[-1]
        self.start = int(headers.get("Range", "bytes=0-")[6:-1])
        self.data["calls"].append((self.name, self.start))

    def getresponse(self):
        raw = (self.data["source"] / self.name).read_bytes()
        reply = io.BytesIO(raw[self.start:])
        reply.status = 206 if self.start else 200
        headers = {"Content-Length": str(len(raw) - self.start)}
        if self.start:
            headers["Content-Range"] = f"bytes {self.start}-{len(raw)-1}/{len(raw)}"
        if self.name.endswith(".zip"):
            self.data.get("alter", lambda *_: None)(reply, headers)
        reply.getheader = headers.get
        return reply

    def close(self):
        pass


@pytest.fixture
def releases(tmp_path, monkeypatch):
    repo = tmp_path.resolve() / "hosted"
    repo.mkdir()
    key = Ed25519PrivateKey.generate()
    previous = package(repo, key, "0.0.1")
    root = tmp_path.resolve() / "managed"
    initialize(root, key.public_key().public_bytes_raw(), repo, previous,
               feed="https://updates.example.org/updates/", reserve=4096)

    def publish(version="0.0.2", *, old=previous):
        target = package(repo, key, version, source=[old], extra={"server/sample.py": b"\n" * 312000})
        channel = json.dumps(dict(product="AVera", arch=architecture(), target=target, expires=int(time.time())+7200)).encode()
        (repo / "channel.json").write_bytes(channel)
        (repo / "channel.sig").write_bytes(key.sign(channel))
        return target

    target = publish()
    events = {"source": repo, "calls": []}
    monkeypatch.setattr(Repository, "_connect", lambda self: FakeConnection(events))
    app = Installation(root)
    feed = app.feed
    assert feed.poll(previous, idle=False) is None and not events["calls"]
    edition, release = feed.poll(previous, idle=True)
    assert edition.target == target and not release.artifact.exists()
    assert len(events["calls"]) == 4 and all(not name.endswith(".zip") for name, _ in events["calls"])
    return app, previous, target, release, events, publish


@pytest.mark.parametrize("origin", ["file:///tmp/", "http://example.org/daily/", "https://example.org/update",
                                     "https://me@example.org/", "https://example.org/?other", "https://example.org/../",
                                     "https://example.org/a%2fb/", "https://example.org:99999/"])
def test_trust_is_not_a_user_link(origin):
    with pytest.raises(ValueError):
        location(origin)


def test_offer_survives_app_restart_and_a_new_release_does_not_replace_the_selected_one(releases):
    app, previous, target, release, events, publish = releases
    with pytest.raises(Deferred) as chunk:
        app.feed.obtain(release, available=lambda: True, burst=1024)
    assert chunk.value.reason["received"] == 1024
    assert not release.artifact.exists()
    publish("0.0.3")
    other = Installation(app.root)
    result = other.feed.poll(previous, pending=target, idle=True)
    assert result[0].target == target
    assert other.offers(previous)[0] == target
    other.feed.obtain(release, available=lambda: True)
    assert events["calls"][-1] == (target + ".zip", 1024)
    assert read_release(app.repo, target, app.key, app.arch) == result
    assert not app.feed.part.exists() and not app.feed.marker.exists()
    requests = len(events["calls"])
    app.feed.obtain(release, available=lambda: True)
    assert len(events["calls"]) == requests
    assert app.runtime.current() == previous


@pytest.mark.parametrize("fault", ["redirect", "encoding", "changed", "ignore", "missing", "busy", "disconnect"])
def test_incomplete_or_misdirected_release_never_replaces_the_previous_version(releases, fault):
    app, previous, target, release, events, _ = releases
    with pytest.raises(Deferred):
        app.feed.obtain(release, available=lambda: True, burst=4096)
    old = (app.repo / (previous + ".zip")).read_bytes()

    def problem(reply, headers):
        if fault == "redirect":
            reply.status = 302
            headers["Location"] = "https://elsewhere.invalid/stage"
        elif fault == "encoding":
            headers["Content-Encoding"] = "gzip"
        elif fault == "changed":
            headers["Content-Range"] = "bytes 0-8/9"
        elif fault == "ignore":
            reply.status = 200
        elif fault == "missing":
            headers.pop("Content-Length")
        elif fault == "busy":
            reply.status = 429
            headers["Retry-After"] = "900"
        else:
            raise http.client.RemoteDisconnected()

    events["alter"] = problem
    with pytest.raises(Deferred if fault in {"busy", "disconnect"} else ValueError) as err:
        app.feed.obtain(release, available=lambda: True)
    if fault == "busy":
        assert err.value.reason["until"] >= int(time.time()) + 898
    assert app.feed.part.stat().st_size == 4096 and not release.artifact.exists()
    assert (app.repo / (previous + ".zip")).read_bytes() == old and app.runtime.current() == previous


def test_changed_bytes_detected_at_publish(releases):
    app, previous, target, release, events, _ = releases
    remote = events["source"] / (target + ".zip")
    data = remote.read_bytes()
    remote.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(ValueError, match="package"):
        app.feed.obtain(release, available=lambda: True)
    assert not release.artifact.exists() and not app.feed.part.exists()
    assert app.runtime.current() == previous


def test_manifest_is_not_requested_after_untrusted_channel(releases):
    app, prev, target, release, events, _ = releases
    channel = events["source"] / "channel.json"
    channel.write_bytes(channel.read_bytes() + b" ")
    events["calls"].clear()
    app.feed.next_check = 0
    assert app.feed.poll(prev, idle=True) is None and app.feed.issue == "untrusted"
    assert events["calls"] == [("channel.json", 0), ("channel.sig", 0)]
    assert app.runtime.current() == prev and not release.artifact.exists()


def test_download_cleanup_reuses_only_marked_space_and_keeps_recovery_sources(releases):
    from deploy.upgrade.packages import atomic, prepare_tree
    from deploy.upgrade.recovery import clone_live, seal
    from test_upgrade_installation import fill

    app, bootstrap, target, _, events, publish = releases
    feed, runtime = app.feed, app.runtime
    fill(runtime.live)
    versions = []
    for version in range(2, 10):
        if version > 2:
            target = publish(f"0.0.{version}")
        feed.next_check = 0
        edition, package = feed.poll(bootstrap, idle=True)
        assert edition.target == target
        feed.obtain(package, available=lambda: True)
        prepare_tree(runtime.versions, package, edition)
        versions.append(target)
        if version in (2, 3):
            directory = runtime._slot(str(version)*32)
            runtime.storage.allocate(directory)
            clone_live(runtime.live, directory / "original")
            checksum = seal(directory, directory / "original", target, runtime._metadata())
            atomic(directory / "expected", checksum.encode())
            runtime.storage.confirm(directory)
        if version == 4:
            atomic(app.root / "active.json", json.dumps(dict(target=target, previous=versions[1],
                                                           checkpoint="3"*32)).encode())
        assert len(list(app.repo.glob("*.download"))) <= 5
    assert len(list(app.repo.glob("*.zip"))) == 6
    for target in [bootstrap, *versions[:3], versions[-1]]:
        read_release(app.repo, target, app.key, app.arch, installed=True)
    assert not (runtime.versions / versions[3]).exists()
    assert not (app.repo / (versions[3]+".zip")).exists()
    assert len(list(runtime.versions.iterdir())) == 5


@pytest.mark.parametrize("issue", ["foreign", "signature", "recovery", "marker", "busy"])
def test_retention_blocks_instead_of_discarding_unknown_data(releases, monkeypatch, issue):
    from deploy.upgrade.packages import prepare_tree
    import deploy.upgrade.cache as cache
    app, bootstrap, installed, release, events, publish = releases
    feed, runtime = app.feed, app.runtime
    feed.obtain(release, available=lambda: True)
    monkeypatch.setattr(cache, "_LIMIT", 1)
    edition, initial = read_release(app.repo, installed, app.key, app.arch)
    tree = prepare_tree(runtime.versions, initial, edition)
    if issue == "foreign":
        (tree / "private").mkdir()
    if issue == "signature":
        (app.repo / (installed+".sig")).write_bytes(bytes(64))
    if issue == "recovery":
        (runtime.slots / "unknown").mkdir()
    if issue == "marker":
        (app.repo / (installed+".download")).write_bytes(bytes(32))
    publish("0.0.3")
    feed.next_check = 0
    _, update = feed.poll(bootstrap, idle=True)
    calls = len(events["calls"])
    with pytest.raises(Deferred) as block:
        feed.obtain(update, available=lambda: issue != "busy")
    assert block.value.reason["handover" if issue == "busy" else "capacity"] == 1
    assert len(events["calls"]) == calls and release.artifact.is_file() and tree.is_dir()
    assert not update.artifact.exists()
    assert read_release(app.repo, bootstrap, app.key, app.arch)[0].target == bootstrap


def test_limit_date_and_space_shortfall(releases, monkeypatch):
    from email.utils import formatdate
    from types import SimpleNamespace
    from deploy.upgrade.feed import retry_seconds
    app, previous, _, release, events, _ = releases
    assert 7200 <= retry_seconds(formatdate(time.time()+7201, usegmt=True)) <= 7203
    assert retry_seconds("soon") == 300
    monkeypatch.setattr("deploy.upgrade.feed.shutil.disk_usage", lambda p: SimpleNamespace(free=4096))
    with pytest.raises(Deferred) as block:
        app.feed.obtain(release, available=lambda: True)
    assert block.value.reason["shortfall"] == (events["source"] / release.artifact.name).stat().st_size
    assert not app.feed.part.exists() and app.runtime.current() == previous
