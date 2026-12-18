"""Opt-in handover of an existing, self-contained installation.

An interactive administrator can authorize pairing. Only a local installer
can consume the short-lived, single-instance grant, after a clean shutdown.
The HTTP application never accepts a program, directory, address or command.
"""
from __future__ import annotations

from contextlib import contextmanager
import atexit
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from server.upgrade_wire import session_digest

_PREFIX = "AVera offline enrollment v1"
_WINDOW = 1800
_GATE = threading.RLock()
_LEASES = {}
_PROGRAM = Path(__file__).resolve().parents[1]
_WRITER = None


def bind_writer(data, install, target):
    """Called by the independent launcher only while holding the application writer lock."""
    global _WRITER
    if install != companion(data) or _PROGRAM != install / "versions" / target:
        raise ValueError("writer")
    _WRITER = data


def companion(data: Path) -> Path:
    if (not data.is_absolute() or ".." in data.parts or not data.name or data == data.parent
            or not re.fullmatch(r"[\w. -]{1,90}", data.name) or data.name.endswith((" ", "."))):
        raise ValueError("location")
    return data.with_name("." + data.name + ".avera-service")


def location_id(data):
    """Bound to the stable absolute placement. Only directories below it can rotate."""
    return hashlib.sha256(os.fsencode(data)).hexdigest()


def _regular(path, limit=16384):
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or not 0 < info.st_size <= limit):
        raise ValueError("unsafe enrollment file")
    return path


def _state(data):
    return data / "db" / ".update-enrollment"


def _proof(payload, key):
    body = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hmac.digest(key, (_PREFIX + body).encode(), "sha256").hex()


def build_stamp(root):
    """Compare the exact installed Python sources and the served entry page and bundles."""
    code = root / "server"
    if root.resolve() != root or code.resolve() != code or not code.is_dir() or code.is_mount():
        raise ValueError("program")
    entries = {"VERSION", "apps/web/dist/index.html", "apps/web/dist/assets/avera-app.js",
               "apps/web/dist/assets/avera-app.css"}
    def reject(_):
        raise ValueError("program")
    for directory, children, files in os.walk(code, onerror=reject):
        children[:] = [d for d in children if d != "__pycache__"]
        for d in children:
            folder = Path(directory, d)
            if folder.resolve() != folder or folder.is_mount():
                raise ValueError("program link")
        for name in files:
            if name.endswith(".py"):
                entries.add((Path(directory) / name).relative_to(root).as_posix())
    if not {"server/app.py", "server/config.py", "server/upgrade_enrollment.py",
            "server/api/v1/server_update.py", "server/upgrade_wire.py"} <= entries or len(entries) > 20000:
        raise ValueError("program files")
    result = hashlib.sha256()
    size = 0
    for name in sorted(entries):
        path = _regular(root / name, 32 << 20)
        data = path.read_bytes()
        size += len(data)
        if size > 512 << 20:
            raise ValueError("program size")
        if name.endswith(".py") or name == "VERSION":
            data = data.replace(b"\r\n", b"\n")
        result.update(name.encode("utf8") + b"\0" + hashlib.sha256(data).digest())
    return result.hexdigest()


def _record(path, payload, key):
    tmp = path.parent / (".enroll-" + secrets.token_hex(16))
    try:
        raw = json.dumps({"claim": payload, "seal": _proof(payload, key)}, separators=(",", ":")).encode()
        if len(raw) > 16384:
            raise ValueError("settings")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def verify_grant(data, key):
    wrapper = json.loads(_regular(_state(data)).read_bytes())
    claim = wrapper["claim"]
    if (not hmac.compare_digest(_proof(claim, key), wrapper["seal"])
            or claim["location"] != location_id(data)
            or not claim["expires"] - _WINDOW <= time.time() < claim["expires"]):
        raise ValueError("permission expired")
    return claim


@contextmanager
def claim_lock(data):
    """Share an OS lock with the installer. A timed-out operation cannot steal the lock."""
    path = companion(data).with_suffix(".avera-lease")
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("placement")
    if path.exists() and path.stat().st_nlink != 1:
        raise ValueError("lease")
    lock_fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(lock_fd, "r+b") as f:
        entry = os.fstat(f.fileno())
        if (not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1
                or not os.path.samestat(path.lstat(), entry)):
            raise ValueError("lease")
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        _regular(path, 8)
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield entry


