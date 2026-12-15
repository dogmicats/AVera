"""Offline site maintainer utility. It never installs, publishes or contacts a website.

Use 'template' to edit a declaration, 'init' for an encrypted signing identity kept
outside the workspace, then 'sign' for one or more declarations. The output can be
read directly by AVera, or served unchanged at a public HTTPS subscription URL.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption, Encoding, PrivateFormat, load_pem_private_key,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.plugins import site_updates as fmt
from server.plugins.site_adapters import DEFAULTS, SiteError, builtin, expect, validate


def make_record(key, author, plugin):
    expect(isinstance(key, Ed25519PrivateKey))
    record = dict(format=fmt.FORMAT, public_key=fmt.encoded(key.public_key().public_bytes_raw()),
                  author=author, plugin=validate(plugin))
    record["signature"] = fmt.encoded(key.sign(fmt.canonical(record)))
    fmt.verify(record)
    return record


def _verified(raw):
    rows, bad = fmt.decode_index(raw)
    expect(not bad, "目录有损坏的条目，请从上次完整签名包开始。")
    return rows


def template(site, previous=None):
    if previous is not None:
        row = next((row for row in _verified(previous) if row["plugin"]["id"] == site), None)
        expect(row, "上一份规则包不含这个站点。新增站点请从兼容的内置模板开始。")
        plugin = row["plugin"]
        expect(plugin["version"] < 2_147_483_647, "版本号已达上限。")
        return dict(plugin, version=plugin["version"] + 1, note="请填写此次修订的原因")
    expect(site in DEFAULTS, "请选择内置模板，或用 --from 指定上一次的签名包。")
    data = builtin(site)
    data.update(version=2, note="请填写此次修订的原因")
    if "board" not in data:
        data["probe"] = {"path": "/", "contains": data["name"] if len(data["name"]) >= 3 else data["origin"][8:]}
    return data


def catalogue(changes, previous=None):
    """Keep untouched entries intact. Reject accidental re-use of a published revision."""
    entries = {row["plugin"]["id"]: row for row in _verified(previous)} if previous is not None else {}
    touched = set()
    for row in changes:
        plugin = fmt.verify(row)
        site = plugin["id"]
        expect(site not in touched, "同一站点只能提交一份修订。")
        touched.add(site)
        if site in entries:
            old = entries[site]
            expect(fmt.fingerprint(old) == fmt.fingerprint(row), "维护者不同，不能覆盖此目录中的站点。")
            expect(plugin["version"] > old["plugin"]["version"], "请提高修订版本号。")
        entries[site] = row
    expect(touched, "没有可发布的修订。")
    raw = fmt.canonical(dict(format=fmt.INDEX, packages=list(entries.values())))
    expect(_verified(raw) == list(entries.values()))
    return raw


def _write(path, data, private=False):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                           0o600 if private else 0o644), "wb") as f:
        f.write(data)


def _password(new):
    provided = os.getenv("AVERA_SITE_SIGNING_PASSWORD")
    password = provided or getpass.getpass("Signing key passphrase: ")
    if new:
        expect(len(password) >= 16, "Use at least 16 characters.")
        if not provided:
            expect(getpass.getpass("Repeat passphrase: ") == password, "Passphrases do not match.")
    return password.encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    draft = modes.add_parser("template", help="export an editable declaration")
    modes.add_parser("list", help="show built-in template identifiers and their uses")
    draft.add_argument("site")
    draft.add_argument("--from", dest="previous", type=Path, help="base this edit on the last signed catalogue")
    draft.add_argument("--out", type=Path, required=True)
    init = modes.add_parser("init", help="create an encrypted publisher identity outside the repository")
    init.add_argument("--key", type=Path, required=True)
    sign = modes.add_parser("sign", help="create a signed offline file or HTTPS feed")
    sign.add_argument("--key", type=Path, required=True)
    sign.add_argument("--author", required=True)
    sign.add_argument("--out", type=Path, required=True)
    sign.add_argument("--base", type=Path, help="retain unedited sites from the same publisher's signed catalogue")
    sign.add_argument("inputs", type=Path, nargs="+")
    verify = modes.add_parser("verify", help="check signatures and schema without any network access")
    verify.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.command == "list":
        for site, info in DEFAULTS.items():
            print(site, info["name"], info["origin"], "、".join(info["uses"]))
        return
    if args.command == "template":
        data = template(args.site, args.previous.read_bytes() if args.previous else None)
        _write(args.out, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())
        return
    if args.command == "verify":
        rows = _verified(args.input.read_bytes())
    else:
        expect(not args.key.resolve().is_relative_to(ROOT), "Keep signing keys outside the repository.")
        if args.command == "init":
            key = Ed25519PrivateKey.generate()
            data = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(_password(True)))
            _write(args.key, data, private=True)
            print("Publisher fingerprint", fmt.fingerprint({"public_key": fmt.encoded(key.public_key().public_bytes_raw())}))
            return
        key = load_pem_private_key(args.key.read_bytes(), password=_password(False))
        rows = [make_record(key, args.author, fmt.unpack(path.read_bytes())) for path in args.inputs]
        raw = catalogue(rows, args.base.read_bytes() if args.base else None)
        rows = _verified(raw)
        _write(args.out, raw)
    print("Publisher fingerprint", fmt.fingerprint(rows[0]))
    for row in rows:
        data = row["plugin"]
        print(data["id"], data["version"], data["origin"], fmt.digest(row))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, SiteError) as exc:
        sys.exit(str(exc) if isinstance(exc, SiteError) else "Cannot read key or rules, or output already exists.")
