"""Build a local Windows x64 distribution from audited sources and installed wheels.

Run the official apps/web build first. No credentials, databases, local configuration
or runtime logs enter the archive. A new output folder is mandatory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def copy(src: Path, dst: Path):
    if not src.is_file() or src.is_symlink():
        raise RuntimeError(f"Expected regular input file: {src.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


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
            source = Path(distribution.locate_file(item))
            copy(source, dst / rel)
    (dst.parent / "versions.json").write_text(
        json.dumps({"python": sys.version.split()[0], **installed}, sort_keys=True, indent=2), encoding="utf-8"
    )


def application(dst: Path):
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "server", "plugins-examples", "apps/legacy-dev"], cwd=ROOT,
    ).decode("utf-8").strip("\0").split("\0")
    assets = {
        "VERSION", "LICENSE", "deploy/windows/launcher.py", "apps/userscript/avera-companion.user.js",
        "packages/design-tokens/tokens.json", "packages/design-tokens/generated/tokens.css",
        "packages/design-tokens/assets/avera-icon-1024.png", "apps/web/index.html",
        "apps/web/dist/index.html", "apps/web/dist/app-icon.png", "apps/web/dist/assets/avera-app.js",
        "apps/web/dist/assets/avera-app.css", "server/domains/playback_history.py", "server/ai/radar_sources.py",
        "server/providers/strm.py", "server/ingest/copy_files.py", "server/ingest/local_copies.py",
        "server/domains/still_exploration.py",
        "server/domains/local_samples.py", "server/domains/personal_memory.py", "server/api/v1/personal_memory.py",
        "server/ingest/edition_alerts.py", "server/domains/personal_updates.py", "server/api/v1/personal_updates.py",
        "server/ingest/source_clues.py", "server/api/v1/local_copies.py", "server/plugins/available/owned_http_export/plugin.py",
        "server/plugins/available/owned_http_export/manifest.json",
    }
    assets.update(rel for rel in tracked if Path(rel).suffix in {".py", ".js", ".css", ".html", ".json", ".onnx"})
    for rel in sorted(assets):
        copy(ROOT / rel, dst / rel)
    for package in ("react", "react-dom", "react-router", "react-router-dom", "lucide-react", "scheduler",
                    "@tanstack/query-core", "@tanstack/react-query", "@tanstack/virtual-core", "@tanstack/react-virtual"):
        for notice in (ROOT / "apps/web/node_modules" / package).glob("LICENSE*"):
            if notice.is_file():
                copy(notice, dst / "notices" / package / notice.name)


def compile_launcher(folder: Path):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
                    "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/out:" + str(folder / "AVera.exe"),
                    "/win32icon:" + str(ROOT / "apps/desktop/src-tauri/icons/icon.ico"), str(ROOT / "deploy/windows/AVera.cs")], check=True, cwd=ROOT)


def build(output: Path, *, archive: bool = True):
    if os.name != "nt" or sys.maxsize <= 2**32 or sys.version_info < (3, 12):
        raise RuntimeError("Build on Windows with 64-bit CPython 3.12 or later")
    if output.exists() or (archive and output.with_suffix(".zip").exists()):
        raise FileExistsError("Choose a fresh output path. Existing data is protected.")
    output.mkdir(parents=True)
    compile_launcher(output)
    application(output / "app")
    runtime = output / "runtime"
    interpreter(runtime)
    wheels(runtime / "vendor")
    (output / "使用说明.txt").write_text(
        "AVera · 本机版\r\n\r\n"
        "请将整个文件夹解压到可写位置，双击 AVera.exe。首次打开请自己创建管理员账号。\r\n"
        "从「管理片源」添加本机文件夹，切到「片库」即可边看边整理。无需填写大模型密钥。\r\n"
        "AVera 仅在本机提供服务。关闭网页后仍可从右下角托盘打开或退出。\r\n"
        "程序使用系统中的 FFmpeg 和 FFprobe。缺少它们会影响截帧、探测和转封装。\r\n\r\n"
        "data 文件夹保留账号、进度、缓存和私密信息，请勿分享。更换或还原程序前先从托盘退出。\r\n"
        "升级或恢复请先退出旧程序，解压到新文件夹。首次运行前把旧 data 文件夹拖到新的 AVera.exe，确认后会复制、检查并打开。只使用自己的可信备份，保留原目录备用。\r\n"
        "回退时退出新程序，再从原目录启动旧程序。新版本期间产生的记录仍在新目录中。\r\n",
        encoding="utf-8-sig", newline="",
    )
    # Isolated Python must import even where no Python or Node environment exists.
    subprocess.run([str(runtime / "python.exe"), "-I", "-B", "-c",
                    "import cv2,numpy,sqlite3,ssl,uvicorn,PIL,server.app,server.ai.radar_sources,python_multipart"],
                   check=True, cwd=output)
    if archive:
        target = output.with_suffix(".zip")
        with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for f in sorted(output.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(output)
                    if rel.parts[0] not in ("runtime", "app", "AVera.exe", "使用说明.txt") or f.suffix in (".db", ".log", ".env"):
                        raise RuntimeError("Unexpected file in staging")
                    z.write(f, "AVera/" + rel.as_posix())
        with target.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        target.with_suffix(".sha256").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
        print(f"{target.name} {target.stat().st_size} bytes sha256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--no-archive", action="store_true")
    args = parser.parse_args()
    build(args.output.resolve(), archive=not args.no_archive)
