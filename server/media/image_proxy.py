"""Unified public image proxy, SSRF guard, anti-hotlink Referer & allowed local asset checks."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import threading
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from server.plugins.site_adapters import sites

if TYPE_CHECKING:
    from server.context import AppContext

ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
MAX_REMOTE_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MiB
DEFAULT_PROXY_CACHE_MAX_MB = 512
_CLIENT_POOL_MAX = 8
_CACHE_WRITE_LOCK = threading.Lock()
_CACHE_WRITE_COUNT = 0
_REAL_HTTPX_CLIENT = httpx.Client
_CLIENT_POOL_LOCK = threading.Lock()
_CLIENT_POOL: dict[str, httpx.Client] = {}
_EMBY_IMAGE_PATH_RE = re.compile(r"^(/emby)?/(Items|Users)/[^/]+/Images/", re.IGNORECASE)
_RESTRICTED_ASSET_DIRS = frozenset({
    "posters", "stills", "thumbs", "frames", "frame_posters",
    "live_portraits", "portrait_cache", "cn_covers", "vhash_previews", "photos",
})

_REFERER_RULES: tuple[tuple[str, str], ...] = (
    ("dmm.co.jp", "https://www.dmm.co.jp/"),
    ("fanza", "https://www.dmm.co.jp/"),
    ("javbus", "https://www.javbus.com/"),
    ("javdb", "https://javdb.com/"),
    ("jdbstatic", "https://javdb.com/"),
    ("javtrailers", "https://javtrailers.com/"),
    ("jav321", "https://www.jav321.com/"),
    ("giga-web.jp", "https://www.giga-web.jp/"),
    ("mgstage.com", "https://www.mgstage.com/"),
    ("prestige-av.com", "https://www.prestige-av.com/"),
    ("sod.co.jp", "https://ec.sod.co.jp/"),
    ("r18.dev", "https://r18.dev/"),
)


def _pooled_client(proxy: str | None) -> httpx.Client:
    key = proxy or ""
    with _CLIENT_POOL_LOCK:
        client = _CLIENT_POOL.get(key)
        if client is not None and not client.is_closed:
            return client
        kw: dict[str, Any] = {
            "timeout": httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0),
            "follow_redirects": False,
            "trust_env": False,
            "limits": httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60.0),
        }
        if proxy:
            kw["proxy"] = proxy
        client = _REAL_HTTPX_CLIENT(**kw)
        if len(_CLIENT_POOL) >= _CLIENT_POOL_MAX:
            old_key = next(iter(_CLIENT_POOL))
            old_client = _CLIENT_POOL.pop(old_key, None)
            if old_client is not None:
                try:
                    old_client.close()
                except Exception:
                    pass
        _CLIENT_POOL[key] = client
        return client


def _detect_verified_image_ext(buf: bytes | bytearray, ctype: str) -> str | None:
    """Validate actual image magic bytes and reject JSON/HTML/text responses."""
    raw_ct = (ctype or "").split(";", 1)[0].strip().lower()
    if raw_ct and not raw_ct.startswith("image/") and raw_ct not in ("application/octet-stream", "binary/octet-stream"):
        return None
    if raw_ct == "image/svg+xml":
        return None
    head = bytes(buf[:16])
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if head.startswith(b"BM"):
        return ".bmp"
    if len(head) >= 12 and head[4:8] == b"ftyp" and any(b in head[8:16] for b in (b"avif", b"avis", b"mif1", b"heic", b"heix")):
        return ".avif"
    return None


def b64url_encode(raw: str) -> str:
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def b64url_decode(encoded: str) -> str:
    s = (encoded or "").strip()
    if not s:
        return ""
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii")).decode("utf-8")


def referer_for_url(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for needle, ref in _REFERER_RULES:
        if needle in host:
            return ref
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/"
    return ""


_TRANSPARENT_PROXY_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def _ip_is_forbidden(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _ip_is_transparent_proxy_fake_ip(ip_str: str) -> bool:
    """RFC 2544 (198.18.0.0/15) used as Fake-IP pool by Clash/Mihomo/Sing-box/Surge."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv4Address) and ip in _TRANSPARENT_PROXY_FAKE_IP_NET


