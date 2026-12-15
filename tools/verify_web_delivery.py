"""Compare the actual AVera entry points with the packaged Web build, without signing in.

Example:
    python tools/verify_web_delivery.py --dist apps/web/dist http://127.0.0.1:8780/

Supply each URL as it is used, including a reverse proxy's trailing slash.
A match proves the bundle reached that entry point. It does not prove the layout.
"""
from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import httpx


class DeliveryError(Exception):
    """A public-facing check failed. Never include URLs, headers or page contents."""


class _Entry(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.assets: dict[str, list[str]] = {"avera-app.js": [], "avera-app.css": []}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        pairs = dict(attrs)
        if tag == "base" and "href" in pairs:
            raise DeliveryError("入口更改了资源根路径，需核对子目录部署。")
        if tag == "script" and pairs.get("type") == "module":
            self.assets["avera-app.js"].append(pairs.get("src") or "")
        if tag == "link" and "stylesheet" in (pairs.get("rel") or "").split():
            self.assets["avera-app.css"].append(pairs.get("href") or "")


def _read(client: httpx.Client, url: str, name: str, limit: int) -> tuple[bytes, str]:
    with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code != 200:
            raise DeliveryError(f"{name} 返回 HTTP {response.status_code}，请核对最终入口及路径末尾的斜杠。")
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > limit:
                raise DeliveryError(f"{name} 超出预期大小，请检查返回内容或旧缓存。")
            data.extend(chunk)
        return bytes(data), response.headers.get("cache-control", "").lower()


def verify(client: httpx.Client, url: str, dist: Path) -> dict[str, str]:
    loc = urlsplit(url)
    if (
        loc.scheme not in ("http", "https") or not loc.hostname or loc.username is not None
        or loc.query or loc.fragment not in ("", "/") or not loc.path.endswith("/")
    ):
        raise DeliveryError("请提供以 / 结尾的服务入口，不附账号、查询参数或子页面。")
    base = loc._replace(fragment="").geturl()
    page, cache = _read(client, base, "入口", 512 * 1024)
    if not {"no-cache", "no-store"}.intersection(item.strip() for item in cache.split(",")):
        raise DeliveryError("首页没有声明重新验证或禁止存储，刷新后仍可能使用旧入口。")
    entry = _Entry()
    entry.feed(page.decode("utf-8"))
    entry.close()
    passed = {}
    for name, links in entry.assets.items():
        packaged = dist / "assets" / name
        data = packaged.read_bytes()
        if not data:
            raise DeliveryError(f"交付包里的 {name} 为空。")
        digest = hashlib.sha256(data).hexdigest()
        relative = f"assets/{name}?v={digest[:20]}"
        if links != ["./" + relative]:
            raise DeliveryError(f"入口引用的 {name} 与交付包不符，请检查运行中的服务和入口缓存。")
        # Fetch only these two known paths, exactly as requested by the browser.
        actual, _ = _read(client, base + relative, name, len(data))
        if hashlib.sha256(actual).hexdigest() != digest:
            raise DeliveryError(f"{name} 地址版本吻合，但内容不同，请检查静态目录或代理缓存。")
        passed[name] = digest[:20]
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="核对真实访问入口返回的 AVera 网页与交付包。")
    parser.add_argument("--dist", type=Path, required=True, help="交付包内包含 assets 的目录")
    parser.add_argument("urls", nargs="+", help="一个或多个实际访问入口，末尾保留 /")
    args = parser.parse_args()
    failed = False
    for i, url in enumerate(args.urls, 1):
        try:
            with httpx.Client(timeout=20, trust_env=False) as client:
                result = verify(client, url, args.dist)
            print(f"入口 {i} 内容一致", *result.values())
        except DeliveryError as exc:
            print(f"入口 {i} 核对失败，{exc}")
            failed = True
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
            print(f"入口 {i} 无法核对，请检查地址、网络与构建目录（{type(exc).__name__}）。")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
