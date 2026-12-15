"""Private chart repairs only affect the selected account's selected row."""
import json

from test_subscription_inventory import api
from test_source_clues import viewer
from test_short_dramas import BASE, feed, send
from server.ingest import short_dramas as drama

FIRST = "https://alpha.example/list"
SECOND = "https://bravo.example/list"
REPLACEMENT = "https://new.example/show"


def test_retry_one_source_only_replace_and_undo(api, monkeypatch):
    c, ctx = api
    seen = []
    failed = set()

    def read(router, url, **kwargs):
        if url == REPLACEMENT:
            assert not kwargs["follow_redirects"]
        seen.append(url)
        if url in failed:
            raise OSError(url)
        nr = {FIRST: 1, SECOND: 2, REPLACEMENT: 3}[url]
        return 200, {}, json.dumps([{"title": f"窗外 第{nr}集", "uri": f"https://play.example/{nr}"}]).encode()

    monkeypatch.setattr(drama, "public_fetch", read)
    state = feed(c, "榜单", FIRST + "\n" + SECOND)
    assert state["feed_tools"] and len(state["feeds"]) == 2
    key = state["items"][0]["key"]
    send(c, "follow", key=key, enabled=True)
    source = state["feeds"][0]["id"]
    seen.clear()
    other = viewer(c)
    send(c, "feed", id=source, action="preview", address=REPLACEMENT, expected=403, headers=other)
    send(c, "feed", id=source, action="preview", address="https://localhost/test", expected=409)
    assert seen == []
    failed.add(FIRST)
    before = send(c, "feed", id=source, action="retry")
    assert seen == [FIRST] and before["feeds"][0]["warning"]
    assert not before["feeds"][1]["warning"]
    assert before["items"][0]["following"] and before["items"][0]["episode_count"] == 2
    failed.add(REPLACEMENT)
    send(c, "feed", id=source, action="preview", address=REPLACEMENT, expected=409)
    failed.clear()
    send(c, "feed", id=source, action="preview", address=SECOND, expected=409)
    candidate = send(c, "feed", id=source, action="preview", address=REPLACEMENT)
    details = candidate["feed_preview"]
    assert details["overlap"] == 1 and candidate["feeds"] == before["feeds"]
    assert FIRST not in json.dumps(candidate)
    seen.clear()
    updated = send(c, "feed", id=source, action="replace", receipt=details["receipt"])
    assert seen == [] and updated["items"][0]["following"]
    assert [ep["number"] for ep in updated["items"][0]["episodes"]] == [2, 3]
    assert source == updated["feeds"][0]["id"] and not updated["feeds"][0]["warning"]
    send(c, "feed", id=source, action="replace", receipt=details["receipt"], expected=409)
    undo = send(c, "feed", id=source, action="undo", receipt=updated["feed_undo"]["receipt"])
    assert undo["items"] == before["items"]
    assert seen == []
    check = send(c, "feed", id=source, action="preview", address=REPLACEMENT)["feed_preview"]
    send(c, "feed", id=source, action="retry")
    send(c, "feed", id=source, action="replace", receipt=check["receipt"], expected=409)
    assert seen[-1] == FIRST and not c.get(BASE).json()["feeds"][0]["warning"]
