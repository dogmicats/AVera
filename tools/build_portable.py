"""Build a local Windows x64 distribution from audited sources and installed wheels.

Run the official apps/web build first. No credentials, databases, local configuration
or runtime logs enter the archive. A new output folder is mandatory.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

if __package__:
    from . import release_files
else:
    import release_files

ROOT = Path(__file__).resolve().parents[1]


def copy(src: Path, dst: Path):
    if not src.is_file() or src.is_symlink() or src.resolve() != src.absolute():
        raise RuntimeError(f"Expected regular input file: {src.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def media_tools(source: Path, dst: Path):
    """Package explicitly supplied Windows tools and their distribution notices."""
    source = source.resolve(strict=True)
    for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSE.txt", "SOURCE.txt"):
        path = source / name
        if not path.is_file() or path.is_symlink() or path.resolve() != path:
            raise RuntimeError(f"Missing regular media tool input: {name}")
        if not path.stat().st_size:
            raise RuntimeError(f"Empty media tool input: {name}")
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        result = subprocess.run([str(source / name), "-version"], capture_output=True, timeout=15, check=True)
        if not result.stdout.lower().startswith(name[:-4].encode("ascii") + b" version "):
            raise RuntimeError(f"Unexpected media tool: {name}")
    for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSE.txt", "SOURCE.txt"):
        copy(source / name, dst / name)


def interpreter(dst: Path):
    home = Path(sys.base_prefix)
    dll = "python%d%d" % sys.version_info[:2]
    for name in ("python.exe", "python3.dll", dll + ".dll", "LICENSE.txt", "vcruntime140.dll", "vcruntime140_1.dll"):
        copy(home / name, dst / name)
    for f in (home / "DLLs").iterdir():
        if f.suffix in (".dll", ".pyd") and not f.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk")):
            copy(f, dst / "DLLs" / f.name)
    # Copy the standard library only. Never recursively package the interpreter installation.
    lib = home / "Lib"
    omitted = {"__pycache__", "site-packages", "idlelib", "tkinter", "turtledemo", "venv",
               "ensurepip", "test", "tests", "sitecustomize.py", "usercustomize.py"}
    for folder, dirs, files in os.walk(lib):
        dirs[:] = [d for d in dirs if d not in omitted]
        for name in files:
            f = Path(folder) / name
            if name not in omitted and f.suffix in (".py", ".pem", ".pickle", ".txt"):
                copy(f, dst / f.relative_to(home))
    (dst / (dll + "._pth")).write_text("Lib\nDLLs\nvendor\n../app\n", encoding="ascii")


def _optional_video_backend(name: str, rel: Path) -> bool:
    # Only image processing is needed from OpenCV. Its separately distributed
    # video plugin is optional (OpenCV 3rdparty/ffmpeg/readme.txt).
    return (name == "opencv-python-headless" and rel.parent == Path("cv2")
            and re.fullmatch(r"opencv_videoio_ffmpeg[0-9]*(?:_64)?\.dll", rel.name, re.I) is not None)


def wheels(dst: Path):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    # Uvicorn's h11 server is sufficient for this HTTP-only application.
    pending = list(project["dependencies"]) + list(project["optional-dependencies"]["vision"]) + ["tzdata"]
    installed: dict[str, str] = {}
    while pending:
        requirement = Requirement(pending.pop())
        if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
            continue
        name = canonicalize_name(requirement.name)
        distribution = metadata.distribution(name)
        if distribution.version not in requirement.specifier:
            raise RuntimeError(f"Installed version does not satisfy {requirement}")
        if name in installed:
            continue
        installed[name] = distribution.version
        pending.extend(distribution.requires or [])
        if not distribution.files:
            raise RuntimeError(f"No wheel manifest for {name}")
        for item in distribution.files:
            rel = Path(item)
            if (rel.is_absolute() or ".." in rel.parts or "__pycache__" in rel.parts or
                    rel.suffix in (".pyc", ".pyo", ".pth") or
                    rel.name in ("RECORD", "direct_url.json", "INSTALLER", "REQUESTED")):
                continue
            if "tests" in rel.parts and not rel.parts[0].endswith(".dist-info"):
                continue
            if _optional_video_backend(name, rel):
                continue
            source = Path(distribution.locate_file(item))
            destination = dst / rel
            if destination.exists():
                raise RuntimeError(f"Overlapping wheel content: {rel}")
            copy(source, destination)
            verify_wheel_file(destination, item.hash)
    (dst.parent / "versions.json").write_text(
        json.dumps({"python": sys.version.split()[0], **installed}, sort_keys=True, indent=2), encoding="utf-8"
    )


def verify_wheel_file(path: Path, expected):
    if expected is None or expected.mode not in ("sha256", "sha384", "sha512"):
        raise RuntimeError(f"Missing wheel digest: {path.name}")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, expected.mode).digest()
    if base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii") != expected.value:
        raise RuntimeError(f"Wheel content changed: {path.name}")


def application(dst: Path):
    if dst.exists() or dst.resolve() != dst:
        raise ValueError("Expected a new application directory")
    files = release_files.standalone(ROOT)
    files["deploy/windows/launcher.py"] = release_files.checked(ROOT, "deploy/windows/launcher.py")
    release_files.write_files(dst, files)


def signed_application(dst: Path, repo: Path, target: str, key: bytes, zone: str, feed: str | None):
    """Use the exact signed release. A channel-less build is for disconnected tests only."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from deploy.upgrade.feed import location
    from deploy.upgrade.installer import architecture, NightWindow
    from deploy.upgrade.packages import inspect_bundle, read_release

    if dst.exists() or dst.resolve() != dst:
        raise ValueError("Expected a new application directory")
    if feed is not None:
        location(feed)
    NightWindow(zone, 60, 300).bounds(time.time())
    public = Ed25519PublicKey.from_public_bytes(key)
    edition, release = read_release(repo, target, public, architecture())
    for ext in (".zip", ".json", ".sig"):
        copy(repo / (target + ext), dst / "initial" / (target + ext))
    edition, release = read_release(dst / "initial", target, public, architecture())
    contents = inspect_bundle(release.artifact, edition.version, extract=dst)
    if not {"server/upgrade_enrollment.py", "server/upgrade_wire.py"} <= contents.keys():
        raise ValueError("Release lacks managed desktop support")
    for name in ("activity", "admission", "adopt", "cache", "child", "continuity", "control", "diagnose",
                 "feed", "installer", "locations", "locks", "packages", "plugins", "reconcile",
                 "recovery", "remote_orders", "runtime", "slots", "snapshot", "supervisor", "windows"):
        rel = "deploy/upgrade/" + name + ".py"
        copy(ROOT / rel, dst / rel)
    for rel in ("deploy/windows/launcher.py", "deploy/windows/managed.py", "LICENSE"):
        copy(ROOT / rel, dst / rel)
    release_files.write_files(dst, release_files.notices(ROOT, contents))
    (dst / "portable.json").write_text(json.dumps(dict(
        target=target, key=key.hex(), feed=feed, zone=zone, format="avera-portable-v1", offline=feed is None,
    )), encoding="utf-8")


