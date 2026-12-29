"""Generate the BedControl app icon (AMOLED black / graphite / white / amber)."""
from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

AMBER = (242, 169, 59, 255)
AMBER_LIGHT = (255, 200, 96, 255)
WHITE = (246, 246, 244, 255)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def make_master(size: int = 1024) -> Image.Image:
    s = size
    # Graphite-on-black diagonal gradient
    grad = Image.new("RGB", (s, s))
    px = grad.load()
    c1, c2 = (24, 26, 30), (5, 6, 7)
    for y in range(s):
        for x in range(s):
            t = max(0.0, min(1.0, (x * 0.45 + y * 0.75) / (s * 1.05)))
            c = lerp(c1, c2, t)
            px[x, y] = c
    canvas = grad.convert("RGBA")

    # Soft amber glow behind the monitor
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((s * 0.16, s * 0.18, s * 0.84, s * 0.74), fill=(242, 169, 59, 46))
    glow = glow.filter(ImageFilter.GaussianBlur(s * 0.11))
    canvas = Image.alpha_composite(canvas, glow)

    draw = ImageDraw.Draw(canvas)

    # Amber rounded border
    inset = int(s * 0.055)
    draw.rounded_rectangle((inset, inset, s - inset, s - inset), radius=int(s * 0.19), outline=AMBER, width=int(s * 0.030))

    # Monitor body (white)
    mx0, my0, mx1, my1 = int(s * 0.215), int(s * 0.27), int(s * 0.785), int(s * 0.645)
    draw.rounded_rectangle((mx0, my0, mx1, my1), radius=int(s * 0.052), outline=WHITE, width=int(s * 0.048))
    # Stand
    draw.rounded_rectangle((int(s * 0.445), int(s * 0.645), int(s * 0.555), int(s * 0.755)), radius=int(s * 0.012), fill=WHITE)
    draw.rounded_rectangle((int(s * 0.33), int(s * 0.75), int(s * 0.67), int(s * 0.795)), radius=int(s * 0.022), fill=WHITE)

    # Cursor arrow (amber)
    ax, ay = int(s * 0.40), int(s * 0.35)
    arrow = [
        (ax, ay),
        (ax + int(s * 0.215), ay + int(s * 0.095)),
        (ax + int(s * 0.125), ay + int(s * 0.135)),
        (ax + int(s * 0.175), ay + int(s * 0.245)),
        (ax + int(s * 0.135), ay + int(s * 0.265)),
        (ax + int(s * 0.085), ay + int(s * 0.155)),
        (ax + int(s * 0.035), ay + int(s * 0.205)),
    ]
    draw.polygon(arrow, fill=AMBER)

    # Signal waves (amber) top-right
    dx, dy = int(s * 0.745), int(s * 0.22)
    draw.ellipse((dx - int(s * 0.022), dy - int(s * 0.022), dx + int(s * 0.022), dy + int(s * 0.022)), fill=AMBER_LIGHT)
    for rr, wd in ((int(s * 0.070), 0.024), (int(s * 0.125), 0.024)):
        draw.arc((dx - rr, dy - rr, dx + rr, dy + rr), start=270, end=360, fill=AMBER_LIGHT, width=int(s * wd))

    # Rounded-square mask
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.23), fill=255)
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(canvas, (0, 0), mask)
    return out


def main():
    master = make_master(1024)
    docs = os.path.join(ROOT, "docs")
    os.makedirs(docs, exist_ok=True)
    master.resize((512, 512), Image.LANCZOS).save(os.path.join(docs, "icon.png"))

    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    master.save(os.path.join(ROOT, "windows-client", "assets", "bedcontrol.ico"), format="ICO", sizes=[(x, x) for x in ico_sizes])
    master.save(os.path.join(ROOT, "windows-client", "assets", "icon.png"))

    densities = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for name, px in densities.items():
        p = os.path.join(ROOT, "android-client", "res", f"mipmap-{name}", "ic_launcher.png")
        master.resize((px, px), Image.LANCZOS).save(p)
    print("icons written")


if __name__ == "__main__":
    main()
