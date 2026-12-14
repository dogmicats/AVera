"""A native card and its web counterpart refer to one work and one duration."""
import pytest

from test_subscription_inventory import api, _catalog, _source


@pytest.mark.parametrize("runtime", [0, 120, 599, 6060])
def test_home_library_and_detail_keep_explicit_seconds(api, runtime):
    client, ctx = api
    iid = _catalog(ctx, "SAMPLE-501")
    _source(ctx, iid, "short")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET runtime_sec = ? WHERE id = ?", (runtime, iid))

    def get(path):
        response = client.get("/api/user/" + path)
        assert response.is_success
        return response.json()

    home = get("home")
    detail = get(f"item/{iid}")
    assert len(home["hero"]) == 1
    (card,) = get("browse")["items"]
    (folded,) = get("browse?series_collapse=1")["items"]
    for view in (home["hero"][0], home["daily"][0], card, folded, detail):
        assert view["id"] == iid
        # runtime remains seconds for already installed AVera builds.
        assert view["runtime"] == runtime
        assert view["runtime_sec"] == runtime


def test_native_kernel_guard_detects_drift(tmp_path):
    from pathlib import Path
    from shutil import copyfile

    from tools.check_native_parity import _KERNELS, check_ids, check_sources

    root = Path(__file__).resolve().parents[1]
    assert check_ids(root) == []
    for path in _KERNELS:
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        copyfile(root / path, f)
    assert check_sources(tmp_path) == []

    for name, before, after in (
        ("ShortsView.ets", "hwdec: false", "hwdec: true"),
        ("playback_bridge.dart", "'auto-safe'", "'auto'"),
        ("player_page.dart", "await FrozenMpvConfig.applyTo(_player);", ""),
    ):
        path = next(path for path in _KERNELS if path.endswith("/" + name))
        f = tmp_path / path
        src = f.read_text(encoding="utf-8")
        assert before in src
        f.write_text(src.replace(before, after), encoding="utf-8")
        (error,) = check_sources(tmp_path)
        assert path in error
        f.write_text(src, encoding="utf-8")


def test_native_account_shelves_do_not_mistake_catalog_for_history(api):
    client, ctx = api
    keys = ["SAMPLE-501", "SAMPLE-502", "SAMPLE-503"]
    ids = [_catalog(ctx, k) for k in keys]
    files = [_source(ctx, i, k) for k, i in zip(keys, ids)]

    def shelves():
        def read(route, field="items"):
            response = client.get("/api/" + route)
            assert response.is_success
            return [row["number"] for row in response.json()[field]]

        return (
            read("user/home", "continue_watching"),
            read("user/history?limit=60"),
            read("v1/catalog/items?state=fav"),
            read("v1/catalog/items?watchlater=1"),
        )

    assert shelves() == ([], [], [], [])
    assert client.put("/api/v1/user/favorites/" + keys[1]).is_success
    assert client.post("/api/v1/watch-later/" + keys[2]).is_success
    a, b, c = keys
    assert shelves() == ([], [], [b], [c])
    assert client.post("/api/user/history", json={
        "metadata_id": ids[0], "file_key": f"f{files[0]}", "client_ts_ms": 10100,
        "position": 17.5, "duration": 100,
    }).is_success
    assert shelves() == ([a], [a], [b], [c])
    assert client.post("/api/v1/user/history", json={
        "canonical_key": a, "file_key": f"f{files[0]}", "client_ts_ms": 10500,
        "position": 98.5, "duration": 100,
    }).is_success
    assert shelves() == ([], [a], [b], [c])
    detail = client.get(f"/api/user/item/{ids[0]}").json()
    # Finishing removes a home card, not the last exit point on the work.
    assert detail["finished"] and detail["position"] == 98.5
    assert detail["resume_file_key"] == f"f{files[0]}"
    assert client.delete("/api/v1/user/favorites/" + b).is_success
    assert client.delete("/api/v1/watch-later/" + c).is_success
    assert shelves() == ([], [a], [], [])
