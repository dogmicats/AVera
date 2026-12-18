"""The local installer can manage its own slots or one original adjacent data directory."""
import hashlib
import os
import re

_ENVIRON = {
    "cookie_secure": "AVERA_COOKIE_SECURE",
    "backup_retention": "AVERA_BACKUP_RETENTION",
    "thumb_cache_max_mb": "AVERA_THUMB_CACHE_MAX_MB",
    "play_cache_max_mb": "AVERA_PLAY_CACHE_MAX_MB",
    "disable_bg_prewarm": "AVERA_DISABLE_BG_PREWARM",
    "watchdog_interval_sec": "AVERA_WATCHDOG_INTERVAL_SEC",
    "skip_remote_frame_warm": "AVERA_SKIP_REMOTE_FRAME_WARM",
    "trailers_enabled": "AVERA_TRAILERS_ENABLED",
    "discovery_enabled": "AVERA_DISCOVERY_ENABLED",
    "discovery_udp_port": "AVERA_DISCOVERY_UDP_PORT",
    "discovery_mdns_enabled": "AVERA_DISCOVERY_MDNS",
}


def live_data(install, conf):
    if "enrolled" not in conf:
        return install / "live"
    marker = conf["enrolled"]
    name = re.fullmatch(r"\.([\w. -]{1,90})\.avera-service", install.name)
    if not name or name[1].endswith((" ", ".")) or not isinstance(marker, dict):
        raise ValueError("installation")
    data = install.with_name(name[1])
    if (marker.get("location") != hashlib.sha256(os.fsencode(data)).hexdigest()
            or data.resolve() != data or data.is_symlink()):
        raise ValueError("installation")
    return data


def enrolled_environment(conf):
    if "enrolled" not in conf:
        return {}
    profile = conf["enrolled"]["config"]
    if (set(profile) != set(_ENVIRON) | {"host", "port", "server_name"}
            or profile["host"] != conf["host"] or profile["port"] != conf["port"]
            or (profile["server_name"] or "AVera") != conf["name"]
            or any(type(profile[k]) not in (bool, int, float) for k in _ENVIRON)):
        raise ValueError("settings")
    return {var: str(int(profile[k]) if k == "disable_bg_prewarm" else profile[k])
            for k, var in _ENVIRON.items()}
