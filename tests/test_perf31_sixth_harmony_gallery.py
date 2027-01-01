"""Real local API contract for the native discovery and gallery preview request shapes."""
from io import BytesIO

from PIL import Image

from test_gallery_explorer import api, cards, get, sample


def test_discover_uses_card_search_term_and_private_thumbnail_needs_revalidated_credentials(api):
    client, ctx = api
    for i in range(4):
        sample(ctx, f"DEMO-{i:03}", ["hotel"], [["glasses", "suit"]], i=i)

    client.cookies.clear()
    page = get(client, "outfit", limit=12)
    assert all("photos" not in entry and "term" not in entry for entry in page["terms"])
    card = next(c for c in cards(page) if c["query"]["groups"] == [["glasses"]])
    assert card["id"] != "glasses"
    url = card["photos"][0]["url"] + "&w=480"
    assert "token" not in url and "sig=" not in url

    # Isolate network credentials from any WebView cookie jar.
    response = client.get(url)
    assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    assert Image.open(BytesIO(response.content)).width == 480
    assert response.headers["cache-control"] == "private, no-cache"
    client.headers.pop("authorization")
    client.cookies.clear()
    assert client.get(url, headers={"If-None-Match": response.headers["etag"]}).status_code == 401
