"""Read the in-game character panel (C key) from a screenshot with Windows' built-in Korean OCR.

Only a screenshot is used (the same pixels you see); nothing in the game is read or changed.
The panel shows labels and numbers apart (attributes and resistances: number to the right of the
label; life/ES/mana/spirit tiles: number under the label), so values are paired by position.
"""
import asyncio, io, os, re, sys

from PIL import Image, ImageGrab


async def _ocr_async(img, lang):
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    buf = io.BytesIO()
    img.save(buf, "PNG")
    stream = InMemoryRandomAccessStream()
    w = DataWriter(stream)
    w.write_bytes(buf.getvalue())
    await w.store_async()
    await w.flush_async()
    stream.seek(0)
    bmp = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
    eng = OcrEngine.try_create_from_language(Language(lang))
    if eng is None:
        raise RuntimeError("Windows 한국어 OCR이 없습니다 (설정 → 언어에서 한국어 추가)")
    res = await eng.recognize_async(bmp)
    lines, words = [], []
    for line in res.lines:
        r = None
        for wd in line.words:
            b = wd.bounding_rect
            box = (b.x, b.y, b.x + b.width, b.y + b.height)
            words.append((wd.text, box))
            r = box if r is None else (min(r[0], box[0]), min(r[1], box[1]), max(r[2], box[2]), max(r[3], box[3]))
        lines.append((line.text, r))
    return lines, words


def ocr(img, lang="ko", scale=2):
    """(lines, words): lists of (text, (x0,y0,x1,y1)) in the original image's coordinates."""
    big = img.convert("RGB").resize((img.width * scale, img.height * scale), Image.LANCZOS)
    lines, words = asyncio.run(_ocr_async(big, lang))
    f = lambda lst: [(t, tuple(v / scale for v in r) if r else None) for t, r in lst]
    return f(lines), f(words)


# label word -> stat, and where its number sits: "right" (same row) or "below" (tile)
LABELS = [
    ("힘", "Str", "right"), ("민첩", "Dex", "right"), ("지능", "Int", "right"),
    ("화염", "FireResist", "right"), ("냉기", "ColdResist", "right"),
    ("번개", "LightningResist", "right"), ("카오스", "ChaosResist", "right"),
    ("생명력", "Life", "below"), ("보호막", "EnergyShield", "below"), ("마나", "Mana", "below"),
    ("정신력", "Spirit", "below"),
]
NUM_RE = re.compile(r"^[(]?([+-]?\d{1,5})(%|96)?[)]?$")


def _num(text):
    t = text.replace("O", "0").replace("o", "0").replace(",", "")
    m = NUM_RE.match(t)
    return int(m.group(1)) if m else None


def parse_layout(words, size):
    W, H = size
    u = H / 1080.0  # the game UI scales with screen height
    nums = [(n, b) for t, b in words for n in [_num(t)] if n is not None and b]
    cx = lambda b: (b[0] + b[2]) / 2
    cy = lambda b: (b[1] + b[3]) / 2
    found = {}
    for label, key, where in LABELS:
        best = None
        for t, b in words:
            if not b or not t.strip(":*•").endswith(label) or len(t.strip(":*•")) > len(label) + 1:
                continue
            for n, nb in nums:
                if where == "right":
                    dx, dy = nb[0] - b[2], abs(cy(nb) - cy(b))
                    if not (0 <= dx <= 260 * u and dy <= 10 * u):
                        continue
                    score = dx
                else:
                    dy, dx = nb[1] - b[3], abs(cx(nb) - cx(b))
                    if not (-2 <= dy <= 40 * u and dx <= 60 * u):
                        continue
                    score = dy
                cand = (b[1], score, n)  # topmost label first, then the closest number
                if best is None or cand < best:
                    best = cand
        if best is not None:
            found[key] = best[2]
    return found


def _expected_boxes(words, size):
    """Where each stat's label is, also for labels OCR missed (inferred from their neighbours)."""
    u = size[1] / 1080.0
    lab = {}
    for label, key, where in LABELS:
        for t, b in words:
            if b and t.strip(":*•").endswith(label) and len(t.strip(":*•")) <= len(label) + 1:
                if key not in lab or b[1] < lab[key][1]:
                    lab[key] = b
    row = 24 * u
    shift = lambda b, dx, dy: (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)
    if "Str" not in lab and "Dex" in lab:
        lab["Str"] = shift(lab["Dex"], 0, -row)
    if "Dex" not in lab and "Int" in lab:
        lab["Dex"] = shift(lab["Int"], 0, -row)
    if "Int" not in lab and "Dex" in lab:
        lab["Int"] = shift(lab["Dex"], 0, row)
    tiles = ["Life", "EnergyShield", "Mana", "Spirit"]   # one row of tiles, ~150 px apart
    known = [k for k in tiles if k in lab]
    if known:
        k0 = known[0]
        i0 = tiles.index(k0)
        c0, y0, y1 = (lab[k0][0] + lab[k0][2]) / 2, lab[k0][1], lab[k0][3]
        if len(known) > 1:
            k1 = known[-1]
            step = ((lab[k1][0] + lab[k1][2]) / 2 - c0) / (tiles.index(k1) - i0)
        else:
            step = 150 * u
        for i, k in enumerate(tiles):
            if k not in lab:
                c = c0 + (i - i0) * step
                lab[k] = (c - 15 * u, y0, c + 15 * u, y1)
    return lab


