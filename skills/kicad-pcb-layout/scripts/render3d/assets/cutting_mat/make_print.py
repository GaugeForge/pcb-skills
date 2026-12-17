"""Draw the printed face of a self-healing cutting mat, and a mask of knife marks, as textures.

  python -X utf8 make_print.py [--size 450 300] [--margin 10] [--px 20] [--base 36 74 57] [--ink 150 163 124]
                               [--opacity 0.6] [--no-angles] [--no-numbers] [--label "A3  450 x 300 mm"]
                               [--marks 34] [--seed 7] [--out .] [--name cutting_mat_a3]

Needs Pillow 10.1 or newer (for its built-in scalable font; no font file is read or shipped).
Writes <name>_print.png (sRGB colour: the mat's face with its print) and <name>_wear.png (grey: knife marks,
white where the surface is cut), both at --px pixels per millimetre.

The print, the way these mats usually look (sizes in mm):
- a field inside the margin, in whole 10 mm squares: fine lines every 10 mm, heavier every 50 mm, a frame round it;
- millimetre ticks just inside the frame on all four sides, longer at 5 mm;
- centimetre numbers in the margin: along the bottom and top from the left, along the left and right from the bottom;
- angle lines from the lower left corner of the field at 15, 30, 45, 60 and 75 degrees with their labels, two arcs
  round that corner, and the two diagonals of the field;
- a small size label in the upper right margin. No maker's mark.
Colours are looks, not data: --base is the PVC, --ink the print, laid on at --opacity.
"""
import argparse
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--size', type=float, nargs=2, default=(450.0, 300.0), help='mat width and height, mm')
    ap.add_argument('--margin', type=float, default=10.0)
    ap.add_argument('--px', type=int, default=20, help='pixels per mm')
    ap.add_argument('--base', type=int, nargs=3, default=(36, 74, 57))
    ap.add_argument('--ink', type=int, nargs=3, default=(150, 163, 124))
    ap.add_argument('--opacity', type=float, default=0.6)
    ap.add_argument('--no-angles', action='store_true')
    ap.add_argument('--no-numbers', action='store_true')
    ap.add_argument('--label', default='A3  450 x 300 mm')
    ap.add_argument('--marks', type=int, default=34, help='number of knife marks in the wear mask')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--out', default='.')
    ap.add_argument('--name', default='cutting_mat_a3')
    a = ap.parse_args()

    W, H = a.size
    m, k = a.margin, a.px
    fw, fh = W - 2 * m, H - 2 * m
    if abs(fw / 10 - round(fw / 10)) > 1e-6 or abs(fh / 10 - round(fh / 10)) > 1e-6:
        raise SystemExit(f'the printed field {fw:g} x {fh:g} mm is not in whole 10 mm squares; change --size or --margin')
    size = (round(W * k), round(H * k))
    ink = Image.new('L', size, 0)                  # the print as coverage, composited onto the base at the end
    d = ImageDraw.Draw(ink)

    def P(x, y):
        """mm (origin lower left of the mat, y up) -> pixels."""
        return x * k, (H - y) * k

    def line(x0, y0, x1, y1, w):
        d.line([P(x0, y0), P(x1, y1)], fill=255, width=max(1, round(w * k)))

    def text(s, x, y, h, anchor='mm'):
        d.text(P(x, y), s, fill=255, font=ImageFont.load_default(size=h * k), anchor=anchor)

    x0, y0, x1, y1 = m, m, W - m, H - m
    for i in range(round(fw / 10) + 1):            # grid
        x = x0 + 10 * i
        line(x, y0, x, y1, 0.45 if i % 5 == 0 else 0.2)
    for j in range(round(fh / 10) + 1):
        y = y0 + 10 * j
        line(x0, y, x1, y, 0.45 if j % 5 == 0 else 0.2)
    for i in range(round(fw) + 1):                 # millimetre ticks inside the frame, bottom and top
        if i % 10:
            t = 2.6 if i % 5 == 0 else 1.5
            line(x0 + i, y0, x0 + i, y0 + t, 0.12)
            line(x0 + i, y1, x0 + i, y1 - t, 0.12)
    for j in range(round(fh) + 1):                 # left and right
        if j % 10:
            t = 2.6 if j % 5 == 0 else 1.5
            line(x0, y0 + j, x0 + t, y0 + j, 0.12)
            line(x1, y0 + j, x1 - t, y0 + j, 0.12)
    d.rectangle([P(x0, y1), P(x1, y0)], outline=255, width=round(0.8 * k))     # frame
    if not a.no_numbers:
        for i in range(round(fw / 10) + 1):
            text(str(i), x0 + 10 * i, m / 2, 3.2)
            text(str(i), x0 + 10 * i, H - m / 2, 3.2)
        for j in range(round(fh / 10) + 1):
            text(str(j), m / 2, y0 + 10 * j, 3.2)
            text(str(j), W - m / 2, y0 + 10 * j, 3.2)
    if not a.no_angles:
        for deg in (15, 30, 45, 60, 75):
            t = math.radians(deg)
            r = min(fw / math.cos(t), fh / math.sin(t))                        # to the frame
            line(x0, y0, x0 + r * math.cos(t), y0 + r * math.sin(t), 0.3)
            rl = min(r - 14, 212)                                              # label on a clear patch beside the line
            text(f'{deg}\N{DEGREE SIGN}', x0 + rl * math.cos(t) - 4.5 * math.sin(t), y0 + rl * math.sin(t) + 4.5 * math.cos(t), 4.0)
        for r in (100, 200):
            box = [P(x0 - r, y0 + r), P(x0 + r, y0 - r)]
            d.arc(box, start=270, end=360, fill=255, width=round(0.3 * k))     # the quarter inside the field
        line(x0, y0, x1, y1, 0.25)
        line(x0, y1, x1, y0, 0.25)
    if a.label:
        text(a.label, x1 - 2, H - m / 2, 2.6, anchor='rm')

    base = Image.new('RGB', size, tuple(a.base))
    face = Image.composite(Image.new('RGB', size, tuple(a.ink)), base, ink.point(lambda v: round(v * a.opacity)))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    face.save(out / f'{a.name}_print.png', optimize=True)

    rnd = random.Random(a.seed)                    # knife marks: straight, thin, mostly along the grid directions
    wear = Image.new('L', (size[0] // 2, size[1] // 2), 0)
    wd = ImageDraw.Draw(wear)
    kk = k / 2
    for _ in range(a.marks):
        cx, cy = rnd.uniform(m, W - m), rnd.uniform(m, H - m)
        length = rnd.uniform(18, 130)
        ang = math.radians(rnd.choice((0, 0, 90, 90, rnd.uniform(0, 180))) + rnd.uniform(-4, 4))
        dx, dy = math.cos(ang) * length / 2, math.sin(ang) * length / 2
        wd.line([((cx - dx) * kk, (H - cy + dy) * kk), ((cx + dx) * kk, (H - cy - dy) * kk)],
                fill=rnd.randint(90, 255), width=rnd.choice((1, 1, 1, 2)))
    wear.save(out / f'{a.name}_wear.png', optimize=True)
    print(f'wrote {a.name}_print.png {size[0]} x {size[1]} and {a.name}_wear.png {wear.size[0]} x {wear.size[1]} in {out.resolve()}')


if __name__ == '__main__':
    main()
