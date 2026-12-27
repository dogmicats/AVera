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
    config = dict(username="  SEL  ", sync_mode="memory_only")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                   "VALUES('qa','qa',?,?,?,'then','then')", (provider, url, json.dumps(config)))
    users = [dict(Id="one", Name="First"), dict(Id="two", Name="Other")]
    calls = []

    def remote(req):
        path = req.url.path
        calls.append(path)
        if path == "/Users":
            return httpx.Response(200, json=users)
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
        assert calls[-2:] == ["/Users", "/Users/two/Items"]
        assert records() == [[1], [55], [4]]
    users.extend([None, 42, {"Name": 42, "Id": "n"}, {"Name": "Ghost", "Id": []}])
    result = c.post(preview, json=dict(payload, username="sel")).json()
    assert result["users"] == ["First", "Sel"] and result["selected_user"] == "Sel"
    assert c.post(scan).is_success and calls[-1] == "/Users/two/Items"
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
