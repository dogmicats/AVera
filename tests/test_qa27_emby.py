"""Exercise real scan and preview routes with a synthetic remote library."""
from concurrent.futures import ThreadPoolExecutor
import json

import httpx
import pytest

from test_subscription_inventory import api, _catalog, _source


@pytest.mark.parametrize("provider", ["emby", "jellyfin"])
def test_missing_remote_account_never_imports_first_users_state(api, provider):
    c, ctx = api
    key = "JET-700"
    _source(ctx, _catalog(ctx, key), key)
    url = "http://offline.invalid"
    config = dict(username="  SEL  ", sync_mode="memory_only", remote_server_id="server", remote_user_id="two")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                   "VALUES('qa','qa',?,?,?,'then','then')", (provider, url, json.dumps(config)))
    users = [dict(Id="one", Name="First"), dict(Id="two", Name="Other")]
    calls = []

    def remote(req):
        path = req.url.path
        calls.append(path)
        if path == "/Users":
            return httpx.Response(200, json=[dict(u, ServerId="server") if isinstance(u, dict) else u for u in users])
        if path.endswith("/Views"):
            return httpx.Response(200, json={"Items": []})
        assert path == "/Users/two/Items"
        item = dict(Id=key, Name=key, Path="/sample/JET-700.mp4", RunTimeTicks=1000000000,
                    UserData=dict(IsFavorite=True, PlaybackPositionTicks=550000000, Rating=8,
                                  LastPlayedDate="2025-01-03"))
        return httpx.Response(200, json={"TotalRecordCount": 1, "Items": [item]})

    def records():
        with ctx.db.user_db() as db:
            return [[r[0] for r in db.execute(
                f"SELECT {field} FROM {table} WHERE canonical_key=? AND user_id=1", (key,))]
                for table, field in (("favorites", "user_id"), ("history", "position"), ("user_ratings", "score"))]

    ctx.emby_provider._transport = httpx.MockTransport(remote)
    preview = "/api/v1/libraries/emby/preview-views"
    scan = "/api/v1/libraries/qa/scan"
    payload = dict(base_url=url, api_key="synthetic")
    assert records() == [[], [], []]
    with ThreadPoolExecutor(2) as pool:
        for response in pool.map(c.post, [scan, scan]):
            assert response.status_code == 409 and "重新选择" in response.text
    users.reverse()
    assert c.post(scan).status_code == 409
    assert c.post(preview, json=dict(payload, username="sel")).status_code == 502
    assert calls == ["/Users"] * 4 and records() == [[], [], []]
    assert c.post(preview, json=payload).json()["selected_user"] == "Other"
    users[0]["Name"] = "Sel"
    users.reverse()
    for _ in range(2):
        assert c.post(scan).is_success
        assert calls[-3:] == ["/Users", "/Users/two/Items", "/Users"]
        assert records() == [[1], [55], [4]]
    users.extend([None, 42, {"Name": 42, "Id": "n"}, {"Name": "Ghost", "Id": []}])
    result = c.post(preview, json=dict(payload, username="sel")).json()
    assert result["users"] == ["First", "Sel"] and result["selected_user"] == "Sel"
    assert c.post(scan).is_success and calls[-2:] == ["/Users/two/Items", "/Users"]
    users.append({"Name": "sel", "Id": None})
    assert c.post(scan).status_code == 409 and calls[-1] == "/Users"
    users.pop()
    users[0]["Name"] = "sel"
    assert c.post(scan).status_code == 409
    assert records() == [[1], [55], [4]]


@pytest.mark.parametrize("names", [["Strasse"], ["Straße", "Strasse"]])
def test_folded_spelling_is_not_identity(names):
    from server.providers.emby_jellyfin import EmbyJellyfinProvider, UserSelectionError
    with pytest.raises(UserSelectionError):
        EmbyJellyfinProvider._pick_user([dict(Name=name, Id=str(i)) for i, name in enumerate(names)], "Straße")