def _url_matches_origin_base(url: str, base: str) -> bool:
    """Match an origin and its path subtree, never a hostname prefix."""
    try:
        target = urllib.parse.urlparse(url)
        origin = urllib.parse.urlparse(base)
        if origin.scheme not in ("http", "https") or not origin.hostname:
            return False
        base_path = origin.path.rstrip("/")
        target_port = target.port if target.port is not None else (443 if target.scheme == "https" else 80)
        origin_port = origin.port if origin.port is not None else (443 if origin.scheme == "https" else 80)
        return bool(
            target.scheme == origin.scheme
            and (target.hostname or "").lower() == origin.hostname.lower()
            and target_port == origin_port
            and (target.path == base_path or target.path.startswith(base_path + "/"))
        )
    except ValueError:
        return False


def is_safe_public_url(
    url: str,
    *,
    allowed_internal_bases: tuple[str, ...] = (),
    fail_closed_on_dns: bool = False,
) -> tuple[bool, str]:
    """Validate an external HTTP(S) URL against SSRF (blocks loopback/private/link-local/metadata IPs)."""
    raw = (url or "").strip()
    if not raw:
        return False, "Empty URL"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http/https schemes are allowed"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Missing URL host"
    # Allow explicitly configured Emby/Jellyfin library servers on LAN
    for base in allowed_internal_bases:
        b = (base or "").strip().rstrip("/")
        if b and _url_matches_origin_base(raw, b):
            return True, "allowed_library_origin"
    norm_host = host.rstrip(".")
    if (
        not norm_host
        or norm_host in ("localhost", "localhost.localdomain")
        or norm_host.endswith((".local", ".lan", ".internal", ".home", ".arpa"))
    ):
        return False, f"Forbidden internal hostname: {host}"
    # Literal IP check (always strict — never allow literal 198.18.x.x or private IPs)
    try:
        ip = ipaddress.ip_address(norm_host)
        if _ip_is_forbidden(str(ip)):
            return False, f"Forbidden internal IP: {host}"
        return True, "ok"
    except ValueError:
        pass
    # DNS resolution check (all returned A/AAAA records must be public, or transparent-proxy Fake-IP for FQDNs)
    is_public_fqdn = "." in norm_host and not norm_host.startswith(".")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        if fail_closed_on_dns:
            return False, "DNS resolution failed"
        # If DNS fails locally (e.g. only resolvable via upstream proxy), still block known bad hostnames
        return True, "dns_deferred_to_proxy"
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        resolved_ip = str(sockaddr[0])
        if _ip_is_forbidden(resolved_ip):
            if is_public_fqdn and _ip_is_transparent_proxy_fake_ip(resolved_ip):
                continue
            return False, f"Hostname {host} resolves to forbidden IP {resolved_ip}"
    return True, "ok"


def configured_emby_bases(
    ctx: AppContext,
    *,
    allowed_library_keys: set[str] | None = None,
) -> list[tuple[str, str]]:
    """Return list of (base_url, api_key) for configured Emby/Jellyfin libraries."""
    out: list[tuple[str, str]] = []
    with ctx.db.catalog_db() as cconn:
        for lib in cconn.execute(
            "SELECT library_key, provider, root_path, config_json FROM libraries WHERE provider IN ('emby', 'jellyfin')"
        ).fetchall():
            lkey = str(lib["library_key"] or "")
            if allowed_library_keys is not None and lkey not in allowed_library_keys:
                continue
            cfg = json.loads(lib["config_json"] or "{}")
            base = str(cfg.get("base_url") or lib["root_path"] or "").rstrip("/")
            if base:
                out.append((base, str(cfg.get("api_key") or "").strip()))
    return out


