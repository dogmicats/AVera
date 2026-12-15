"""Pinned SigLIP 2 files. Only an explicit admin install can start a network transfer."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx

MODEL_REPO = "onnx-community/siglip2-base-patch16-224-ONNX"
REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
# https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/tree/dedd1e35000301332db9d8d769b3c0f9d5af72ad
# path, byte length, SHA256. No scripts, pickles or remote configuration.
MODEL_FILES = (
    ("tokenizer.json", 34363039, "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
    ("onnx/vision_model_int8.onnx", 94553333, "0dd31785a2713f1113ef2272472165c69d580473dae38d7b47568ac587795e70"),
    ("onnx/text_model_int8.onnx", 283438275, "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"),
)
# Historical installations used a different grid. These digests identify
# patch16-256 specifically. The ONNX input shape itself is marked dynamic.
# https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX/tree/d1114256522a37ffa257a0a58017348ab0058db2/onnx
LEGACY_REPO = "onnx-community/siglip2-base-patch16-256-ONNX"
LEGACY_FP16 = (
    MODEL_FILES[0],
    ("onnx/vision_model_fp16.onnx", 186131676, "fe9ad8020a6d3d98d394c9be8f07064066135fc2f87ec11692de0b677c0ac4db"),
    ("onnx/text_model_fp16.onnx", 564862230, "80954edffdc689599e5d5bc6a1738380bc9e8139a18e5c8892485f248b6b4890"),
)
MIRROR_BASES = tuple(f"https://{host}/{MODEL_REPO}/resolve/{REVISION}" for host in ("huggingface.co", "hf-mirror.com"))
TOTAL = sum(size for _, size, _ in MODEL_FILES)
_RELEASE = "avera-" + REVISION[:12]
_FILES = {Path(name).name for name, *_ in MODEL_FILES}
_STAGE = re.compile(r"\.avera-install-[a-f0-9]{32}")


class _Cancelled(Exception):
    pass


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _owned_dir(path: Path) -> bool:
    return (path.name == _RELEASE or _STAGE.fullmatch(path.name) is not None) and (
        path.is_dir() and not path.is_symlink() and path.resolve() == path.absolute()
    )


def _remove_staging(path: Path) -> None:
    """Only remove the three files the installer itself creates, never walk external storage."""
    if not _owned_dir(path) or not _STAGE.fullmatch(path.name):
        return
    for name in _FILES:
        item = path / name
        if not item.is_symlink() and item.is_file():
            item.unlink(missing_ok=True)
    if not any(path.iterdir()):
        path.rmdir()


class ModelStore:
    """An installed set is published by one rename. A failed download cannot replace a working set."""

    def __init__(self, assets: Path, legacy: tuple[Path, ...] = (), proxy_router=None, transport=None):
        self.assets = assets.absolute()
        self.root = self.assets / "models" / "siglip2"
        self.installed = self.root / _RELEASE
        self.legacy = legacy
        self.router = proxy_router
        self.transport = transport
        self._dl_lock = threading.Lock()
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        self._verified: dict[tuple, bool] = {}
        self.progress: dict[str, Any] = dict(downloading=False, pct=0, current_file="", bytes_done=0,
                                              bytes_total=TOTAL, error="")
        self._sweep()

    def _sweep(self) -> None:
        try:
            if self.root.is_dir() and self.root.resolve() == self.root:
                for p in self.root.iterdir():
                    if _STAGE.fullmatch(p.name) and not p.is_symlink() and p.stat().st_mtime < time.time() - 1800:
                        _remove_staging(p)
        except OSError:
            self.progress["error"] = "临时文件被占用，请稍后重试。"

    def _sets(self):
        yield self.installed, MODEL_FILES, "managed", True
        for base in (self.assets, *self.legacy):
            yield base / "models" / "siglip2", MODEL_FILES, "existing", True
            yield base / "models" / "siglip2-base" / "v1", LEGACY_FP16, "existing", False

    def locate(self, *, verify: bool = False):
        for folder, manifest, owner, flat in self._sets():
            try:
                if not folder.is_dir() or folder.is_symlink() or folder.resolve() != folder.absolute():
                    continue
                files = tuple(folder / (Path(name).name if flat else name) for name, *_ in manifest)
                fingerprint = []
                for path, (_, size, digest) in zip(files, manifest):
                    if not path.is_file() or path.is_symlink() or path.resolve() != path.absolute():
                        break
                    info = path.stat()
                    if info.st_size != size:
                        break
                    fingerprint.append((path, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, digest))
                if len(fingerprint) != len(files):
                    continue
                key = tuple(fingerprint)
                if verify and key not in self._verified:
                    self._verified = {key: all(_digest(row[0]) == row[-1] for row in fingerprint)}
                if self._verified.get(key, True):
                    return files, owner, "int8" if flat else "fp16", sum(x[1] for x in manifest)
            except OSError:
                continue
        return None

    def free_mb(self) -> int:
        try:
            return shutil.disk_usage(self.assets).free // 1048576
        except OSError:
            return 0

    def _fetch(self, base: str, spec, stage: Path, done: int) -> None:
        remote, size, digest = spec
        dst = stage / Path(remote).name
        url = base + "/" + remote
        opts: dict[str, Any] = {"timeout": 45, "follow_redirects": True, "max_redirects": 5}
        if self.transport is not None:
            opts["transport"] = self.transport
        if self.router is not None:
            _, proxy = self.router.resolve(url, channel="ai_proxy")
            opts["trust_env"] = False
            if proxy:
                opts["proxy"] = proxy
        self.progress.update(current_file=dst.name, bytes_done=done)
        length = 0
        checksum = hashlib.sha256()
        with httpx.Client(**opts) as client, client.stream("GET", url) as response:
            response.raise_for_status()
            if response.url.scheme != "https" or response.status_code != 200:
                raise ValueError("model source")
            with dst.open("xb") as stream:
                for chunk in response.iter_bytes(262144):
                    if self._cancel.is_set():
                        raise _Cancelled
                    length += len(chunk)
                    if length > size:
                        raise ValueError("model size")
                    checksum.update(chunk)
                    stream.write(chunk)
                    self.progress.update(bytes_done=done + length, pct=min(99, (done + length) * 100 // TOTAL))
                stream.flush()
                os.fsync(stream.fileno())
        if length != size or checksum.hexdigest() != digest:
            raise ValueError("model checksum")

    def _download(self, on_complete: Callable[[], None] | None) -> None:
        stage = self.root / (".avera-install-" + uuid.uuid4().hex)
        try:
            self._sweep()
            self.root.mkdir(parents=True, exist_ok=True)
            if self.root.resolve() != self.root or self.installed.exists():
                raise OSError("model location")
            stage.mkdir()
            done = 0
            for spec in MODEL_FILES:
                for base in MIRROR_BASES:
                    if self._cancel.is_set():
                        raise _Cancelled
                    try:
                        self._fetch(base, spec, stage, done)
                        done += spec[1]
                        break
                    except (httpx.HTTPError, ValueError):
                        (stage / Path(spec[0]).name).unlink(missing_ok=True)
                else:
                    raise ValueError("incomplete model")
            if self._cancel.is_set():
                raise _Cancelled
            stage.rename(self.installed)
            self.progress.update(pct=100, bytes_done=TOTAL)
            if on_complete:
                on_complete()
        except _Cancelled:
            self.progress.update(pct=0, bytes_done=0)
        except OSError:
            self.progress.update(error="模型目录无法写入，请检查可用空间和写入权限，或继续使用轻量模式。")
        except Exception:
            self.progress.update(error="模型下载或完整性校验未通过。请检查网络后重试，轻量找图仍可使用。")
        finally:
            try:
                _remove_staging(stage)
            except OSError:
                self.progress.update(error="暂存文件被占用，下次启动时将重新清理。")
            self.progress.update(downloading=False, current_file="")

    def start_download(self, on_complete=None) -> bool:
        with self._dl_lock:
            if self.progress["downloading"] or self.locate(verify=True):
                return False
            if self.free_mb() * 1048576 < TOTAL + 128 * 1048576:
                self.progress.update(error="磁盘空间不足，至少留出 550 MB 后重试。")
                return False
            self._cancel.clear()
            self.progress.update(downloading=True, bytes_done=0, pct=0, error="")
            self._worker = threading.Thread(target=self._download, args=(on_complete,), daemon=True, name="siglip-install")
            self._worker.start()
            return True

    def stop(self) -> None:
        self._cancel.set()
        if self._worker and self._worker is not threading.current_thread():
            self._worker.join(timeout=2)

    def uninstall(self) -> int:
        with self._dl_lock:
            if self.progress["downloading"]:
                raise ValueError("请先停止模型下载。")
            if not _owned_dir(self.installed) or {p.name for p in self.installed.iterdir()} != _FILES:
                raise ValueError("只可移除由 AVera 安装的模型。旧版和手动放入的模型始终保留。")
            info = self.locate(verify=True)
            if not info or info[1] != "managed":
                raise ValueError("模型文件已被替换，未做删除。请检查模型目录。")
            stage = self.root / (".avera-install-" + uuid.uuid4().hex)
            self.installed.rename(stage)
            _remove_staging(stage)
            self._verified.clear()
            self.progress.update(pct=0, bytes_done=0, error="")
            return info[-1]
