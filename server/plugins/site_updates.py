"""Signed, individually installable JSON site adapters and optional read-only channels."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from server.plugins.site_adapters import bounded, expect, origin_allowed, public_path, validate, SiteError

FORMAT = "avera.site.1"
INDEX = "avera.site-index.1"
MAX_BYTES = 256 * 1024
MAX_RECORD = 12 * 1024
MAX_ENTRIES = 64


def _object(pairs):
    data = dict(pairs)
    expect(len(data) == len(pairs), "规则中有重复字段，未读取。")
    return data


def unpack(raw):
    expect(0 < len(raw) <= MAX_BYTES, "规则文件为空或超过 256 KB，请重新选择。")
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_object,
                          parse_constant=lambda _: expect(False))
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise SiteError("没能读懂这份文件，请检查是否选中了签名规则包。") from exc


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def _bytes(value, size):
    expect(isinstance(value, str) and len(value) <= 100)
    data = base64.b64decode(value, validate=True)
    expect(len(data) == size and encoded(data) == value)
    return data


def fingerprint(record):
    return hashlib.sha256(_bytes(record["public_key"], 32)).hexdigest()


def digest(record):
    return hashlib.sha256(canonical(record)).hexdigest()


def verify(record):
    try:
        expect(isinstance(record, dict) and set(record) == {"format", "public_key", "author", "plugin", "signature"},
               "请使用维护者签署的站点规则，普通配置或脚本不能安装。")
        expect(record["format"] == FORMAT and len(canonical(record)) <= MAX_RECORD)
        expect(bounded(record["author"], 64) and re.fullmatch(r"[\w. @()·-]+", record["author"]))
        key = Ed25519PublicKey.from_public_bytes(_bytes(record["public_key"], 32))
        key.verify(_bytes(record["signature"], 64), canonical({k: v for k, v in record.items() if k != "signature"}))
        return validate(record["plugin"])
    except SiteError:
        raise
    except (ValueError, TypeError, InvalidSignature, OverflowError, RecursionError) as exc:
        raise SiteError("规则签名或内容有误，已保留原版。请向维护者重新获取。") from exc


def decode_index(raw, pinned=""):
    """Reject ambiguous or mixed-publisher feeds. Bad siblings cannot supersede valid records."""
    payload = unpack(raw)
    expect(isinstance(payload, dict))
    if payload.get("format") == FORMAT:
        records = [payload]
    else:
        expect(set(payload) == {"format", "packages"} and payload["format"] == INDEX,
               "请选择 AVera 站点规则包或目录。")
        records = payload["packages"]
    expect(isinstance(records, list) and 0 < len(records) <= MAX_ENTRIES)
    valid, failures, keys = {}, [], set()
    for record in records:
        try:
            plugin = verify(record)
            signer = fingerprint(record)
        except SiteError as exc:
            failures.append(str(exc))
            continue
        expect(not pinned or pinned == signer, "维护者签名已更换，未接收。请通过原渠道核对后重新订阅。")
        keys.add(signer)
        expect(len(keys) == 1, "规则目录中有不同的签名，请按维护者分别订阅。")
        expect(plugin["id"] not in valid, "同一站点有两份规则，请维护者确认版本。")
        valid[plugin["id"]] = record
    if not valid:
        raise SiteError(failures[0])
    return list(valid.values()), len(failures)


def channel_url(address):
    try:
        parsed = urlsplit(address)
    except ValueError as exc:
        raise SiteError("请使用公开规则目录的 HTTPS 链接。") from exc
    expect(origin_allowed("https://" + parsed.netloc) and public_path(parsed.path)
           and address == "https://" + parsed.netloc + parsed.path and len(address) <= 360,
           "请使用公开 HTTPS 规则地址，去掉账号、端口和查询参数。")
    return address


def download(router, address):
    from server.ai.vision import public_fetch
    status, _, data = public_fetch(router, channel_url(address), timeout=6.0, limit=MAX_BYTES,
                                   follow_redirects=False, headers={"Accept": "application/json"})
    expect(status == 200, "更新地址暂时无法读取。请检查原地址或改用离线包，站点仍用原版。")
    return data


def local_index(db_dir):
    """A server operator can publish atomically without distributing the AVera application."""
    path = db_dir / "site-updates" / "catalog.json"
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as f:
        return f.read(MAX_BYTES + 1)
