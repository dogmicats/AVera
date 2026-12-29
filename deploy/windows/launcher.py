"""Serve the bundled Web client on this computer. Never attach to an existing process."""
from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import stat
import tempfile
import sys
import threading
from pathlib import Path


def restore_copy(source: Path, destination: Path) -> None:
    """Offline copy only. Never open the original databases or replace existing data."""
    if source.is_symlink() or source.is_junction():
        raise ValueError("linked backup")
    source = source.resolve(strict=True)
    if destination.exists() or source == destination or source in destination.parents:
        raise FileExistsError("non-empty or recursive destination")
    if any(not (source / "db" / name).is_file() for name in ("catalog.db", "user.db")):
        raise ValueError("missing databases")

    def manifest():
        entries = {}
        def fail(error):
            raise error
        for folder, dirs, files in os.walk(source, onerror=fail):
            for name in dirs + files:
                path = Path(folder) / name
                info = path.lstat()
                if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                    raise ValueError("not a regular backup")
                if name.endswith((".db-wal", ".db-journal")) and info.st_size:
                    raise ValueError("not a clean snapshot")
                entries[path.relative_to(source)] = (stat.S_ISDIR(info.st_mode), info.st_size, info.st_mtime_ns)
        return entries

    expected = manifest()
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=destination.parent) as tmp:
        staging = Path(tmp) / "copy"
        staging.mkdir()
        for rel, (directory, size, _) in expected.items():
            dest = staging / rel
            if directory:
                dest.mkdir()
            elif not rel.name.endswith((".db-shm", ".db-wal", ".db-journal")):
                # Do not copy read-only attributes that can make a valid recovery unusable.
                shutil.copyfile(source / rel, dest)
                if dest.stat().st_size != size:
                    raise ValueError("incomplete copy")
        if manifest() != expected:
            raise ValueError("backup changed during copy")
        for name, table in (("catalog.db", "catalog_items"), ("user.db", "users")):
            db = sqlite3.connect((staging / "db" / name).as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("damaged backup")
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    raise ValueError("unexpected database")
            finally:
                db.close()
        # On Windows rename fails if a destination appeared while copying.
        if destination.exists():
            raise FileExistsError("destination exists")
        staging.rename(destination)


def local_server(app, settings):
    import uvicorn
    # Closing a tab during a Range response can leave a Windows socket in
    # asyncio.Server.wait_closed() even after all ASGI requests have finished.
    # Bound the network drain only. Uvicorn still awaits lifespan shutdown,
    # including the copy worker and database cleanup, before returning.
    return uvicorn.Server(uvicorn.Config(
        app, host=settings.host, port=settings.port,
        proxy_headers=False, access_log=False, log_level="warning", log_config=None, server_header=False,
        timeout_graceful_shutdown=8,
    ))


def use_bundled_media_tools(root: Path) -> None:
    """Make the complete bundled pair available to existing subprocess callers."""
    folder = root / "runtime" / "media-tools"
    if folder.is_dir() and all((folder / name).is_file() for name in ("ffmpeg.exe", "ffprobe.exe")):
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


def _legacy_layout(data: Path) -> None:
    """Older portable backups with no extensions may contain only db and assets."""
    try:
        if (data.name != "data" or data.resolve() != data or data.is_mount()
                or {entry.name for entry in data.iterdir()} != {"db", "assets"}):
            return
        for path in (data / "db", data / "assets"):
            if path.resolve() != path or not path.is_dir() or path.is_mount():
                return
        (data / "plugins").mkdir(mode=0o700)
    except OSError:
        # Lack of permission to add an empty slot must not prevent legacy use.
        print("未能在本机资料目录准备扩展位置。请保留原启动方式，检查写入权限。", file=sys.stderr)


def main() -> int:
    root = Path(__file__).resolve().parents[3]
    use_bundled_media_tools(root)
    restore = os.environ.pop("AVERA_RESTORE_FROM", "") if "--restore" in sys.argv else ""
    # Do not inherit deployment paths, credentials or a LAN binding from another installation.
    for name in list(os.environ):
        if name.upper().startswith("AVERA_"):
            os.environ.pop(name)
    # The optional second address is loopback only. No arbitrary host or
    # port override; both the preflight socket and the ASGI server agree.
    host = "127.0.0.4" if "--isolated" in sys.argv else "127.0.0.1"
    os.environ.update(
        AVERA_DEPLOYMENT="windows", AVERA_HOST=host, AVERA_PORT="8780", AVERA_DISCOVERY_ENABLED="0",
        AVERA_DISCOVERY_MDNS="0", AVERA_DATA_DIR=str(root / "data"),
        AVERA_PLUGINS_DIR=str(root / "data" / "plugins"),
        OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", OPENCV_FOR_THREADS_NUM="1",
    )
    os.chdir(root / "app")
    if "--recovery-check" in sys.argv:
        if sys.argv[1:] != ["--managed", "--recovery-check"]:
            return 18
        from deploy.windows.managed import recovery_check
        sys.stdout.reconfigure(encoding="utf-8")
        return recovery_check(root)
    offer = "--offer-enrollment" in sys.argv
    if offer and sys.argv[1:] != ["--managed", "--offer-enrollment"]:
        return 17
    if "--managed" in sys.argv:
        try:
            from deploy.windows.managed import run, Ineligible
            try:
                code = run(root, host, restore, offer=offer)
            except Ineligible:
                return 20 if offer and not (root / ".data.avera-service").exists() else 17
            if code is not None:
                return code
        except FileExistsError:
            return 15 if restore else 17
        except OSError as exc:
            return 12 if getattr(exc, "winerror", 0) in (10013, 10048) else 17
        except Exception:
            # A failed handoff must never invoke the standalone boot path.
            return 17
    elif (root / ".avera-instance").exists() or (root / ".data.avera-service").exists():
        return 17
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((host, 8780))
        except OSError:
            return 12
        if restore:
            if (root / "data").exists():
                return 15
            try:
                restore_copy(Path(restore), root / "data")
            except Exception:
                return 16
        from server.app import create_app
        from server.config import AveraSettings

        settings = AveraSettings.from_env()
        app = create_app(settings)
        if "--managed" in sys.argv and host == "127.0.0.1":
            _legacy_layout(root / "data")
        server = local_server(app, settings)
        finished = threading.Event()

        def supervise():
            while not server.started:
                if finished.wait(0.05):
                    return
            tools = all(shutil.which(exe) for exe in ("ffmpeg", "ffprobe"))
            print("AVERA_READY" if tools else "AVERA_READY_NO_TOOLS", flush=True)
            # A blocking Windows CRT stdin read holds a handle lock needed
            # by native dependencies (including NumPy) during DLL startup.
            # This private pipe only ever carries a quit command or EOF.
            try:
                fd = sys.stdin.fileno()
                os.set_blocking(fd, False)
                while not finished.is_set():
                    try:
                        os.read(fd, 32)
                    except BlockingIOError:
                        finished.wait(0.2)
                        continue
                    except BrokenPipeError:
                        pass
                    break
            finally:
                server.should_exit = True

        threading.Thread(target=supervise, name="local-launcher", daemon=True).start()
        try:
            server.run(sockets=[listener])
        finally:
            finished.set()
        return 0 if server.started else 13


if __name__ == "__main__":
    sys.exit(main())