@pytest.mark.parametrize("provider", ["emby", "jellyfin"])
def test_remote_identity_through_save_rescan_and_reselection(api, provider):
    c, ctx = api
    base = "http://offline.invalid"
    key = "SEA-981"
    _source(ctx, _catalog(ctx, key), key)
    remote = {"Name": "Casey", "Id": "c", "ServerId": "box"}
    calls, during = [], []

    def reply(req):
        calls.append((req.url.path, req.url.params.get("ParentId")))
        assert req.url.host == "offline.invalid"
        if req.url.path == "/Users":
            return httpx.Response(200, json=[remote])
        if req.url.path.endswith("/Views"):
            return httpx.Response(200, json={"Items": [dict(Id="v1"), dict(Id="v2")]})
        if req.url.params.get("Limit") == "0":
            return httpx.Response(200, json={"TotalRecordCount": 1})
        assert req.url.path == "/Users/c/Items"
        if during:
            during.pop()()
        row = dict(Id="sample", Name=key, Path=f"/sample/{key}.mp4", RunTimeTicks=1500000000,
                   UserData=dict(IsFavorite=True, PlaybackPositionTicks=340000000, Rating=8, LastPlayedDate="2025-04-01"))
        return httpx.Response(200, json={"Items": [row], "TotalRecordCount": 1})

    def memory():
        with ctx.db.user_db() as db:
            return [db.execute(f"SELECT count(*) FROM {table} WHERE canonical_key=?", (key,)).fetchone()[0]
                    for table in ("favorites", "history", "user_ratings")]

    ctx.emby_provider._transport = httpx.MockTransport(reply)
    libraries = "/api/v1/libraries"
    preview = libraries + "/emby/preview-views"
    edit = libraries + "/box"
    scan = edit + "/scan"
    params = dict(username="Casey", api_key="synthetic", base_url=base)
    info = c.post(preview, json=params).json()
    cfg = dict(params, remote_server_id=info["selected_server_id"], remote_user_id=info["selected_user_id"],
               selected_view_ids=["v1"], view_selection_explicit=True, sync_mode="memory_only")
    payload = dict(provider=provider, name="Bridge", library_key="box", root_path=base, config=cfg)
    remote["Id"] = "new"
    assert c.post(libraries, json=payload).status_code == 409
    remote.update(Id="c", ServerId="other")
    assert c.post(libraries, json=payload).status_code == 409
    remote["ServerId"] = "box"
    assert c.post(libraries, json=dict(payload, config=dict(cfg, selected_view_ids=[]))).status_code == 422
    implicit = {k: v for k, v in cfg.items() if k not in ("view_selection_explicit", "selected_view_ids")}
    for extra in ({}, {"selected_view_ids": None}, {"selected_view_ids": [" "]},
                  {"selected_view_ids": ["v1"], "sync_mode": "memory-only"}):
        assert c.post(libraries, json=dict(payload, config=dict(implicit, **extra))).status_code == 422
    assert c.post(libraries, json=dict(payload, config=dict(cfg, selected_view_ids=["gone"]))).status_code == 409
    assert c.post(libraries, json=payload).is_success
    assert c.put(edit, json={"config": {"selected_view_ids": []}}).status_code == 422
    assert c.put(edit, json={"config": dict(implicit, remote_user_id="new")}).status_code == 422
    assert c.put(edit, json={"name": "rename"}).is_success
    assert c.post(preview, json={"library_key": "box", "base_url": "http://other.invalid"}).status_code == 422
    for field, value in (("Id", "new"), ("Name", "Dee"), ("ServerId", "second")):
        previous = remote[field]
        remote[field] = value
        assert c.post(scan).status_code == 409 and calls[-1][0] == "/Users"
        remote[field] = previous
    during.append(lambda: remote.update(Id="new"))
    assert c.post(scan).status_code == 409
    remote["Id"] = "c"

    def switch():
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE libraries SET config_json=? WHERE library_key='box'",
                       (json.dumps(dict(cfg, selected_view_ids=["v2"])),))

    during.append(switch)
    assert c.post(scan).status_code == 409
    assert memory() == [0, 0, 0]
    assert c.post(scan).is_success and calls[-2] == ("/Users/c/Items", "v2")
    assert memory() == [1, 1, 1]
    remote["Id"] = "new"
    assert c.post(scan).status_code == 409 and memory() == [1, 1, 1]
    remote["Id"] = "c"
    for old in [params, dict(params, selected_view_ids=[])]:
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE libraries SET config_json=? WHERE library_key='box'", (json.dumps(old),))
        calls.clear()
        assert c.post(scan).status_code == 409 and not calls
        assert c.put(edit, json={"name": "keep"}).is_success
        info = c.post(preview, json={"library_key": "box", "username": "Casey"}).json()
        pair = dict(remote_server_id=info["selected_server_id"], remote_user_id=info["selected_user_id"])
        assert c.put(edit, json={"config": pair}).status_code == 422
        assert c.put(edit, json={"config": dict(pair, selected_view_ids=["v2"])}).is_success
        assert c.post(scan).is_success and calls[-2] == ("/Users/c/Items", "v2")
        # An already-bound historical library may retain its old full scope.
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE libraries SET config_json=? WHERE library_key='box'", (json.dumps(dict(old, **pair)),))
        assert c.put(edit, json={"name": "rename only"}).is_success
        assert c.post(scan).is_success and calls[-2] == ("/Users/c/Items", None)
        with ctx.db.catalog_db() as db:
            conflict = dict(old, **pair, selected_view_ids=[], included_view_ids=["v1"])
            db.execute("UPDATE libraries SET config_json=? WHERE library_key='box'", (json.dumps(conflict),))
        calls.clear()
        assert c.post(scan).status_code == 422 and not calls
        assert c.put(edit, json={"config": dict(pair, selected_view_ids=["v2"])}).is_success
        assert c.post(scan).is_success and calls[-2] == ("/Users/c/Items", "v2")
        assert memory() == [1, 1, 1]


