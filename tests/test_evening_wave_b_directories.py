import pytest

from server.downloads.directories import Directories
from test_subscription_inventory import api


@pytest.mark.parametrize("folder", ["国产", "短剧"])
@pytest.mark.parametrize("marks", [[], ["LTX"]])
def test_incompatible_default_requires_review_but_explicit_choice_is_respected(folder, marks):
    directories = Directories(None)
    snapshot = dict(destinations=[dict(key="default", label="默认", name=folder)],
                    rules=[], needs_review=False, revision="r")
    directories.snapshot = lambda *args: snapshot
    facts = dict(source="discovery", category="", purpose="first", decision="selected", marks=marks)
    choose = lambda **kwargs: directories.choose(None, 1, "p", {"name": "p"}, facts, "default", **kwargs)

    fallback = choose()
    assert fallback["folder_key"] == "default"
    assert fallback["category_mismatch"] and fallback["needs_review"]
    assert "没有匹配" in fallback["rule"] and "默认目录" in fallback["rule"] and folder in fallback["rule"]
    selected = choose(override="default")
    assert selected["folder_key"] == "default" and selected["rule"] == "仅本次指定"
    assert not selected["category_mismatch"] and not selected["needs_review"]

    snapshot["rules"] = [dict(key="default", source="discovery", purpose="", decision="", marks=[])]
    matched = choose()
    assert matched["rule"] == "目录规则 1" and not matched["needs_review"]


def test_discovery_preview_uses_work_category_and_allows_one_task_override(api):
    from test_download_center import BASE, LEFT, attach, connect
    from test_download_intents import extra, planned, resource
    from test_download_selection import sent

    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    creator_slot = extra(client, ctx)
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_destinations SET name='国产' WHERE user_id=1 AND destination_key=?", (creator_slot,))
        c.execute("UPDATE download_places SET label='国产' WHERE user_id=1 AND destination_key=?", (creator_slot,))
        c.execute("UPDATE download_destinations SET name='短剧' WHERE user_id=1 AND destination_key='default'")
    saved = client.post(BASE + "/links/save", json={"selected_uri": resource(), "origin": "discovery"})
    assert saved.is_success, saved.text
    draft = dict(link_id=saved.json()["id"], provider=LEFT)
    preview = planned(client, draft)
    assert preview["folder_key"] == "default" and preview["folder"] == "短剧"
    assert preview["category_mismatch"] and preview["needs_review"] and preview["can_choose_folder"]
    assert "默认目录" in preview["rule"] and "没有匹配" in preview["rule"]
    selected = planned(client, dict(draft, folder_key=creator_slot))
    assert selected["folder_key"] == creator_slot and selected["rule"] == "仅本次指定"
    assert not selected["category_mismatch"] and not selected["needs_review"]
    selected_default = planned(client, dict(draft, folder_key="default"))
    assert selected_default["can_confirm"] and not selected_default["needs_review"]
    accepted = client.post(BASE + "/selections", json={**draft, "folder_key": "default",
                                                         "plan_revision": selected_default["revision"]})
    assert accepted.is_success, accepted.text
    assert accepted.json()["task"]["intent"]["rule"] == "仅本次指定"
    assert not sent(receiver)
