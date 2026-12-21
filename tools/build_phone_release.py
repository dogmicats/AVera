"""Inspect a signed Android build and assemble a local, verified client release.

Step one produces a signing request, never a private key. Sign its original
request.bin bytes externally with the installation's Ed25519 release key. Step
two stages a fresh local directory. No uploads or changes to a running server.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server import phone_releases as mobile


def _run(args):
    return subprocess.check_output(
        args, stdin=subprocess.DEVNULL, timeout=150, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _describe(apk: Path, tools: Path, signer: str):
    if not mobile.HEX.fullmatch(signer):
        raise ValueError("expected a pinned, lowercase signer SHA256")
    archive = str(apk)
    result = _run(["java", "-jar", str(tools / "lib/apksigner.jar"), "verify", "--print-certs", archive])
    if re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})\s*$", result, re.M) != [signer]:
        raise ValueError("unexpected Android signer")
    badging = _run([str(tools / ("aapt.exe" if os.name == "nt" else "aapt")), "dump", "badging", archive])
    package = re.match(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badging)
    sdk = re.search(r"^sdkVersion:'(\d+)'", badging, re.M)
    if not package or package[1] != mobile.PACKAGE or not sdk or "application-debuggable" in badging:
        raise ValueError("not a supported standalone application")
    with zipfile.ZipFile(apk) as z:
        names = set(z.namelist())
        if len(names) != len(z.infolist()):
            raise ValueError("duplicate APK entry")
        # Native dependencies may include architectures without an app payload.
        abis = sorted(abi for abi in mobile.ABIS
                      if {f"lib/{abi}/libapp.so", f"lib/{abi}/libflutter.so"} <= names)
    if not abis:
        raise ValueError("no complete Android client")
    return {"package": package[1], "code": int(package[2]), "version": package[3], "signer": signer,
            "min_sdk": int(sdk[1]), "abis": abis}


def request(apk: Path, tools: Path, signer: str, notes: str, servers: list[str], expires: int) -> bytes:
    size = mobile._regular(apk, mobile.MAX_APK).st_size
    with mobile._open(apk, mobile.MAX_APK) as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    data = dict(**_describe(apk, tools, signer), format="avera-android-v1", size=size,
                sha256=digest, notes=notes, servers=servers, expires=expires)
    mobile._validate(data, int(time.time()))
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > 16384:
        raise ValueError("manifest too large")
    return mobile.SIGNING_CONTEXT + raw


def stage(apk: Path, payload: bytes, signature: bytes, public: bytes, output: Path) -> None:
    if not payload.startswith(mobile.SIGNING_CONTEXT):
        raise ValueError("wrong signature scope")
    Ed25519PublicKey.from_public_bytes(public).verify(signature, payload)
    raw = payload[len(mobile.SIGNING_CONTEXT):]
    if len(raw) > 16384:
        raise ValueError("manifest too large")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=mobile._unique_fields)
    mobile._validate(data, int(time.time()))
    if output.exists() or output.resolve() != output:
        raise ValueError("new staging directory required")
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        dest = Path(scratch) / "android"
        dest.mkdir()
        copy = dest / (data["sha256"] + ".apk")
        with mobile.AndroidRelease(apk, data).verified_stream() as f, copy.open("xb") as dst:
            shutil.copyfileobj(f, dst)
        with mobile.AndroidRelease(copy, data).verified_stream():
            (dest / "android.json").write_bytes(raw)
            (dest / "android.sig").write_bytes(signature)
        if output.exists():
            raise FileExistsError(output.name)
        dest.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="mode", required=True)
    make = cmds.add_parser("request")
    make.add_argument("--tools", required=True, type=Path, help="SDK build-tools version directory")
    make.add_argument("--signer", required=True, help="Pinned Android release certificate SHA256")
    make.add_argument("--notes", required=True, type=Path, help="UTF-8 release notes")
    make.add_argument("--server", action="append", required=True, help="Tested server release, repeatable")
    make.add_argument("--expires", type=int, required=True, help="Expiry in Unix seconds")
    make.add_argument("--apk", required=True, type=Path)
    make.add_argument("--request", required=True, type=Path)
    seal = cmds.add_parser("stage")
    for arg in ("request", "apk", "signature", "public", "output"):
        seal.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    if args.mode == "request":
        payload = request(args.apk.absolute(), args.tools.resolve(strict=True), args.signer,
                          args.notes.read_text("utf-8").strip(), args.server, args.expires)
        with args.request.open("xb") as f:
            f.write(payload)
    else:
        stage(args.apk.absolute(), mobile._read(args.request.absolute(), 16512),
              mobile._read(args.signature.absolute(), 64), mobile._read(args.public.absolute(), 32),
              args.output.absolute())


if __name__ == "__main__":
    main()
