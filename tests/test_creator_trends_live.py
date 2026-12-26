from server.domains.creator_trends_live import (
    _clean_candidate_name, _creator_dedup_tokens, _extract_creator_from_release,
    _normalize_platform,
)


def test_structured_platform_credit_and_noise():
    name, aliases, kind, platform = _extract_creator_from_release(
        "[Fantia] [あんころ (あんちゃん)]", "cn_selfie", "Fantia"
    )
    assert (name, aliases, kind, platform) == ("あんころ", ["あんちゃん"], "cn_selfie", "Fantia")
    assert _normalize_platform("fansly") == "Fansly"
    for word in ("fantia", "SWAG开票大秀", "中文字幕", "SWAG开票"):
        assert not _clean_candidate_name(word)


def test_dedup_handles_and_bilingual_names():
    one = _creator_dedup_tokens("yuumeilyn虞梅")
    assert one & _creator_dedup_tokens("yuumeilyn 虞梅")
    assert one & _creator_dedup_tokens("yuumeilyn")
    assert _creator_dedup_tokens("小丁_lilim_azra") & _creator_dedup_tokens("lilim_azra")
    assert not (_creator_dedup_tokens("onlyfans") & _creator_dedup_tokens("onlyfans someone"))


def test_contact_sheet_crop_and_plain_image():
    from PIL import Image, ImageDraw
    from server.domains.creator_visuals import _is_or_crop_contact_sheet

    plain = Image.new("RGB", (1000, 800), "black")
    assert not _is_or_crop_contact_sheet(plain)[0]
    image = Image.new("RGB", (1000, 800), "white")
    draw = ImageDraw.Draw(image)
    for y in range(4):
        for x in range(4):
            draw.rectangle((x * 250 + 6, y * 200 + 6, (x + 1) * 250 - 7, (y + 1) * 200 - 7),
                           fill=(40 + x * 35, 50 + y * 35, 100))
    found, cropped = _is_or_crop_contact_sheet(image)
    assert found and cropped.width >= 360 and cropped.height < image.height
