"""Read-only local release audit. Keep deployment-specific markers outside Git.

Report categories and file identifiers only. Source archives, OCR, dependency
licences and approval for publication are independent review steps.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile
from collections import Counter

from check_secrets import BANNED_CONTENT, BANNED_PATHS, TEXT_SUFFIXES

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {"download_bridge", "owned_http_export", "openlist_cloud"}
TEXT = TEXT_SUFFIXES | {".conf", ".plist", ".lock", ".xml", ".properties", ".map"}
RUNTIME_STATE = re.compile(r"(?i)(^|/)(?:node_modules|logs?|secrets?|credentials|\.git|\.ssh)/|"
                           r"\.(?:sqlite3?|db|db-shm|db-wal|log|p12|jks|key|jsonl|map)$")
PLUGIN = re.compile(r"(?:^|/)server/plugins/available/([^/]+)/")
MAX_PACKED = 256 * 1024**2


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


class Audit:
    def __init__(self, markers):
        self.sections = Counter()
        self.findings = []
        self.patterns = {}
        self.unchecked = Counter()
        self.files = set()
        self.binary_terms = {}
        if not isinstance(markers, dict) or not markers:
            raise ValueError("Specify external release markers")
        for name, words in markers.items():
            if (not re.fullmatch("[a-z][a-z0-9_-]{0,40}", name) or not isinstance(words, list)
                    or not words or any(not isinstance(w, str) or len(w) < 4 for w in words)):
                raise ValueError("Expected category names and lists of local patterns")
            for w in words:
                forms = {w, json.dumps(w, ensure_ascii=True)[1:-1], w.replace("\\", "/")}
                for s in forms:
                    for enc in ("utf-8", "utf-16le"):
                        self.binary_terms[s.encode(enc).lower()] = name
        self.pattern = re.compile(b"|".join(map(re.escape, sorted(self.binary_terms, key=len, reverse=True))))
        self.max_len = max(map(len, self.binary_terms))
        self.sensitive = [re.compile(p) for p in BANNED_PATHS]

    def scan(self, scope, path, raw, *, sources=False, nested=0):
        self.sections[scope] += 1
        flags = set()
        if sources and any(p.search(path) for p in self.sensitive):
            flags.add("restricted-name")
        if not sources and RUNTIME_STATE.search(path):
            flags.add("not-for-distribution")
        plugin = PLUGIN.search(path)
        if plugin:
            self.files.add(plugin[1])
            if plugin[1] not in PUBLIC:
                flags.add("unapproved-plugin")
        tokens = (path.encode("utf-8", "replace") + b"\n" + raw).lower()
        for hit in self.pattern.finditer(tokens):
            flags.add(self.binary_terms[hit[0]])
        suffix = Path(path).suffix.lower()
        if (suffix in TEXT or Path(path).name.lower() in ("dockerfile", "commit", "tag")) and path != "tools/check_secrets.py":
            text = raw.decode("utf-8", "replace")
            for n, (pattern, _) in enumerate(BANNED_CONTENT):
                if pattern.search(text):
                    flags.add("sensitive-literal-" + str(n))
        if flags:
            label = path if not self.pattern.search(path.lower().encode("utf8","replace")) else (
                "path-" + hashlib.sha256(path.encode("utf8","replace")).hexdigest()[:14])
            self.findings.append([scope, label, sorted(flags)])
        if not sources and suffix in (".apk", ".jar", ".whl", ".aab", ".zip"):
            if nested >= 4:
                self.unchecked["nested limit"] += 1
                return
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for item in archive.infolist():
                    if item.is_dir():
                        continue
                    if item.file_size > MAX_PACKED or item.flag_bits & 1:
                        self.unchecked["zip member"] += 1
                    else:
                        self.scan(scope, path + "/" + item.filename, archive.read(item), nested=nested+1)

    def history(self):
        revs = git("rev-list", "--objects", "--all").splitlines()
        child = subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT,
                                 stdout=subprocess.PIPE, stdin=subprocess.PIPE)
        try:
            for row in revs:
                oid, _, name = row.partition(b" ")
                child.stdin.write(oid + b"\n")
                child.stdin.flush()
                key, kind, size = child.stdout.readline().split()
                if key != oid:
                    raise ValueError("Git object changed")
                data = child.stdout.read(int(size))
                if child.stdout.read(1) != b"\n":
                    raise ValueError("incomplete Git object")
                if kind in (b"commit", b"tag", b"blob", b"tree"):
                    path = name.decode("utf-8","replace") if kind == b"blob" else kind.decode()
                    self.scan("history", path or kind.decode(), data, sources=True)
        finally:
            child.stdin.close()
            child.stdout.close()
            if child.wait() != 0:
                raise ValueError("cannot examine history")

    def working_tree(self):
        paths = git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
        for item in paths.strip(b"\0").split(b"\0"):
            path = item.decode("utf-8")
            src = ROOT / path
            if src.is_symlink() or not src.resolve().is_relative_to(ROOT) or not src.is_file():
                self.unchecked["unavailable working file"] += 1
                continue
            self.scan("tree", path, src.read_bytes(), sources=True)

    def docker(self, file):
        # Read all layers individually, including files deleted by whiteouts.
        layers = set()
        manifest = []
        with tarfile.open(file, "r:*") as reader:
            for item in reader:
                if not item.isfile():
                    continue
                f = reader.extractfile(item)
                if item.name == "manifest.json":
                    manifest = json.load(f)
                if item.name.startswith("blobs/sha256/"):
                    file_hash = hashlib.sha256()
                    f.seek(0)
                    while chunk := f.read(2**20):
                        file_hash.update(chunk)
                    if file_hash.hexdigest() != item.name.split("/")[-1]:
                        raise ValueError("image digest mismatch")
            if len(manifest) != 1:
                raise ValueError("single image required")
            required = set(manifest[0]["Layers"])
            if not required:
                raise ValueError("empty image")
        with tarfile.open(file, "r|*") as reader:
            for item in reader:
                if not item.isfile():
                    continue
                f = reader.extractfile(item)
                if item.name not in required:
                    self.scan("image-config", item.name + ".json", f.read())
                    continue
                if item.name in layers:
                    raise ValueError("ambiguous layer")
                layers.add(item.name)
                with tarfile.open(fileobj=f,mode="r|*") as layer:
                    for entry in layer:
                        if entry.size > MAX_PACKED:
                            self.unchecked["image entry"] += 1
                            continue
                        raw = (layer.extractfile(entry).read() if entry.isfile() else
                               entry.linkname.encode("utf-8","replace"))
                        self.scan("layer-" + item.name.split("/")[-1][:12], entry.name, raw)
        if required != layers:
            raise ValueError("incomplete image")
        return len(layers)

    def package(self, path):
        if not path.is_dir() or path.resolve() != path:
            raise ValueError("expected a real package directory")
        for src in sorted(path.rglob("*")):
            if src.is_symlink() or src.resolve() != src:
                self.unchecked["links"] += 1
            elif src.is_file():
                if src.name.endswith(".tar.gz"):
                    self.sections["checked-layers"] += self.docker(src)
                elif src.stat().st_size > MAX_PACKED:
                    self.unchecked["large file"] += 1
                else:
                    self.scan("package", src.relative_to(path).as_posix(), src.read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--markers", type=Path, required=True)
    parser.add_argument("--package", type=Path, action="append", default=[])
    parser.add_argument("--sources", action="store_true")
    args = parser.parse_args()
    if not args.sources and not args.package:
        parser.error("Specify --sources and/or --package")
    path = args.markers.resolve()
    if path.is_relative_to(ROOT) and subprocess.run(
        ["git", "check-ignore", "--quiet", "--", str(path)], cwd=ROOT,
    ).returncode:
        parser.error("Keep markers outside tracked files")
    audit = Audit(json.loads(path.read_text(encoding="utf-8")))
    if args.sources:
        audit.working_tree()
        audit.history()
    for p in args.package:
        audit.package(p.absolute())
    print(json.dumps(dict(checked=audit.sections, unchecked=audit.unchecked, findings=audit.findings,
                          allowed_plugins=sorted(PUBLIC.intersection(audit.files))), ensure_ascii=False))
    return int(bool(audit.findings or audit.unchecked))


if __name__ == "__main__":
    raise SystemExit(main())
