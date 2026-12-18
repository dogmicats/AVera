"""AVera runtime configuration, hot/cold storage layout, PathMapper, and 4-channel ProxyRouter."""

from __future__ import annotations

import ipaddress
import os
import secrets
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Frozen invariants (checked by tools/check_frozen.py)
DEFAULT_PORT = 8780
DISCOVERY_UDP_PORT = 8781
DISCOVERY_MAGIC = "AVERA_DISCOVER_V1"
MDNS_SERVICE_TYPE = "_avera._tcp.local."
SQLITE_BUSY_TIMEOUT_MS = 10000
TRAILERS_ENABLED_DEFAULT = False
FINISH_RATIO = 0.95
LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 900

REPO_ROOT = Path(__file__).resolve().parent.parent


def read_version() -> str:
    vf = REPO_ROOT / "VERSION"
    if vf.exists():
        return vf.read_text(encoding="utf-8").strip()
    return "0.1.0-m1"


VERSION = read_version()


@dataclass
class PathMappingRule:
    name: str
    source_prefix: str
    target_prefix: str
    desktop_smb_prefix: str = ""
    priority: int = 100

    def normalize_prefix(self, value: str) -> str:
        return value.replace("\\", "/").rstrip("/")


class PathMapper:
    """Cross-environment path prefix mapper (Emby/Host <-> AVera Container <-> Desktop SMB)."""

    def __init__(self, rules: list[PathMappingRule] | None = None) -> None:
        self._rules: list[PathMappingRule] = sorted(
            rules or [], key=lambda r: (r.priority, -len(r.source_prefix))
        )

    @property
    def rules(self) -> list[PathMappingRule]:
        return list(self._rules)

    def set_rules(self, rules: list[PathMappingRule]) -> None:
        self._rules = sorted(rules, key=lambda r: (r.priority, -len(r.source_prefix)))

    def to_local(self, raw_path: str) -> str:
        if not raw_path:
            return raw_path
        norm = raw_path.replace("\\", "/")
        for rule in self._rules:
            src = rule.normalize_prefix(rule.source_prefix)
            dst = rule.normalize_prefix(rule.target_prefix)
            if not src or not dst:
                continue
            if norm == src or norm.startswith(src + "/"):
                return dst + norm[len(src):]
        return raw_path

    def to_desktop_smb(self, local_path: str) -> str | None:
        if not local_path:
            return None
        norm = local_path.replace("\\", "/")
        for rule in self._rules:
            dst = rule.normalize_prefix(rule.target_prefix)
            smb = rule.normalize_prefix(rule.desktop_smb_prefix)
            if not dst or not smb:
                continue
            if norm == dst or norm.startswith(dst + "/"):
                return smb + norm[len(dst):]
        return None


@dataclass
class ProxyChannelsConfig:
    """Four-channel split proxy routing configuration (DESIGN_DATA_SCRAPER.md §3.1)."""

    # Channel 1: Local/LAN forced direct bypass (never proxied)
    local_bypass_hosts: list[str] = field(
        default_factory=lambda: ["localhost", "127.0.0.1", "::1", ".local", ".lan"]
    )
    # Channel 2: General scraper & sniffing proxy
    scraper_proxy: str = ""
    # Channel 3: Per-site independent proxy overrides (e.g. {"dmm.co.jp": "http://..."})
    site_proxies: dict[str, str] = field(default_factory=dict)
    # Channel 4: Independent AI / LLM proxy (blank = direct)
    ai_proxy: str = ""


def _matches_no_proxy(host: str, port: int | None) -> bool:
    host = host.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    for entry in (os.getenv("no_proxy") or os.getenv("NO_PROXY") or "").split(","):
        rule = entry.strip().lower()
        if rule == "*":
            return True
        if rule.startswith("["):
            literal, sep, suffix = rule[1:].partition("]")
            if not sep or (suffix and suffix != f":{port}"):
                continue
            rule = literal
        elif rule.count(":") == 1:
            rule, expected = rule.split(":")
            if expected != str(port):
                continue
        rule = rule.strip(".")
        if not rule:
            continue
        if address is not None:
            try:
                if address in ipaddress.ip_network(rule, strict=False):
                    return True
            except ValueError:
                continue
        elif host == rule or host.endswith("." + rule):
            return True
    return False


