"""Cold import of only the staged application, never falling back to the checkout."""
import hashlib
from importlib.metadata import FileHash
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from deploy.upgrade.packages import inspect_bundle
from tools import build_portable as portable, release_files


@pytest.fixture
def sources(tmp_path):
    root = tmp_path.resolve() / "export"
    files = release_files.python_files(release_files.ROOT)
    for key in (*release_files.DATA, *release_files.COMPAT_FILES, *release_files.NOTICES,
                "LICENSE", "deploy/windows/launcher.py", "apps/web/index.html"):
        if not key.startswith("apps/web/dist/"):
            files[key] = release_files.checked(release_files.ROOT, key)
    # CI has no Node checkout. This fixture exercises file selection only.
    files["apps/web/package-lock.json"] = b'{"packages":{"":{"dependencies":{}}}}'
    for name in release_files.WEB_SOURCES:
        files.setdefault(name, b"fixture")
    for name in release_files.WEB:
        files["apps/web/dist/" + name] = b"fixture"
    files["apps/web/dist/index.html"] = b'<script src="./assets/avera-app.js"></script><link href="./assets/avera-app.css">'
    release_files.write_files(root, files)
    for name in release_files.WEB:
        (root / "apps/web/dist" / name).touch()
    return root


def test_plain_application_and_reproducible_release_share_inputs(sources, tmp_path, monkeypatch):
    dst = tmp_path.resolve() / "standalone"
    monkeypatch.setattr(portable, "ROOT", sources)
    (sources / "server/local-only.json").write_text("do not include")
    (sources / "server/user.db").write_bytes(b"not a database")
    portable.application(dst)
    assert {d.name for d in (dst / "plugins-examples").iterdir()} == {
        "caretaker_notify", "creator_trends_feed", "local_cloud_archive", "local_delete"}
    assert not (dst / "server/local-only.json").exists()
    assert not (dst / "server/user.db").exists()
    assert not (dst / "portable.json").exists() and not (dst / "initial").exists()
    assert not list(dst.rglob("*.apk"))
    assert (dst / "notices/YuNet-MIT.txt").is_file()
    verify = """import pathlib,sys
root=pathlib.Path.cwd()
sys.path.insert(0,str(root))
import server.app, server.api.v1.client_update, server.phone_releases
from server.db.text_norm import to_pinyin_keys, norm_query, load_builtin_aliases
assert pathlib.Path(server.app.__file__).resolve()==root/'server/app.py'
assert all(pathlib.Path(m.__file__).resolve().is_relative_to(root) for n,m in sys.modules.items()
           if n.startswith('server.') and getattr(m,'__file__',None))
assert norm_query('國語')==norm_query('国语') and to_pinyin_keys('中文')==('zw','zhongwen')
assert load_builtin_aliases() and server.phone_releases.current() is None
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", verify], cwd=dst, timeout=60, check=True,
                   env={k: v for k, v in os.environ.items() if not k.upper().startswith(("AVERA_", "PYTHON"))})
    one, two = tmp_path / "one.zip", tmp_path / "two.zip"
    release_files.bundle(sources, one)
    release_files.bundle(sources, two)
    assert one.read_bytes() == two.read_bytes()
    hashes = inspect_bundle(one, (sources / "VERSION").read_text().strip())
    with zipfile.ZipFile(one) as z:
        assert "server/notices/YuNet-MIT.txt" in z.namelist()
        assert not set(release_files.COMPAT_FILES).intersection(z.namelist())
    for rel, sha in hashes.items():
        if not rel.startswith("server/notices/"):
            assert hashlib.sha256((dst / rel).read_bytes()).hexdigest() == sha


def test_extraneous_browser_output_is_not_shipped(sources):
    (sources / "apps/web/dist/assets/debug.map").write_text("unexpected")
    with pytest.raises(ValueError, match="Unexpected Web output"):
        release_files.application_files(sources)


def test_outdated_browser_bundle_cannot_silently_ship(sources):
    os.utime(sources / "apps/web/dist/assets/avera-app.js", (1, 1))
    with pytest.raises(ValueError, match="Stale Web"):
        release_files.application_files(sources)


def test_clean_docker_context_has_build_inputs_and_no_cached_dist(sources):
    for rel in ("README.md", "pyproject.toml", "deploy/Dockerfile", "tools/release_files.py", "tools/check_secrets.py"):
        path = sources / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    (sources / "apps/web/.env").write_bytes(b"private")
    (sources / "server/unrelated.py").write_bytes(b"unrelated")
    inputs = release_files.docker_context(sources)
    assert {"pyproject.toml", "README.md"} <= inputs.keys() and "AGENTS.md" not in inputs
    assert set(release_files.NOTICES) <= inputs.keys()
    assert set(release_files.COMPAT_FILES) <= inputs.keys()
    assert "server/phone_releases.py" in inputs and "apps/web/dev.html" in inputs
    assert not any(name.startswith("apps/web/dist/") for name in inputs)
    assert not {"apps/web/.env", "server/unrelated.py"}.intersection(inputs)


def test_portable_opencv_omits_only_its_optional_video_backend():
    opencv = "opencv-python-headless"
    plugin = "cv2/opencv_videoio_ffmpeg510_64.dll"
    assert portable._optional_video_backend(opencv, Path(plugin))
    assert portable._optional_video_backend(opencv, Path("cv2/opencv_videoio_ffmpeg_64.dll"))
    assert not portable._optional_video_backend("other", Path(plugin))
    for keep in ("cv2/cv2.pyd", "cv2/other.dll", "vendor/opencv_videoio_ffmpeg510_64.dll",
                 "cv2/opencv_videoio_ffmpeg_help.dll", "cv2/LICENSE.txt"):
        assert not portable._optional_video_backend(opencv, Path(keep))


def test_runtime_wheel_digests_are_required(tmp_path):
    path = tmp_path / "library"
    path.write_bytes(b"abc")
    digest = FileHash("sha256=ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0")
    portable.verify_wheel_file(path, digest)
    with pytest.raises(RuntimeError, match="Missing wheel digest"):
        portable.verify_wheel_file(path, None)
    path.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="Wheel content changed"):
        portable.verify_wheel_file(path, digest)


def test_media_tools_require_complete_inputs_and_check_both_executables(tmp_path, monkeypatch):
    from types import SimpleNamespace
    source, target = tmp_path / "input", tmp_path / "runtime/media-tools"
    source.mkdir()
    for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSE.txt", "SOURCE.txt"):
        (source / name).write_bytes(name.encode())
    calls = []
    def version(args, **kwargs):
        calls.append(Path(args[0]).name)
        return SimpleNamespace(stdout=Path(args[0]).stem.encode() + b" version fixture")
    monkeypatch.setattr(portable.subprocess, "run", version)
    portable.media_tools(source, target)
    assert calls == ["ffmpeg.exe", "ffprobe.exe"]
    assert {p.name for p in target.iterdir()} == {"ffmpeg.exe", "ffprobe.exe", "LICENSE.txt", "SOURCE.txt"}
    (source / "SOURCE.txt").unlink()
    with pytest.raises(RuntimeError, match="SOURCE.txt"):
        portable.media_tools(source, tmp_path / "missing")
    assert not (tmp_path / "missing").exists()


def test_bundled_media_tools_precede_path_only_when_pair_exists(tmp_path, monkeypatch):
    from deploy.windows.launcher import use_bundled_media_tools
    monkeypatch.setenv("PATH", "system-path")
    folder = tmp_path / "runtime/media-tools"
    folder.mkdir(parents=True)
    (folder / "ffmpeg.exe").touch()
    use_bundled_media_tools(tmp_path)
    assert os.environ["PATH"] == "system-path"
    (folder / "ffprobe.exe").touch()
    use_bundled_media_tools(tmp_path)
    assert os.environ["PATH"].split(os.pathsep) == [str(folder), "system-path"]
