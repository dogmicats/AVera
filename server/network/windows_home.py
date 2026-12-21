"""Additional LAN listener for the Windows edition. The original loopback socket never moves."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import time
import threading
from dataclasses import dataclass

from server.network.discovery import DISCOVERY_MAGIC, utc_now_iso
from server.network.windows_profiles import private_ids

log = logging.getLogger(__name__)
_PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
# Static script, no browser-supplied command, profile name or executable.
_PROFILES = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
while ([Console]::ReadLine() -eq "profiles") {
$cards = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')
$profiles = @(Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Private')
foreach ($card in $cards) {
  $profile = @($profiles | Where-Object InterfaceIndex -eq $card.ifIndex)
  if ($profile.Count -ne 1) { continue }
  foreach ($ip in @(Get-NetIPAddress -InterfaceIndex $card.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
    if ($ip.AddressState -ne 'Preferred' -or $ip.SkipAsSource) { continue }
    [pscustomobject]@{adapter=[string]$card.InterfaceGuid;
      name=$profile[0].Name; index=$card.ifIndex; ip=$ip.IPAddress; bits=$ip.PrefixLength} | ConvertTo-Json -Compress
  }
}
[Console]::WriteLine("END")
}
"""


@dataclass(frozen=True)
class Network:
    key: str
    name: str
    index: int
    address: ipaddress.IPv4Interface
    adapter: str = ""

    @property
    def host(self):
        return str(self.address.ip)

    def accepts(self, peer):
        ip = ipaddress.IPv4Address(peer)
        net = self.address.network
        return ip in net and ip not in (net.network_address, net.broadcast_address)


