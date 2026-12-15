"""Zero-API-Key Open Metadata Clients for Anime/Hentai (Bangumi) & Doujin/3D/ASMR (DLsite).

Both providers work out-of-the-box without requiring user registration or API keys:
  - `BangumiClient` (`api.bgm.tv/v0`): Native Chinese titles, release dates, studios, tags & HD covers.
  - `DLsiteClient` (`www.dlsite.com/maniax/api/=/product.json`): Official RJ/VJ/BJ work metadata, circles (creators),
    tags, release dates & covers for 3D CG, Motion Comics & ASMR.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from server.plugins.site_adapters import sites

from server.config import ProxyRouter

BANGUMI_API_BASE = "https://api.bgm.tv/v0"
DLSITE_CODE_RE = re.compile(r"(?<![a-z0-9])((?:RJ|VJ|BJ)\d{6,8})(?!\d)", re.I)


def extract_dlsite_code(text: str) -> str:
    m = DLSITE_CODE_RE.search(text or "")
    return m.group(1).upper() if m else ""


class BangumiClient:
    """Bangumi v0 API client (zero API key required, supports NSFW subjects when `nsfw=True`)."""

    def __init__(
        self,
        *,
        base_url: str = BANGUMI_API_BASE,
        access_token: str = "",
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = (base_url or BANGUMI_API_BASE).strip().rstrip("/")
        self.access_token = (access_token or "").strip()
        self.proxy_router = proxy_router
        self._transport = transport
        self.last_network_error = False
        self.timeout = max(3.0, min(25.0, float(timeout)))

    def _options(self, url: str) -> dict[str, Any]:
        headers = {
            "User-Agent": "AVera/1.0 (https://github.com/dogmicats/AVera)",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        kw: dict[str, Any] = {"timeout": self.timeout, "follow_redirects": True, "headers": headers}
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        if not self.access_token:
            return sites(self.proxy_router).client_options("bangumi", url, kw)
        return kw

    def _endpoint(self, suffix):
        address = self.base_url + suffix
        # A configured API token remains scoped to its provider even after a public site move.
        if self.access_token or self.base_url != BANGUMI_API_BASE:
            return address
        return sites(self.proxy_router).url("bangumi", address)

    def episodes(self, subject_id: str) -> tuple[list[dict[str, Any]], str]:
        """Only normal episodes. Retain earlier pages on interrupted responses."""
        self.last_network_error = False
        url = self._endpoint("/episodes")
        rows: dict[int, dict[str, Any]] = {}
        if not subject_id.isdecimal():
            return [], "未能确认动画条目，请核对名称。"
        try:
            with httpx.Client(**self._options(url)) as client:
                for _ in range(30):
                    res = client.get(url, params={"subject_id": int(subject_id), "type": 0,
                                                  "offset": len(rows), "limit": 100})
                    res.raise_for_status()
                    payload = res.json()
                    page, total = payload["data"], int(payload["total"])
                    if not isinstance(page, list) or total < 0:
                        break
                    before = len(rows)
                    for item in page:
                        if (not isinstance(item, dict) or not item.get("id") or
                            str(item.get("subject_id", subject_id)) != subject_id or int(item.get("type", 0)) != 0):
                            return list(rows.values()), "分集信息不完整，请稍后再核对。"
                        rows[int(item["id"])] = item
                    if len(rows) == total:
                        return list(rows.values()), ""
                    if len(rows) == before:
                        break
        except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError):
            self.last_network_error = True
        return list(rows.values()), "分集目录尚未查完，已保留查到的集数，请稍后再试。"

    def search_anime(self, keyword: str, *, limit: int = 5) -> list[dict[str, Any]]:
        self.last_network_error = False
        q = (keyword or "").strip()
        if not q:
            return []
        url = self._endpoint("/search/subjects")
        kw = self._options(url)
        payload = {
            "keyword": q,
            "sort": "match",
            "filter": {"type": [2], "nsfw": True},  # type=2 -> Anime / OVA / H-anime
        }
        try:
            with httpx.Client(**kw) as hc:
                resp = hc.post(url, params={"limit": max(1, min(15, int(limit)))}, json=payload)
            if resp.status_code != 200:
                self.last_network_error = True
                return []
            body = resp.json()
            rows = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), list) else []
        except (httpx.HTTPError, OSError):
            self.last_network_error = True
            return []
        except Exception:
            return []

        out: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            sid = str(r.get("id") or "").strip()
            cn_name = str(r.get("name_cn") or "").strip()
            jp_name = str(r.get("name") or "").strip()
            title = cn_name or jp_name
            if not sid or not title:
                continue
            imgs = r.get("images") if isinstance(r.get("images"), dict) else {}
            cover = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or r.get("image") or "").strip()
            tags = [
                str(t.get("name") or "").strip()
                for t in (r.get("tags") or [])
                if isinstance(t, dict) and t.get("name")
            ][:16]
            score = 0.0
            rating = r.get("rating") if isinstance(r.get("rating"), dict) else {}
            if rating.get("score"):
                try:
                    score = float(rating["score"])
                except (TypeError, ValueError):
                    score = 0.0
            out.append({
                "source": "bangumi",
                "external_id": sid,
                "title": title,
                "original_title": jp_name,
                "plot": str(r.get("summary") or "").strip()[:1200],
                "release_date": str(r.get("date") or "").strip()[:10],
                "cover_url": cover,
                "tags": tags,
                "score": score,
                "eps": int(r.get("eps") or 0),
            })
        return out


class DLsiteClient:
    """DLsite official public JSON metadata client (RJ / VJ / BJ works, zero API key required)."""

    def __init__(
        self,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.proxy_router = proxy_router
        self._transport = transport
        self.last_network_error = False
        self.timeout = max(3.0, min(25.0, float(timeout)))

    def fetch_work(self, code: str) -> dict[str, Any] | None:
        self.last_network_error = False
        workno = extract_dlsite_code(code)
        if not workno:
            return None
        view = sites(self.proxy_router)
        url = view.url("dlsite", f"https://www.dlsite.com/maniax/api/=/product.json?workno={workno}&locale=zh_CN")
        kw: dict[str, Any] = {
            "timeout": self.timeout,
            "follow_redirects": True,
            "headers": {
                "User-Agent": "Mozilla/5.0 AVera-Metadata/1.0",
                "Accept": "application/json",
                "Cookie": "adultchecked=1; locale=zh-cn",
            },
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        try:
            with httpx.Client(**view.client_options("dlsite", url, kw)) as hc:
                resp = hc.get(url)
            if resp.status_code != 200:
                return None
            data = resp.json()
            item = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)
            if not isinstance(item, dict) or not item.get("work_name"):
                return None
        except (httpx.HTTPError, OSError):
            self.last_network_error = True
            return None
        except Exception:
            return None

        title = str(item.get("work_name") or "").strip()
        maker = str(item.get("maker_name") or item.get("circle_name") or "").strip()
        img_main = ""
        if isinstance(item.get("image_main"), dict):
            img_main = str(item["image_main"].get("url") or "").strip()
        elif isinstance(item.get("image_main"), str):
            img_main = item["image_main"].strip()
        if img_main.startswith("//"):
            img_main = f"https:{img_main}"
        tags = []
        for g in item.get("genres") or []:
            nm = str(g.get("name") if isinstance(g, dict) else g).strip()
            if nm and nm not in tags:
                tags.append(nm)
        cvs = []
        cre = item.get("creaters") if isinstance(item.get("creaters"), dict) else {}
        for v in cre.get("voice_by") or []:
            nm = str(v.get("name") if isinstance(v, dict) else v).strip()
            if nm and nm not in cvs:
                cvs.append(nm)
        rel_date = str(item.get("regist_date") or "").strip()[:10].replace("/", "-")
        return {
            "source": "dlsite",
            "external_id": workno,
            "title": title,
            "plot": str(item.get("intro_s") or item.get("intro") or "").strip()[:1200],
            "studio": maker,
            "actors": cvs or ([maker] if maker else []),
            "release_date": rel_date,
            "cover_url": img_main,
            "tags": tags[:20],
        }