def _read_number(full, box, anchor):
    """OCR one small number. Windows OCR skips lone digits, so the crop is glued after a number it
    already read (anchor) and that number is stripped from the result."""
    a_text, a_box = anchor
    known = full.crop((int(a_box[0]) - 2, int(a_box[1]) - 3, int(a_box[2]) + 2, int(a_box[3]) + 3))
    unk = full.crop(tuple(int(v) for v in box))
    # trim to the bright glyph pixels so the digit sits right after the anchor number
    bb = unk.convert("L").point(lambda p: 255 if p > 150 else 0).getbbox()
    if not bb:
        return None
    unk = unk.crop((max(0, bb[0] - 2), 0, min(unk.width, bb[2] + 2), unk.height))
    h = max(known.height, unk.height)
    gap = 3
    im = Image.new("RGB", (known.width + gap + unk.width, h), (0, 0, 0))
    im.paste(known, (0, (h - known.height) // 2))
    im.paste(unk, (known.width + gap, (h - unk.height) // 2))
    from PIL import ImageOps
    im = ImageOps.expand(im, border=12, fill=(0, 0, 0))
    _, words = ocr(im, lang="en-US", scale=3)
    texts = [t for t, _ in words]
    if texts and texts[0] == a_text:
        texts = texts[1:]
    elif texts and texts[0].startswith(a_text):
        texts[0] = texts[0][len(a_text):]
    for t in texts:
        n = _num(t)
        if n is not None:
            return n
    return None


def fill_missing(full, words, found):
    u = full.size[1] / 1080.0
    # a plain 2-4 digit number to glue onto ("096" is "0%" misread, so no leading zero)
    anchors = [(t, b) for t, b in words if b and re.fullmatch(r"[1-9]\d{1,3}", t)]
    if not anchors:
        return found
    lab = _expected_boxes(words, full.size)
    for label, key, where in LABELS:
        if key in found or key not in lab:
            continue
        b = lab[key]
        if where == "right":
            box = (b[2] + 60 * u, b[1] - 4 * u, b[2] + 135 * u, b[3] + 4 * u)
        else:
            c = (b[0] + b[2]) / 2
            box = (c - 35 * u, b[3] + 4 * u, c + 35 * u, b[3] + 30 * u)
        try:
            # glue onto the nearest number read in the first pass (same font size and row style)
            near = min(anchors, key=lambda a: abs(a[1][1] - box[1]) + abs(a[1][0] - box[0]) / 4)
            n = _read_number(full, box, near)
        except Exception:
            n = None
        if n is not None:
            found[key] = n
    return found


def parse_lines(lines):
    found = {}
    for text, _ in lines:
        m = re.search(r"레벨\s*(\d{1,3})", text)
        if m and "level" not in found:
            found["level"] = int(m.group(1))
    return found


def read_character_panel(img=None):
    full = img or ImageGrab.grab()
    W, H = full.size
    # the character panel opens on the left side of the screen
    panel = full.crop((0, 0, min(W, int(H * 0.64)), int(H * 0.8)))
    lines, words = ocr(panel)
    vals = parse_lines(lines)
    vals.update(parse_layout(words, full.size))
    if len(vals) >= 3:  # it is the character panel: read the numbers OCR skipped one by one
        fill_missing(full.convert("RGB"), words, vals)
    return vals, (lines, words), panel


def run_to_files(out_dir, src=None):
    """Used by the stat bar: OCR in its own process, results written to out_dir."""
    import json
    os.makedirs(out_dir, exist_ok=True)
    try:
        vals, (lines, words), img = read_character_panel(Image.open(src) if src else None)
        with open(os.path.join(out_dir, "ocr_last.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(f"{t}\t{tuple(int(v) for v in b) if b else ''}" for t, b in words)
                    + "\n---\n" + json.dumps(vals, ensure_ascii=False))
        img.save(os.path.join(out_dir, "ocr_last.png"))
        res = {"vals": vals}
    except Exception as ex:
        res = {"error": str(ex)}
    with open(os.path.join(out_dir, "ocr_result.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--out":
    run_to_files(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
elif __name__ == "__main__":
    import time
    t = time.time()
    vals, (lines, words), _ = read_character_panel(Image.open(sys.argv[1]) if len(sys.argv) > 1 else None)
    sys.stdout.reconfigure(encoding="utf-8")
    if "-v" in sys.argv:
        for tx, b in words:
            print(tx, tuple(int(v) for v in b))
    print("---", vals, f"{time.time() - t:.1f}s")
