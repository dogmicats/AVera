"""Discovery-only RSS feed parsing and pool ingestion (zero inline download links)."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from types import SimpleNamespace

import secrets
from fastapi.testclient import TestClient
import pytest

from server.app import create_app
from server.config import AveraSettings


def _build_manager(tmp_path: Path):
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=pdir,
        signing_secret=secrets.token_hex(32),
        discovery_enabled=False,
        sandbox_mode=True,
    ))
    with TestClient(app) as client:
        creds = {"username": "admin", "password": secrets.token_urlsafe(18)}
        assert client.post("/api/v1/auth/setup", json=creds).is_success
    ctx = app.state.ctx
    return ctx.db, ctx.pool, ctx.plugins


RSS_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>LTX 破解发现源</title>
    <item>
      <title>SSIS-369 自插入直到射精、永遠的騎乗位</title>
      <category>SSIS-369</category>
      <guid isPermaLink="false">ltx-SSIS-369</guid>
      <pubDate>Tue, 30 Dec 2026 01:00:00 +0000</pubDate>
      <enclosure url="https://pics.dmm.co.jp/mono/movie/adult/ssis369/ssis369pl.jpg" type="image/jpeg" length="20858199010" />
      <description><![CDATA[番号：SSIS-369
女优：坂道みる
片商：S1 NO.1 STYLE
发行日：2022-04-12
大小：19.43 GB
版本：破解 / LTX / 4K / 中字
来源：LTX（新片发现）]]></description>
    </item>
    <item>
      <title>420ERK-122 [LTX无码破解] 赤坂ちゃん(24)</title>
      <category>420ERK-122</category>
      <guid isPermaLink="false">ltx-420ERK-122</guid>
      <description><![CDATA[番号：420ERK-122
大小：4.50 GB
版本：破解 / LTX]]></description>
    </item>
  </channel>
</rss>
"""


def test_discovery_rss_without_links_extracts_rich_metadata_and_ingests(tmp_path, monkeypatch):
    db, pool, mgr = _build_manager(tmp_path)

    @contextmanager
    def fake_client(**_kw):
        class Resp:
            headers = {"X-LTX-Health": "ok"}
            text = RSS_SAMPLE
            def raise_for_status(self):
                return None
        class Cl:
            def get(self, _u):
                return Resp()
        yield Cl()

    monkeypatch.setattr(mgr, "_make_http_client", fake_client)

    captured = {}
    p_sub = tmp_path / "plugins" / "test-rss"
    p_sub.mkdir()
    (p_sub / "manifest.json").write_text(json.dumps({
        "id": "test-rss", "name": "测试发现源", "version": "1.0.0", "slot": "sources",
        "entry": "plugin.py", "default_enabled": True,
    }), encoding="utf-8")
    (p_sub / "plugin.py").write_text(
        "def setup(api):\n"
        "    def run(_p):\n"
        "        rows = api.fetch_rss_items('http://127.0.0.1:8767/ltx-all.xml')\n"
        "        items = []\n"
        "        for r in rows:\n"
        "            if not r.get('number'): continue\n"
        "            items.append({\n"
        "                'number': r['number'], 'title': r['title'], 'links': r['links'],\n"
        "                **({k: r[k] for k in ('cover','actors','studio','release_date','file_size','version_tags') if k in r})\n"
        "            })\n"
        "        res = api.ingest_pool(items, channel='rss:破解待下载')\n"
        "        return {'rows': rows, 'ing': res}\n"
        "    api.register_action('sync', run)\n",
        encoding="utf-8",
    )
    mgr.reload_all()
    resp = mgr.invoke_action("test-rss", "sync", {"user_id": 1}, is_admin=True)
    assert resp["ok"] is True, resp
    out = resp["result"]
    rows = out["rows"]
    assert len(rows) == 2
    assert rows[0]["number"] == "SSIS-369"
    assert rows[0]["links"] == []
    assert rows[0]["actors"] == ["坂道みる"]
    assert rows[0]["studio"] == "S1 NO.1 STYLE"
    assert rows[0]["release_date"] == "2022-04-12"
    assert "破解" in rows[0]["version_tags"] and "LTX" in rows[0]["version_tags"] and "4K" in rows[0]["version_tags"]
    assert rows[0]["cover"].startswith("https://pics.dmm.co.jp/")
    assert rows[1]["number"] == "420ERK-122"
    assert out["ing"]["inserted_new"] == 2

    listed = pool.list_pool(source_channel="rss_forum", state="review", limit=20, user_id=1)
    by_ck = {it["canonical_key"]: it for it in listed["items"]}
    assert "SSIS-369" in by_ck and "420ERK-122" in by_ck
    ssis = by_ck["SSIS-369"]
    assert ssis["cover"].startswith("/api/v1/pool/art/")
    assert ssis["actors"] == ["坂道みる"]
    assert ssis["studio"] == "S1 NO.1 STYLE"
    assert ssis["release_date"] == "2022-04-12"
    assert "破解" in (ssis["payload"].get("version_tags") or [])
    assert ssis["work"]["resource_state"] == "unsearched"


def test_discovery_rss_surfaces_upstream_verification_expiry(tmp_path, monkeypatch):
    _, _, mgr = _build_manager(tmp_path)

    @contextmanager
    def expired_client(**_kw):
        class Resp:
            headers = {"X-LTX-Health": "verification_required"}
            text = RSS_SAMPLE
            def raise_for_status(self):
                return None
        class Cl:
            def get(self, _u):
                return Resp()
        yield Cl()

    monkeypatch.setattr(mgr, "_make_http_client", expired_client)
    p_sub = tmp_path / "plugins" / "test-expired"
    p_sub.mkdir()
    (p_sub / "manifest.json").write_text(json.dumps({
        "id": "test-expired", "name": "过期检测", "version": "1.0.0", "slot": "sources",
        "entry": "plugin.py", "default_enabled": True,
    }), encoding="utf-8")
    (p_sub / "plugin.py").write_text(
        "def setup(api):\n"
        "    api.register_action('sync', lambda _p: api.fetch_rss_items('http://127.0.0.1:8767/ltx-all.xml'))\n",
        encoding="utf-8",
    )
    mgr.reload_all()
    resp = mgr.invoke_action("test-expired", "sync", {"user_id": 1}, is_admin=True)
    assert resp["ok"] is False
    assert "浏览器验证已过期" in resp["error"]