def _pins(folder: Path) -> bytes:
    records = []
    for name in ("runtime", "app"):
        root = folder / name
        if root.resolve() != root or not root.is_dir():
            raise ValueError("Unexpected bundle placement")
        for path in sorted(root.rglob("*")):
            if path.resolve() != path or path.is_symlink() or path.is_junction():
                raise ValueError("Linked input in application")
            if path.is_dir():
                continue
            if not path.is_file() or path.suffix.lower() in (".env", ".db", ".log", ".pyc", ".pyo"):
                raise ValueError("Unexpected input in application")
            with path.open("rb") as stream:
                records.append(hashlib.file_digest(stream, "sha256").hexdigest()
                               + " " + path.relative_to(folder).as_posix() + "\n")
    return "".join(records).encode("utf-8")


def compile_launcher(folder: Path, *, managed=False):
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    # A fixed compiler and deterministic PE output allow an independent rebuild.
    studio = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio"
    compiler = studio / "2022/BuildTools/MSBuild/Current/Bin/Roslyn/csc.exe"
    flags = []
    if compiler.is_file():
        flags = ["/deterministic+", "/noconfig", "/nostdlib+", "/r:" + str(framework / "mscorlib.dll"),
                 "/r:" + str(framework / "System.dll"), "/r:" + str(framework / "System.Core.dll")]
    else:
        compiler = framework / "csc.exe"
    with tempfile.TemporaryDirectory() as temporary:
        resource = []
        if managed:
            pins = Path(temporary) / "files.txt"
            pins.write_bytes(_pins(folder))
            resource = ["/resource:" + str(pins) + ",AVera.Pins"]
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
                        *flags, "/r:" + str(framework / "System.Windows.Forms.dll"),
                        "/r:" + str(framework / "System.Drawing.dll"), "/out:" + str(folder / "AVera.exe"),
                        "/win32icon:" + str(ROOT / "apps/desktop/src-tauri/icons/icon.ico"),
                        *resource, str(ROOT / "deploy/windows/AVera.cs")], check=True, cwd=ROOT)


