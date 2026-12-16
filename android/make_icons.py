# -*- coding: utf-8 -*-
"""Generate launcher icons for 终端面板 (terminal style: black bg, phosphor green)."""
import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = os.path.dirname(os.path.abspath(__file__))
BG = (4, 11, 7, 255)
GREEN = (86, 255, 138, 255)
BRIGHT = (176, 255, 200, 255)
MID = (46, 168, 92, 255)
DIM = (22, 72, 42, 255)

SIZES = {"mipmap-mdpi": 48, "mipmap-hdpi": 72, "mipmap-xhdpi": 96, "mipmap-xxhdpi": 144}
S = 512  # master size


def master():
    img = Image.new("RGBA", (S, S), BG)
    d = ImageDraw.Draw(img)
    # terminal window frame
    m = 46
    d.rounded_rectangle([m, m + 24, S - m, S - m], radius=46, outline=GREEN, width=16)
    # top title bar
    d.line([m, m + 120, S - m, m + 120], fill=GREEN, width=12)
    for i, cx in enumerate((m + 54, m + 104, m + 154)):
        r = 15
        d.ellipse([cx - r, m + 58 - r, cx + r, m + 58 + r], fill=(GREEN if i == 0 else MID))
    # prompt  >_
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\consolab.ttf", 240)
    except Exception:
        f = ImageFont.load_default()
    d.text((m + 62, m + 160), ">", font=f, fill=BRIGHT)
    d.rectangle([m + 236, m + 344, m + 386, m + 380], fill=GREEN)
    # scanlines overlay
    px = img.load()
    for y in range(0, S, 8):
        for x in range(S):
            r, g, b, a = px[x, y]
            px[x, y] = (int(r * 0.72), int(g * 0.72), int(b * 0.72), a)
    return img


def main():
    m = master()
    for folder, size in SIZES.items():
        out_dir = os.path.join(ROOT, "res", folder)
        os.makedirs(out_dir, exist_ok=True)
        im = m.resize((size, size), Image.LANCZOS)
        out = os.path.join(out_dir, "ic_launcher.png")
        im.save(out)
        print("saved", out, im.size)


if __name__ == "__main__":
    main()