def is_allowed_local_image(
    img_path: Path,
    ctx: AppContext,
    *,
    allowed_library_keys: set[str] | None = None,
) -> bool:
    """Strictly verify img_path has an image extension and lies inside allowed library/asset roots."""
    if img_path.suffix.lower() not in ALLOWED_IMAGE_EXTS:
        return False
    try:
        resolved = img_path.resolve()
    except OSError:
        return False
    assets_root = ctx.settings.assets_dir.resolve()
    if resolved == assets_root or assets_root in resolved.parents:
        rel_parts = resolved.relative_to(assets_root).parts
        # Feedback attachments are served only through their owner-scoped report.
        if rel_parts and rel_parts[0].lower() == "feedback_reports":
            return False
        if allowed_library_keys is not None:
            top = rel_parts[0].lower() if rel_parts else ""
            if top in _RESTRICTED_ASSET_DIRS:
                return False
        return True

    allowed_roots: list[Path] = []
    with ctx.db.catalog_db() as cconn:
        for r in cconn.execute("SELECT library_key, root_path FROM libraries WHERE root_path != ''").fetchall():
            if allowed_library_keys is not None and str(r["library_key"] or "") not in allowed_library_keys:
                continue
            allowed_roots.append(Path(ctx.path_mapper.to_local(str(r["root_path"]))))
        if allowed_library_keys is None:
            for r in cconn.execute("SELECT target_prefix FROM path_mappings WHERE target_prefix != ''").fetchall():
                allowed_roots.append(Path(str(r["target_prefix"])))
    for root in allowed_roots:
        try:
            rr = root.resolve()
        except OSError:
            continue
        if resolved == rr or rr in resolved.parents:
            return True
    return False


def _enforce_proxy_cache_cap(cache_dir: Path, max_mb: int = DEFAULT_PROXY_CACHE_MAX_MB) -> None:
    limit_bytes = max(32, int(max_mb)) * 1024 * 1024
    try:
        files = [p for p in cache_dir.iterdir() if ".tmp" not in p.name and p.is_file()]
    except OSError:
        return
    total = sum(p.stat().st_size for p in files if p.exists())
    if total <= limit_bytes:
        return
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0)
    for p in files:
        if total <= int(limit_bytes * 0.85):
            break
        try:
            sz = p.stat().st_size
            p.unlink(missing_ok=True)
            total -= sz
        except OSError:
            continue


def media_type_for_path(p: Path) -> str:
    ext = p.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".avif": "image/avif",
    }.get(ext, "image/jpeg")