def _claim_live(data):
    # Keep the OS lease while any background writer from this process might
    # be alive, including after the HTTP listener has stopped accepting work.
    with _GATE:
        if data not in _LEASES:
            guard = claim_lock(data)
            guard.__enter__()
            _LEASES[data] = guard


@atexit.register
def _release():
    with _GATE:
        while _LEASES:
            _, guard = _LEASES.popitem()
            guard.__exit__(None, None, None)


def _managed_child(data, supervisor):
    """The environment flag alone must never allow a second writer to start."""
    from server.upgrade_wire import Pair
    try:
        path = Path(os.getenv("AVERA_UPGRADE_CONNECTION", ""))
        if (_WRITER != data or path != supervisor / "channel" or _PROGRAM.parent != supervisor / "versions"
                or not re.fullmatch(r"[a-f0-9]{64}", _PROGRAM.name)
                or supervisor.resolve() != supervisor):
            return False
        config = json.loads(_regular(supervisor / "installation.json").read_bytes())
        return (config.get("enrolled", {}).get("location") == location_id(data)
                and Pair.load(path).instance == config["instance"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def check_legacy_start(data):
    """The old launcher must never bootstrap a new DB during a handoff."""
    if data is None or data == data.parent:
        return
    try:
        supervisor = companion(data)
    except ValueError:
        return
    canonical = data.resolve()
    if data != canonical:
        check_legacy_start(canonical)
    lease = supervisor.with_suffix(".avera-lease")
    if supervisor.exists() or supervisor.is_symlink():
        if _managed_child(data, supervisor):
            return
        raise RuntimeError("这套资料已接入本机更新服务。请用原配套安装器启动或检查恢复状态，勿重新初始化。")
    if lease.exists() or lease.is_symlink() or _state(data).exists():
        try:
            with _GATE:
                restarting = data not in _LEASES
                _claim_live(data)
                if restarting and _state(data).exists() and not os.getenv("AVERA_UPGRADE_CONNECTION"):
                    # A new unpaired process might have a different launch profile.
                    # Only the session that is still running may issue a new grant.
                    if not supervisor.exists() and not supervisor.is_symlink():
                        try:
                            key = _regular(data / "db/.signing_key", 512).read_bytes().strip()
                            verify_grant(data, key)
                        except (OSError, ValueError, TypeError, KeyError):
                            pass
                        else:
                            _regular(_state(data)).unlink()
        except (OSError, ValueError):
            raise RuntimeError("另一进程正在接入或使用这套资料。请先核对安装器状态，勿重复启动。") from None
        if supervisor.exists() or supervisor.is_symlink():
            raise RuntimeError("已完成接入，请用原配套安装器启动。")


def _layout(settings):
    db = settings.db_dir.absolute()
    data = db.parent
    if (settings.sandbox_mode or settings.server_environment == "docker" or db.name != "db" or data.parent == data or data.resolve() != data or
            settings.assets_dir.absolute() != data / "assets" or
            settings.plugins_dir.absolute() != data / "plugins" or
            {p.name for p in data.iterdir()} != {"assets", "plugins", "db"} or
            any(not f.is_dir() or f.resolve() != f or f.is_mount() for f in data.iterdir()) or
            data.is_mount() or data.parent.stat().st_dev != data.stat().st_dev):
        return None
    if companion(data).exists() or companion(data).is_symlink():
        return None
    return data


def _compatible(settings, data):
    if any((data / "plugins").iterdir()):
        return "这台服务器有外部插件。请先用配套安装器核对插件兼容性，保留现有插件和配置。"
    if (settings.host not in ("127.0.0.1", "0.0.0.0") or not 1024 <= settings.port <= 65535
            or len(settings.server_name) > 80 or settings.sandbox_limit or settings.admin_password_init
            or settings.ml_model != "ViT-B-32" or settings.ml_api_key or settings.legacy_amane_dir
            or settings.legacy_user_dir or settings.legacy_resources_dir
            or settings.mcp_allow_plugin_write or settings.download_dispatch_enabled or
            settings.upgrade_dispatch_enabled or settings.ml_base_url or settings.advertise_url
            or settings.wan_url or settings.discovery_share_wan or os.getenv("AVERA_SIGNING_SECRET")
            or os.getenv("AVERA_CORS_ORIGINS") or os.getenv("AVERA_TRUSTED_PROXIES")
            or any(os.getenv("AVERA_" + k) for k in (
                "MCP_TOKEN", "MCP_SCOPE", "UPDATE_MANIFEST", "MOUNTED_ROOTS_FILE",
                "CREATOR_SNIFF_INDEXERS", "LIVE_PORTRAIT_ROTATE_DAYS", "MEDIA_ROOT",
                "MEDIA_CLOUD_DIR", "MEDIA_LOCAL_DIR", "FFMPEG_MAX_HEAVY", "FFMPEG_MAX_SNAP", "FFMPEG_THREADS"))):
        return "这台服务器有独立的授权或网络配置。请保留原启动方式，先在本机核对配置兼容性。"
    if (data.parent.stat().st_dev != data.stat().st_dev or not os.access(data.parent, os.W_OK)
            or os.name == "posix" and data.stat().st_uid != os.geteuid()):
        return "安装器在原位置没有安全接入权限。请用原安装账号核对数据目录。"
    if not hmac.compare_digest(_regular(data / "db" / ".signing_key", 512).read_bytes().strip(),
                               settings.signing_secret.encode()):
        raise ValueError("identity")
    return ""


def profile(s):
    # Closed list only. Do not serialize settings, environment variables or credentials.
    fields = (
        "host", "port", "server_name", "cookie_secure", "backup_retention", "thumb_cache_max_mb",
        "play_cache_max_mb", "watchdog_interval_sec", "skip_remote_frame_warm", "trailers_enabled",
        "discovery_enabled", "discovery_udp_port", "discovery_mdns_enabled",
    )
    return {key: getattr(s, key) for key in fields} | {
        "disable_bg_prewarm": os.getenv("AVERA_DISABLE_BG_PREWARM", "").lower() in ("1", "true", "yes")
    }


def handover(settings, version, principal, action=None):
    """No file is created on an ordinary GET."""
    if os.getenv("AVERA_UPGRADE_CONNECTION"):
        raise PermissionError()
    unavailable = {"state": "unsupported", "message": (
        "当前安装需要先核对数据目录和启动方式。可继续用原来的更新与备份入口。")}
    if settings.server_environment == "docker":
        return dict(unavailable, message="这套容器还没有配套的更新服务。请保留原来的容器更新和备份方式。")
    if settings.sandbox_mode:
        return dict(unavailable, message="独立测试环境不接管原服务。版本检查和备份入口仍然可用。")
    try:
        data = _layout(settings)
        if data is None:
            return unavailable
        issue = _compatible(settings, data)
        if issue:
            return dict(unavailable, message=issue)
        path = _state(data)
        key = settings.signing_secret.encode()
        if action is not None:
            with _GATE:
                _claim_live(data)
                if _layout(settings) != data:
                    raise ValueError("already managed")
                if action == "prepare":
                    existing = None
                    if path.exists():
                        try:
                            existing = verify_grant(data, key)
                        except (KeyError, ValueError, TypeError):
                            pass
                    if existing and existing["owner"] != principal.user_id:
                        return dict(state="busy", message="另一位管理员已在准备接入，请稍后重新检查。")
                    if not existing:
                        grant = dict(owner=principal.user_id, session=session_digest(principal.session_id),
                                     expires=int(time.time()) + _WINDOW, request=secrets.token_hex(16),
                                     version=version, location=location_id(data), config=profile(settings),
                                     program=build_stamp(_PROGRAM))
                        _record(path, grant, key)
                elif action == "cancel":
                    if path.exists():
                        try:
                            current = verify_grant(data, key)
                        except (KeyError, ValueError, TypeError):
                            current = None
                        if current and current["owner"] != principal.user_id:
                            raise ValueError("different administrator")
                        _regular(path).unlink()
                        if os.name == "posix":
                            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                            try:
                                os.fsync(fd)
                            finally:
                                os.close(fd)
                else:
                    raise ValueError("action")
        if path.exists():
            try:
                pending = verify_grant(data, key)
            except (KeyError, TypeError, ValueError):
                pending = None
            if pending:
                if pending["owner"] != principal.user_id:
                    return dict(state="busy", message="另一位管理员已在准备接入，请稍后重新检查。")
                return dict(state="prepared", expires=pending["expires"],
                            remaining_seconds=max(0, pending["expires"] - int(time.time())),
                            message="已为本机安装器保留接入许可。当前版本仍在运行，还没有切换。")
        return dict(state="ready", message="本机安装器可以检查现有资料。第一次接入后，升级会自动备份。")
    except (AttributeError, OSError, ValueError, TypeError, KeyError):
        if action:
            raise ValueError("enrollment unavailable") from None
        return unavailable
