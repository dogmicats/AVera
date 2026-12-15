"""Optional, explicit handoff to an operator's existing receiver. No cloud login here."""
from __future__ import annotations

import hashlib
import ipaddress
from urllib.parse import urlsplit

import httpx

from server.ingest.source_clues import resource_identity

TARGETS = ("115", "pikpak", "other")


def valid_url(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 512:
        return False
    if not value:
        return True
    if any(c.isspace() or ord(c) < 32 or c in "\\?#@" for c in value):
        return False
    try:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.port == 0:
            return False
        try:
            ip = ipaddress.ip_address(url.hostname)
        except ValueError:
            ip = None
        if ip and (ip.is_link_local or ip.is_multicast or ip.is_unspecified):
            return False
        # Plain HTTP is for a loopback, private network or Docker service.
        return url.scheme == "https" or (ip.is_private if ip else "." not in url.hostname or
                                          url.hostname.endswith((".lan", ".local", ".internal")))
    except (ValueError, UnicodeError):
        return False


def valid_config(cfg: dict) -> bool:
    return all(k in {f"to_{target}" for target in TARGETS} and valid_url(v) for k, v in cfg.items())


def dispatch(url: str, target: str, payload: dict) -> dict:
    links = payload.get("links") or []
    if not isinstance(links, list) or len(links) != 1 or not isinstance(links[0], str):
        return {"accepted": False}
    link = links[0]
    key = resource_identity(link)
    if (not key or len(link) > 8192 or not link.lower().startswith(("magnet:?", "ed2k://|file|"))
            or any(ord(c) < 32 for c in link)):
        return {"accepted": False}
    # No user profile, notes, history, cookies, paths or other candidates.
    uid = f"{payload.get('item_id')}:{target}:{key}"
    envelope = {"schema": "avera.download.v1", "target": target, "canonical_key": payload.get("canonical_key"),
                "request_id": hashlib.sha256(uid.encode()).hexdigest(), "uri": link}
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=8) as client:
            with client.stream("POST", url, json=envelope) as response:
                if response.status_code in {400, 401, 403, 404, 405, 410, 413, 415, 422}:
                    return {"accepted": False}
                if not response.is_success:
                    return {}
                data = bytearray()
                for part in response.iter_bytes(4096):
                    if len(data) + len(part) > 8192:
                        return {}
                    data.extend(part)
        import json
        receipt = json.loads(data)
        if not isinstance(receipt, dict) or receipt.get("request_id", envelope["request_id"]) != envelope["request_id"]:
            return {}
        if isinstance(receipt.get("accepted"), bool):
            return {"accepted": receipt["accepted"]}
    except (httpx.HTTPError, ValueError, UnicodeError):
        pass
    return {}  # Receipt lost. Do not claim failure and silently resend.


def setup(api) -> None:
    if not valid_config(api.config):
        raise ValueError("请填写接收脚本地址，去掉账号和网址参数。")
    for target in TARGETS:
        url = api.config.get("to_" + target)
        if url:
            api.register_action("send_" + target, lambda payload, url=url, target=target: dispatch(url, target, payload))