def fetch_remote_image_cached(
    url: str,
    ctx: AppContext,
    *,
    max_bytes: int = MAX_REMOTE_IMAGE_BYTES,
    cache_max_mb: int = DEFAULT_PROXY_CACHE_MAX_MB,
    public_art_only: bool = False,
    allowed_library_keys: set[str] | None = None,
) -> tuple[Path, str] | None:
    """Safely fetch a remote image via ProxyRouter with SSRF protection, Referer & bounded disk cache."""
    all_emby_bases = configured_emby_bases(ctx)
    emby_bases = [] if public_art_only else configured_emby_bases(ctx, allowed_library_keys=allowed_library_keys)
    allowed_bases = tuple(b for b, _k in emby_bases)
    all_emby_origins = tuple(b for b, _k in all_emby_bases)
    view = sites(ctx)
    # A plugin cannot acquire a configured library's authentication by choosing its origin.
    moved = view.asset(url) if not public_art_only and not any(_url_matches_origin_base(url, b) for b in all_emby_origins) else url
    if moved != url and any(_url_matches_origin_base(moved, b) for b in all_emby_origins):
        raise PermissionError("请核对图片站点地址。")
    adjusted = bool(view.match(moved, view.overrides)) and not any(
        _url_matches_origin_base(url, b) for b in all_emby_origins)
    url = moved
    if any(_url_matches_origin_base(url, b) for b in all_emby_origins):
        if not any(_url_matches_origin_base(url, b) for b in allowed_bases):
            raise PermissionError("当前账号无权访问该媒体库图片源。")
        parsed_emby = urllib.parse.urlparse(url)
        if not _EMBY_IMAGE_PATH_RE.match(parsed_emby.path or ""):
            raise PermissionError("仅允许代理 Emby/Jellyfin 图片接口路径。")
    ok, _reason = is_safe_public_url(url, allowed_internal_bases=allowed_bases,
                                    fail_closed_on_dns=adjusted)
    if not ok:
        raise PermissionError(f"Blocked unsafe remote image URL: {_reason}")

    cache_dir = ctx.settings.assets_dir / "img_proxy_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]

    def _check_cache() -> tuple[Path, str] | None:
        for ext in (".jpg", ".webp", ".png", ".gif", ".avif"):
            cand = cache_dir / f"p_{digest}{ext}"
            if cand.is_file() and cand.stat().st_size > 32:
                return cand, media_type_for_path(cand)
        return None

    cached_hit = _check_cache()
    if cached_hit is not None:
        return cached_hit

    base_headers: dict[str, str] = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    global _CACHE_WRITE_COUNT
    current_url = url
    for _hop in range(4):
        headers = dict(base_headers)
        channel = "scraper_proxy"
        if any(_url_matches_origin_base(current_url, b) for b in all_emby_origins):
            parsed_hop = urllib.parse.urlparse(current_url)
            if not _EMBY_IMAGE_PATH_RE.match(parsed_hop.path or ""):
                raise PermissionError("仅允许代理 Emby/Jellyfin 图片接口路径。")
            matched_emby = False
            for base, api_key in emby_bases:
                if _url_matches_origin_base(current_url, base):
                    if api_key:
                        headers["X-Emby-Token"] = api_key
                    channel = "local_direct"
                    matched_emby = True
                    break
            if not matched_emby:
                raise PermissionError("当前账号无权访问该媒体库图片源。")
        if channel != "local_direct":
            ref = referer_for_url(current_url)
            if ref:
                ref = view.generated(ref, view.overrides)
            if ref:
                headers["Referer"] = ref
        _ch, proxy = ctx.proxy_router.resolve(current_url, channel=channel)
        ok, reason = is_safe_public_url(
            current_url, allowed_internal_bases=allowed_bases,
            fail_closed_on_dns=not bool(proxy),
        )
        if not ok:
            raise PermissionError(f"Blocked unsafe remote image URL: {reason}")
        use_pool = httpx.Client is _REAL_HTTPX_CLIENT
        client_kwargs: dict[str, Any] = {"timeout": 15.0, "follow_redirects": False, "trust_env": False}
        if proxy:
            client_kwargs["proxy"] = proxy
        try:
            if use_pool:
                client = _pooled_client(proxy)
                stream_ctx = client.stream("GET", current_url, headers=headers)
                own_client = None
            else:
                own_client = httpx.Client(**client_kwargs)
                own_client.__enter__()
                stream_ctx = own_client.stream("GET", current_url, headers=headers)
            try:
                with stream_ctx as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        if public_art_only:
                            return None
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            return None
                        nxt = urllib.parse.urljoin(current_url, loc)
                        ok_hop, reason_hop = is_safe_public_url(nxt, allowed_internal_bases=allowed_bases)
                        if not ok_hop:
                            raise PermissionError(f"Blocked unsafe redirect target: {reason_hop}")
                        if adjusted and not _url_matches_origin_base(nxt, url):
                            return None
                        current_url = nxt
                        continue
                    if resp.status_code != 200:
                        return None
                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            return None
                    if len(buf) < 32:
                        return None
                    ctype = (resp.headers.get("content-type") or "").lower()
                    ext = _detect_verified_image_ext(buf, ctype)
                    if ext is None:
                        return None
                    from server.media.disk_headroom import has_headroom
                    if not has_headroom(cache_dir, len(buf)):
                        return None
                    out_path = cache_dir / f"p_{digest}{ext}"
                    tmp = out_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
                    try:
                        tmp.write_bytes(bytes(buf))
                        # Windows cannot replace a destination while another writer/evictor holds it.
                        with _CACHE_WRITE_LOCK:
                            tmp.replace(out_path)
                            _CACHE_WRITE_COUNT += 1
                            if cache_max_mb != DEFAULT_PROXY_CACHE_MAX_MB or _CACHE_WRITE_COUNT % 32 == 0:
                                _enforce_proxy_cache_cap(cache_dir, max_mb=cache_max_mb)
                    finally:
                        tmp.unlink(missing_ok=True)
                    return out_path, media_type_for_path(out_path)
            finally:
                if own_client is not None:
                    own_client.__exit__(None, None, None)
        except PermissionError:
            raise
        except Exception:
            return None
    return None
