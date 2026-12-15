"""Multi-source on-demand trailer streaming proxy (V1.0 hidden by default via trailers.enabled=false)."""

from __future__ import annotations

import json
from typing import Any, Iterator

import httpx

from server.plugins.site_adapters import sites
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from server.config import ProxyRouter
from server.db.connection import DatabaseManager


def sort_trailer_urls(urls: list[str]) -> list[str]:
    """Prioritize non-geo-blocked sources (JavDB/MGStage/SOD/Prestige/FC2/GIGA) over DMM."""
    non_dmm = [u for u in urls if u and "dmm.co.jp" not in u.lower()]
    dmm = [u for u in urls if u and "dmm.co.jp" in u.lower()]
    return non_dmm + dmm


class TrailerProxyService:
    def __init__(
        self,
        db: DatabaseManager,
        proxy_router: ProxyRouter,
        *,
        enabled: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.proxy_router = proxy_router
        self.enabled = enabled
        self._transport = transport

    def get_urls_for_item(self, canonical_key: str) -> list[str]:
        with self.db.catalog_db() as conn:
            row = conn.execute(
                "SELECT trailer_urls_json FROM catalog_items WHERE canonical_key = ?", (canonical_key,)
            ).fetchone()
        if not row:
            return []
        raw = json.loads(row["trailer_urls_json"] or "[]")
        return sort_trailer_urls([str(u) for u in raw if isinstance(u, str) and u.startswith("http")])

    def stream_trailer(self, canonical_key: str, index: int, request: Request) -> Response:
        if not self.enabled:
            raise HTTPException(
                status_code=404,
                detail="预告片能力默认隐藏（trailers.enabled=false），未开启前不对外提供流式播放。",
            )
        urls = self.get_urls_for_item(canonical_key)
        if not urls:
            raise HTTPException(status_code=404, detail="该影片暂无可用预告片地址")
        target_url = urls[index if 0 <= index < len(urls) else 0]
        view = sites(self.proxy_router)
        site = ""
        if "?" not in target_url and "#" not in target_url:
            site = view.match(target_url, ("javtrailers", "javdb", "javbus", "giga", "mgstage", "fc2_market"))
            target_url = view.url(site, target_url)
        # DMM automatically routes via site_proxy channel if configured
        channel = "site_proxy" if "dmm.co.jp" in target_url.lower() else "scraper_proxy"
        _eff, proxy = self.proxy_router.resolve(target_url, channel=channel)

        req_headers = {"User-Agent": "AVera/0.2"}
        if request.headers.get("range"):
            req_headers["Range"] = request.headers["range"]

        kwargs: dict[str, Any] = {"timeout": 20.0, "follow_redirects": True, "trust_env": False}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy

        client = httpx.Client(**view.client_options(site, target_url, kwargs))
        try:
            resp = client.send(client.build_request("GET", target_url, headers=req_headers), stream=True)
        except httpx.HTTPError as exc:
            client.close()
            raise HTTPException(502, "这个预告暂时无法访问，请切换其他预告或稍后重试。") from exc
        if site and 300 <= resp.status_code < 400:
            resp.close()
            client.close()
            raise HTTPException(502, "预告片地址有变化，请先核对站点规则。")
        if resp.status_code >= 400:
            code = resp.status_code
            resp.close()
            client.close()
            raise HTTPException(status_code=code, detail=f"预告片源返回 HTTP {code}")

        resp_headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=1800",
            "X-AVera-Trailer-Channel": channel,
        }
        for hk in ("content-length", "content-range"):
            if hk in resp.headers:
                resp_headers[hk.title()] = resp.headers[hk]
        ctype = resp.headers.get("content-type", "video/mp4")

        def _gen() -> Iterator[bytes]:
            try:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    yield chunk
            finally:
                resp.close()
                client.close()

        return StreamingResponse(_gen(), status_code=resp.status_code, headers=resp_headers, media_type=ctype)
