"""Private launcher entry. Run only from the installed rescue runtime with -I -B."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import sys
import threading
from pathlib import Path


def main():
    # All four locations are resolved by the installer, never provided by the API.
    install, tree, db_root, mode = sys.argv[1:]
    if (mode not in {"live", "rehearse", "portable-side", "portable-rehearse"}
            or not sys.flags.isolated or not sys.dont_write_bytecode):
        return 2
    install, tree, db_root = map(Path, (install, tree, db_root))
    if any(p.resolve() != p or not p.is_dir() for p in (install, tree, db_root)):
        return 2
    conf = json.loads((install / "installation.json").read_bytes())
    probe = mode in ("rehearse", "portable-rehearse")
    if mode.startswith("portable-") and (
            not conf.get("portable") or conf.get("host") != "127.0.0.1" or conf.get("port") != 8780):
        return 2
    address = "127.0.0.4" if mode.startswith("portable-") else conf["host"]
    parent = Path(__file__).resolve().parents[2]
    sys.path.append(str(parent))
    from deploy.upgrade.locations import live_data, enrolled_environment
    if (tree.parent != install / "versions" or
            db_root != (install / "rehearsal" if probe else live_data(install, conf))):
        return 2
    trial = os.environ.pop("AVERA_UPGRADE_STANDBY", "")
    if trial and probe:
        return 2
    for key in list(os.environ):
        if key.startswith("AVERA_"):
            del os.environ[key]
    os.environ.update(AVERA_DATA_DIR=str(db_root), AVERA_DB_DIR=str(db_root / "db"),
                      AVERA_ASSETS_DIR=str(db_root / "assets"), AVERA_PLUGINS_DIR=str(db_root / "plugins"),
                      AVERA_UPGRADE_CONNECTION=str(install / "channel"), AVERA_SERVER_NAME=conf["name"],
                      AVERA_HOST=conf["host"], AVERA_PORT=str(conf["port"]),
                      AVERA_DISCOVERY_ENABLED="0", AVERA_DISCOVERY_MDNS="0")
    # Do not expose the checkout's server modules in a candidate process.
    os.environ.update(enrolled_environment(conf))
    if conf.get("portable"):
        os.environ.update(AVERA_DEPLOYMENT="windows", AVERA_HOST=address)
        conf["host"] = address
    if conf.get("container"):
        os.environ["AVERA_DEPLOYMENT"] = "docker"
    sys.path.insert(0, str(tree))
    vendor = parent / "runtime/vendor"
    if vendor.is_dir():
        sys.path.append(str(vendor))
    if conf.get("offline"):
        os.environ.update(AVERA_DISABLE_BG_PREWARM="1", AVERA_SANDBOX_MODE="1")
    offline = threading.Event()
    offline.set()

    # Bootstrap the loop before denying connections. Windows creates a loopback
    # socket pair for its internal wake-up pipe, even for a fully offline trial.
    runner = asyncio.Runner()
    runner.get_loop()
    admitted = threading.Event()
    channel = None

    def isolation(event, args):
        if not offline.is_set():
            return
        if event in ("socket.connect", "socket.getaddrinfo"):
            if (not admitted.is_set() or event != "socket.connect" or not isinstance(args[1], tuple)
                    or args[1] != channel.address):
                raise PermissionError("candidate offline")
        if event in ("socket.sendto", "subprocess.Popen", "os.system"):
            raise PermissionError("candidate offline")

    sys.addaudithook(isolation)
    from deploy.upgrade.locks import exclusive
    from deploy.upgrade import admission
    from contextlib import nullcontext
    from server.upgrade_wire import Pair
    channel = Pair.load(install / "channel")
    monitoring = (admission.startup(install, Pair.load(install / "internal"), trial, tree.name)
                  if trial else nullcontext())
    with nullcontext() if probe else exclusive(install, writer=True), monitoring as ready:
        if not probe and "enrolled" in conf:
            from server.upgrade_enrollment import bind_writer
            bind_writer(db_root, install, tree.name)
        return _serve(runner, install, tree, db_root, conf, probe, admitted, offline, ready)


async def _check_sign_in():
    """Exercise the candidate's HTTP login on a disposable installation, never on live accounts."""
    import secrets
    import tempfile

    import httpx
    from server.app import create_app
    from server.config import AveraSettings

    with tempfile.TemporaryDirectory(prefix="avera-sign-in-") as tmp:
        root = Path(tmp).resolve()
        settings = AveraSettings(db_dir=root / "db", assets_dir=root / "assets", plugins_dir=root / "plugins",
                                 signing_secret=secrets.token_hex(32), discovery_enabled=False, sandbox_mode=True)
        sample = create_app(settings)
        auth = sample.state.ctx.auth
        if auth.db.user_path.resolve() != root / "db/user.db" or auth.has_any_user():
            raise ValueError("sign-in isolation")
        credentials = {"username": "check" + secrets.token_hex(6), "password": secrets.token_urlsafe(24)}
        # No lifespan, listener, remote service, account lookup or authenticated request to the real app.
        transport = httpx.ASGITransport(app=sample, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost", trust_env=False) as client:
            created = await client.post("/api/v1/auth/setup", json=credentials)
            if created.status_code != 200:
                raise ValueError("sign-in setup")
            client.cookies.clear()
            result = await client.post("/api/v1/auth/login", json=credentials)
            if result.status_code != 200:
                raise ValueError("sign-in unavailable")
            token = result.json().get("bearer_token")
            if not isinstance(token, str) or not token:
                raise ValueError("sign-in session")
            for headers in ({}, {"Authorization": "Bearer " + token}):
                if headers:
                    client.cookies.clear()
                me = await client.get("/api/v1/auth/me", headers=headers)
                if (me.status_code != 200 or me.json().get("username") != credentials["username"]
                        or me.json().get("role") != "admin"):
                    raise ValueError("sign-in identity")


def _serve(runner, install, tree, db_root, conf, probe, admitted, offline, ready):
    import httpx
    import uvicorn
    from server.app import create_app, REPO_ROOT
    from server.config import VERSION
    from server.upgrade_wire import Pair, session_digest
    from deploy.upgrade import admission
    from deploy.upgrade.activity import Admission
    from deploy.upgrade.control import listen

    if REPO_ROOT != tree or VERSION != (tree / "VERSION").read_text().strip():
        return 2
    os.chdir(tree)
    app = create_app()
    gate = Admission(app, db_root)
    gate.bind()
    ctx = app.state.ctx

    identity = {"schema": {k: ctx.schema_versions[k + "_version"] for k in ("catalog", "user")},
                "version": VERSION, "target": tree.name,
                **({"address": conf["host"]} if conf.get("portable") else {})}

    async def health():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                     trust_env=False) as client:
            health = (await client.get("/api/v1/health")).json()
            if not health.get("ok") or health["version"] != VERSION:
                raise ValueError("version")
            if (await client.get("/api/v1/auth/me")).status_code != 401:
                raise ValueError("auth")
            if (await client.get("/api/v1/update/server")).status_code != 401:
                raise ValueError("control")
            index = await client.get("/")
            if index.status_code != 200 or "avera-app.js" not in index.text:
                raise ValueError("web")
            for name in ("avera-app.js", "avera-app.css"):
                data = await client.get("/assets/" + name)
                f = tree / "apps/web/dist/assets" / name
                if data.status_code != 200 or not data.content or data.content != f.read_bytes():
                    raise ValueError("asset")

    async def run():
        phased = not probe and (ready is not None or bool(conf.get("container")))
        if not phased:
            await health()
        if probe:
            await _check_sign_in()
            print(json.dumps(identity), flush=True)
            return
        loop = asyncio.get_running_loop()
        pair = Pair.load(install / "internal")
        config = uvicorn.Config(gate, host=conf["host"], port=conf["port"], lifespan="off", access_log=False,
                                log_level="warning", http="h11", server_header=False,
                                timeout_graceful_shutdown=8 if conf.get("portable") else None)
        server = uvicorn.Server(config)
        lifecycle = app.router.lifespan_context(app)
        live = False
        activation = asyncio.Lock()

        async def activate():
            nonlocal live
            async with activation:
                if live:
                    return True
                if admitted.is_set() or server.should_exit:
                    raise RuntimeError("uncertain activation")
                # No outbound access, task startup or user input before the installation
                # has consumed the durable marker for this exact checkpoint.
                state = json.loads((install / "active.json").read_bytes())
                if state["target"] != tree.name:
                    raise ValueError("inactive release")
                admission.release(install, pair, state)
                admitted.set()
                if not conf.get("offline"):
                    offline.clear()
                await lifecycle.__aenter__()
                with gate.lock:
                    gate.blocked = False
                    live = True
            return True

        class Local:
            instance = pair.instance

            def handle(self, owner, ticket, request):
                if owner != 1 or ticket != session_digest(tree.name):
                    raise PermissionError()
                if request == "startup":
                    if phased and not server.started:
                        # Only the paired supervisor can observe progress. Do not
                        # retire the timer or permit admission on this response.
                        return dict(identity, checking=True, live=False, blocked=True, process=os.getpid())
                    request = "check"
                if not server.started:
                    raise PermissionError()
                if ready is not None and request in ("check", "admit"):
                    ready()
                if request == "check":
                    return dict(identity, live=live, blocked=gate.blocked, process=os.getpid())
                if request == "status":
                    return gate.observe()
                if request == "admit":
                    asyncio.run_coroutine_threadsafe(activate(), loop).result(timeout=30)
                    return {"admitted": True}
                if request == "close":
                    result = gate.observe(freeze=True) if live else {}
                    if any(result.values()):
                        return {"deferred": result}
                    server.should_exit = True
                    return {"closing": True}
                raise ValueError("request")

        if ready is not None:
            ready(checking=True)
        with listen(pair, Local()):
            try:
                if phased:
                    await health()
                if ready is not None:
                    await _check_sign_in()
                await server.serve()
            finally:
                if live:
                    await lifecycle.__aexit__(None, None, None)

    with runner:
        runner.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
