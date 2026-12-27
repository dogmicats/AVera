"""Select public application inputs without relying on a Git index or executing the app.

Normal Python dependencies follow the imports of the public entry points.
Dynamic entry points, data and browser outputs have separate explicit allowlists.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
from importlib.util import resolve_name
import json
from pathlib import Path
import re
import stat
import sys
import zipfile

if __package__:
    from .check_secrets import BANNED_CONTENT, BANNED_PATHS
else:
    from check_secrets import BANNED_CONTENT, BANNED_PATHS


ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ("download_bridge", "openlist_cloud", "owned_http_export")
EXAMPLES = ("caretaker_notify", "creator_trends_feed", "local_cloud_archive", "local_delete")
COMPAT_EXAMPLES = ("custom_category_asmr", "favorite_ingest", "ok_rating")
COMPAT_FILES = tuple(f"plugins-examples/{name}/{leaf}" for name in COMPAT_EXAMPLES
                     for leaf in ("manifest.json", "plugin.py"))
ENTRY_POINTS = ("server.app", "server.mcp.__main__", *(
    f"server.plugins.available.{name}.plugin" for name in PLUGINS
))
MODEL = "server/scraper/models/face_detection_yunet_2023mar.onnx"
MODEL_HASH = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
NOTICES = {
    # Use the exact upstream texts even on a checkout configured for CRLF.
    "publishing/licenses/YuNet-MIT.txt": "c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958",
    "deploy/licenses/tokenizers-Apache-2.0.txt": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
}
TABLES = ("alias.tsv", "jp2s.tsv", "pinyin.tsv", "t2s.tsv", "NOTICE.txt",
          "OpenCC-LICENSE.txt", "OpenCC-NOTICE.txt", "pypinyin-LICENSE.txt")
WEB = ("index.html", "app-icon.png", "assets/avera-app.js", "assets/avera-app.css")
_WEB_CHUNK_RE = re.compile(r"^assets/chunk-[A-Za-z0-9_-]+-[A-Za-z0-9_-]+\.js$")
WEB_SOURCES = ("apps/web/dev.html", "apps/web/index.html", "apps/web/public/app-icon.png",
               "apps/web/package.json", "apps/web/package-lock.json", "apps/web/vite.config.ts",
               "apps/web/tsconfig.json", "packages/design-tokens/generated/tokens.css",
               "packages/design-tokens/tokens.json")
DATA = (
    "VERSION", "apps/userscript/avera-companion.user.js", "apps/legacy-dev/app.js",
    "apps/legacy-dev/index.html", "apps/legacy-dev/styles.css",
    "packages/design-tokens/tokens.json", "packages/design-tokens/generated/tokens.css",
    "packages/design-tokens/assets/avera-icon-1024.png",
    "server/domains/cn_creators_seed.json", "server/domains/cn_studios_seed.json",
    "server/plugins/site_defaults.json", "server/scraper/default_rules.json", MODEL,
    *(f"server/search_tables/{name}" for name in TABLES),
    *(f"apps/web/dist/{name}" for name in WEB),
    *(f"server/plugins/available/{name}/manifest.json" for name in PLUGINS),
    *(f"plugins-examples/{name}/{file}" for name in EXAMPLES for file in ("manifest.json", "plugin.py")),
)


def checked(root: Path, rel: str) -> bytes:
    p = root / rel
    if (not p.is_relative_to(root) or p.resolve() != p or not stat.S_ISREG(p.lstat().st_mode)
            or any(re.search(pattern, rel) for pattern in BANNED_PATHS)):
        raise ValueError(f"Unsafe release input: {rel}")
    data = p.read_bytes()
    if rel == MODEL and hashlib.sha256(data).hexdigest() != MODEL_HASH:
        raise ValueError("Unexpected YuNet model")
    if rel in NOTICES:
        data = data.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != NOTICES[rel]:
            raise ValueError(f"License text changed: {rel}")
    if rel != "tools/check_secrets.py" and p.suffix in {
            ".py", ".js", ".ts", ".tsx", ".tsv", ".json", ".css", ".html", ".txt", ".md", ".toml"}:
        text = data.decode("utf-8-sig")
        if any(pattern.search(text) for pattern, _ in BANNED_CONTENT):
            raise ValueError(f"Sensitive release input: {rel}")
    return data


def python_files(root: Path, entries=ENTRY_POINTS) -> dict[str, bytes]:
    """Read both branches of conditional imports, including lazy and relative imports."""
    pending = list(entries)
    result = {}
    while pending:
        name = pending.pop()
        if name != "server" and not name.startswith("server."):
            continue
        parts = name.split(".")
        if (not all(piece.isidentifier() and piece.isascii() for piece in parts)
                or {"tests", "test", "private", "secrets", "__pycache__"}.intersection(parts)
                or name.startswith("server.plugins.available.") and name not in ENTRY_POINTS):
            raise ValueError(f"Non-public module: {name}")
        stem = "/".join(parts)
        package = (root / stem / "__init__.py").is_file()
        if package and (root / (stem + ".py")).exists():
            raise ValueError(f"Ambiguous module: {name}")
        rel = stem + ("/__init__.py" if package else ".py")
        if rel in result:
            continue
        if not (root / rel).is_file():
            raise ValueError(f"Missing runtime module: {name}")
        data = result[rel] = checked(root, rel)
        for i in range(1, len(parts)):
            if (root.joinpath(*parts[:i]) / "__init__.py").is_file():
                pending.append(".".join(parts[:i]))
        parent = name if package else name.rpartition(".")[0]
        tree = ast.parse(data, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                pending.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                source = resolve_name("." * node.level + (node.module or ""), parent)
                if source != "server" and not source.startswith("server."):
                    continue
                pending.append(source)
                # AVera's packages expose submodules as well as named exports.
                init = source.replace(".", "/") + "/__init__.py"
                if (root / init).is_file():
                    exported = _exports(checked(root, init))
                    for alias in node.names:
                        if alias.name != "*" and alias.name not in exported:
                            pending.append(f"{source}.{alias.name}")
    return result


def _exports(data: bytes) -> set[str]:
    names = set()
    for item in ast.parse(data).body:
        if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(item.name)
        elif isinstance(item, (ast.ImportFrom, ast.Import)):
            names.update(x.asname or x.name.split(".")[0] for x in item.names)
        elif isinstance(item, ast.Assign):
            names.update(x.id for x in item.targets if isinstance(x, ast.Name))
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            names.add(item.target.id)
    return names


def web_sources(root: Path):
    yield from WEB_SOURCES
    for p in sorted((root / "apps/web/src").rglob("*")):
        if p.is_file() and p.suffix in {".ts", ".tsx", ".js", ".css"}:
            yield p.relative_to(root).as_posix()


def docker_context(root: Path) -> dict[str, bytes]:
    """Stage a source-only Docker context. No caches, local settings, or prebuilt Web output."""
    files = python_files(root)
    paths = [p for p in DATA if not p.startswith("apps/web/dist/")]
    # One image serves both fresh and upgraded persistent volumes. The
    # host discovers these files only for an existing built-in registration.
    paths.extend(COMPAT_FILES)
    paths.extend(("pyproject.toml", "README.md", "VERSION", "LICENSE", "deploy/Dockerfile",
                  "tools/release_files.py", "tools/check_secrets.py", *NOTICES, *web_sources(root)))
    for rel in paths:
        files[rel] = checked(root, rel)
    return files


def _check_web_chunks(files: dict[str, bytes], extra: set[str]) -> None:
    pending = ["assets/avera-app.js"]
    seen = set()
    while pending:
        rel = pending.pop()
        if rel in seen:
            continue
        if rel != "assets/avera-app.js" and rel not in extra:
            raise ValueError("Missing Web route chunk")
        seen.add(rel)
        script = files[f"apps/web/dist/{rel}"]
        for name in re.findall(rb"""["']\./(chunk-[A-Za-z0-9_-]+\.js)["']""", script):
            pending.append("assets/" + name.decode("ascii"))
    if extra - seen:
        raise ValueError("Unexpected unreferenced Web chunk")


def application_files(root: Path) -> dict[str, bytes]:
    files = python_files(root)
    for rel in DATA:
        files[rel] = checked(root, rel)
    # Only emit the reviewed Vite output shape: fixed entry files plus hashed lazy route chunks.
    web = root / "apps/web/dist"
    actual = {p.relative_to(web).as_posix() for p in web.rglob("*") if not p.is_dir()}
    required = set(WEB)
    extra = actual - required
    if not required.issubset(actual) or any(not _WEB_CHUNK_RE.fullmatch(rel) for rel in extra):
        raise ValueError("Unexpected Web output. Rebuild in a clean directory and review new assets.")
    for rel in sorted(extra):
        files[f"apps/web/dist/{rel}"] = checked(root, f"apps/web/dist/{rel}")
    # A lazy route may import its own shared chunks. A glob alone would
    # silently ship both missing dependencies and stale, unrelated scripts.
    _check_web_chunks(files, extra)
    for asset in ("avera-app.js", "avera-app.css"):
        if ('"./assets/' + asset + '"').encode() not in files["apps/web/dist/index.html"]:
            raise ValueError(f"Missing Web entry: {asset}")
    # Guard against a previous build left in a developer checkout. For release
    # evidence also rebuild from clean sources and compare the resulting hashes.
    built = min((web / "assets" / name).stat().st_mtime_ns for name in ("avera-app.js", "avera-app.css"))
    if any((root / rel).stat().st_mtime_ns > built for rel in web_sources(root)):
        raise ValueError("Stale Web output. Run npm run build in apps/web first.")
    return files


def notices(root: Path, hashes: dict[str, str]) -> dict[str, bytes]:
    if MODEL in hashes and hashes[MODEL] != MODEL_HASH:
        raise ValueError("Unexpected YuNet model in release")
    return {"notices/" + Path(rel).name: checked(root, rel) for rel in NOTICES
            if MODEL in hashes or "YuNet" not in rel}


def browser_notices(root: Path) -> dict[str, bytes]:
    """Follow production dependencies from the lock, without dev tooling and type declarations."""
    web = root / "apps/web"
    packages = json.loads(checked(root, "apps/web/package-lock.json"))["packages"]
    pending = list(packages[""]["dependencies"])
    seen = set()
    result = {}
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        if not re.fullmatch(r"(?:@[a-z0-9_-]+/)?[a-z0-9_-]+(?:\.[a-z0-9_-]+)*", name):
            raise ValueError("Invalid browser package")
        seen.add(name)
        key = "node_modules/" + name
        package = packages[key]
        current = json.loads(checked(root, "apps/web/" + key + "/package.json"))
        if current["name"] != name or current["version"] != package["version"]:
            raise ValueError(f"Browser dependency differs from lock: {name}")
        pending.extend(package.get("dependencies", {}))
        paths = sorted(p for p in (web / key).iterdir()
                       if re.fullmatch(r"(?i)(?:licen[cs]e|notice)(?:\.(?:md|txt))?", p.name))
        if not paths:
            raise ValueError(f"Missing browser license: {name}")
        for p in paths:
            result[f"notices/{name}/{p.name}"] = checked(root, p.relative_to(root).as_posix())
    return result


def write_files(dst: Path, files: dict[str, bytes]):
    for rel, body in sorted(files.items()):
        p = dst / rel
        if not p.is_relative_to(dst) or p.resolve() != p:
            raise ValueError("Unsafe output location")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("xb") as stream:
            stream.write(body)


def standalone(root: Path, *, docker: bool = False) -> dict[str, bytes]:
    files = application_files(root)
    if docker:
        files.update({rel: checked(root, rel) for rel in COMPAT_FILES})
    files.update(notices(root, {MODEL: MODEL_HASH}))
    files.update(browser_notices(root))
    for name in ("LICENSE", "apps/web/index.html"):
        files[name] = checked(root, name)
    return files


def _match_examples(files: dict[str, bytes], previous: Path, public_key: Path, arch: str):
    """Retain the installed set of optional public examples for an upgrade.

    A previous artifact supplies no executable content or paths to copy.
    The only possible change is omission of a *new* optional example pair.
    Missing existing components and unknown layouts need a compatibility review.
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from deploy.upgrade.packages import digest, inspect_bundle, read_release, regular

    if previous.suffix != ".zip" or not arch:
        raise ValueError("Choose a signed previous release and its architecture")
    regular(public_key, 32)
    key = Ed25519PublicKey.from_public_bytes(public_key.read_bytes())
    # Expiry bars adoption as a *new* release. An installed predecessor can
    # be older than that deadline and supplies only signed names and hashes.
    edition, release = read_release(previous.parent, previous.stem, key, arch, installed=True)
    old = inspect_bundle(release.artifact, edition.version)
    if digest(release.artifact) != edition.target:
        raise ValueError("Previous release changed during inspection")
    # Core receivers are mandatory in both releases. Never infer a different
    # account adapter or add a new receiver to compensate for an unknown layout.
    prefix = "server/plugins/available/"
    required = {prefix + name + "/" + leaf for name in PLUGINS for leaf in ("manifest.json", "plugin.py")}
    for source in (files, old):
        entries = {p for p in source if p.startswith(prefix) and p.endswith(("/manifest.json", "/plugin.py"))}
        if entries != required:
            raise ValueError("Incompatible built-in receivers")
    pairs = [{f"plugins-examples/{name}/{leaf}" for leaf in ("manifest.json", "plugin.py")}
             for name in (*EXAMPLES, *COMPAT_EXAMPLES)]
    examples = {p for p in old if p.startswith("plugins-examples/")}
    keep = set().union(*(pair for pair in pairs if pair <= examples))
    if examples != keep or not keep <= files.keys():
        raise ValueError("Incomplete or unknown installed example")
    for path in required | keep:
        if path.endswith("/manifest.json"):
            # A familiar directory can mask a changed ID, slot or grant.
            # Only checkout line endings can differ without explicit review.
            body = files[path].replace(b"\r\n", b"\n")
            if old[path] not in {hashlib.sha256(data).hexdigest()
                                 for data in (body, body.replace(b"\n", b"\r\n"))}:
                raise ValueError("Installed component manifest changed")
    return {p: data for p, data in files.items() if not p.startswith("plugins-examples/") or p in keep}


def optional_extensions(root: Path, output: Path) -> None:
    """Build separate opt-in downloads without traversing the local plugins volume."""
    skill = "avera-plugin-builder"
    kit = {f"{skill}/{name}": checked(root, f"skills/{skill}/{name}")
           for name in ("SKILL.md", "references/host_api.md", "references/templates.md",
                        "scripts/validate_plugin.py")}
    packs = {skill: kit}
    for pid in COMPAT_EXAMPLES:
        files = {f"{pid}/{leaf}": checked(root, f"plugins-examples/{pid}/{leaf}")
                 for leaf in ("manifest.json", "plugin.py")}
        key = f"{pid}/manifest.json"
        doc = json.loads(files[key])
        if doc.get("id") != pid or doc.get("entry") != "plugin.py":
            raise ValueError(f"Unexpected optional package: {pid}")
        if pid == "custom_category_asmr":
            kit.update({f"{skill}/assets/{name}": body for name, body in files.items()})
            continue
        # Preserve the signed manifest in upgrades. Only these independent
        # downloads get fresh names and an explicit opt-in.
        doc["default_enabled"] = False
        if pid == "ok_rating":
            doc.update(name="OK 快捷评分", description="在作品详情中一键评分，默认 4 星，可在插件设置里更改。")
        else:
            doc.update(name="收藏入库队列", description="手动把作品加入待处理队列。需要另接搬运工具，插件本身不下载文件。")
        files[key] = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode()
        packs[pid] = files
    output.mkdir(parents=True, exist_ok=False)
    for name, contents in packs.items():
        with zipfile.ZipFile(output / f"{name}.zip", "x") as z:
            for rel, content in sorted(contents.items()):
                info = zipfile.ZipInfo(rel)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED)


def bundle(root: Path, target: Path, *, previous=None, public_key=None, arch=None):
    """Create an unsigned application payload. Signing remains a separate decision."""
    files = application_files(root)
    if any(x is not None for x in (previous, public_key, arch)):
        if not (previous and public_key and arch):
            raise ValueError("Previous release, verification key and architecture are required together")
        # The signed predecessor, never a glob or a registry value, selects
        # which legacy pairs are retained. New installs contain none of them.
        files.update({rel: checked(root, rel) for rel in COMPAT_FILES})
        files = _match_examples(files, previous, public_key, arch)
    for rel, body in {**notices(root, {MODEL: MODEL_HASH}), **browser_notices(root)}.items():
        files["server/" + rel] = body
    with zipfile.ZipFile(target, "x") as archive:
        for rel, body in sorted(files.items()):
            item = zipfile.ZipInfo(rel, (1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, body, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("bundle", "stage", "docker", "extensions"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--docker-compat", action="store_true",
                        help="Keep legacy example files for existing Docker volumes (stage only)")
    parser.add_argument("--previous", type=Path, help="Match optional examples in a signed installed <digest>.zip")
    parser.add_argument("--public-key", type=Path, help="Trusted raw public verification key for --previous")
    parser.add_argument("--arch", help="Expected architecture of --previous")
    args = parser.parse_args()
    if args.docker_compat and args.action != "stage":
        parser.error("--docker-compat applies only to the Docker stage")
    if any(x is not None for x in (args.previous, args.public_key, args.arch)):
        if args.action != "bundle" or not (args.previous and args.public_key and args.arch):
            parser.error("Use bundle with --previous, --public-key and --arch together")
    out = args.output.absolute()
    if out.resolve() != out or out.exists():
        parser.error("Choose a fresh output")
    if args.action == "bundle":
        bundle(ROOT, out, previous=args.previous.absolute() if args.previous else None,
               public_key=args.public_key.absolute() if args.public_key else None, arch=args.arch)
    elif args.action == "extensions":
        optional_extensions(ROOT, out)
    elif args.action == "docker":
        write_files(out, docker_context(ROOT))
    else:
        write_files(out, standalone(ROOT, docker=args.docker_compat))
