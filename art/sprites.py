#!/usr/bin/env python3
"""Cut the generated sprite sheets in source/ into the small animation strips render.py plays.

Each sheet is a grid of frames on a flat navy background. A row is one four-frame loop. A strip is the
loop's frames side by side, background removed, feet on a common baseline. Run after adding or replacing
a sheet:  python sprites.py            (rebuilds every strip and sprites/preview.png)
"""
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent
SOURCE, OUT = ROOT / "source", ROOT / "sprites"
RES = Image.Resampling
CELL = 80        # a solo loop frame is 80 x 80; a shared idle frame is 160 x 80
BASELINE = 78    # the row the lowest drawn pixel sits on, so every loop stands on the same floor
# sheet -> (columns, rows, loop name per row or None to skip, frame size)
SHEETS = {
    "eve-1": (4, 2, (None, "cabinet"), (CELL, CELL)),
    "eve-2": (4, 2, ("globe", "panel"), (CELL, CELL)),
    "eve-3": (4, 2, ("whiteboard", "helpers"), (CELL, CELL)),
    "eve-4": (4, 2, ("ask", None), (CELL, CELL)),
    "eve-5": (4, 2, ("terminal", "rack"), (CELL, CELL)),
    "eve-6": (4, 2, ("mail", "printer"), (CELL, CELL)),
    "friday-1": (4, 2, (None, "cabinet"), (CELL, CELL)),
    "friday-2": (4, 2, ("globe", "panel"), (CELL, CELL)),
    "friday-3": (4, 2, ("whiteboard", "helpers"), (CELL, CELL)),
    "friday-4": (4, 2, ("ask", None), (CELL, CELL)),
    "friday-5": (4, 2, ("terminal", "rack"), (CELL, CELL)),
    "friday-6": (4, 2, ("mail", "printer"), (CELL, CELL)),
    "idle-1": (2, 2, ("chat",), (2 * CELL, CELL)),   # a 2 x 2 sheet read left to right, top to bottom
    "idle-2": (2, 2, ("chess",), (2 * CELL, CELL)),
    "event-1": (2, 2, ("doorbell",), (2 * CELL, CELL)),  # house events, played by both together
    "event-2": (2, 2, ("package",), (2 * CELL, CELL)),
}


def cut_out(cell):
    """Return the cell with its flat background made transparent."""
    w, h = cell.size
    corners = [cell.getpixel(p) for p in ((3, 3), (w - 4, 3), (3, h - 4), (w - 4, h - 4))]
    background = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    # Background reachable from the edge goes, even where it is noisy. Enclosed pockets go only when they
    # match it closely, so dark clothing that merely resembles the background stays.
    marked = cell.copy()
    key = (255, 0, 255)
    for x in range(2, w, 16):
        for y in (2, h - 3):
            ImageDraw.floodfill(marked, (x, y), key, thresh=20)
    for y in range(2, h, 16):
        for x in (2, w - 3):
            ImageDraw.floodfill(marked, (x, y), key, thresh=20)
    reached = ImageChops.difference(marked, Image.new("RGB", cell.size, key)).convert("L").point(lambda v: 255 if v == 0 else 0)
    r, g, b = ImageChops.difference(cell, Image.new("RGB", cell.size, background)).split()
    close = ImageChops.add(ImageChops.add(r, g), b).point(lambda v: 255 if v <= 7 else 0)
    alpha = ImageChops.invert(ImageChops.lighter(reached, close))
    out = cell.convert("RGBA")
    out.putalpha(alpha)
    return out


def shrink(cell, size):
    small = cell.resize(size, RES.LANCZOS)
    small.putalpha(small.getchannel("A").point(lambda v: 255 if v >= 128 else 0))
    return small


def steady(frames, tolerance=26):
    """The generator redraws every frame slightly. Keep the first frame except where something really moves."""
    base = frames[0]
    out = [base]
    for frame in frames[1:]:
        moved = ImageChops.difference(frame.convert("RGB"), base.convert("RGB")).convert("L").point(
            lambda v: 255 if v > tolerance else 0)
        moved = ImageChops.lighter(moved, ImageChops.difference(frame.getchannel("A"), base.getchannel("A")))
        moved = moved.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.MaxFilter(3))
        out.append(Image.composite(frame, base, moved))
    return out


def settle(frames, size):
    """Stand the loop on the baseline, centred, and limit it to a small shared palette."""
    box = None
    for frame in frames:
        b = frame.getchannel("A").getbbox()
        if b:
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    dx = (size[0] - (box[0] + box[2])) // 2
    dy = BASELINE + 1 - box[3]
    strip = Image.new("RGBA", (size[0] * len(frames), size[1]), (0, 0, 0, 0))
    for i, frame in enumerate(frames):
        strip.paste(frame, (i * size[0] + dx, dy))
    alpha = strip.getchannel("A")
    flat = strip.convert("RGB").quantize(56, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGBA")
    flat.putalpha(alpha)
    return flat, (box[2] - box[0], box[3] - box[1])


def build():
    OUT.mkdir(exist_ok=True)
    built = []
    for sheet_name, (columns, rows, loops, size) in SHEETS.items():
        path = SOURCE / (sheet_name + ".png")
        if not path.exists():
            print("missing", path.name)
            continue
        sheet = Image.open(path).convert("RGB")
        cw, ch = sheet.width / columns, sheet.height / rows
        cells = [sheet.crop((round(c * cw), round(r * ch), round((c + 1) * cw), round((r + 1) * ch)))
                 for r in range(rows) for c in range(columns)]
        per_loop = len(cells) // len(loops)
        owner = sheet_name.split("-")[0]
        for index, loop in enumerate(loops):
            if not loop:
                continue
            frames = steady([shrink(cut_out(cell), size) for cell in cells[index * per_loop:(index + 1) * per_loop]])
            strip, extent = settle(frames, size)
            name = f"{owner}-{loop}"
            strip.save(OUT / (name + ".png"))
            built.append((name, strip, size))
            print(f"{name:20} frames {len(frames)}  drawn {extent[0]} x {extent[1]}")
    # A preview on a mid-tone wall, three times life size.
    rows = [Image.new("RGB", (640, CELL), "#3b2b4f") for _ in built]
    for row, (name, strip, size) in zip(rows, built):
        row.paste(strip, (0, 0), strip)
    sheet = Image.new("RGB", (640, CELL * len(rows) + 4 * (len(rows) + 1)), "#080b12")
    for i, row in enumerate(rows):
        sheet.paste(row, (0, 4 + i * (CELL + 4)))
    sheet.resize((sheet.width * 2, sheet.height * 2), RES.NEAREST).save(OUT / "preview.png")


if __name__ == "__main__":
    build()