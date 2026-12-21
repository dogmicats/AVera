"""SigLIP 2 Base 224. Adapted from self's public vision extension.

No model download on startup, during browsing, or on a request for the engine status.
Sessions are per service. A text lookup does not load the image encoder.
"""
from __future__ import annotations

import io
import os
import platform
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from server.ai.siglip_models import LEGACY_REPO, MODEL_REPO, ModelStore

try:
    import numpy as np
except ImportError:  # base server without the optional vision dependencies
    np = None

MODEL = "siglip2-base-224-v1"
MODEL_256 = "siglip2-base-256-v1"
LEGACY = "legacy_sem"
LIGHT = "local-hsv64-v1"
FALLBACK = "fallback_64d"
DIM = 768
MAX_TEXT_LEN = 64
PAD_ID = 0
EOS_ID = 1
IDLE_UNLOAD_SEC = 1800.0
_LABEL = {
    "cuda": "NVIDIA · CUDA", "openvino_gpu": "Intel · OpenVINO", "dml": "Windows · DirectML",
    "coreml": "Apple · Core ML", "cpu": "多核 CPU", FALLBACK: "轻量 64 维",
}
_PROVIDERS = {
    "cuda": "CUDAExecutionProvider", "openvino_gpu": "OpenVINOExecutionProvider",
    "dml": "DmlExecutionProvider", "coreml": "CoreMLExecutionProvider", "cpu": "CPUExecutionProvider",
}


