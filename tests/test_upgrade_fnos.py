"""Offline FPK staging. Real app-center installation is a separate gate."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

from PIL import Image
import pytest
import yaml

from deploy.upgrade import container
from test_upgrade_container import bundle
from tools import build_fnos
from tools.build_managed_container import prepare


ARCH = "linux-x86_64-py312"
FEED = "https://updates.example.invalid/manager/"
IMAGE = "d" * 64


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "releases"
    target, key = bundle(repo, ARCH)
    context = tmp_path / "context"
    prepare(context, repo, key, target, ARCH, FEED, fnos=True)
    return context, key


def test_only_signed_version_can_supply_the_package(source, tmp_path):
    context, key = source
    with pytest.raises(ValueError, match="versions"):
        build_fnos.prepare(tmp_path / "package", context, key, IMAGE)
    assert not (tmp_path / "package").exists()


@pytest.mark.parametrize("revision, result", [
    ("0.3.0-m3", "0.3.0-30000"), ("0.3.5-m3.5", "0.3.5-30500"),
    ("0.3.5-m3.5.1", "0.3.5-30501"), ("1.0.0", "1.0.0")])
def test_official_integer_revisions_are_stable(revision, result):
    assert build_fnos._revision(revision) == result


@pytest.mark.parametrize("version", ["1.0.0-rc1", "0.3.5-m3.5.0", "0.3.5-m3.101", "0.3.5-m3.05.1"])
def test_unrecognized_revision_never_falls_back_to_a_stable_build(version):
    with pytest.raises(ValueError):
        build_fnos._revision(version)


def test_ordinary_container_cannot_opt_in_by_setting_the_environment(tmp_path):
    assert container._package_user(tmp_path, 65532, 65532, None) is None
    for uid, gid, value in [(1001, 1002, "1001:1002"), (65532, 65532, "65532:65532"),
                             (0, 0, None), (1001, 65532, None)]:
        with pytest.raises(ValueError):
            container._package_user(tmp_path, uid, gid, value)


def test_only_correct_package_owner_can_boot(source):
    boot = source[0] / "boot"
    assert container._package_user(boot, 1001, 1002, "1001:1002") == "1001:1002"
    for uid, gid, value in [(0, 1, "0:1"), (1, 0, "1:0"), (65534, 3, "65534:3"),
                             (1001, 1002, None), (1001, 1002, "1001:1003")]:
        with pytest.raises(ValueError):
            container._package_user(boot, uid, gid, value)
    (boot / "fnos.json").write_bytes(b"{}")
    with pytest.raises(ValueError):
        container._package_user(boot, 1001, 1002, "1001:1002")


@pytest.mark.parametrize("change", ["key", "digest", "unknown-image", "marker", "lost", "arm"])
def test_wrong_context_does_not_create_partial_package(source, tmp_path, change):
    context, key = source
    digest = IMAGE
    if change == "key":
        key = b"0" * 32
    elif change == "digest":
        with pytest.raises(ValueError, match="immutable"):
            build_fnos._compose("latest")
        return
    elif change == "unknown-image":
        (context / "boot/fnos.json").unlink()
    elif change == "marker":
        (context / "fresh.json").write_bytes(b"{}")
    elif change == "lost":
        next((context / "boot/initial").glob("*.zip")).unlink()
    else:
        with pytest.raises(ValueError, match="x86_64"):
            prepare(tmp_path / "arm", context, key, IMAGE, "linux-aarch64-py312", FEED, fnos=True)
        return
    with pytest.raises((FileNotFoundError, ValueError)):
        build_fnos.prepare(tmp_path / "package", context, key, digest)
    assert not (tmp_path / "package").exists()


@pytest.mark.parametrize("fault", ["ok", "write", "no-exec", "duplicate", "extra", "link", "missing"])
def test_verify_archived_scripts_without_extracting_them(fault):
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as tar:
        script = tarfile.TarInfo("cmd/main")
        script.mode = {"write": 0o777, "no-exec": 0o644}.get(fault, 0o755)
        script.size = 3
        if fault == "link":
            script.type, script.linkname, script.size = tarfile.SYMTYPE, "/bin/true", 0
        if fault != "missing":
            tar.addfile(script, io.BytesIO(b"abc"))
        if fault in ("duplicate", "extra"):
            if fault == "extra":
                script.name = "cmd/other"
            tar.addfile(script, io.BytesIO(b"abc"))
    if fault == "ok":
        assert build_fnos._members(payload.getvalue(), {"cmd/main"}, set()) == {"cmd/main": b"abc"}
    else:
        with pytest.raises(ValueError):
            build_fnos._members(payload.getvalue(), {"cmd/main"}, set())


@pytest.mark.skipif(sys.platform != "linux" or not os.geteuid() or not os.getegid(),
                    reason="requires an unprivileged Linux package user")
def test_install_retry_never_seeds_an_existing_or_disconnected_installation(tmp_path):
    program = (build_fnos.ROOT / "deploy/managed/fnos.sh").read_text(encoding="utf-8")
    script = tmp_path / "main"
    script.write_text(program.replace("@SEED@", "a" * 64).replace("@IMAGE@", IMAGE), encoding="utf-8")
    private, media, app = (tmp_path / p for p in ("state", "多层 片库", "application"))
    for p in (private, media, app):
        p.mkdir()
    settings = dict(PATH="/usr/bin:/bin", TRIM_APPNAME="avera", TRIM_PKGVAR=str(private),
                    TRIM_UID=str(os.geteuid()), TRIM_GID=str(os.getegid()), TRIM_APPDEST=str(app),
                    TRIM_APP_STATUS="INSTALL", TRIM_DATA_ACCESSIBLE_PATHS=str(media))

    def invoke(command, **variation):
        result = subprocess.run(["/bin/bash", str(script), command], cwd=tmp_path,
                                env={**settings, **variation}, capture_output=True, timeout=10)
        return result.returncode

    assert invoke("install_callback", TRIM_UID="0") == 1
    assert not list(private.iterdir())
    assert invoke("install_callback") == invoke("install_callback") == 0
    root = private / "avera/state"
    assert root.stat().st_mode & 0o777 == 0o700
    assert invoke("start") == 0
    assert invoke("start", TRIM_DATA_ACCESSIBLE_PATHS="") == 1
    assert invoke("start", TRIM_DATA_ACCESSIBLE_PATHS=str(private)) == 1
    assert invoke("start", TRIM_DATA_ACCESSIBLE_PATHS=str(media) + ":" + str(app)) == 1
    assert not list(media.iterdir())
    marker = root / "fresh.json"
    marker.rename(root / "paired.json")
    assert invoke("install_callback") == 0 and not marker.exists()
    (root / "paired.json").rename(tmp_path / "held")
    assert invoke("install_callback") == invoke("start") == 1
    assert not marker.exists()


def test_pinned_project_is_small_read_only_and_repeatable(tmp_path):
    repo = tmp_path / "repo"
    version = (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    target, public = bundle(repo, ARCH, version=version)
    context = tmp_path / "context"
    prepare(context, repo, public, target, ARCH, FEED, fnos=True)
    (context / "must-stay-out").write_bytes(b"non-release")
    with pytest.raises(ValueError):
        build_fnos.prepare(context / "unsafe", context, public, IMAGE)
    out = tmp_path / "stage"
    build_fnos.prepare(out, context, public, IMAGE)
    with pytest.raises(ValueError):
        build_fnos.prepare(out, context, public, IMAGE)
    other = tmp_path / "second"
    build_fnos.prepare(other, context, public, IMAGE)

    def inputs(root):
        return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    content = inputs(out)
    assert content == inputs(other)
    assert all(b"non-release" not in data and FEED.encode() not in data for data in content.values())
    assert (out / "wizard").is_dir()
    assert (out / "app/VERSION").read_text().strip() == version
    manifest = dict(row.split("=", 1) for row in (out / "manifest").read_text("utf-8").splitlines())
    assert manifest["platform"] == "x86" and manifest["checkport"] == "true"
    assert manifest["disable_authorization_path"] == "false"
    launch = json.loads((out / "app/ui/config").read_bytes())[".url"][manifest["desktop_applaunchname"]]
    assert launch["port"] == manifest["service_port"] == "8780" and not launch["allUsers"]
    with Image.open(out / "ICON.PNG") as small, Image.open(out / "ICON_256.PNG") as large:
        assert small.size == (64, 64) and large.size == (256, 256)
    assert json.loads((out / "config/privilege").read_bytes())["defaults"]["run-as"] == "package"
    assert set(json.loads((out / "config/resource").read_bytes())) == {"docker-project"}
    service = yaml.safe_load((out / "app/docker/docker-compose.yaml").read_bytes())["services"]["avera"]
    assert service["image"] == "ghcr.io/dogmicats/avera@sha256:" + IMAGE
    assert service["user"] == service["environment"]["AVERA_FNOS_PACKAGE"]
    assert service["read_only"] and service["cap_drop"] == ["ALL"] and service["platform"] == "linux/amd64"
    state, media = service["volumes"]
    assert state["target"] == "/var/lib/avera" and "TRIM_PKGVAR" in state["source"]
    assert media["read_only"] and "TRIM_DATA_ACCESSIBLE_PATHS" in media["source"]
    assert all(v["bind"]["create_host_path"] is False for v in (state, media))
    for script in (out / "cmd").iterdir():
        data = script.read_bytes()
        assert b"\r" not in data and b"docker " not in data
        assert b"@SEED@" not in data and b"@IMAGE@" not in data
