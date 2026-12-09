"""Integration Tests for Emby-Grade Zero-Config LAN Auto-Discovery (DESIGN_CLIENTS_PARITY.md §4.3.1).

Verifies real UDP socket discovery (`AVERA_DISCOVER_V1`), zero-login privacy redline on
`GET /api/v1/discover`, permanent `server_id` persistence, `AVERA_ADVERTISE_URL` & opt-in
`wan_url`, runtime + env kill-switch (`AVERA_DISCOVERY_ENABLED=0`), and RFC 6762 mDNS
wire encoding/decoding.
"""

from __future__ import annotations

import socket
import struct
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.network.discovery import (
    _encode_dns_name,
    build_mdns_response_packet,
    parse_mdns_questions,
    probe_udp_discovery,
)


def _make_app(
    tmp_path: Path,
    *,
    discovery_enabled: bool = True,
    udp_port: int = 0,
    mdns_enabled: bool = False,
    server_name: str = "",
    advertise_url: str = "",
    wan_url: str = "",
    share_wan: bool = False,
):
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="lan-discovery-test-secret",
        cookie_secure=False,
        sandbox_mode=True,
        sandbox_limit=100,
        watchdog_interval_sec=3600.0,
        discovery_enabled=discovery_enabled,
        discovery_udp_port=udp_port,
        discovery_mdns_enabled=mdns_enabled,
        discovery_share_wan=share_wan,
        server_name=server_name,
        advertise_url=advertise_url,
        wan_url=wan_url,
    )
    return create_app(cfg)


def test_zero_login_discover_privacy_redline_and_permanent_server_id(tmp_path: Path) -> None:
    app1 = _make_app(tmp_path, udp_port=0, mdns_enabled=False)
    with TestClient(app1) as client:
        # Before initial setup: setup_required is True, zero auth needed
        r0 = client.get("/api/v1/discover")
        assert r0.status_code == 200, r0.text
        d0 = r0.json()
        assert d0["service"] == "AVera"
        assert d0["server_id"].startswith("avera-")
        assert d0["port"] == 8780
        assert d0["sandbox_mode"] is True
        assert d0["setup_required"] is True
        assert set(d0.keys()) == {
            "service",
            "server_id",
            "server_name",
            "version",
            "port",
            "sandbox_mode",
            "setup_required",
        }
        first_server_id = d0["server_id"]

        # Create admin user + seed private movie title -> MUST NEVER leak into /api/v1/discover!
        r_set = client.post(
            "/api/v1/auth/setup",
            json={"username": "private_owner_name", "password": "StrongPassword123!"},
        )
        assert r_set.status_code == 200
        with app1.state.ctx.db.catalog_db() as cconn:
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) "
                "VALUES('SECRET-999','SECRET-999','绝密私人片名','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
            )

        r1 = client.get("/api/v1/discover")
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["setup_required"] is False
        assert d1["server_id"] == first_server_id
        raw_txt = r1.text
        assert "private_owner_name" not in raw_txt
        assert "SECRET-999" not in raw_txt
        assert "绝密私人片名" not in raw_txt
        assert "library_count" not in d1 and "item_count" not in d1

    # Simulated restart / IP change -> permanent server_id MUST remain 100% identical!
    app2 = _make_app(tmp_path, udp_port=0, mdns_enabled=False)
    with TestClient(app2) as client2:
        d2 = client2.get("/api/v1/discover").json()
        assert d2["server_id"] == first_server_id


def test_real_udp_broadcast_responder_plain_and_json_nonce(tmp_path: Path) -> None:
    app = _make_app(tmp_path, udp_port=0, mdns_enabled=False, server_name="AVera 书房 NAS")
    with TestClient(app) as client:
        ctx = app.state.ctx
        bound_port = ctx.lan_discovery._udp_bound_port
        assert bound_port > 0

        # 1) Plain-text AVERA_DISCOVER_V1 probe
        hits = probe_udp_discovery("127.0.0.1", bound_port, timeout=1.0)
        assert len(hits) == 1
        h = hits[0]
        assert h["service"] == "AVera"
        assert h["protocol"] == "AVERA_DISCOVER_V1"
        assert h["server_name"] == "AVera 书房 NAS"
        assert h["port"] == 8780
        assert h["_sender_ip"] == "127.0.0.1"
        assert h["server_id"] == client.get("/api/v1/discover").json()["server_id"]

        # 2) JSON probe with nonce -> echoed back cleanly
        hits_nonce = probe_udp_discovery("127.0.0.1", bound_port, timeout=1.0, nonce="probe-xyz-42")
        assert len(hits_nonce) == 1
        assert hits_nonce[0]["nonce"] == "probe-xyz-42"

        # 3) Malformed & oversized junk packets are silently ignored without crashing responder
        junk_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            junk_sock.sendto(b"RANDOM_NOISE", ("127.0.0.1", bound_port))
            junk_sock.sendto(b"X" * 900, ("127.0.0.1", bound_port))
        finally:
            junk_sock.close()

        hits_after = probe_udp_discovery("127.0.0.1", bound_port, timeout=1.0, nonce="still-alive")
        assert len(hits_after) == 1 and hits_after[0]["nonce"] == "still-alive"