@pytest.mark.parametrize("provider", ["emby", "jellyfin"])
def test_malformed_user_data_rejects_entire_scan_but_null_and_missing_are_valid(api, provider):
    c, ctx = api
    url = "http://offline.invalid"
    config = dict(username="Casey", remote_user_id="one", remote_server_id="srv",
                  selected_view_ids=["films"], sync_mode="full")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                   "VALUES('qa','qa',?,?,?,'then','then')", (provider, url, json.dumps(config)))
    rows = [dict(Id=str(n), Name=f"SUN-{n}", Path=f"/sample/SUN-{n}.mp4") for n in range(710, 713)]
    rows[0]["UserData"] = dict(IsFavorite=True, PlaybackPositionTicks=550000000, Rating=8)
    rows[1]["UserData"] = [1]

    def remote(req):
        assert req.url.host == "offline.invalid"
        if req.url.path == "/Users":
            return httpx.Response(200, json=[dict(Name="Casey", Id="one", ServerId="srv")])
        assert req.url.path == "/Users/one/Items" and req.url.params["ParentId"] == "films"
        return httpx.Response(200, json=dict(Items=rows, TotalRecordCount=3))

    def counts():
        with ctx.db.catalog_db() as catalog, ctx.db.user_db() as user:
            return [catalog.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("catalog_items", "catalog_sources")] + [
                user.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("favorites", "history", "user_ratings")]

    ctx.emby_provider._transport = httpx.MockTransport(remote)
    path = "/api/v1/libraries/qa/scan"
    before = counts()
    error = c.post(path)
    assert error.status_code == 502 and "本次未同步" in error.json()["detail"]
    assert "SUN-" not in error.text and counts() == before
    rows[1]["UserData"] = None
    for _ in range(2):
        response = c.post(path)
        assert response.is_success and response.json()["items_synced"] == 3
        assert [a - b for a, b in zip(counts(), before)] == [3, 3, 1, 1, 1]
