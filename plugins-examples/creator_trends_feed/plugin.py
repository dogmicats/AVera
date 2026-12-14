"""MIT. Each JSON item needs canonical_name. RSS uses one creator per item."""
import html
import json
import re
from xml.etree import ElementTree

from server.media.image_proxy import is_safe_public_url


def parse_feed(data):
    if data.lstrip().startswith(b"<"):
        root = ElementTree.fromstring(data)
        for item in root.findall(".//item"):
            text = html.unescape(item.findtext("description") or "")
            yield {
                "canonical_name": item.findtext("creator") or item.findtext("title", "").strip(),
                "source_url": item.findtext("link", "").strip(),
                "raw_text": " ".join(re.sub(r"<[^>]*>", " ", text).split())[:4000],
                "style_tags": [tag.text.strip() for tag in item.findall("category") if tag.text],
                "preview_images": [el.get("url") for el in item.findall("enclosure")
                                   if el.get("type", "").startswith("image/") and el.get("url")],
            }
        return
    payload = json.loads(data)
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("JSON 榜单需要数组或 items 字段")
    yield from rows


def setup(host):
    def pull(limit=30):
        rows = []
        for url in host.get_config("feed_urls", []):
            if not is_safe_public_url(url, fail_closed_on_dns=True)[0]:
                raise ValueError("请配置公开榜单地址")
            with host.http_client(target_url=url, timeout=8) as client:
                with client.stream("GET", url, follow_redirects=False) as response:
                    response.raise_for_status()
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        if len(data) + len(chunk) > 2 * 1024 * 1024:
                            raise ValueError("榜单过大，请使用分页地址")
                        data.extend(chunk)
            for row in parse_feed(bytes(data)):
                rows.append(row)
                if len(rows) >= limit:
                    return rows
        return rows

    # Scheduled pulls are ingested by the host. A separate action illustrates push.
    def sync_now(payload):
        return host.ingest_creator_trends(
            pull(), source_name=host.get_config("source_name", ""),
            distill_with_llm=host.get_config("distill_with_llm", False) is True,
        )

    host.register_creator_trend_provider(pull)
    host.register_action("sync_now", sync_now)
