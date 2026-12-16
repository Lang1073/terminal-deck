# -*- coding: utf-8 -*-
"""Generate the TerminalDeck config app icon: black tile + flat green iPhone-4 line art.

Flat phosphor-green strokes on a dark rounded tile, no glow / no text, matching the
terminal radio icon style.
"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024
BG = (4, 11, 7, 255)
RIM = (26, 44, 34, 255)
GREEN = (86, 255, 138, 255)
MID = (46, 168, 92, 255)


def main():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # dark rounded tile with a subtle rim, like the terminal radio icon
    d.rounded_rectangle([10, 10, S - 10, S - 10], radius=190, fill=BG, outline=RIM, width=10)

    # iPhone 4 line art: every stroke has the same width/colour
    pen = 22
    left, top, right, bottom = 316, 116, 708, 908
    d.rounded_rectangle([left, top, right, bottom], radius=48, outline=GREEN, width=pen)
    # screen inset
    d.rounded_rectangle([left + 42, top + 98, right - 42, bottom - 128], radius=8,
                        outline=GREEN, width=pen)
    # earpiece speaker slit
    d.rounded_rectangle([S // 2 - 44, top + 50, S // 2 + 44, top + 50 + pen],
                        radius=8, fill=GREEN)
    # front camera dot
    d.ellipse([left + 76, top + 48, left + 76 + pen, top + 48 + pen], fill=GREEN)
    # round home button (ring only; same stroke width)
    hcx, hcy, hr = S // 2, bottom - 66, 40
    d.ellipse([hcx - hr, hcy - hr, hcx + hr, hcy + hr], outline=GREEN, width=pen)

    out = img.resize((256, 256), Image.LANCZOS)
    out.save(os.path.join(HERE, "app.ico"), format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    out.save(os.path.join(HERE, "icon_preview.png"))
    print("saved app.ico + icon_preview.png")


if __name__ == "__main__":
    main()
