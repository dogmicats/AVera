"""The management page needs names and times, never stored credentials."""
from test_source_clues import viewer
from test_subscription_inventory import api

URL = "/api/v1/auth/tokens"


def test_only_my_connection_labels_are_listed_and_revocable(api):
    c, ctx = api
    other = viewer(c)
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO scoped_tokens(token_id,user_id,name,scope,token_hash,created_at) "
                         "VALUES (?,?,'阅读助手','mcp:read',?,'opening')",
                         [("one", 1, "example-one"), ("two", 2, "example-two")])
    assert c.get(URL, headers=other).status_code == 403
    assert c.get(URL).json()["items"] == [
        {"id": "one", "name": "阅读助手", "scope": "mcp:read", "created_at": "opening", "last_used_at": ""}]
    assert c.delete(URL + "/two").status_code == 404
    assert c.delete(URL + "/one").json()["revoked"]
    assert not c.get(URL).json()["items"]
    assert c.delete(URL + "/one").status_code == 404
    assert ctx.auth.owned_grants(2)[0]["id"] == "two"