def _limits(total: int, available: int, cores: int, root: Path) -> tuple[int, int, int]:
    # cgroup v2 or v1. Use the smaller of container and host limits.
    for high, usage in [("memory.max", "memory.current"), ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes")]:
        try:
            limit = int((root / high).read_text())
            if 0 < limit < 2**60:
                total = min(total, limit)
                available = min(available, total, max(0, limit - int((root / usage).read_text())))
                break
        except (OSError, ValueError):
            available = min(total, available)
    try:
        if (root / "cpu.max").is_file():
            quota, period = (root / "cpu.max").read_text().split()
        else:
            quota, period = ((root / "cpu" / key).read_text() for key in ("cpu.cfs_quota_us", "cpu.cfs_period_us"))
        if int(quota) > 0 and int(period) > 0:
            cores = min(cores, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return total, available, cores


def _capacity() -> tuple[int, int, int]:
    cores = (getattr(os, "process_cpu_count", os.cpu_count)() or 1)
    try:
        if os.name == "nt":
            import ctypes

            # MEMORYSTATUSEX contains two DWORDs and seven DWORDLONGs.
            state = (ctypes.c_ulonglong * 8)()
            state[0] = ctypes.sizeof(state)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
                return state[1], state[2], cores
        elif platform.system() == "Darwin":
            import subprocess

            total = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
            vm = subprocess.check_output(["/usr/bin/vm_stat"], text=True, timeout=2)
            pages = sum(int(line.split(":")[1].strip().strip(".")) for line in vm.splitlines()
                        if line.startswith(("Pages free:", "Pages inactive:", "Pages speculative:")))
            return total, pages * os.sysconf("SC_PAGE_SIZE"), cores
        else:
            if hasattr(os, "sched_getaffinity"):
                cores = min(cores, len(os.sched_getaffinity(0)))
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                mem = {ln.split(":")[0]: int(ln.split()[1]) * 1024 for ln in fh
                       if ln.startswith(("MemTotal:", "MemAvailable:"))}
            return _limits(mem["MemTotal"], mem["MemAvailable"], cores, Path("/sys/fs/cgroup"))
    except Exception:
        pass
    return 0, 0, cores


@lru_cache(maxsize=1)
def _providers() -> tuple[tuple[str, ...], bool]:
    try:
        import onnxruntime as ort

        providers = tuple(ort.get_available_providers())
    except Exception:
        providers = ()
    try:
        from tokenizers import Tokenizer

        return providers, Tokenizer is not None
    except Exception:
        return providers, False


def detect_hardware() -> dict[str, Any]:
    total, available, cores = _capacity()
    system = platform.system()
    has_dri = os.path.exists("/dev/dri/renderD128") or os.path.exists("/dev/dri/card0")
    has_nvidia = os.path.exists("/dev/nvidia0")
    providers, tok_ok = _providers()
    choices = []
    reason = ""
    if not providers or not tok_ok or np is None:
        reason = "当前安装包缺少本地视觉运行组件，可使用轻量找图或连接视觉服务。"
    elif total < 2.8 * 1024**3:
        reason = "可用内存上限不足 2.8 GB，已切换为轻量找图。" if total else "暂时无法读取设备内存，已使用轻量找图。"
    elif available < 1.25 * 1024**3:
        reason = "当前空闲内存较少，先用轻量找图，资源空闲后自动恢复。"
    else:
        options = [("cuda", has_nvidia or system == "Windows"),
                   ("openvino_gpu", has_dri or system == "Windows"),
                   ("dml", system == "Windows"), ("coreml", system == "Darwin"), ("cpu", True)]
        choices = [k for k, ok in options if ok and _PROVIDERS[k] in providers]
        if not choices:
            reason = "当前设备没有匹配的推理后端，已使用轻量找图。"
    tier = choices[0] if choices else FALLBACK
    return {
        "arch": platform.machine().lower(), "cores": cores,
        "ram_total_gb": round(total / 1024**3, 1), "ram_avail_gb": round(available / 1024**3, 1),
        "has_dri": has_dri, "has_nvidia": has_nvidia,
        "ort_ok": bool(providers), "tok_ok": tok_ok, "providers": list(providers), "tiers": choices,
        "best_tier": tier, "best_tier_label": _LABEL[tier], "reason": reason,
    }


def _create_session(onnx_path: str, hw: dict[str, Any], tiers: list[str]) -> tuple[Any, str, str]:
    import onnxruntime as ort

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    # Limit CPU inference to half the available cores, at most four.
    cpu_threads = max(1, min(4, int(hw.get("cores") or 2) // 2))
    sess_opts.intra_op_num_threads = cpu_threads
    sess_opts.inter_op_num_threads = 1
    sess_opts.enable_cpu_mem_arena = False
    sess_opts.log_severity_level = 3
    sess_opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    for tier in tiers:
        try:
            provider = _PROVIDERS[tier]
            if tier == "dml":
                sess_opts.enable_mem_pattern = False
                sess_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            request = (provider, {"device_type": "GPU"}) if tier == "openvino_gpu" else provider
            try:
                sess = ort.InferenceSession(onnx_path, sess_options=sess_opts, providers=[request])
            except Exception as exc:
                # A CPU graph rewrite in some ORT builds references a removed
                # fp16 constant. Retry the same verified model without that pass.
                if (tier != "cpu" or not str(onnx_path).endswith("_fp16.onnx")
                        or "SimplifiedLayerNormFusion" not in str(exc)):
                    raise
                sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
                sess = ort.InferenceSession(onnx_path, sess_options=sess_opts, providers=[request])
            # ORT can transparently select CPU even if a GPU provider was requested.
            used = next(iter(sess.get_providers()), "")
            actual = next((k for k, v in _PROVIDERS.items() if v == used), "")
            if actual in tiers:
                return sess, actual, used
        except Exception:
            continue
    raise RuntimeError("无法启动本机视觉模型。")


def _l2_norm(arr: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(arr, axis=-1, keepdims=True)
    norms = np.maximum(norms, 1e-12)
    return (arr / norms).astype(np.float32)


def _pooled(outs, count: int):
    emb = None
    for o in outs:
        a = np.asarray(o, dtype=np.float32)
        if a.ndim == 2 and a.shape[-1] == DIM:
            emb = a
            break
    if emb is None:
        a = np.asarray(outs[0], dtype=np.float32)
        emb = a.mean(axis=1) if a.ndim == 3 else a
    if emb.shape != (count, DIM) or not np.isfinite(emb).all() or (np.linalg.norm(emb, axis=1) < 1e-8).any():
        raise ValueError("unexpected embedding")
    return _l2_norm(emb)


class SiglipEngine:
    """One pair of lazy sessions per application. Serialize inference and unload after idle."""

    def __init__(self, store: ModelStore):
        self.store = store
        self._lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._last_used = 0.0
        self._sessions: dict[str, tuple[Any, str, str]] = {}
        self._tokenizer = None
        self._text_cache: dict[str, Any] = {}
        self._skip_until = 0.0
        self._last_error = ""
        self._last_tier = ""
        self._last_provider = ""
        self._sampled = False
        self._prefer_cpu = False
        self._compare: dict[str, int] = {}
        self._model = None

    @property
    def model_id(self):
        info = self._model or self.store.locate()
        return MODEL_256 if info and info[2] == "fp16" else MODEL

    def _sync_model(self):
        info = self.store.locate()
        if self._model != info:
            if self._model is not None:
                self._release()
                self._skip_until = 0
                self._prefer_cpu = self._sampled = False
                self._compare = {}
            self._model = info
        return info

    def _release(self) -> None:
        self._sessions.clear()
        self._tokenizer = None
        self._text_cache.clear()
        self._last_tier = self._last_provider = ""
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def unload(self) -> None:
        with self._lock:
            self._release()
            self._last_error = ""
            self._skip_until = 0

    def _schedule(self, seconds: float) -> None:
        self._timer = threading.Timer(seconds, self._idle_unload)
        self._timer.daemon = True
        self._timer.start()

    def _idle_unload(self) -> None:
        with self._lock:
            if threading.current_thread() is not self._timer:
                return
            remaining = self._last_used + IDLE_UNLOAD_SEC - time.monotonic()
            if remaining <= 0:
                self._release()
            else:
                self._schedule(remaining)

    def status(self, enabled: bool) -> dict[str, Any]:
        hw = detect_hardware()
        info = self.store.locate()
        active = self._last_tier
        reason = hw["reason"]
        if not enabled:
            reason = "本地语义分析已停用，现有剧照与索引保留。"
        elif time.monotonic() < self._skip_until:
            reason = self._last_error
        elif not reason and not info:
            reason = "还没有本地视觉模型，正在按色彩、光影和构图找图。"
        ready = bool(enabled and info and not reason)
        tier = (active or hw["best_tier"]) if ready else FALLBACK
        return {
            "ready": ready, "files_ready": bool(info), "loaded": bool(self._sessions),
            "active_tier": tier, "active_tier_label": _LABEL[tier],
            "active_provider": self._last_provider if ready else "",
            "hardware": hw, "reason": reason, "download": dict(self.store.progress),
            "timings_ms": dict(self._compare), "cpu_faster": self._prefer_cpu,
            "model_source": info[1] if info else "", "precision": info[2] if info else "",
            "model_mb": round(info[-1] / 1048576, 1) if info else 0,
            "free_mb": self.store.free_mb(), "dim": DIM if ready else 64,
            "model_repo": LEGACY_REPO if info and info[2] == "fp16" else MODEL_REPO,
        }

    def _unavailable(self, message: str) -> None:
        self._release()
        self._last_error = message
        self._skip_until = time.monotonic() + 120

    def _check_speed(self, hw, feeds, matrix, elapsed):
        # Measure normal inference, never charge the provider for cold session construction.
        # Avoid a second resident image session when memory is tight.
        if self._sampled or "cpu" not in hw["tiers"] or elapsed < 0.20 or hw["ram_avail_gb"] < 3.5:
            return matrix
        self._sampled = True
        info = self.store.locate(verify=True)
        if not info:
            return matrix
        try:
            candidate = _create_session(str(info[0][1]), hw, ["cpu"])
            sess = candidate[0]
            start = time.monotonic()
            cpu = _pooled(sess.run(None, feeds), len(matrix))
            duration = time.monotonic() - start
            self._compare = {"accelerator": round(elapsed * 1000), "cpu": round(duration * 1000)}
            if duration < elapsed * 0.75 and np.all((cpu * matrix).sum(axis=1) >= 0.97):
                self._sessions["image"] = candidate
                self._prefer_cpu = True
                return cpu
        except Exception:
            pass
        return matrix

    def _run(self, kind: str, count: int, prepare):
        if time.monotonic() < self._skip_until or np is None:
            return None
        info = self.store.locate(verify=True)
        if not info or info != self._model:
            if self._sessions:
                self._release()
            return None
        hw = detect_hardware()
        if not hw["tiers"]:
            self._release()
            return None
        paths, _, precision, _ = info
        if precision == "fp16" and hw["ram_avail_gb"] < 2.5 and kind not in self._sessions:
            self._unavailable("加载旧模型需要更多空闲内存，空闲后自动重试。")
            return None
        is_text = kind == "text"
        tiers = hw["tiers"]
        # Keep the original CPU preference for text. The much more frequent image jobs use the GPU.
        if (is_text or self._prefer_cpu) and "cpu" in tiers:
            tiers = ["cpu"]
        if kind in self._sessions and self._sessions[kind][1] not in tiers:
            del self._sessions[kind]
        while tiers:
            try:
                if is_text and self._tokenizer is None:
                    from tokenizers import Tokenizer

                    self._tokenizer = Tokenizer.from_file(str(paths[0]))
                    self._tokenizer.no_padding()  # add EOS exactly once before fixed-length padding
                warm = kind in self._sessions
                if not warm:
                    self._sessions[kind] = _create_session(str(paths[2 if is_text else 1]), hw, tiers)
                sess, tier, provider = self._sessions[kind]
                inp = prepare()
                inputs = sess.get_inputs()
                feeds = {inputs[0].name: inp}
                if is_text and any(item.name == "attention_mask" for item in inputs):
                    feeds["attention_mask"] = (inp != PAD_ID).astype(np.int64)
                start = time.monotonic()
                matrix = _pooled(sess.run(None, feeds), count)
                if not is_text and tier != "cpu" and warm:
                    matrix = self._check_speed(hw, feeds, matrix, (time.monotonic() - start))
                    _, tier, provider = self._sessions[kind]
                self._last_used = time.monotonic()
                self._last_error = ""
                if not is_text or "image" not in self._sessions:
                    self._last_tier, self._last_provider = tier, provider
                if self._timer is None:
                    self._schedule(IDLE_UNLOAD_SEC)
                return matrix
            except Exception:
                failed = self._sessions.pop(kind, None)
                if failed and failed[1] != "cpu" and "cpu" in tiers:
                    tiers = ["cpu"]
                    continue
                break
        self._unavailable("本机语义分析暂时不可用，已切到轻量找图。稍后会再次尝试。")
        return None

    def encode_images_bytes(self, raw_list: list[bytes]) -> list[Any]:
        out_res = [None] * len(raw_list)
        if not raw_list or np is None:
            return out_res
        info = self.store.locate()
        if not info:
            return out_res
        # Only the pinned, read-only fp16 set has a 16 x 16 patch grid.
        edge = 256 if info[2] == "fp16" else 224
        from PIL import Image

        valid_idx = []
        arrs = []
        for i, raw in enumerate(raw_list):
            if not raw:
                continue
            try:
                with Image.open(io.BytesIO(raw)) as im:
                    if im.width * im.height > 24_000_000:
                        continue
                    rgb = im.convert("RGB").resize((edge, edge), Image.Resampling.BILINEAR)
                    arr = np.asarray(rgb, dtype=np.float32) * (1.0 / 255.0)
                    arr = (arr - 0.5) * 2.0
                    arrs.append(np.transpose(arr, (2, 0, 1)))
                    valid_idx.append(i)
            except Exception:
                continue
        if not arrs:
            return out_res
        with self._lock:
            if self._sync_model() != info:
                return out_res
            matrix = self._run("image", len(arrs), lambda: np.stack(arrs, axis=0).astype(np.float32))
        if matrix is not None:
            for j, idx in enumerate(valid_idx):
                out_res[idx] = matrix[j]
        return out_res

    def encode_image_bytes(self, raw: bytes) -> list[float]:
        vec = self.encode_images_bytes([raw])[0]
        return vec.tolist() if vec is not None else []

    def _text_inputs(self, missing: list[str]):
        batch_ids: list[list[int]] = []
        for t in missing:
            ids = list(self._tokenizer.encode(t).ids)
            if ids and ids[-1] == EOS_ID:
                ids.pop()
            ids = ids[: MAX_TEXT_LEN - 1] + [EOS_ID]
            if len(ids) < MAX_TEXT_LEN:
                ids += [PAD_ID] * (MAX_TEXT_LEN - len(ids))
            batch_ids.append(ids)
        return np.asarray(batch_ids, dtype=np.int64)

    def encode_texts(self, texts: list[str]) -> list[list[float]]:
        clean = [str(t or "").strip().lower() for t in texts]
        if not clean or not all(clean) or len(clean) > 64 or not self.store.locate():
            return []
        with self._lock:
            if not self._sync_model():
                return []
            missing = [t for t in dict.fromkeys(clean) if t not in self._text_cache]
            if len(self._text_cache) + len(missing) > 512:
                self._text_cache.clear()
                missing = list(dict.fromkeys(clean))
            if missing:
                matrix = self._run("text", len(missing), lambda: self._text_inputs(missing))
                if matrix is None:
                    return []
                for j, t in enumerate(missing):
                    self._text_cache[t] = matrix[j]
            self._last_used = time.monotonic()
            return [self._text_cache[t].tolist() for t in clean]


def pack_sem_vec(vec: np.ndarray) -> bytes:
    """768d float16 压缩落盘（仅 1,536 字节/张剧照，2 万张仅 30MB）。"""
    return np.asarray(vec, dtype=np.float16).tobytes()


def unpack_sem_vec(blob: bytes) -> np.ndarray | None:
    if not blob or len(blob) != DIM * 2:
        return None
    try:
        return np.frombuffer(blob, dtype=np.float16).astype(np.float32)
    except Exception:
        return None
