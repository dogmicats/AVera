"""Release selection must work from exported sources without Git or a prepared index."""
import hashlib
import json
from pathlib import Path

import pytest

from tools import release_files as files


def put(root, path, content=""):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf8")
    return p


@pytest.fixture
def tree(tmp_path):
    root = tmp_path.resolve()
    put(root, "server/__init__.py")
    put(root, "server/app.py", "from .api import api\nfrom server import enabled")
    put(root, "server/api/__init__.py", "from .router import api")
    put(root, "server/api/router.py", "def api():\n    from .. import payload\n    return payload.get()")
    put(root, "server/enabled.py", "if False:\n    import server.optional")
    put(root, "server/optional.py")
    put(root, "server/payload.py", "def get():return 1")
    return root


def test_no_git_or_ambient_files_needed(tree):
    for extra in ("server/test_manual.py", "server/notes.json", "server/local.py", "server/private/other.py",
                  "server/db/user.db", "server/plugins/available/another/plugin.py", "server/.env", "demo.apk"):
        put(tree, extra, "never ship")
    assert set(files.python_files(tree, ("server.app",))) == {
        "server/app.py", "server/__init__.py", "server/api/__init__.py", "server/api/router.py",
        "server/optional.py", "server/enabled.py", "server/payload.py",
    }


@pytest.mark.parametrize("name", ["payload", "enabled", "optional", "api/router"])
def test_missing_dependency_blocks_even_lazy_branches(tree, name):
    (tree / ("server/" + name + ".py")).unlink()
    with pytest.raises(ValueError, match="Missing runtime"):
        files.python_files(tree, ("server.app",))


def test_private_plugin_is_never_added_by_an_import(tree):
    put(tree, "server/app.py", "import server.plugins.available.private_hook.plugin")
    put(tree, "server/plugins/available/private_hook/plugin.py")
    with pytest.raises(ValueError, match="Non-public"):
        files.python_files(tree, ("server.app",))


def test_suspect_literal_never_echoed(tree):
    marker = "x" * 31
    put(tree, "server/enabled.py", "api_key = " + repr(marker))
    with pytest.raises(ValueError, match="Sensitive") as error:
        files.python_files(tree, ("server.app",))
    assert marker not in str(error.value)


def test_exact_model_and_attribution_are_required(tree):
    source = files.ROOT
    notices = files.notices(source, {files.MODEL: files.MODEL_HASH})
    assert set(notices) == {"notices/YuNet-MIT.txt", "notices/tokenizers-Apache-2.0.txt"}
    assert b"Shiqi Yu" in notices["notices/YuNet-MIT.txt"]
    assert hashlib.sha256(files.checked(source, files.MODEL)).hexdigest() == files.MODEL_HASH
    put(tree, files.MODEL, "substitution")
    with pytest.raises(ValueError, match="YuNet"):
        files.checked(tree, files.MODEL)
    with pytest.raises(ValueError, match="YuNet"):
        files.notices(source, {files.MODEL: "0" * 64})
    put(tree, "publishing/licenses/YuNet-MIT.txt", "truncated")
    with pytest.raises(ValueError, match="License"):
        files.notices(tree, {files.MODEL: files.MODEL_HASH})


def test_browser_production_license_closure_is_locked(tree):
    pkg = lambda name, version="1": {"name": name, "version": version}
    lock = {"packages": {"": {"dependencies": {"runtime": "1"}},
                         "node_modules/runtime": {**pkg("runtime"), "dependencies": {"helper": "1"}},
                         "node_modules/helper": pkg("helper"), "node_modules/dev": pkg("dev")}}
    put(tree, "apps/web/package-lock.json", json.dumps(lock))
    for name in ("runtime", "helper", "dev"):
        put(tree, f"apps/web/node_modules/{name}/package.json", json.dumps(pkg(name)))
        put(tree, f"apps/web/node_modules/{name}/LICENSE.md", name)
    assert files.browser_notices(tree) == {
        "notices/runtime/LICENSE.md": b"runtime", "notices/helper/LICENSE.md": b"helper",
    }
    put(tree, "apps/web/node_modules/helper/package.json", json.dumps(pkg("helper", "2")))
    with pytest.raises(ValueError, match="differs from lock"):
        files.browser_notices(tree)


def test_web_chunks_follow_lazy_and_shared_routes():
    prefix = "apps/web/dist/assets/"
    data = {prefix + "avera-app.js": b'import("./chunk-reader-abcd1234.js")',
            prefix + "chunk-reader-abcd1234.js": b'import "./chunk-shared-asdf1234.js"',
            prefix + "chunk-shared-asdf1234.js": b"export default 1"}
    extra = {"assets/chunk-reader-abcd1234.js", "assets/chunk-shared-asdf1234.js"}
    files._check_web_chunks(data, extra)
    with pytest.raises(ValueError, match="Missing Web"):
        files._check_web_chunks(data, {"assets/chunk-reader-abcd1234.js"})
    with pytest.raises(ValueError, match="unreferenced"):
        files._check_web_chunks(data, extra | {"assets/chunk-unused-abcd1234.js"})