def build(output: Path, *, archive: bool = True, managed=None, media_source: Path | None = None):
    if os.name != "nt" or sys.maxsize <= 2**32 or sys.version_info < (3, 12):
        raise RuntimeError("Build on Windows with 64-bit CPython 3.12 or later")
    if output.resolve() != output or output.exists() or (archive and any(
            output.with_suffix(ext).exists() for ext in (".zip", ".sha256"))):
        raise FileExistsError("Choose a fresh output path. Existing data is protected.")
    output.mkdir(parents=True)
    if managed is not None:
        signed_application(output / "app", **managed)
        if not (output / "app/server/notices").is_dir():
            release_files.write_files(output / "app", release_files.browser_notices(ROOT))
    else:
        application(output / "app")
    runtime = output / "runtime"
    interpreter(runtime)
    wheels(runtime / "vendor")
    copy(ROOT / "THIRD_PARTY_NOTICES.md", runtime / "THIRD_PARTY_NOTICES.md")
    if media_source is not None:
        media_tools(media_source, runtime / "media-tools")
    compile_launcher(output, managed=managed is not None)
    update = (
        "首次启动会配置本机更新服务。用管理员账号打开「版本与更新」即可安排升级或查看恢复结果。\r\n"
        "关闭网页不会中断更新。如任务尚未结束，退出会等待，可从托盘取消等待。\r\n"
        "如果网页无法打开，按住 Ctrl 双击 AVera.exe 可以只读检查恢复资料，不会覆盖数据。\r\n"
        "请把整个目录放在仅自己可访问、可以写入的固定位置，保留 data 及相邻的更新和恢复文件。\r\n"
        "拖入的旧资料默认保留原有更新方式。可在「版本与更新」点「准备接入」，等任务结束后从托盘退出。\r\n"
        "请在许可有效期内双击同一目录的 AVera.exe，在本机确认接入。选择“否”仍按原方式启动。\r\n"
        "请勿用解压覆盖的方式替换正在使用的程序。\r\n\r\n"
        if managed is not None else ""
    )
    if managed is not None and managed.get("feed") is None:
        update = "本地验证版未连接在线更新源。请保留原来的安装和资料。\r\n\r\n"
    (output / "使用说明.txt").write_text(
        "AVera · 本机版\r\n\r\n"
        "请将整个文件夹解压到可写位置，双击 AVera.exe。首次打开请自己创建管理员账号。\r\n"
        "从「管理片源」添加本机文件夹，切到「片库」即可边看边整理。无需填写大模型密钥。\r\n"
        "默认仅本机访问。用管理员账号在「管理与设置 → 网络与共享」打开家庭共享，手机连接同一专用网络即可发现或扫码登录。仅在可信网络使用。关闭网页后仍可从右下角托盘打开或退出。\r\n"
        "程序优先使用随包的视频工具；缺少时会尝试系统工具。视频工具损坏或缺失会影响截帧、读取时长和转封装。\r\n\r\n"
        "data 文件夹保留账号、进度、缓存和私密信息，请勿分享。更换或还原程序前先从托盘退出。\r\n"
        + update + "手动升级或恢复请先退出旧程序，解压到新文件夹。首次运行前把旧 data 文件夹拖到新的 AVera.exe，确认后会复制、检查并打开。只使用自己的可信备份，保留原目录备用。\r\n"
        "回退时退出新程序，再从原目录启动旧程序。新版本期间产生的记录仍在新目录中。\r\n",
        encoding="utf-8-sig", newline="",
    )
    # Isolated Python must import even where no Python or Node environment exists.
    subprocess.run([str(runtime / "python.exe"), "-I", "-B", "-c",
                    "import cv2,numpy,sqlite3,ssl,uvicorn,PIL,server.app,server.ai.radar_sources,python_multipart;"
                    "from pathlib import Path; "
                    "assert Path(server.app.__file__).resolve()==Path('app/server/app.py').resolve()"],
                   check=True, cwd=output)
    if archive:
        target = output.parent / f"{output.name}.zip"
        with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for f in sorted(output.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(output)
                    if rel.parts[0] not in ("runtime", "app", "AVera.exe", "使用说明.txt") or f.suffix in (".db", ".log", ".env"):
                        raise RuntimeError("Unexpected file in staging")
                    item = zipfile.ZipInfo("AVera/" + rel.as_posix(), (1980, 1, 1, 0, 0, 0))
                    item.create_system = 3
                    item.external_attr = 0o100644 << 16
                    item.compress_type = zipfile.ZIP_DEFLATED
                    with f.open("rb") as src, z.open(item, "w") as out:
                        shutil.copyfileobj(src, out, length=1024 * 1024)
        with target.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        with (output.parent / f"{output.name}.sha256").open("x", encoding="utf-8") as stream:
            stream.write(f"{digest}  {target.name}\n")
        print(f"{target.name} {target.stat().st_size} bytes sha256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--no-archive", action="store_true")
    parser.add_argument("--media-tools", type=Path,
                        help="Audited Windows ffmpeg.exe and ffprobe.exe, with LICENSE.txt and SOURCE.txt")
    parser.add_argument("--repository", type=Path, help="Directory with the signed initial edition")
    parser.add_argument("--public-key", type=Path, help="Pinned raw Ed25519 verification key")
    parser.add_argument("--edition", help="Digest of the signed initial edition")
    parser.add_argument("--feed", help="Fixed HTTPS directory containing signed updates")
    parser.add_argument("--zone", help="Installation time zone for idle hours")
    args = parser.parse_args()
    options = None
    managed_args = (args.repository, args.public_key, args.edition, args.feed, args.zone)
    if any(value is not None for value in managed_args):
        if not all(managed_args):
            parser.error("Managed builds require --repository, --public-key, --edition, --feed and --zone together")
        sys.path.insert(0, str(ROOT))
        options = dict(repo=args.repository.resolve(strict=True), target=args.edition,
                       key=args.public_key.read_bytes(), zone=args.zone, feed=args.feed)
    build(args.output.resolve(), archive=not args.no_archive, managed=options, media_source=args.media_tools)
