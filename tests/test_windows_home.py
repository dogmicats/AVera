"""Windows home sharing. Real TCP/UDP on loopback, simulated network profile only."""
import asyncio
import ipaddress
import json
import socket

import httpx
import pytest

from deploy.upgrade.activity import Admission
from tools.release_files import browser_notices
from test_local_copies import prepare, sample
from test_subscription_inventory import api
from server.app import create_app
from server.config import AveraSettings
from server.network import windows_home as lan
from server.network.discovery import probe_udp_discovery


def port(kind):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.2", 0))
        return sock.getsockname()[1]


def test_trusted_profile_boundary():
    row = dict(network="home", adapter="nic", index=3, ip="192.168.1.5", bits=24, name="Home")
    def parse(**kw):
        return lan.profiles(json.dumps({**row, **kw}), {"nic": kw.get("network", "home")})
    first, = parse().values()
    assert first.accepts("192.168.1.25")
    assert not any(first.accepts(x) for x in ["192.168.1.255", "192.168.1.0", "192.168.2.5", "8.8.8.8"])
    assert first.key in parse(ip="192.168.1.6")
    assert first.key not in parse(network="cafe")
    assert not parse(network=None)
    assert first.key not in parse(adapter="other")
    assert not parse(ip="203.0.113.5") and not parse(bits=8) and not parse(index=0)


def test_dotted_browser_dependency_notices(tmp_path):
    web = tmp_path / "apps/web"
    package = web / "node_modules/qrcode.react"
    package.mkdir(parents=True)
    record = {"name": "qrcode.react", "version": "4.2.0"}
    (package / "package.json").write_text(json.dumps(record))
    (package / "LICENSE").write_text("fixture")
    for name in ["qrcode.react", "../qrcode.react", "qrcode..react", "."]:
        lock = {"packages": {"": {"dependencies": {name: "4.2.0"}}, "node_modules/" + name: record}}
        (web / "package-lock.json").write_text(json.dumps(lock))
        if name == "qrcode.react":
            assert browser_notices(tmp_path)["notices/qrcode.react/LICENSE"] == b"fixture"
        else:
            with pytest.raises(ValueError):
                browser_notices(tmp_path)


