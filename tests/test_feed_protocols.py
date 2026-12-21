"""Protocol is a transport choice. It is not a quality or authenticity signal."""
from urllib.parse import quote

import pytest

from server.ingest.sniffer import _feed_resources, parse_resource_links
from server.ingest.work_cards import _links
from test_subscription_inventory import api


KEY = "UNIT-841"
BYTES = 586793136


def versions(leaf):
    return [
        "magnet:?xt=urn:btih:"+"a"*40+"&dn="+quote(leaf)+"&xl="+str(BYTES),
        f"ed2k://|file|{quote(leaf)}|{BYTES}|"+"c"*32+"|/",
    ]


@pytest.mark.parametrize("suffix", ["", "_restored_C", " 中字 破解 1080P"])
@pytest.mark.parametrize("reverse", [True, False])
def test_equal_content_uses_source_order(suffix, reverse):
    pair = versions(KEY+suffix+".mp4")
    if reverse:
        pair.reverse()
    text = "\n".join(pair)
    for items in (parse_resource_links(text, KEY), _links(KEY, [{"links": pair}], [], [])):
        assert [r["uri"] for r in items] == pair
        assert items[0]["quality_score"] == items[1]["quality_score"]
    xml = "<rss><channel><item><description><![CDATA[" + text + "]]></description></item></channel></rss>"
    assert [x["uri"] for x in _feed_resources(xml)] == pair


def test_rank_old_results_before_limit_without_changing_received_links(api):
    _, ctx = api
    pair = versions(KEY+".mp4")
    ctx.sniffer.ingest_links_for_item(KEY, pair, user_id=1)
    with ctx.db.user_db() as c:
        c.execute("UPDATE sniff_scoped SET quality_score=9999 WHERE protocol='ed2k'")
    preferred, = ctx.sniffer.list_resources(KEY, limit=1)
    assert preferred["uri"] == pair[0]
    items = ctx.sniffer.list_resources(KEY)
    assert items[0]["score"] == items[1]["score"] and len(items) == 2
    assert not ctx.sniffer.list_resources(KEY, user_id=2)
    with ctx.db.user_db() as c:
        assert c.execute("SELECT quality_score FROM sniff_scoped WHERE protocol='ed2k'").fetchone()[0] == 9999
    for bad in ["OTHER-882.mp4", KEY+".exe"]:
        assert not parse_resource_links("\n".join(versions(bad)), KEY)