def _environment_proxy(target: urllib.parse.ParseResult) -> str | None:
    scheme = target.scheme.lower()
    port = target.port or {"http": 80, "https": 443}.get(scheme)
    if _matches_no_proxy(target.hostname or "", port):
        return None
    names = (f"{scheme}_proxy", "all_proxy") if scheme in {"http", "https"} else ("all_proxy",)
    for name in names:
        for key in (name, name.upper()):
            candidate = os.getenv(key, "").strip()
            if not candidate or any(ch.isspace() for ch in candidate):
                continue
            try:
                proxy = urllib.parse.urlsplit(candidate)
                if (
                    proxy.scheme in {"http", "https", "socks5", "socks5h"}
                    and proxy.hostname and proxy.port != 0 and not proxy.netloc.endswith(":")
                ):
                    return candidate
            except ValueError:
                continue  # Invalid IPv6 literal or port. Never log proxy credentials.
    return None


class ProxyRouter:
    """Resolves the exact proxy (or forced direct) per channel and target URL."""

    CHANNELS = ("local_direct", "scraper_proxy", "site_proxy", "ai_proxy")

    def __init__(self, cfg: ProxyChannelsConfig | None = None) -> None:
        self.cfg = cfg or ProxyChannelsConfig()

    def is_local_or_lan(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").strip().lower()
        if not host:
            return True
        for suffix in self.cfg.local_bypass_hosts:
            s = suffix.lower()
            if host == s or (s.startswith(".") and host.endswith(s)):
                return True
        try:
            ip = ipaddress.ip_address(host)
            return ip.is_private or ip.is_loopback or ip.is_link_local
        except ValueError:
            return False

    def resolve(self, url: str, channel: str = "scraper_proxy") -> tuple[str, str | None]:
        """Returns (effective_channel, proxy_url_or_None)."""
        if channel == "local_direct" or self.is_local_or_lan(url):
            return "local_direct", None

        if channel == "ai_proxy":
            return "ai_proxy", (self.cfg.ai_proxy.strip() or None)

        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        for domain, proxy_url in self.cfg.site_proxies.items():
            d = domain.strip().lower()
            if d and (host == d or host.endswith("." + d)):
                if proxy_url.strip():
                    return "site_proxy", proxy_url.strip()

        if channel == "site_proxy":
            return "site_proxy", None

        configured = self.cfg.scraper_proxy.strip()
        if configured:
            return "scraper_proxy", configured
        return "scraper_proxy", _environment_proxy(parsed)

    def masked_dict(self) -> dict[str, Any]:
        return {
            "local_direct": {
                "forced_direct": True,
                "bypass_hosts": list(self.cfg.local_bypass_hosts),
            },
            "scraper_proxy": mask_proxy_url(self.cfg.scraper_proxy),
            "site_proxies": {k: mask_proxy_url(v) for k, v in self.cfg.site_proxies.items()},
            "ai_proxy": mask_proxy_url(self.cfg.ai_proxy),
        }


def mask_secret(value: str) -> str:
    """Return a safe masked representation of secrets (never echo plaintext)."""
    s = (value or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return f"{s[:3]}****{s[-4:]}"


def mask_proxy_url(url: str) -> str:
    s = (url or "").strip()
    if not s:
        return ""
    parsed = urllib.parse.urlparse(s)
    if parsed.password:
        netloc = f"{parsed.username or ''}:****@{parsed.hostname or ''}"
        if parsed.port:
            netloc += f":{parsed.port}"
        return urllib.parse.urlunparse(parsed._replace(netloc=netloc))
    return s


DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
)


@dataclass
class AveraSettings:
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    db_dir: Path = field(default_factory=lambda: Path("./.avera-data/db"))
    assets_dir: Path = field(default_factory=lambda: Path("./.avera-data/assets"))
    plugins_dir: Path = field(default_factory=lambda: Path("./plugins"))
    sandbox_mode: bool = False
    sandbox_limit: int = 0
    skip_remote_frame_warm: bool = False
    cookie_secure: bool = False
    cors_allowed_origins: list[str] = field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))
    trusted_proxies: list[str] = field(default_factory=lambda: ["127.0.0.1", "::1"])
    signing_secret: str = ""
    admin_password_init: str = ""
    trailers_enabled: bool = TRAILERS_ENABLED_DEFAULT
    backup_retention: int = 14
    thumb_cache_max_mb: int = 2048
    play_cache_max_mb: int = 2048
    watchdog_interval_sec: float = 60.0
    ml_base_url: str = ""
    ml_model: str = "ViT-B-32"
    ml_api_key: str = ""
    mcp_allow_plugin_write: bool = False
    download_dispatch_enabled: bool = False
    upgrade_dispatch_enabled: bool = False
    discovery_enabled: bool = True
    discovery_udp_port: int = DISCOVERY_UDP_PORT
    discovery_mdns_enabled: bool = True
    discovery_share_wan: bool = False
    server_name: str = ""
    advertise_url: str = ""
    wan_url: str = ""
    legacy_amane_dir: str = ""
    legacy_user_dir: str = ""
    legacy_resources_dir: str = ""
    server_environment: str = "native"

    def ensure_dirs(self) -> None:
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("thumbs", "posters", "stills", "subtitles", "actors", "backups", "resources", "logs", "play-cache"):
            (self.assets_dir / sub).mkdir(parents=True, exist_ok=True)

    @property
    def catalog_db_path(self) -> Path:
        return self.db_dir / "catalog.db"

    @property
    def user_db_path(self) -> Path:
        return self.db_dir / "user.db"

    @property
    def thumbs_dir(self) -> Path:
        return self.assets_dir / "thumbs"

    @property
    def subtitles_dir(self) -> Path:
        return self.assets_dir / "subtitles"

    @property
    def backups_dir(self) -> Path:
        return self.assets_dir / "backups"

    @property
    def resources_dir(self) -> Path:
        return self.assets_dir / "resources"

    @property
    def play_cache_dir(self) -> Path:
        return self.assets_dir / "play-cache"

    @classmethod
    def from_env(cls) -> "AveraSettings":
        from server.providers.install_paths import installation_mode

        data_root = Path(os.environ.get("AVERA_DATA_DIR", "./.avera-data"))
        db_dir = Path(os.environ.get("AVERA_DB_DIR", str(data_root / "db")))
        assets_dir = Path(os.environ.get("AVERA_ASSETS_DIR", str(data_root / "assets")))
        plugins_dir = Path(os.environ.get("AVERA_PLUGINS_DIR", "./plugins"))
        if db_dir.name == "db":
            # Also guard non-HTTP launchers, before creating a signing key or directory.
            from server.upgrade_enrollment import check_legacy_start
            check_legacy_start(db_dir.absolute().parent)
        signing_secret = os.environ.get("AVERA_SIGNING_SECRET", "").strip()
        if not signing_secret:
            secret_file = db_dir / ".signing_key"
            db_dir.mkdir(parents=True, exist_ok=True)
            if secret_file.exists():
                signing_secret = secret_file.read_text(encoding="utf-8").strip()
            else:
                signing_secret = secrets.token_hex(32)
                secret_file.write_text(signing_secret, encoding="utf-8")
        return cls(
            host=os.environ.get("AVERA_HOST", "0.0.0.0"),
            port=int(os.environ.get("AVERA_PORT", str(DEFAULT_PORT))),
            db_dir=db_dir,
            assets_dir=assets_dir,
            plugins_dir=plugins_dir,
            sandbox_mode=os.environ.get("AVERA_SANDBOX_MODE", "0").lower() in ("1", "true", "yes"),
            sandbox_limit=int(os.environ.get("AVERA_SANDBOX_LIMIT", "0") or "0"),
            skip_remote_frame_warm=os.environ.get("AVERA_SKIP_REMOTE_FRAME_WARM", "0").lower()
            in ("1", "true", "yes"),
            cookie_secure=os.environ.get("AVERA_COOKIE_SECURE", "0").lower() in ("1", "true", "yes"),
            cors_allowed_origins=[
                o
                for o in dict.fromkeys(
                    list(DEFAULT_CORS_ORIGINS)
                    + [
                        x.strip().rstrip("/")
                        for x in os.environ.get("AVERA_CORS_ORIGINS", "").split(",")
                        if x.strip()
                    ]
                )
                if o != "*"
            ],
            trusted_proxies=[
                x.strip()
                for x in os.environ.get("AVERA_TRUSTED_PROXIES", "127.0.0.1,::1").split(",")
                if x.strip()
            ],
            signing_secret=signing_secret,
            admin_password_init=os.environ.get("AVERA_ADMIN_PASSWORD", ""),
            trailers_enabled=os.environ.get("AVERA_TRAILERS_ENABLED", "0").lower() in ("1", "true", "yes"),
            backup_retention=max(1, int(os.environ.get("AVERA_BACKUP_RETENTION", "14"))),
            thumb_cache_max_mb=max(64, int(os.environ.get("AVERA_THUMB_CACHE_MAX_MB", "2048"))),
            play_cache_max_mb=max(64, int(os.environ.get("AVERA_PLAY_CACHE_MAX_MB", "2048"))),
            watchdog_interval_sec=max(0.1, float(os.environ.get("AVERA_WATCHDOG_INTERVAL_SEC", "60"))),
            ml_base_url=os.environ.get("AVERA_ML_BASE_URL", "").strip(),
            ml_model=os.environ.get("AVERA_ML_MODEL", "ViT-B-32").strip() or "ViT-B-32",
            ml_api_key=os.environ.get("AVERA_ML_API_KEY", "").strip(),
            upgrade_dispatch_enabled=os.environ.get("AVERA_UPGRADE_DISPATCH_ENABLED", "0").lower()
            in ("1", "true", "yes"),
            download_dispatch_enabled=os.environ.get("AVERA_DOWNLOAD_DISPATCH_ENABLED", "0").lower()
            in ("1", "true", "yes"),
            mcp_allow_plugin_write=os.environ.get("AVERA_MCP_ALLOW_PLUGIN_WRITE", "0").lower()
            in ("1", "true", "yes"),
            discovery_enabled=os.environ.get("AVERA_DISCOVERY_ENABLED", "1").lower()
            not in ("0", "false", "no", "off"),
            discovery_udp_port=max(
                0, min(65535, int(os.environ.get("AVERA_DISCOVERY_UDP_PORT", str(DISCOVERY_UDP_PORT)) or DISCOVERY_UDP_PORT))
            ),
            discovery_mdns_enabled=os.environ.get("AVERA_DISCOVERY_MDNS", "1").lower()
            not in ("0", "false", "no", "off"),
            discovery_share_wan=os.environ.get("AVERA_DISCOVERY_SHARE_WAN", "0").lower()
            in ("1", "true", "yes"),
            server_name=os.environ.get("AVERA_SERVER_NAME", "").strip(),
            advertise_url=os.environ.get("AVERA_ADVERTISE_URL", "").strip().rstrip("/"),
            wan_url=os.environ.get("AVERA_WAN_URL", "").strip().rstrip("/"),
            legacy_amane_dir=os.environ.get("AVERA_LEGACY_AMANE_DATA_DIR")
            or os.environ.get("AVERA_LEGACY_AMANE_DIR", ""),
            legacy_user_dir=os.environ.get("AVERA_LEGACY_USER_DATA_DIR", ""),
            legacy_resources_dir=os.environ.get("AVERA_LEGACY_RESOURCES_DIR", ""),
            server_environment=installation_mode(),
        )
