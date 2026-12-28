"""Exercise plugin-specific aliases through a registered source, without network access."""
import json

from test_subscription_inventory import api


def test_public_image_aliases_respect_native_values_and_types(api):
    client, ctx = api
    plugin = "qa_public_stills"
    path = ctx.settings.plugins_dir / plugin
    path.mkdir(parents=True)
    manifest = dict(id=plugin, name="Test stills", slot="scrapers", entry="plugin.py", default_enabled=False)
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    image = "https://press.invalid/test.webp"
    alt = "https://press.invalid/other.webp"
    records = {
        "ONE": dict(cover_url=alt, stills=[alt], poster_url=image, extrafanart=[image]),
        "TWO": dict(cover_url=alt, stills=["file:///private", None, 2, alt, alt], poster_url="", extrafanart=[]),
        "THREE": dict(cover_url=["local"], stills=alt),
    }
    code = f"def setup(host):\n    host.register_scraper_source({plugin!r}, {records!r}.get)\n"
    (path / "plugin.py").write_text(code, encoding="utf8")
    assert client.post("/api/v1/plugins/reload").is_success
    assert client.put("/api/v1/plugins/" + plugin, json={"enabled": True}).is_success
    source = ctx.scraper._adapters[plugin]
    for key, expected in (("ONE", image), ("TWO", alt), ("THREE", "")):
        result = source.fetch(key)
        assert result.poster_url == expected
        assert result.extrafanart == ([expected] if expected else [])
    assert source.fetch("EMPTY") is None
    assert client.put("/api/v1/plugins/" + plugin, json={"enabled": False}).is_success
    assert plugin not in ctx.scraper._adapters
