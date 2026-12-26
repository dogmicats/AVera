import json

from server.downloads.editions import source_marks
from server.providers.base import source_edition_marks
from test_subscription_inventory import _catalog, _source, api


def test_upgrade_subtitle_uses_same_source_evidence(api):
    _, ctx = api
    for n, (tags, zh, expected) in enumerate([
        ([], True, True), (["中字"], False, False), (["中字"], True, True),
        ([], False, False), (["CHT"], None, True), (["CHS"], None, True),
        (["SUB"], None, True), (["EN"], None, False), (["JA"], None, False),
        ([], None, False), (["SUB"], False, False),
    ]):
        key = f"DEMO-{100+n}"
        src = _source(ctx, _catalog(ctx, key), key, tags=tags, sub=True)
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET media_info_json=? WHERE id=?", (json.dumps({"zh_subtitle": zh}), src))
            row = db.execute("SELECT * FROM catalog_sources WHERE id=?", (src,)).fetchone()
        assert ("中字" in source_marks(row)) is expected
        assert ("中字" in source_edition_marks(row)) is expected
        assert ctx.downloads.upgrades.edition(1, key, "中字").present is expected
