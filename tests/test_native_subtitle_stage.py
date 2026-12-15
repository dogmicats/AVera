"""An exempt title is never reported as a failed online search."""
from test_subscription_inventory import _catalog, api


def test_reclassified_after_import_skip_before_touching_media_or_sources(api, monkeypatch):
    _, ctx = api
    mid = _catalog(ctx, "TEST-140")

    def never(*args, **kwargs):
        raise AssertionError("No subtitle discovery, download or media probe for an exempt item")

    pipeline = ctx.ingest_pipeline
    for name in ("auto_match_one", "discover_subtitles", "list_item_subtitles"):
        monkeypatch.setattr(pipeline.subtitles, name, never)
    for kind in ("cn_selfie", "cn_studio", "cn", "clip", "comic_3d"):
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE catalog_items SET content_type=? WHERE id=?", (kind, mid))
        result = pipeline._run_stage3({"canonical_key": "TEST-140", "content_type": "jav"}, {})
        assert result["skipped"] and result["reason"] == "native_cn" and "无需" in result["note"]
        assert "error" not in result and "matched" not in result
