# Pixel avatar (github-profile/avatar.png, 48x48 on #c97b4a) -> logo.svg: an LED dot matrix, brighter dot = lighter pixel.
import sys
from PIL import Image
src, out = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("RGB"); W, H = im.size
BG = (0xc9, 0x7b, 0x4a)
dots = []
for y in range(H):
    for x in range(W):
        r, g, b = im.getpixel((x, y))
        if sum(abs(a - c) for a, c in zip((r, g, b), BG)) < 40: continue  # background: no dot
        lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
        level = min(3, int(lum * 6))  # lifted: the avatar is dark, so most pixels land in the bright steps  # 4 steps, like a 2-bit screen
        rad = (0.22, 0.30, 0.38, 0.46)[level]; op = (0.6, 0.8, 0.95, 1)[level]
        dots.append(f'<circle cx="{x + .5}" cy="{y + .5}" r="{rad}" opacity="{op}"/>')
svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Logo">
<defs><linearGradient id="t" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#c3cbff"/><stop offset="1" stop-color="#7cf0bd"/></linearGradient>
<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".9"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
<mask id="m"><g fill="#fff">{"".join(dots)}</g></mask></defs>
<rect width="{W}" height="{H}" fill="url(#t)" mask="url(#m)"/>
<rect class="scan" width="{W}" height="6" fill="url(#s)" mask="url(#m)"><animate attributeName="y" values="-6;{H};{H}" keyTimes="0;.45;1" dur="5s" repeatCount="indefinite"/></rect>
</svg>'''
open(out, "w").write(svg)
