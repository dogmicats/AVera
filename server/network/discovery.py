"""Emby-Grade Zero-Config LAN Auto-Discovery (DESIGN_CLIENTS_PARITY.md §4.3.1).

Provides three complementary server-side channels for instant, reliable LAN discovery
across NAS `host` mode, Docker `bridge` mode, iOS/macOS Bonjour, Android NSD,
HarmonyOS, and Tauri 2 Desktop:
  1. UDP 8781 Broadcast Responder (`AVERA_DISCOVER_V1` plain-text or JSON probe);
  2. Standard mDNS / Bonjour Advertiser (`_avera._tcp.local.`, uses `zeroconf` if
     installed, otherwise zero-dependency pure-Python RFC 6762 multicast responder);
  3. Zero-login minimal HTTP endpoint (`GET /api/v1/discover`) for `/24` subnet fallback
     and IP-change self-healing by permanent `server_id`.

Privacy redline (STRICT):
  - ONLY returns `{ service, server_id, server_name, version, port, sandbox_mode,
    setup_required }` plus optional `advertise_url` and admin-explicit `wan_url`.
  - NEVER exposes library counts, movie titles, usernames, tokens, or internal paths.
  - One-switch disable via `AVERA_DISCOVERY_ENABLED=0` (or runtime admin toggle).
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import struct
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlparse

from server.auth import AuthService
from server.config import DISCOVERY_MAGIC, DISCOVERY_UDP_PORT, MDNS_SERVICE_TYPE, VERSION, AveraSettings
from server.db.connection import DatabaseManager, utc_now_iso

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
_MAX_UDP_PROBE_BYTES = 512
_SAFE_MDNS_LABEL_RE = re.compile(r"[^A-Za-z0-9_-]+")


def detect_local_ipv4s() -> list[str]:
    """Detect non-loopback, non-link-local IPv4 addresses on this host."""
    found: list[str] = []
    # Method 1: OS routing table primary LAN IP (zero packets sent)
    for target in (("10.255.255.255", 1), ("192.0.2.1", 80)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(target)
            ip = s.getsockname()[0]
            if ip and ip not in found:
                found.append(ip)
        except OSError:
            pass
        finally:
            s.close()
    # Method 2: hostname resolution
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and ip not in found:
                found.append(ip)
    except OSError:
        pass
    valid: list[str] = []
    for ip in found:
        try:
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_loopback and not addr.is_link_local and not addr.is_unspecified:
                valid.append(ip)
        except ValueError:
            continue
    return valid


def _validate_optional_url(raw: str, field_name: str) -> str:
    s = (raw or "").strip().rstrip("/")
    if not s:
        return ""
    parsed = urlparse(s)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field_name} 必须是以 http:// 或 https:// 开头的完整地址")
    return s


# ---------------------------------------------------------------------------
# Minimal Pure-Python RFC 6762 mDNS Wire Encoder / Decoder (Zero Dependencies)
# ---------------------------------------------------------------------------


def _encode_dns_name(name: str) -> bytes:
    out = bytearray()
    for part in name.strip(".").split("."):
        b = part.encode("utf-8")[:63]
        out.append(len(b))
        out.extend(b)
    out.append(0)
    return bytes(out)


def _decode_dns_name(pkt: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_next = offset
    seen_offsets: set[int] = set()
    while offset < len(pkt):
        if offset in seen_offsets:
            break
        seen_offsets.add(offset)
        length = pkt[offset]
        if length == 0:
            if not jumped:
                orig_next = offset + 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(pkt):
                break
            ptr = ((length & 0x3F) << 8) | pkt[offset + 1]
            if not jumped:
                orig_next = offset + 2
                jumped = True
            offset = ptr
            continue
        offset += 1
        if offset + length > len(pkt):
            break
        labels.append(pkt[offset : offset + length].decode("utf-8", errors="ignore"))
        offset += length
        if not jumped:
            orig_next = offset
    return ".".join(labels) + ("." if labels else ""), orig_next


def parse_mdns_questions(pkt: bytes) -> list[tuple[str, int]]:
    """Extract (qname_lower, qtype) tuples from an incoming mDNS query packet."""
    if len(pkt) < 12:
        return []
    _txid, flags, qdcount, _ancount, _nscount, _arcount = struct.unpack("!HHHHHH", pkt[:12])
    # QR bit == 0 means query
    if (flags & 0x8000) != 0 or qdcount == 0 or qdcount > 32:
        return []
    off = 12
    out: list[tuple[str, int]] = []
    for _ in range(qdcount):
        qname, off = _decode_dns_name(pkt, off)
        if off + 4 > len(pkt):
            break
        qtype, _qclass = struct.unpack("!HH", pkt[off : off + 4])
        off += 4
        if qname:
            out.append((qname.lower(), qtype))
    return out


def build_mdns_response_packet(
    *,
    service_type: str,
    instance_name: str,
    host_fqdn: str,
    port: int,
    ipv4s: list[str],
    txt_kv: dict[str, str],
    ttl: int = 120,
) -> bytes:
    """Build a standards-compliant RFC 6762 mDNS response (PTR + SRV + TXT + A records)."""
    instance_fqdn = f"{instance_name}.{service_type.strip('.')}."
    svc_fqdn = f"{service_type.strip('.')}."
    host_clean = f"{host_fqdn.strip('.')}."

    def _rr(name: str, rtype: int, rclass: int, rttl: int, rdata: bytes) -> bytes:
        return _encode_dns_name(name) + struct.pack("!HHIH", rtype, rclass, rttl, len(rdata)) + rdata

    # TXT rdata: length-prefixed "k=v" byte strings
    txt_buf = bytearray()
    for k, v in txt_kv.items():
        pair = f"{k}={v}".encode("utf-8")[:250]
        txt_buf.append(len(pair))
        txt_buf.extend(pair)
    if not txt_buf:
        txt_buf.append(0)

    records: list[bytes] = [
        # PTR: _avera._tcp.local. -> <instance>._avera._tcp.local.
        _rr(svc_fqdn, 12, 0x0001, ttl, _encode_dns_name(instance_fqdn)),
        # SRV (cache-flush 0x8001): priority=0, weight=0, port, target
        _rr(instance_fqdn, 33, 0x8001, ttl, struct.pack("!HHH", 0, 0, int(port)) + _encode_dns_name(host_clean)),
        # TXT (cache-flush 0x8001)
        _rr(instance_fqdn, 16, 0x8001, ttl, bytes(txt_buf)),
    ]
    # A records (cache-flush 0x8001)
    for ip in ipv4s[:4]:
        try:
            packed_ip = socket.inet_aton(ip)
            records.append(_rr(host_clean, 1, 0x8001, ttl, packed_ip))
        except OSError:
            continue

    # Header: ID=0, Flags=0x8400 (QR=1, AA=1), QD=0, AN=len(records), NS=0, AR=0
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, len(records), 0, 0)
    return header + b"".join(records)


def probe_udp_discovery(
    target_host: str = "127.0.0.1",
    port: int = DISCOVERY_UDP_PORT,
    *,
    timeout: float = 1.0,
    nonce: str = "",
    broadcast: bool = False,
) -> list[dict[str, Any]]:
    """Client-side UDP probe helper (used by integration tests & diagnostics)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    try:
        if broadcast:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(max(0.1, float(timeout)))
        probe_bytes = (
            json.dumps({"magic": DISCOVERY_MAGIC, "nonce": nonce}, ensure_ascii=False).encode("utf-8")
            if nonce
            else DISCOVERY_MAGIC.encode("utf-8")
        )
        t0 = time.perf_counter()
        sock.sendto(probe_bytes, (target_host, int(port)))
        deadline = time.perf_counter() + max(0.1, float(timeout))
        while time.perf_counter() < deadline:
            rem = max(0.05, deadline - time.perf_counter())
            sock.settimeout(rem)
            try:
                data, addr = sock.recvfrom(4096)
            except (socket.timeout, ConnectionResetError, OSError):
                break
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            try:
                obj = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(obj, dict) or obj.get("service") != "AVera":
                continue
            sid = str(obj.get("server_id") or f"{addr[0]}:{obj.get('port')}")
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            results.append({**obj, "_sender_ip": addr[0], "_sender_port": addr[1], "_latency_ms": latency_ms})
            if not broadcast:
                break
    finally:
        sock.close()
    return results


