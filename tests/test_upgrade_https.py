"""A private loopback publisher for exercising signed transfer and resume. No external traffic."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import ipaddress
import json
from pathlib import Path
import re
import ssl
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives import hashes, serialization
import pytest

from deploy.upgrade.feed import Repository
from deploy.upgrade.installer import initialize, architecture, Installation
from deploy.upgrade.supervisor import Deferred
from test_upgrade_installation import package


@contextmanager
def serve(directory: Path, work: Path, events: list, *, interrupt=False):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().issuer_name(name).subject_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    private, public = work / "loopback.key", work / "loopback.crt"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    public.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(public, private)
    private.unlink()
    trust = ssl.create_default_context(cafile=str(public))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            nonlocal interrupt
            if not re.fullmatch(r"/stable/(?:channel|[0-9a-f]{64})\.(?:json|sig|zip)", self.path):
                return self.send_error(404)
            path = directory / self.path.rsplit("/", 1)[-1]
            if not path.is_file():
                return self.send_error(404)
            data = path.read_bytes()
            start = int(self.headers.get("Range", "bytes=0-")[6:-1])
            events.append((path.suffix, start))
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            if interrupt and path.suffix == ".zip":
                interrupt = False
                self.wfile.write(data[start:start+131072])
                self.wfile.flush()
                self.close_connection = True
            else:
                self.wfile.write(data[start:])

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as host:
        host.socket = server_tls.wrap_socket(host.socket, server_side=True)
        thread = threading.Thread(target=host.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://127.0.0.1:{host.server_port}/stable/", trust
        finally:
            host.shutdown()
            thread.join(5)


def test_tls_pinned_manifest_resume_does_not_change_live(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    root, repo = base / "managed", base / "source"
    repo.mkdir()
    key = ed25519.Ed25519PrivateKey.generate()
    old = package(repo, key, "test-first")
    new = package(repo, key, "test-second", source=[old], extra={"server/guide.txt": b"v" * 300000})
    raw = json.dumps(dict(product="AVera", target=new, arch=architecture(), expires=int(time.time())+3600)).encode()
    (repo / "channel.json").write_bytes(raw)
    (repo / "channel.sig").write_bytes(key.sign(raw))
    events = []
    with serve(repo, base, events, interrupt=True) as (address, trust):
        initialize(root, key.public_key().public_bytes_raw(), repo, old, feed=address, reserve=1024)
        app = Installation(root)
        assert app.feed.poll(old, idle=True) is None
        assert not events and not app.offers(old)[0]
        monkeypatch.setattr(Repository, "_connect", lambda self: http.client.HTTPSConnection(
            self.url.hostname, self.url.port, context=trust, timeout=5))
        app.feed.next_check = 0
        app.runtime.running = old
        monkeypatch.setattr(app.runtime, "activity", lambda: {k: 0 for k in (
            "playback", "transfer", "generation", "maintenance", "receipt", "unknown")})
        app.refresh(online=True)
        assert app.offers(old)[0] == new and len(events) == 4
        assert all(ext != ".zip" for ext, _ in events)
        with pytest.raises(Deferred) as err:
            app.feed.obtain(app.engine.releases[new], available=lambda: True)
        assert err.value.reason["network"] == 1 and app.feed.part.stat().st_size == 131072
        restarted = Installation(root)
        assert restarted.runtime.current() == old and restarted.offers(old)[0] == new
        restarted.feed.obtain(restarted.engine.releases[new], available=lambda: True)
        assert events[-2:] == [(".zip", 0), (".zip", 131072)]
        assert (restarted.repo / (new + ".zip")).read_bytes() == (repo / (new + ".zip")).read_bytes()
        assert restarted.runtime.current() == old