def test_home_playback(api, sample, tmp_path, monkeypatch):
    client, ctx = api
    _, _, _, sid = prepare(api, tmp_path, sample)
    key = "e" * 64
    item = lan.Network(key, "lab", 1, ipaddress.IPv4Interface("127.0.0.2/8"))
    monkeypatch.setattr(lan.ProfileReader, "__call__", lambda self: {key: item})
    # Isolated settings use a fresh TCP and UDP port, never the daily defaults.
    monkeypatch.setattr(lan.HomeSharing, "_discover", unavailable_udp)
    home = ctx.lan_discovery.home = lan.HomeSharing(client.app)
    home.port = port(socket.SOCK_STREAM)
    gate = Admission(client.app, tmp_path, blocked=False)
    gate.bind()

    async def check():
        try:
            await home.change(key)
            async with httpx.AsyncClient(base_url=home.url, trust_env=False) as phone:
                path = f"/api/v1/media/play/{sid}"
                assert (await phone.get(path)).status_code in (401, 403)
                for offset in (0, len(sample)//2, len(sample)-512):
                    res = await phone.get(path, headers={
                        "Authorization": client.headers["Authorization"],
                        "Range": f"bytes={offset}-{offset+511}",
                    })
                    assert res.status_code == 206 and res.content == sample[offset:offset+512]
                assert gate.observe(freeze=True)["playback"] >= 1 and not gate.blocked
        finally:
            await home.stop()

    asyncio.run(check())


async def unavailable_udp(self, profile):
    raise OSError("UDP unavailable in this test")


def test_windows_home(tmp_path, monkeypatch):
    asyncio.run(run_home(tmp_path, monkeypatch))


async def run_home(root, monkeypatch):
    monkeypatch.setenv("AVERA_DEPLOYMENT", "windows")
    monkeypatch.delenv("AVERA_UPGRADE_CONNECTION", raising=False)
    cfg = AveraSettings(db_dir=root / "db", assets_dir=root / "assets", plugins_dir=root / "plugins",
                        host="127.0.0.1", port=port(socket.SOCK_STREAM), cookie_secure=False,
                        discovery_udp_port=port(socket.SOCK_DGRAM), discovery_enabled=False,
                        discovery_mdns_enabled=False, watchdog_interval_sec=0,
                        wan_url="https://example.invalid", discovery_share_wan=True,
                        signing_secret="local-only-windows-home-test", sandbox_mode=False)
    key = "a" * 64
    def profile(ip):
        return lan.Network(key, "家庭网络", 1, ipaddress.IPv4Interface(ip + "/8"))
    choices = {key: profile("127.0.0.2")}
    monkeypatch.setattr(lan.ProfileReader, "__call__", lambda self: choices.copy())
    app = create_app(cfg)
    ctx = app.state.ctx
    if lan.os.name == "nt":
        assert ctx.lan_discovery.home
    home = ctx.lan_discovery.home = lan.HomeSharing(app)
    local = f"http://127.0.0.1:{cfg.port}"
    auth = dict(username="admin", password="LocalTestOnly123!")
    path = "/api/v1/network/home"
    header = {"X-AVera-Home": "1"}
    async def probe():
        return await asyncio.to_thread(probe_udp_discovery, "127.0.0.2", cfg.discovery_udp_port,
                                       timeout=.2, nonce="abc")
    async def offline(ip):
        with pytest.raises(OSError):
            await asyncio.wait_for(asyncio.open_connection(ip, cfg.port), timeout=4)
    try:
        await home.start()
        assert not home.selected and not home.active and not await probe()
        with pytest.raises(ValueError):
            await home.change(key)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 54321)),
                                     base_url=local, trust_env=False) as pc:
            async def switch(value, headers=header):
                return await pc.put(path, headers=headers, json={"network": value})
            assert (await switch(key)).status_code in (401, 403)
            (await pc.post("/api/v1/auth/setup", json=auth)).raise_for_status()
            login = await pc.post("/api/v1/auth/login", json={**auth, "device_type": "cli", "device_name": "test"})
            pc.headers["Authorization"] = "Bearer " + login.json()["bearer_token"]
            pc.cookies.clear()
            before = (await pc.get("/api/v1/network/discovery")).json()["home"]
            assert before["local"] and not before["enabled"] and before["networks"][0]["key"] == key
            for bad in [{}, {**header, "Origin": "https://example.invalid"}, {**header, "Host": "evil.invalid"},
                        {**header, "X-Forwarded-For": "127.0.0.1"}]:
                assert (await switch(key, bad)).status_code == 403
            assert (await switch("b"*64)).status_code == 400
            assert not home.selected
            gate = Admission(app, root, blocked=False)
            gate.bind()
            result = (await switch(key)).raise_for_status().json()
            assert result["active"] and result["discovery"], result
            found, = await probe()
            assert found["advertise_url"] == result["address"] and found["nonce"] == "abc"
            assert "wan_url" not in found and not found["setup_required"]
            async with httpx.AsyncClient(base_url=result["address"], trust_env=False) as phone:
                assert (await phone.get("/api/v1/auth/me")).status_code == 401
                assert (await phone.get("/api/v1/discover")).json()["server_id"] == found["server_id"]
                for extra in [{"Host": "evil.invalid"}, {"Origin": "http://example.invalid"},
                              {"X-Forwarded-For": "127.0.0.1"}]:
                    assert (await phone.get("/api/v1/health", headers=extra)).status_code == 403
                assert (await phone.post("/api/v1/auth/setup", json=auth)).status_code == 403
                login = await phone.post("/api/v1/auth/login", json={**auth, "device_type": "cli", "device_name": "phone"})
                phone.headers["Authorization"] = "Bearer " + login.json()["bearer_token"]
                phone.cookies.clear()
                assert (await phone.get("/api/v1/auth/me")).status_code == 200
                assert not (await phone.get("/api/v1/network/discovery")).json()["home"]["local"]
                assert (await phone.put(path, json={"network": ""}, headers=header)).status_code == 403
                gate.blocked = True
                assert (await phone.get("/api/v1/health")).status_code == 503
                gate.blocked = False
                choices.clear()
                home.checked = 0.
                await home.refresh()
                assert not home.active and home.selected
                assert not await probe()
                await offline("127.0.0.2")
            await home.stop()
            choices[key] = profile("127.0.0.3")
            home = ctx.lan_discovery.home = lan.HomeSharing(app)
            await home.start()
            await home.refresh()
            assert home.active == choices[key]
            assert (await switch("")).raise_for_status().json()["enabled"] is False
            await offline("127.0.0.3")
            assert (await pc.get("/api/v1/auth/me")).status_code == 200
            await home.stop()
            home = ctx.lan_discovery.home = lan.HomeSharing(app)
            await home.start()
            assert not home.selected
            # A legacy supervisor without the shared admission hook must not
            # accidentally open an independent listener during an upgrade.
            monkeypatch.setenv("AVERA_UPGRADE_CONNECTION", "isolated")
            ctx.home_admission = None
            with pytest.raises(ValueError):
                await home.change(key)
            assert not home.selected and not home.active
            ctx.home_admission = gate
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.bind(("127.0.0.3", cfg.discovery_udp_port))
                await home.change(key)
                assert home.active and home.issue and not home.udp
                await home.change("")
            with socket.socket() as occupied:
                occupied.bind(("127.0.0.3", cfg.port))
                occupied.listen()
                await home.change(key)
                assert not home.active and home.issue
                await home.change("")
            network = lan.Network("a"*64, "test", 1, ipaddress.IPv4Interface("10.0.0.4/24"), "nic")
            home.active = network
            monkeypatch.setattr(lan, "private_ids", lambda: {"nic": "other-home"})
            assert not await home.current(network)
            assert not home.active
    finally:
        await home.stop()
