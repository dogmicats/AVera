"""Delivery to an independent receiver. Only loopback, synthetic files and local receipts."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from test_source_clues import BATCH, HINT, KEY, keep, viewer
from test_subscription_inventory import api, _item

PLUGIN = "/api/v1/plugins/download_bridge"
SEND = "download_bridge:send_115"
SECOND = "magnet:?xt=urn:btih:" + "a" * 40


@pytest.fixture
def receiver():
    requests = []
    results = []

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            result = results.pop(0)
            self.send_response(200 if result != "redirect" else 307)
            self.send_header("Content-Type", "application/json")
            if result == "redirect":
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Local) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/accept", requests, results
        finally:
            server.shutdown()
            thread.join()


def activate(c, url):
    assert c.post("/api/v1/plugins/reload").is_success
    def actions():
        return [v["id"] for v in c.get("/api/v1/plugins").json()["summary"]["actions"]
                if v["plugin_id"] == "download_bridge" and v["delivery"]]
    assert actions() == []
    assert c.put(PLUGIN, json={"enabled": True, "config": {"to_115": url}}).is_success
    assert actions() == ["send_115"]
    tools = c.get("/api/v1/pool/tools")
    assert url not in tools.text
    assert [(t["plugin_id"], t["id"], t["single_link"]) for t in tools.json()["items"]] == [
        ("download_bridge", "send_115", True)]
    keep(c)
    item = _item(c, KEY)
    return {"item_ids": [item["id"]], "decision": "want", "trigger_action": SEND, "selected_uri": HINT}


def test_only_selected_resource_handed_off_and_receipt_not_a_movie(api, receiver):
    c, ctx = api
    url, requests, results = receiver
    other = viewer(c)
    body = activate(c, url)
    assert c.post(BATCH, json=body, headers=other).status_code == 403
    assert url not in c.get("/api/v1/plugins", headers=other).text
    assert not c.get("/api/v1/pool/tools", headers=other).json()["items"]
    assert c.post(BATCH, json=dict(body, selected_uri="")).status_code == 400
    assert c.post(BATCH, json=dict(body, selected_uri=SECOND)).json()["failed"] == 1
    assert c.post(PLUGIN + "/actions/send_115", json={"payload": {"links": [HINT]}}).status_code == 400
    assert not requests
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO sniff_scoped(canonical_key,uri,created_at) VALUES (?,?,'now')", (KEY, SECOND))
    results.extend([{"accepted": False}, {"accepted": True}])
    body["selected_uri"] = SECOND
    assert c.post(BATCH, json=body).json()["delivery_failed"] == 1
    assert _item(c, KEY)["delivery"]["can_retry"]
    retry = f"/api/v1/pool/items/{body['item_ids'][0]}/retry-delivery"
    assert c.post(retry).json()["state"] == "sent"
    assert c.post(retry).status_code == 409
    assert c.post(BATCH, json=body).is_success
    assert len(requests) == 2 and requests[0] == requests[1]
    path, receipt = requests[0]
    assert path == "/accept"
    assert receipt["uri"] == SECOND and receipt["target"] == "115"
    assert set(receipt) == {"schema", "canonical_key", "target", "request_id", "uri"}
    assert receipt["schema"] == "avera.download.v1" and receipt["canonical_key"] == KEY
    assert _item(c, KEY)["state"] == "wanted"
    assert _item(c, KEY)["delivery"]["state"] == "sent"


@pytest.mark.parametrize("reply", [{"ok": True}, {"accepted": True, "request_id": "another"}, "redirect"])
def test_lost_or_irrelevant_reply_never_follows_or_repeats(api, receiver, reply):
    c, _ = api
    url, requests, results = receiver
    results.append(reply)
    body = activate(c, url)
    for _ in range(2):
        assert c.post(BATCH, json=body).json()["delivery_unknown"] == 1
    assert len(requests) == 1
    assert _item(c, KEY)["delivery"]["state"] == "unknown"


def test_no_replay_to_replaced_resource_or_unconfigured_plugin(api, receiver):
    c, ctx = api
    url, requests, results = receiver
    body = activate(c, url)
    results.append({"accepted": False})
    assert c.post(BATCH, json=body).json()["delivery_failed"] == 1
    retry = f"/api/v1/pool/items/{body['item_ids'][0]}/retry-delivery"
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subscription_pool_items SET meta_json=json_patch(meta_json,?) WHERE canonical_key=?",
                     (json.dumps({"links": [SECOND]}), KEY))
        conn.execute("DELETE FROM sniff_scoped")
    assert c.post(retry).status_code == 409
    assert len(requests) == 1
    for bad in ["https://example.invalid/receiver?x=1", "file:///tmp/test", "https://name@example.invalid/"]:
        assert c.put(PLUGIN, json={"config": {"to_115": bad}}).status_code == 422
    assert c.put(PLUGIN, json={"enabled": False}).is_success
    assert c.post(BATCH, json=body).status_code == 409
