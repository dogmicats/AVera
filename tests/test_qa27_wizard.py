"""Exercise both names of the migration wizard flags on synthetic remotes."""
import json

import httpx
import pytest

from test_subscription_inventory import api


@pytest.mark.parametrize("provider", ["emby", "jellyfin"])
def test_old_wizard_binding_does_not_widen_import(api, provider):
    client, ctx = api
    remote = dict(Name="Casey", Id="owner", ServerId="box")
    parents = []

    def send(req):
        assert req.url.host == "wizard.invalid"
        if req.url.path == "/Users":
            return httpx.Response(200, json=[remote])
        if req.url.path == "/Users/owner/Views":
            return httpx.Response(200, json={"Items": [{"Id": "picked"}, {"Id": "other"}]})
        assert req.url.path == "/Users/owner/Items"
        if req.url.params.get("Limit") == "0":
            return httpx.Response(200, json={"TotalRecordCount": 2})
        parents.append(req.url.params.get("ParentId"))
        batch = [dict(Id="one", Name="Holiday", Path="/sample/Holiday.mp4"),
                 dict(Id="two", Name="AAA-904", Path="/sample/AAA-904.mp4")]
        return httpx.Response(200, json={"TotalRecordCount": 2, "Items": batch})

    ctx.emby_provider._transport = httpx.MockTransport(send)
    root = "http://wizard.invalid"
    url = "/api/v1/libraries"
    old = {"username": "Casey", "api_key": "mock", "base_url": root, "memory_only": True,
           "jav_only": True, "included_view_ids": ["picked"]}
    payload = dict(library_key="wizard", name="From wizard", provider=provider, read_only=True,
                   root_path=root, config=old)
    # A pre-upgrade submission cannot silently bind the first matching name.
    assert client.post(url, json=payload).status_code == 409
    with ctx.db.catalog_db() as db:
        assert not db.execute("SELECT 1 FROM libraries WHERE library_key='wizard'").fetchone()
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                   "VALUES('wizard','From wizard',?,?,?,'then','then')", (provider, root, json.dumps(old)))
    scan = url + "/wizard/scan"
    assert client.post(scan).status_code == 409 and not parents
    res = client.post(url + "/emby/preview-views",
                      json={"base_url": root, "library_key": "wizard", "api_key": "", "username": "Casey"}).json()
    pair = {"username": res["selected_user"], "remote_user_id": res["selected_user_id"],
            "remote_server_id": res["selected_server_id"]}
    selected = dict(pair, selected_view_ids=["other"], view_selection_explicit=True)
    assert client.put(url + "/wizard", json={"config": selected}).is_success

    def check(library, view):
        result = client.post(url + "/" + library + "/scan").json()
        print(provider, library, result.get("sync_mode"), result.get("filtered_non_jav"), parents)
        assert parents == [view]
        parents.clear()
        assert result["sync_mode"] == "memory_only" and result["filtered_non_jav"] == 1
        assert result["unmatched_memory_only"] == 1 and result["items_synced"] == 0
        with ctx.db.catalog_db() as db:
            assert db.execute("SELECT count(*) FROM catalog_sources").fetchone()[0] == 0

    check("wizard", "other")
    modern = dict(selected, base_url=root, api_key="mock", sync_mode="memory_only", only_jav_pattern=True)
    assert client.post(url, json=dict(payload, library_key="modern", config=modern)).is_success
    check("modern", "other")
    # A mixed-version request with a verified identity still respects its original scope.
    assert client.post(url, json=dict(payload, library_key="bridge", config=dict(old, **pair))).is_success
    check("bridge", "picked")
    cleared = dict(old, **pair, included_view_ids=[], view_selection_explicit=True)
    assert client.post(url, json=dict(payload, library_key="cleared", config=cleared)).status_code == 422
