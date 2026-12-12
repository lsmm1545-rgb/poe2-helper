"""Turns a screenshot of the in-game map into a clean picture: only the map's outline, icons and labels
on a plain dark background, cropped to the map, with the important icons redrawn large.
Pure image work on a file the user saved themselves."""
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

BG = (11, 16, 13)
ORANGE, BLUE, GOLD = (255, 122, 40), (70, 170, 255), (255, 214, 90)


def _parts(mask, reach=1):
    """Groups of marked pixels that lie within `reach` pixels of each other: [(pixel count, x0, y0, x1, y1, ys, xs)]."""
    ys, xs = np.nonzero(mask)
    left = set(zip(ys.tolist(), xs.tolist()))
    near = [(dy, dx) for dy in range(-reach, reach + 1) for dx in range(-reach, reach + 1) if dy or dx]
    out = []
    while left:
        todo = [left.pop()]
        got = []
        while todo:
            y, x = todo.pop()
            got.append((y, x))
            for dy, dx in near:
                p = (y + dy, x + dx)
                if p in left:
                    left.remove(p)
                    todo.append(p)
        gy = np.fromiter((p[0] for p in got), int, len(got))
        gx = np.fromiter((p[1] for p in got), int, len(got))
        out.append((len(got), gx.min(), gy.min(), gx.max(), gy.max(), gy, gx))
    return out


def _bars(col, min_len=30):
    """Boxes around long flat runs of bar-coloured pixels (the life / mana bar over the character)."""
    boxes = []
    for y in np.nonzero(col.sum(1) >= min_len)[0]:
        row = np.concatenate(([0], col[y].astype(np.int8), [0]))
        d = np.diff(row)
        for s, e in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]):
            if e - s >= min_len:
                boxes.append((s, y, e, y))
    return boxes


def _skull(d, x, y, q):
    """A small skull, about 2q wide: red backing so it stands out, bone-white head and jaw, dark eyes and nose."""
    bone, dark, red = (240, 236, 220), (20, 14, 14), (200, 40, 40)
    d.ellipse((x - q * 1.25, y - q * 1.3, x + q * 1.25, y + q * 1.3), fill=red)
    d.ellipse((x - q, y - q * 1.05, x + q, y + q * 0.55), fill=bone)                       # head
    d.rectangle((x - q * 0.55, y + q * 0.2, x + q * 0.55, y + q * 0.95), fill=bone)        # jaw
    e = q * 0.3
    for sx in (-1, 1):
        cx = x + sx * q * 0.42
        d.ellipse((cx - e, y - q * 0.4, cx + e, y - q * 0.4 + 2 * e), fill=dark)           # eyes
    d.polygon(((x, y + q * 0.12), (x - q * 0.14, y + q * 0.42), (x + q * 0.14, y + q * 0.42)), fill=dark)   # nose
    w = max(1, round(q * 0.1))
    for t in (-0.27, 0, 0.27):                                                           # teeth
        d.line((x + q * t, y + q * 0.6, x + q * t, y + q * 0.95), fill=dark, width=w)


