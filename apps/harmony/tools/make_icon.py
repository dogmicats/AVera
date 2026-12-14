"""生成 Amane 应用图标（分层图标 background/foreground + 启动图标）。

用法：python make_icon.py <输出目录>...
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SIZE = 1024
BG_TOP = (44, 27, 96)
BG_BOTTOM = (10, 10, 18)
ACCENT = (124, 92, 255)
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
]


def load_font(px):
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, px)
    return ImageFont.load_default()


def make_background():
    img = Image.new("RGB", (SIZE, SIZE), BG_BOTTOM)
    px = img.load()
    for y in range(SIZE):
        t = y / (SIZE - 1)
        # 缓动，让上半部分更亮
        k = t ** 0.85
        r = int(BG_TOP[0] * (1 - k) + BG_BOTTOM[0] * k)
        g = int(BG_TOP[1] * (1 - k) + BG_BOTTOM[1] * k)
        b = int(BG_TOP[2] * (1 - k) + BG_BOTTOM[2] * k)
        for x in range(SIZE):
            px[x, y] = (r, g, b)

    # 右上角柔光
    glow = Image.new("L", (SIZE, SIZE), 0)
    gd = ImageDraw.Draw(glow)
    gd.ellipse([SIZE * 0.42, -SIZE * 0.28, SIZE * 1.22, SIZE * 0.52], fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(SIZE // 6))
    accent_layer = Image.new("RGB", (SIZE, SIZE), ACCENT)
    img = Image.composite(accent_layer, img, glow.point(lambda v: int(v * 0.55)))
    return img


def make_foreground():
    # 先把字母画在画布上，按真实墨迹裁切，避免字体行高带来的偏差
    canvas = Image.new("RGBA", (1400, 1400), (0, 0, 0, 0))
    cd = ImageDraw.Draw(canvas)
    font = load_font(960)
    cd.text((80, 40), "A", font=font, fill=(255, 255, 255, 255))
    bbox = canvas.getbbox()
    if bbox is None:
        return canvas
    ink = canvas.crop(bbox)

    target_h = 470
    target_w = int(ink.width * target_h / ink.height)
    ink = ink.resize((target_w, target_h), Image.LANCZOS)

    bar_h = 26
    gap = 48
    bar_w = int(target_w * 0.94)
    total_h = target_h + gap + bar_h
    top = (SIZE - total_h) / 2

    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    img.paste(ink, (int((SIZE - target_w) / 2), int(top)), ink)

    d = ImageDraw.Draw(img)
    bx = (SIZE - bar_w) / 2
    by = top + target_h + gap
    d.rounded_rectangle([bx, by, bx + bar_w, by + bar_h], radius=bar_h / 2, fill=ACCENT + (255,))
    return img


def main():
    dirs = sys.argv[1:]
    if not dirs:
        print("usage: make_icon.py <out_dir> [...]")
        return 1

    bg = make_background()
    fg = make_foreground()
    start = Image.alpha_composite(bg.convert("RGBA"), fg)

    for out in dirs:
        os.makedirs(out, exist_ok=True)
        bg.save(os.path.join(out, "background.png"))
        fg.save(os.path.join(out, "foreground.png"))
        start.save(os.path.join(out, "startIcon.png"))
        print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
