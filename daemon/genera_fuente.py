#!/usr/bin/env python3
"""Genera font8x16.h: Latin-1, 8x16, 8 bits de opacidad, desde DejaVu Sans Mono."""
import sys
from PIL import Image, ImageDraw, ImageFont

ttf = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
f = ImageFont.truetype(ttf, 13)
print("/* Generado por genera_fuente.py a partir de DejaVu Sans Mono (licencia libre). */")
print("static const unsigned char font8x16[224][128] = {")
for c in range(32, 256):
    im = Image.new("L", (8, 16), 0)
    if not 126 < c < 160:
        ImageDraw.Draw(im).text((0, 12), chr(c), font=f, fill=255, anchor="ls")
    print("{" + ",".join(map(str, im.tobytes())) + "},")
print("};")