def clean(raw, width=None):
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    a = np.asarray(im).astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    lo, hi = a.min(2), a.max(2)
    orange = (r >= 170) & (b <= 90) & (r - g >= 60)
    blue = (b >= 170) & (b - r >= 70)
    gold = (r >= 170) & (r - b >= 50) & (g >= 130) & (r - g < 50)
    violet = (lo >= 105) & (b - r >= 14) & (b - r < 70) & (b - g >= 8)        # the map's outline
    white = lo >= 150                                                       # label text
    H, W = lo.shape

    # not a capture of the open map (no thin outline to be found): leave the picture alone
    vim = Image.fromarray((violet * 255).astype(np.uint8))
    total = int(violet.sum())
    solid = vim.filter(ImageFilter.MinFilter(5)).histogram()[255]
    if total < 0.002 * W * H or solid > 0.1 * total:
        return None

    # the character's life / mana bar: long flat green or blue runs
    gone = np.zeros((H, W), bool)
    for x0, y0, x1, y1 in _bars((g - r >= 40) | ((b - r >= 90) & (b >= 150))):
        gone[max(0, y0 - 5):y1 + 6, max(0, x0 - 4):x1 + 5] = True
    for m in (orange, blue, gold, violet, white):
        m &= ~gone

    keep = np.zeros((H, W), bool)
    for n, x0, y0, x1, y1, ys, xs in _parts(violet, 1):
        if n >= 45:                                   # real outline pieces are long; specks are not
            keep[ys, xs] = True
    marks = []
    for mask, kind, reach, least in ((orange, "exit", 2, 30), (blue, "check", 2, 8), (gold, "special", 3, 20)):
        for n, x0, y0, x1, y1, ys, xs in _parts(mask, reach):
            if n >= least and x1 - x0 <= 40 and y1 - y0 <= 40:
                keep[ys, xs] = True
                marks.append((kind, (x0 + x1) / 2, (y0 + y1) / 2))
    for n, x0, y0, x1, y1, ys, xs in _parts(white, 4):      # labels: several characters close together
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if n >= 50 and 6 <= h <= 40 and w <= 170 and n >= 0.08 * w * h:
            keep[ys, xs] = True

    ys, xs = np.nonzero(keep & violet)
    if not len(xs):
        return None
    pad = 30
    box = (max(0, xs.min() - pad), max(0, ys.min() - pad), min(W, xs.max() + pad), min(H, ys.max() + pad))
    # the outline hidden under the removed bar: join the loose ends on either side of the hole
    mask = Image.fromarray((keep * 255).astype(np.uint8))
    line = keep & violet
    for n, x0, y0, x1, y1, gy, gx in _parts(gone, 1):
        ring = np.zeros((H, W), bool)
        ring[max(0, y0 - 3):y1 + 4, max(0, x0 - 3):x1 + 4] = True
        ring[y0:y1 + 1, x0:x1 + 1] = False
        ends = [(float(xs.mean()), float(ys.mean())) for _n, _a, _b, _c, _d, ys, xs in _parts(line & ring, 3)]
        while len(ends) >= 2:
            i, j = min(((i, j) for i in range(len(ends)) for j in range(i + 1, len(ends))),
                       key=lambda p: (ends[p[0]][0] - ends[p[1]][0]) ** 2 + (ends[p[0]][1] - ends[p[1]][1]) ** 2)
            for target, colour in ((im, (150, 150, 186)), (mask, 255)):
                ImageDraw.Draw(target).line((ends[i], ends[j]), fill=colour, width=2)
            ends = [e for n2, e in enumerate(ends) if n2 not in (i, j)]
    im = im.crop(box)
    mask = mask.crop(box)
    k = 1.0
    if width and im.width > width:
        k = im.width / width
        n = int(k) | 1          # keep thin lines alive through the shrink
        im, mask = im.filter(ImageFilter.MaxFilter(n)), mask.filter(ImageFilter.MaxFilter(n))
        size = (width, max(1, round(im.height / k)))
        im, mask = im.resize(size, Image.LANCZOS), mask.resize(size, Image.LANCZOS)
    out = Image.composite(im, Image.new("RGB", im.size, BG), mask)

    # the important icons again, large: exits (orange square), special places such as the boss (skull),
    # checkpoints (blue dot)
    d = ImageDraw.Draw(out)
    R = max(5, round(out.width / 105))
    order = {"check": 0, "special": 1, "exit": 2}
    for kind, x, y in sorted(marks, key=lambda m: order[m[0]]):
        x, y = (x - box[0]) / k, (y - box[1]) / k + R * 0.7      # a little low, so the label above stays readable
        if kind == "exit":
            d.rectangle((x - R, y - R, x + R, y + R), fill=ORANGE, outline=(255, 255, 255), width=max(1, R // 5))
        elif kind == "special":
            _skull(d, x, y, R * 1.35)
        else:
            q = R * 0.65
            d.ellipse((x - q, y - q, x + q, y + q), fill=BLUE, outline=(255, 255, 255))
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


if __name__ == "__main__":
    import sys
    data = clean(open(sys.argv[1], "rb").read(), int(sys.argv[3]) if len(sys.argv) > 3 else None)
    open(sys.argv[2], "wb").write(data)
