"""HarmonyOS in-app update manifest & signed HAP delivery tests."""
from __future__ import annotations

import hashlib
import json
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from test_subscription_inventory import api


def test_unstaged_harmony_manifest_does_not_advertise_empty_download(api, monkeypatch):
    client, _ = api
    monkeypatch.delenv("AVERA_UPDATE_MANIFEST", raising=False)
    monkeypatch.delenv("AVERA_HARMONY_RELEASE_DIR", raising=False)

    res = client.get("/api/user/update/manifest")
    assert res.is_success
    body = res.json()
    assert body["server"]["version"]
    assert body["client"]["available"] is False
    # Must remain truthy for legacy schema checks while never exceeding an installed 1.x version
    assert body["client"]["version"] == "0.0.0"
    assert body["client"]["url"] == ""
    assert body["client"]["sha256"] == ""


def test_staged_harmony_hap_serves_signed_manifest_and_verified_download(api, tmp_path, monkeypatch):
    client, ctx = api
    monkeypatch.delenv("AVERA_UPDATE_MANIFEST", raising=False)
    rel_dir = tmp_path / "harmony_rel"
    rel_dir.mkdir()
    monkeypatch.setenv("AVERA_HARMONY_RELEASE_DIR", str(rel_dir))

    hap_bytes = b"PK\x03\x04" + b"harmony-signed-hap-payload-" * 4096
    digest = hashlib.sha256(hap_bytes).hexdigest()
    (rel_dir / f"{digest}.hap").write_bytes(hap_bytes)
    (rel_dir / "harmony.json").write_text(
        json.dumps({
            "version": "1.0.2",
            "code": 1000002,
            "size": len(hap_bytes),
            "sha256": digest,
            "published_at": "2026-12-30 19:35",
            "notes": "修复订阅发现源与鸿蒙内置更新下载。",
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    res = client.get("/api/user/update/manifest", headers={"Host": "192.0.2.41:8780"})
    assert res.is_success
    body = res.json()
    c_info = body["client"]
    assert c_info["available"] is True
    assert c_info["version"] == "1.0.2"
    assert c_info["code"] == 1000002
    assert c_info["size"] == len(hap_bytes)
    assert c_info["sha256"] == digest
    assert body["published_at"] == "2026-12-30 19:35"
    assert c_info["url"].startswith("http://192.0.2.41:8780/api/user/update/harmony/" + digest + "?")

    # HarmonyOS system request.agent downloads the signed URL without Authorization headers
    parsed = urlsplit(c_info["url"])
    rel_url = f"{parsed.path}?{parsed.query}"
    with TestClient(client.app) as anon:
        head_resp = anon.head(rel_url)
        assert head_resp.status_code == 200
        assert head_resp.headers["content-length"] == str(len(hap_bytes))

        dl_resp = anon.get(rel_url)
        assert dl_resp.status_code == 200
        assert dl_resp.content == hap_bytes
        assert hashlib.sha256(dl_resp.content).hexdigest() == digest

        # Tampered signature or arbitrary query param rejected
        assert anon.get(f"{parsed.path}?exp=9999999999&sig=bad").status_code == 401
        assert anon.get(f"{rel_url}&extra=1").status_code == 400

        # Tampered file bytes on disk rejected
        (rel_dir / f"{digest}.hap").write_bytes(hap_bytes[:-1] + b"X")
        ctx.search_stats_tier._verified_hap_stamp = None
        assert anon.get(rel_url).status_code == 409