class ProfileReader:
    """Reuse a read-only helper while sharing. EOF on the private pipe ends it on parent exit."""
    process = None

    def close(self):
        proc, self.process = self.process, None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                log.warning("Windows network query helper did not exit promptly")
            finally:
                proc.stdout.close()
                proc.stdin.close()

    def __call__(self):
        if self.process is None:
            exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            self.process = subprocess.Popen(
                [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _PROFILES],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
        proc = self.process
        timer = threading.Timer(10, proc.kill)
        timer.start()
        try:
            proc.stdin.write(b"profiles\n")
            proc.stdin.flush()
            rows = []
            while line := proc.stdout.readline():
                if line.strip() == b"END":
                    return profiles(b"".join(rows).decode("utf8"), private_ids())
                rows.append(line)
            raise OSError("Cannot confirm Windows network profile")
        finally:
            timer.cancel()


def network_key(adapter, identities):
    identity = identities.get(adapter)
    if not identity:
        return ""
    return hashlib.sha256(f"{identity}|{adapter}".encode()).hexdigest()


def profiles(lines, identities):
    result = {}
    for line in lines.splitlines():
        row = json.loads(line)
        address = ipaddress.IPv4Interface(f"{row['ip']}/{row['bits']}")
        adapter = row["adapter"].strip("{}").lower()
        key = network_key(adapter, identities)
        if (not key or not adapter or int(row["index"]) <= 0 or address.network.prefixlen > 30
                or not any(address.network.subnet_of(net) for net in _PRIVATE)):
            continue
        result.setdefault(key, Network(key, str(row["name"])[:64], int(row["index"]), address, adapter))
    return result


def local_control(request):
    # Check both ends of the actual connection, not proxy-supplied addresses.
    server = request.scope.get("server")
    if not server or server[0] != "127.0.0.1" or not request.client or request.client.host != "127.0.0.1":
        return False
    host = request.headers.get("host")
    if host not in (f"127.0.0.1:{server[1]}", f"localhost:{server[1]}"):
        return False
    return (not any(k in request.headers for k in ("forwarded", "x-forwarded-for", "x-forwarded-host"))
            and request.headers.get("origin") in (None, "http://" + host)
            and request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none"))


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, home, profile):
        self.home = home
        self.profile = profile
        self.deadline = 0
        self.budget = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if (len(data) > 512 or not self.home.allowed(self.profile, addr[0])
                or self.transport.is_closing() or self.transport is not self.home.udp):
            return
        now = time.monotonic()
        if now >= self.deadline:
            self.budget, self.deadline = 32, now + 1
        if self.budget <= 0:
            return
        self.budget -= 1
        nonce = ""
        if data.strip() != DISCOVERY_MAGIC.encode():
            try:
                obj = json.loads(data)
            except (ValueError, RecursionError):
                return
            if not isinstance(obj, dict) or obj.get("magic") != DISCOVERY_MAGIC:
                return
            nonce = obj.get("nonce", "")
            if not isinstance(nonce, str) or len(nonce) > 64:
                return
        asyncio.create_task(self._reply(nonce, addr))

    async def _reply(self, nonce, addr):
        if (not await self.home.current(self.profile)
                or self.transport is not self.home.udp or self.transport.is_closing()
                or not self.home.allowed(self.profile, addr[0])):
            return
        payload = self.home.discovery.build_public_payload(nonce=nonce, include_protocol=True)
        self.transport.sendto(json.dumps(payload).encode(), addr)


class HomeSharing:
    def __init__(self, app):
        self.app = app
        self.ctx = app.state.ctx
        self.discovery = self.ctx.lan_discovery
        self.port = self.ctx.settings.port
        self.reader = ProfileReader()
        self.checked = 0.
        self.options = {}
        self.selected = ""
        self.active = self.listener = self.udp = self.watch = None
        self.issue = ""
        self.lock = asyncio.Lock()
        self.identity_lock = asyncio.Lock()
        self.identity_checked = 0.
        self.deadline = 0.
        self.connections = set()
        self.closed = False

    @property
    def url(self):
        return f"http://{self.active.host}:{self.port}" if self.active else ""

    def allowed(self, profile, peer):
        return self.active == profile and time.monotonic() < self.deadline and profile.accepts(peer)

    async def current(self, profile):
        # Check the actual NLM network on use. ConnectionProfile.InstanceID
        # can equal the adapter GUID across different Wi-Fi networks.
        if profile.address.ip.is_loopback:
            return True
        async with self.identity_lock:
            if self.active != profile:
                return False
            if time.monotonic() - self.identity_checked < 0.5:
                return True
            try:
                key = network_key(profile.adapter, await asyncio.to_thread(private_ids))
            except OSError:
                key = ""
            if self.active != profile:
                return False
            if key != profile.key:
                self._close()
                self.issue = "已暂停共享。请检查 Windows 专用网络设置。"
                return False
            self.identity_checked = time.monotonic()
            return True

    def snapshot(self, local):
        return dict(local=local, enabled=bool(self.selected), active=bool(self.active),
                    address=self.url if local else "", issue=self.issue if local else "",
                    selected=self.selected if local else "", discovery=bool(self.udp),
                    networks=[dict(key=p.key, name=p.name, ip=p.host) for p in self.options.values()] if local else [])

    def _save(self, value):
        with self.ctx.db.user_db() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,is_secret,updated_at) "
                         "VALUES('windows_home_v1',?,0,?)", (json.dumps(value), utc_now_iso()))
        self.selected = value

    async def start(self):
        with self.ctx.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key='windows_home_v1'").fetchone()
        if row:
            try:
                value = json.loads(row[0])
                if isinstance(value, str) and len(value) == 64:
                    self.selected = value
            except ValueError:
                log.warning("Invalid home sharing preference, remaining local")
        if self.selected:
            self._monitor()

    def _monitor(self):
        if self.watch is None or self.watch.done():
            self.watch = asyncio.create_task(self._observe(), name="windows-home-profile")

    async def _observe(self):
        while self.selected and not self.closed:
            async with self.lock:
                if not self.selected or self.closed:
                    return
                if time.monotonic() - self.checked >= 4:
                    await self._refresh()
            await asyncio.sleep(5)

    async def refresh(self):
        async with self.lock:
            if not self.active or time.monotonic() - self.checked >= 4:
                await self._refresh()
            if not self.selected:
                self.reader.close()

    async def _refresh(self):
        try:
            self.options = await asyncio.to_thread(self.reader)
            self.checked = time.monotonic()
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            self.options = {}
            self.reader.close()
            self._close()
            self.issue = "无法核实 Windows 网络类型，已保持仅本机访问。请检查网络设置后重试。"
            return
        await self._apply(self.selected)

    async def change(self, key):
        async with self.lock:
            if self.closed:
                raise ValueError("服务正在关闭")
            if key:
                if os.getenv("AVERA_UPGRADE_CONNECTION") and not getattr(self.ctx, "home_admission", None):
                    raise ValueError("请先更新本机更新助手，再开启共享。")
                await self._refresh()
                if key not in self.options:
                    self.reader.close()
                    raise ValueError(self.issue or "可用网络已变化，请刷新后重新选择。")
                if not self.ctx.auth.has_any_user():
                    self.reader.close()
                    raise ValueError("请先在本机创建管理员。")
            self._save(key)
            if not key:
                self._close()
                self.reader.close()
            await self._apply(key)
            if key:
                self._monitor()

    async def _apply(self, key):
        profile = self.options.get(key)
        if self.closed or not key:
            self._close()
            self.issue = ""
            return
        if not profile or not self.ctx.auth.has_any_user():
            self._close()
            self.issue = "已暂停共享。请重新连接已确认的专用网络，或选择新的家庭网络。"
            return
        gate = getattr(self.ctx, "home_admission", None)
        if os.getenv("AVERA_UPGRADE_CONNECTION") and not gate:
            self._close()
            self.issue = "请先更新本机更新助手，再开启共享。"
            return
        self.deadline = time.monotonic() + 12
        if self.active != profile:
            self._close()
            try:
                await self._open(profile, gate or self.app)
            except OSError:
                self._close()
                self.issue = "家庭网络端口不可用。请检查地址及端口占用，仍可在本机使用。"
                return
        self.issue = ""
        if not self.udp:
            try:
                await self._discover(profile)
            except OSError:
                self.issue = "自动发现暂不可用，请在手机输入上方地址。"

    async def _open(self, profile, target):
        import uvicorn
        from uvicorn.protocols.http.h11_impl import H11Protocol
        from uvicorn.server import ServerState
        from starlette.responses import Response

        home = self
        authority = f"{profile.host}:{self.port}".encode()

        async def serve(scope, receive, send):
            from urllib.parse import unquote
            headers = dict(scope["headers"])
            path = unquote(scope["path"]).lower().rstrip("/")
            if (not home.allowed(profile, scope["client"][0])
                    or headers.get(b"host") != authority
                    or headers.get(b"origin", b"http://" + authority) != b"http://" + authority
                    or headers.get(b"sec-fetch-site", b"none") not in (b"none", b"same-origin")
                    or any(k.startswith((b"forwarded", b"x-forwarded-")) for k in headers)
                    or path.startswith(("/api/v1/network/home", "/api/v1/auth/setup",
                                        "/api/v1/update/server", "/api/v1/update/enrollment",
                                        "/docs", "/redoc", "/openapi.json"))):
                return await Response(status_code=403)(scope, receive, send)
            if not await home.current(profile) or not home.allowed(profile, scope["client"][0]):
                return await Response(status_code=403)(scope, receive, send)
            await target(scope, receive, send)

        class Protocol(H11Protocol):
            def connection_made(self, transport):
                super().connection_made(transport)
                if not home.allowed(profile, self.client[0]):
                    transport.abort()

        config = uvicorn.Config(serve, lifespan="off", proxy_headers=False, access_log=False,
                                server_header=False, log_config=None, ws="none", http="h11")
        config.load()
        state = ServerState()
        self.connections = state.connections
        loop = asyncio.get_running_loop()
        with_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                with_socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            with_socket.bind((profile.host, self.port))
            with_socket.setblocking(False)
            self.listener = await loop.create_server(
                lambda: Protocol(config=config, server_state=state, app_state={}, _loop=loop),
                sock=with_socket, start_serving=False)
        except BaseException:
            with_socket.close()
            raise
        self.identity_checked = 0.
        self.active = profile
        await self.listener.start_serving()

    async def _discover(self, profile):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if os.name == "nt" and profile.index:
                # Winsock IP_IFLIST and IP_ADD_IFLIST restrict UDP to the selected interface.
                sock.setsockopt(socket.IPPROTO_IP, 28, 1)
                sock.setsockopt(socket.IPPROTO_IP, 29, profile.index)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            bind = profile.host if profile.address.ip.is_loopback else "0.0.0.0"
            sock.bind((bind, self.ctx.settings.discovery_udp_port))
            sock.setblocking(False)
            self.udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: Discovery(self, profile), sock=sock)
        except BaseException:
            sock.close()
            raise

    def _close(self):
        self.active = None
        if self.udp:
            self.udp.close()
            self.udp = None
        if self.listener:
            self.listener.close()
            self.listener = None
        for protocol in tuple(self.connections):
            protocol.transport.abort()

    async def stop(self):
        self.closed = True
        self._close()
        if self.watch:
            async with self.lock:
                self.watch.cancel()
            await asyncio.gather(self.watch, return_exceptions=True)
        self.reader.close()