# ---------------------------------------------------------------------------
# Main Server Service: LanDiscoveryService
# ---------------------------------------------------------------------------


class LanDiscoveryService:
    """Manages permanent server_id, UDP 8781 responder, mDNS `_avera._tcp.local.` advertiser & public HTTP payload."""

    def __init__(self, db: DatabaseManager, settings: AveraSettings, auth: AuthService) -> None:
        self.db = db
        self.settings = settings
        self.auth = auth
        self.home = None

        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._udp_thread: threading.Thread | None = None
        self._udp_sock: socket.socket | None = None
        self._udp_bound_port: int = 0
        self._udp_error: str = ""

        self._mdns_thread: threading.Thread | None = None
        self._mdns_sock: socket.socket | None = None
        self._mdns_backend: str = "off"
        self._mdns_error: str = ""
        self._zeroconf_obj: Any = None
        self._zeroconf_info: Any = None

        self._server_id = self._ensure_server_id()

    def _ensure_server_id(self) -> str:
        """Load or permanently mint `server_id` (persisted in both db_dir/.server_id and user.db app_settings)."""
        sid = ""
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'lan_discovery_config'").fetchone()
        if row:
            try:
                saved = json.loads(row["value_json"] or "{}")
                sid = str(saved.get("server_id") or "").strip()
            except Exception:
                sid = ""

        id_file = self.settings.db_dir / ".server_id"
        if not sid and id_file.is_file():
            try:
                sid = id_file.read_text(encoding="utf-8").strip()
            except OSError:
                sid = ""

        if not sid:
            sid = f"avera-{uuid.uuid4().hex[:16]}"

        try:
            self.settings.db_dir.mkdir(parents=True, exist_ok=True)
            if not id_file.is_file() or id_file.read_text(encoding="utf-8").strip() != sid:
                id_file.write_text(sid + "\n", encoding="utf-8")
        except OSError:
            pass

        with self.db.user_db() as uconn:
            ex = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'lan_discovery_config'").fetchone()
            cur = json.loads(ex["value_json"] or "{}") if ex else {}
            if cur.get("server_id") != sid:
                cur["server_id"] = sid
                uconn.execute(
                    "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                    "VALUES('lan_discovery_config', ?, 0, ?)",
                    (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
                )
        return sid

    def _default_server_name(self) -> str:
        if self.settings.server_name.strip():
            return self.settings.server_name.strip()[:64]
        if self.home:
            return "AVera 家庭影院"
        host = socket.gethostname().strip() or "Home"
        return f"AVera ({host})"[:64]

    def get_config(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'lan_discovery_config'").fetchone()
        saved = json.loads(row["value_json"] or "{}") if row else {}
        if not isinstance(saved, dict):
            saved = {}

        # Environment kill-switch AVERA_DISCOVERY_ENABLED=0 always overrides to disabled
        env_enabled = bool(self.settings.discovery_enabled) and not self.home
        enabled = env_enabled and bool(saved.get("enabled", True))
        server_name = str(saved.get("server_name") or "").strip() or self._default_server_name()
        advertise_url = str(saved.get("advertise_url") if "advertise_url" in saved else self.settings.advertise_url).strip()
        wan_url = str(saved.get("wan_url") if "wan_url" in saved else self.settings.wan_url).strip()
        share_wan_url = bool(saved.get("share_wan_url", self.settings.discovery_share_wan))

        return {
            "enabled": bool(self.home.active) if self.home else enabled,
            "env_enabled": env_enabled,
            "server_id": self._server_id,
            "server_name": server_name,
            "port": int(self.settings.port),
            "udp_port": int(self.settings.discovery_udp_port),
            "mdns_enabled": bool(self.settings.discovery_mdns_enabled),
            "advertise_url": self.home.url if self.home else advertise_url,
            "wan_url": "" if self.home else wan_url,
            "share_wan_url": False if self.home else share_wan_url,
        }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'lan_discovery_config'").fetchone()
            cur = json.loads(row["value_json"] or "{}") if row else {}
            if not isinstance(cur, dict):
                cur = {}

            if "enabled" in patch and patch["enabled"] is not None:
                cur["enabled"] = bool(patch["enabled"])
            if "server_name" in patch and patch["server_name"] is not None:
                name = str(patch["server_name"]).strip()[:64]
                cur["server_name"] = name or self._default_server_name()
            if "advertise_url" in patch and patch["advertise_url"] is not None:
                cur["advertise_url"] = _validate_optional_url(str(patch["advertise_url"]), "advertise_url")
            if "wan_url" in patch and patch["wan_url"] is not None:
                cur["wan_url"] = _validate_optional_url(str(patch["wan_url"]), "wan_url")
            if "share_wan_url" in patch and patch["share_wan_url"] is not None:
                cur["share_wan_url"] = bool(patch["share_wan_url"])
            cur["server_id"] = self._server_id

            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('lan_discovery_config', ?, 0, ?)",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )

        cfg = self.get_config()
        if self.home:
            return self.get_admin_status()
        # Live reconfigure listeners cleanly without requiring server restart
        self.stop()
        if cfg["enabled"]:
            self.start()
        return self.get_admin_status()

    def build_public_payload(self, *, nonce: str = "", include_protocol: bool = False) -> dict[str, Any]:
        """Minimal zero-login redacted discovery payload (STRICTLY zero private info)."""
        cfg = self.get_config()
        payload: dict[str, Any] = {
            "service": "AVera",
            "server_id": cfg["server_id"],
            "server_name": cfg["server_name"],
            "version": VERSION,
            "port": int(cfg["port"]),
            "sandbox_mode": bool(self.settings.sandbox_mode),
            "setup_required": not self.auth.has_any_user(),
        }
        if include_protocol:
            payload["protocol"] = DISCOVERY_MAGIC
        if cfg["advertise_url"]:
            payload["advertise_url"] = cfg["advertise_url"]
        if cfg["share_wan_url"] and cfg["wan_url"]:
            payload["wan_url"] = cfg["wan_url"]
        if nonce:
            payload["nonce"] = str(nonce)[:64]
        return payload

    def get_admin_status(self) -> dict[str, Any]:
        cfg = self.get_config()
        return {
            "ok": True,
            "config": cfg,
            "runtime": {
                "udp_running": bool(self.home.udp) if self.home else bool(self._udp_thread and self._udp_thread.is_alive()),
                "udp_bound_port": cfg["udp_port"] if self.home and self.home.udp else self._udp_bound_port,
                "udp_error": self._udp_error,
                "mdns_running": bool(
                    self._zeroconf_obj is not None or (self._mdns_thread and self._mdns_thread.is_alive())
                ),
                "mdns_backend": self._mdns_backend,
                "mdns_service_type": MDNS_SERVICE_TYPE,
                "mdns_error": self._mdns_error,
                "local_ips": [] if self.home else detect_local_ipv4s(),
            },
            "public_payload_preview": self.build_public_payload() if cfg["enabled"] else None,
        }

    # --- Lifecycle: Start / Stop UDP 8781 + mDNS `_avera._tcp.local.` ---

    def start(self) -> None:
        if self.home:
            return
        cfg = self.get_config()
        if not cfg["enabled"]:
            return
        with self._lock:
            self._stop_evt.clear()
            self._start_udp_locked(int(cfg["udp_port"]))
            if cfg["mdns_enabled"]:
                self._start_mdns_locked(cfg)

    def stop(self) -> None:
        with self._lock:
            self._stop_evt.set()
            # Stop UDP responder
            sock = self._udp_sock
            self._udp_sock = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            ut = self._udp_thread
            self._udp_thread = None
            self._udp_bound_port = 0
            # Stop mDNS advertiser
            self._stop_mdns_locked()
        if ut is not None and ut.is_alive():
            ut.join(timeout=1.5)

    def _start_udp_locked(self, udp_port: int) -> None:
        if self._udp_thread is not None and self._udp_thread.is_alive():
            return
        self._udp_error = ""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            sock.bind(("0.0.0.0", max(0, int(udp_port))))
            sock.settimeout(0.4)
            self._udp_sock = sock
            self._udp_bound_port = int(sock.getsockname()[1])
            self._udp_thread = threading.Thread(
                target=self._udp_loop, args=(sock,), name="avera-lan-udp-discovery", daemon=True
            )
            self._udp_thread.start()
        except OSError as exc:
            self._udp_error = f"{type(exc).__name__}: {exc}"
            self._udp_bound_port = 0
            try:
                sock.close()
            except OSError:
                pass

    def _udp_loop(self, sock: socket.socket) -> None:
        while not self._stop_evt.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break
            if not data or len(data) > _MAX_UDP_PROBE_BYTES:
                continue
            try:
                raw_txt = data.decode("utf-8", errors="ignore").strip()
            except Exception:
                continue

            nonce = ""
            matched = False
            if raw_txt == DISCOVERY_MAGIC:
                matched = True
            elif raw_txt.startswith("{"):
                try:
                    obj = json.loads(raw_txt)
                    if isinstance(obj, dict) and str(obj.get("magic") or "").strip() == DISCOVERY_MAGIC:
                        matched = True
                        nonce = str(obj.get("nonce") or "").strip()[:64]
                except Exception:
                    matched = False

            if not matched:
                continue
            try:
                reply = json.dumps(
                    self.build_public_payload(nonce=nonce, include_protocol=True),
                    ensure_ascii=False,
                ).encode("utf-8")
                sock.sendto(reply, addr)
            except Exception:
                pass

    def _mdns_txt_map(self, cfg: dict[str, Any]) -> dict[str, str]:
        txt = {
            "service": "AVera",
            "server_id": str(cfg["server_id"]),
            "server_name": str(cfg["server_name"])[:48],
            "version": VERSION,
            "port": str(cfg["port"]),
            "sandbox": "1" if self.settings.sandbox_mode else "0",
            "setup": "1" if not self.auth.has_any_user() else "0",
        }
        if cfg["advertise_url"]:
            txt["advertise_url"] = str(cfg["advertise_url"])[:120]
        if cfg["share_wan_url"] and cfg["wan_url"]:
            txt["wan_url"] = str(cfg["wan_url"])[:120]
        return txt

    def _start_mdns_locked(self, cfg: dict[str, Any]) -> None:
        self._mdns_error = ""
        ipv4s = detect_local_ipv4s()
        if not ipv4s:
            ipv4s = ["127.0.0.1"]
        safe_inst = _SAFE_MDNS_LABEL_RE.sub("-", f"avera-{cfg['server_id'][-8:]}").strip("-") or "avera"
        host_label = _SAFE_MDNS_LABEL_RE.sub("-", socket.gethostname() or "avera").strip("-") or "avera"
        txt_kv = self._mdns_txt_map(cfg)

        # Prefer python `zeroconf` if installed
        try:
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore[import-not-found]

            zc = Zeroconf()
            info = ServiceInfo(
                MDNS_SERVICE_TYPE,
                f"{safe_inst}.{MDNS_SERVICE_TYPE}",
                addresses=[socket.inet_aton(ip) for ip in ipv4s[:4]],
                port=int(cfg["port"]),
                properties=txt_kv,
                server=f"{host_label}.local.",
            )
            zc.register_service(info, allow_name_change=True)
            self._zeroconf_obj = zc
            self._zeroconf_info = info
            self._mdns_backend = "zeroconf"
            return
        except ImportError:
            pass
        except Exception as exc:
            self._mdns_error = f"zeroconf: {exc}"

        # Pure-Python RFC 6762 multicast responder fallback (`224.0.0.251:5353`)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind(("", MDNS_PORT))
            mreq = struct.pack("4s4s", socket.inet_aton(MDNS_GROUP), socket.inet_aton("0.0.0.0"))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.settimeout(0.5)
            self._mdns_sock = sock
            self._mdns_backend = "builtin_rfc6762"

            # Send unsolicited startup announcement
            pkt = build_mdns_response_packet(
                service_type=MDNS_SERVICE_TYPE,
                instance_name=safe_inst,
                host_fqdn=f"{host_label}.local.",
                port=int(cfg["port"]),
                ipv4s=ipv4s,
                txt_kv=txt_kv,
                ttl=120,
            )
            try:
                sock.sendto(pkt, (MDNS_GROUP, MDNS_PORT))
            except OSError:
                pass

            self._mdns_thread = threading.Thread(
                target=self._mdns_loop,
                args=(sock, safe_inst, f"{host_label}.local."),
                name="avera-lan-mdns-responder",
                daemon=True,
            )
            self._mdns_thread.start()
        except OSError as exc:
            self._mdns_backend = "unavailable"
            self._mdns_error = f"{type(exc).__name__}: {exc}"
            try:
                sock.close()
            except OSError:
                pass

    def _mdns_loop(self, sock: socket.socket, instance_name: str, host_fqdn: str) -> None:
        svc_low = MDNS_SERVICE_TYPE.lower()
        inst_low = f"{instance_name}.{svc_low}".lower()
        meta_low = "_services._dns-sd._udp.local."
        while not self._stop_evt.is_set():
            try:
                data, _addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            qs = parse_mdns_questions(data)
            if not qs:
                continue
            wants_us = any(qn in (svc_low, inst_low, meta_low) for qn, _qt in qs)
            if not wants_us:
                continue
            try:
                cfg = self.get_config()
                if not cfg["enabled"]:
                    continue
                pkt = build_mdns_response_packet(
                    service_type=MDNS_SERVICE_TYPE,
                    instance_name=instance_name,
                    host_fqdn=host_fqdn,
                    port=int(cfg["port"]),
                    ipv4s=detect_local_ipv4s() or ["127.0.0.1"],
                    txt_kv=self._mdns_txt_map(cfg),
                    ttl=120,
                )
                sock.sendto(pkt, (MDNS_GROUP, MDNS_PORT))
            except Exception:
                pass

    def _stop_mdns_locked(self) -> None:
        if self._zeroconf_obj is not None:
            try:
                if self._zeroconf_info is not None:
                    self._zeroconf_obj.unregister_service(self._zeroconf_info)
                self._zeroconf_obj.close()
            except Exception:
                pass
            self._zeroconf_obj = None
            self._zeroconf_info = None

        msock = self._mdns_sock
        self._mdns_sock = None
        mt = self._mdns_thread
        self._mdns_thread = None
        if msock is not None:
            try:
                cfg = self.get_config()
                safe_inst = _SAFE_MDNS_LABEL_RE.sub("-", f"avera-{cfg['server_id'][-8:]}").strip("-") or "avera"
                host_label = _SAFE_MDNS_LABEL_RE.sub("-", socket.gethostname() or "avera").strip("-") or "avera"
                goodbye = build_mdns_response_packet(
                    service_type=MDNS_SERVICE_TYPE,
                    instance_name=safe_inst,
                    host_fqdn=f"{host_label}.local.",
                    port=int(cfg["port"]),
                    ipv4s=detect_local_ipv4s() or ["127.0.0.1"],
                    txt_kv=self._mdns_txt_map(cfg),
                    ttl=0,
                )
                msock.sendto(goodbye, (MDNS_GROUP, MDNS_PORT))
            except Exception:
                pass
            try:
                msock.close()
            except OSError:
                pass
        if mt is not None and mt.is_alive():
            mt.join(timeout=1.0)
        self._mdns_backend = "off"