def test_admin_discovery_config_advertise_url_wan_opt_in_and_kill_switch(tmp_path: Path) -> None:
    app = _make_app(tmp_path, udp_port=0, mdns_enabled=False)
    with TestClient(app) as client:
        # Unauthenticated admin config access denied
        assert client.get("/api/v1/network/discovery").status_code == 401

        client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AveraLanPass1!"})
        tok = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "AveraLanPass1!", "device_name": "LanTest", "device_type": "cli"},
        ).json()["bearer_token"]
        hdrs = {"Authorization": f"Bearer {tok}"}

        # Update server_name + advertise_url + wan_url (share_wan_url=False -> MUST NOT leak wan_url!)
        r_upd = client.put(
            "/api/v1/network/discovery",
            headers=hdrs,
            json={
                "server_name": "客厅极空间 NAS",
                "advertise_url": "http://192.168.1.50:8780",
                "wan_url": "https://avera.example.org",
                "share_wan_url": False,
            },
        )
        assert r_upd.status_code == 200, r_upd.text
        pub1 = client.get("/api/v1/discover").json()
        assert pub1["server_name"] == "客厅极空间 NAS"
        assert pub1["advertise_url"] == "http://192.168.1.50:8780"
        assert "wan_url" not in pub1

        # Explicitly opt in share_wan_url=True -> wan_url now included
        r_wan = client.put("/api/v1/network/discovery", headers=hdrs, json={"share_wan_url": True})
        assert r_wan.status_code == 200
        pub2 = client.get("/api/v1/discover").json()
        assert pub2["wan_url"] == "https://avera.example.org"

        # Invalid URL returns clean 400
        r_bad = client.put("/api/v1/network/discovery", headers=hdrs, json={"advertise_url": "ftp://invalid"})
        assert r_bad.status_code == 400

        # Runtime disable immediately shuts down UDP responder & hides /api/v1/discover (404)
        bound_before = app.state.ctx.lan_discovery._udp_bound_port
        r_off = client.put("/api/v1/network/discovery", headers=hdrs, json={"enabled": False})
        assert r_off.status_code == 200
        assert r_off.json()["runtime"]["udp_running"] is False
        assert client.get("/api/v1/discover").status_code == 404
        assert probe_udp_discovery("127.0.0.1", bound_before, timeout=0.25) == []

    # Env-level AVERA_DISCOVERY_ENABLED=0 kill-switch
    app_off = _make_app(tmp_path / "disabled_env", discovery_enabled=False, udp_port=0, mdns_enabled=False)
    with TestClient(app_off) as c_off:
        assert c_off.get("/api/v1/discover").status_code == 404
        assert app_off.state.ctx.lan_discovery._udp_bound_port == 0


def test_mdns_rfc6762_wire_packet_and_question_parser() -> None:
    # Construct a standard DNS query packet for PTR _avera._tcp.local.
    q_header = struct.pack("!HHHHHH", 0, 0x0000, 1, 0, 0, 0)
    q_body = _encode_dns_name("_avera._tcp.local.") + struct.pack("!HH", 12, 1)
    qs = parse_mdns_questions(q_header + q_body)
    assert qs == [("_avera._tcp.local.", 12)]

    # Build a response packet with PTR + SRV + TXT + A
    resp = build_mdns_response_packet(
        service_type="_avera._tcp.local.",
        instance_name="avera-deadbeef",
        host_fqdn="nas-home.local.",
        port=8780,
        ipv4s=["192.168.1.50"],
        txt_kv={"service": "AVera", "server_id": "avera-deadbeef", "port": "8780"},
        ttl=120,
    )
    txid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", resp[:12])
    assert txid == 0 and flags == 0x8400 and qd == 0 and an == 4 and ns == 0 and ar == 0
    assert b"_avera" in resp
    assert b"service=AVera" in resp
    assert b"server_id=avera-deadbeef" in resp
    assert socket.inet_aton("192.168.1.50") in resp
    # Response packets must NOT be parsed as queries
    assert parse_mdns_questions(resp) == []
