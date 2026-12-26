"""Mobile releases are voluntary, authenticated reads. They cannot update the server."""
import hashlib
import json
import os
import secrets
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from server import phone_releases as releases
from test_subscription_inventory import _login, api

ENDPOINT = "/api/v1/update/client/android"


@pytest.fixture
def channel(tmp_path, monkeypatch):
    folder = tmp_path / "mobile"
    folder.mkdir()
    key = Ed25519PrivateKey.generate()
    monkeypatch.setenv("AVERA_CLIENT_RELEASES", str(folder))
    monkeypatch.setenv("AVERA_CLIENT_PUBLIC_KEY", key.public_key().public_bytes_raw().hex())
    apk = b"PK\x03\x04" + b"test data" * 65536
    target = hashlib.sha256(apk).hexdigest()
    (folder / (target + ".apk")).write_bytes(apk)
    data = dict(format="avera-android-v1", package=releases.PACKAGE, code=7, version="1.2.0-rc1",
                notes="本机安装说明\n" + "长" * 512, min_sdk=24, abis=["arm64-v8a", "x86_64"],
                size=len(apk), sha256=target, signer="b" * 64, expires=int(time.time())+1800,
                servers=[releases.VERSION])

    def publish(raw=None):
        raw = raw or json.dumps(data, ensure_ascii=False).encode("utf8")
        (folder / "android.json").write_bytes(raw)
        (folder / "android.sig").write_bytes(key.sign(releases.SIGNING_CONTEXT + raw))

    publish()
    return folder, data, apk, publish


def test_no_release_does_not_infer_android_version_or_enable_server(api, monkeypatch, tmp_path):
    client, _ = api
    for name in ("AVERA_CLIENT_RELEASES", "AVERA_CLIENT_PUBLIC_KEY", "AVERA_UPGRADE_CONNECTION"):
        monkeypatch.delenv(name, raising=False)
    legacy = tmp_path / "custom.json"
    legacy.write_text('{"client":{"version":"99.99.99","code":1000}}')
    monkeypatch.setenv("AVERA_UPDATE_MANIFEST", str(legacy))
    assert client.get("/api/v1/update/manifest").json()["client"]["version"] == "99.99.99"
    assert client.get(ENDPOINT).json() == {"status": "unpublished"}
    assert client.get(ENDPOINT + "/" + "1" * 64).status_code == 409
    assert client.post(ENDPOINT).status_code == 405
    assert not client.get("/api/v1/update/server").json()["paired"]
    client.headers.clear()
    client.cookies.clear()
    assert client.get(ENDPOINT).status_code == 401


def test_viewer_can_only_get_signed_mobile_artifact(api, channel):
    client, ctx = api
    folder, data, apk, publish = channel
    credentials = {"username": "reader", "password": secrets.token_hex(16)}
    assert client.post("/api/v1/auth/users", json={**credentials, "role": "viewer"}).is_success
    client.headers.update(_login(client, credentials))
    reply = client.get(ENDPOINT)
    assert reply.json()["status"] == "available"
    assert "servers" not in reply.json()["release"] and str(folder) not in reply.text
    assert reply.json()["release"]["notes"] == data["notes"]
    path = ENDPOINT + "/" + data["sha256"]
    compressed = client.get(path, headers={"Accept-Encoding": "gzip"})
    assert compressed.content == apk and "no-store" in compressed.headers["cache-control"]
    result = client.get(path, headers={"Accept-Encoding": "identity"})
    assert result.content == apk
    assert result.headers["content-length"] == str(len(apk))
    assert "no-store" in result.headers["cache-control"]
    assert client.get(path + "?url=anything").status_code == 400
    assert client.get(ENDPOINT + "/unknown").status_code == 404
    assert client.get("/api/v1/update/server").status_code == 403
    assert client.post("/api/v1/update/server", json={}).status_code == 403
    data["servers"] = ["0.0.0-unsupported"]
    publish()
    assert client.get(ENDPOINT).json() == {"status": "incompatible"}
    assert client.get(path).status_code == 409
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_wrong_bytes_switched_release_and_revoked_key_are_rejected(api, channel, monkeypatch):
    client, _ = api
    folder, data, apk, publish = channel
    digest = data["sha256"]
    path = ENDPOINT + "/" + digest
    assert client.get(ENDPOINT).is_success
    (folder / (digest + ".apk")).write_bytes(apk[:-1] + b"X")
    assert client.get(path).status_code == 503
    other = apk + b"x"
    data.update(sha256=hashlib.sha256(other).hexdigest(), size=len(other))
    (folder / (data["sha256"] + ".apk")).write_bytes(other)
    publish()
    assert client.get(path).status_code == 409
    assert client.get(ENDPOINT + "/" + data["sha256"]).content == other
    (folder / "android.sig").write_bytes(b"0" * 64)
    assert client.get(ENDPOINT).status_code == 503
    publish()
    monkeypatch.setenv("AVERA_CLIENT_PUBLIC_KEY", "0" * 64)
    reply = client.get(ENDPOINT)
    assert reply.status_code == 503 and "android.json" not in reply.text and str(folder) not in reply.text


@pytest.mark.parametrize(("name", "value"), [
    ("code", True), ("size", 0), ("size", 2**31), ("version", "../bad"),
    ("package", "another.package"), ("min_sdk", "24"), ("abis", ["x86_64", "x86_64"]),
    ("abis", []), ("servers", ["*"]), ("expires", 1), ("sha256", "../other"),
    ("signer", None), ("url", "should never use"), ("notes", "\u202e"), ("notes", "a"*1601),
])
def test_even_a_signed_manifest_cannot_bypass_shape_or_limits(channel, name, value):
    folder, data, _, publish = channel
    data[name] = value
    publish()
    with pytest.raises((ValueError, TypeError)):
        releases.current()


def test_signed_duplicate_key_and_alias_do_not_select_other_files(channel):
    folder, data, _, publish = channel
    publish(raw=b'{"code":70,' + json.dumps(data).encode()[1:])
    with pytest.raises(ValueError, match="duplicate"):
        releases.current()
    publish()
    artifact = folder / (data["sha256"] + ".apk")
    os.link(artifact, folder / "another")
    with pytest.raises(ValueError, match="invalid release object"):
        releases.current()


def test_managed_root_needs_the_installer_key_and_bound_path(channel, monkeypatch, tmp_path):
    folder, data, apk, _ = channel
    public = bytes.fromhex(os.environ["AVERA_CLIENT_PUBLIC_KEY"])
    for key in ("AVERA_CLIENT_PUBLIC_KEY", "AVERA_CLIENT_RELEASES"):
        monkeypatch.delenv(key)
    root = tmp_path / "manager"
    (root / "repository").mkdir(parents=True)
    monkeypatch.setenv("AVERA_UPGRADE_CONNECTION", str(root / "channel"))
    assert releases.current() is None
    folder.rename(root / "repository/android")
    (root / "release.pub").write_bytes(public)
    item = releases.current()
    assert item.compatible and item.data == data
    with item.verified_stream() as stream:
        assert stream.read() == apk
