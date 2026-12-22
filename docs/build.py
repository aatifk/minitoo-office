#!/usr/bin/env python3
"""Build the pictures for the README and the Reddit post from the live renderer, with made-up chat titles.

Run with a Python that has Pillow:  python build.py      (writes the numbered images beside this file)
"""
import contextlib
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ART = HERE.parent / "art"
sys.path.insert(0, str(ART))
from PIL import Image, ImageDraw  # noqa: E402
import render  # noqa: E402
from pixel_font import label, width  # noqa: E402

NEAREST = Image.Resampling.NEAREST
BACK = "#080b12"
TICK = 80  # milliseconds per picture


def scene(spec, when, scale=4, story=None):
    """The frames the speaker is sent, one per TICK. story names a break instead of leaving it to the clock."""
    painted = {"idle": render.smooth_break, "notice": render.smooth_event}.get(spec["scene"])
    with mock.patch.object(render, "break_now", lambda *_: story) if story else contextlib.nullcontext():
        smooth = painted(spec, when) if painted else render.smooth_frames(spec)
        frames, durations = smooth or render.frames(spec, when)
    ms = durations[0]
    if len(frames) > 1:
        frames = [frames[tick * TICK // ms] for tick in range(len(frames) * ms // TICK)]
    return [f.resize((f.width * scale, f.height * scale), NEAREST) for f in frames]


def beside(tiles, columns, gap=16):
    """Lay animated tiles out in a grid, frame by frame. A shorter one repeats while it fits, then rests."""
    count = max(len(frames) for frames in tiles)
    w, h = tiles[0][0].size
    rows = (len(tiles) + columns - 1) // columns
    out = []
    for index in range(count):
        sheet = Image.new("RGB", (columns * w + (columns + 1) * gap, rows * h + (rows + 1) * gap), BACK)
        for n, frames in enumerate(tiles):
            whole = count // len(frames) * len(frames)
            sheet.paste(frames[index % len(frames) if index < whole else 0],
                        (gap + (n % columns) * (w + gap), gap + (n // columns) * (h + gap)))
        out.append(sheet)
    return out


def save(name, frames, ms=TICK):
    """One palette for the whole picture and no dither, so still pixels cost nothing."""
    path = HERE / name
    if len(frames) == 1:
        frames[0].save(path)
    else:
        small = [f.resize((f.width // 4, f.height // 4), NEAREST) for f in frames[::max(1, len(frames) // 12)]]
        board = Image.new("RGB", (small[0].width, small[0].height * len(small)))
        for n, f in enumerate(small):
            board.paste(f, (0, n * f.height))
        palette = board.quantize(255, method=Image.Quantize.MEDIANCUT)
        frames = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=ms, loop=0, disposal=1)
    print(f"{name:28} {frames[0].size[0]} x {frames[0].size[1]}  {len(frames)} frame(s)  {path.stat().st_size // 1024} KB")


def agent(who, verb, clock, title, where, sky, cups=0):
    return {"scene": who, who: {"verb": verb, "clock": clock, "detail": title, "where": where, "cups": cups},
            "sky": {"light": sky[0], "weather": sky[1]}}


NOON = datetime(2026, 12, 7, 12, 10)

# 1. The breaks: little stories by time of day, and the first two in pixels.
STORIES = (("pastry", 7, "day"), ("heist", 8, "day"), ("pingpong", 12, "day"), ("plane", 14, "day"), ("checkmate", 16, "day"),
           ("window", 17, "dusk"), ("film", 20, "night"), ("blanket", 23, "night"))
breaks = [scene({"scene": "idle", "sky": {"light": light, "weather": "snow" if name == "window" else "clear"}},
                datetime(2026, 12, 7, hour, 30), 2, (name, True)) for name, hour, light in STORIES]
save("01-breaks.gif", beside(breaks, 4, 8))
heist = {"scene": "idle", "sky": {"light": "day", "weather": "clear"}}
save("00-heist.gif", scene(heist, datetime(2026, 12, 7, 8, 30), 4, ("heist", True)))

# 2. All nine stations.
stations = [
    agent("friday", "CODING", "12M", "Fix the backup script", "CODEX", ("day", "clear")),
    agent("eve", "READING", "4M", "Find the warranty PDF", "DESKTOP", ("day", "partly")),
    agent("friday", "SEARCHING", "34M", "Compare robot vacuums", "CODEX", ("dusk", "clear"), 2),
    agent("eve", "HOME", "2M", "Kitchen lights schedule", "IPHONE", ("night", "clear")),
    agent("friday", "HOMELAB", "9M", "Why is the NAS slow", "CODEX", ("night", "storm")),
    agent("eve", "THINKING", "1M", "Plan the weekend trip", "DESKTOP", ("day", "rain")),
    agent("friday", "DELEGATED", "6M", "Morning reports", "CODEX", ("day", "cloudy")),
    agent("eve", "MAIL", "3M", "Sort the inbox", "DESKTOP", ("day", "fog")),
    agent("friday", "PRINTER", "1H", "Desk shelf brackets", "CODEX", ("day", "snow"), 4),
]
save("02-stations.gif", beside([scene(spec, NOON, 2) for spec in stations], 3, 8))

# 3. Both working, and 4. one asking while the other carries on, beside the solo question.
shared = {"scene": "both", "friday": {"verb": "CODING", "clock": "32M", "detail": "Fix the backup script", "cups": 2},
          "eve": {"verb": "BROWSING", "clock": "4M", "detail": "Compare robot vacuums"}, "sky": {"light": "day", "weather": "rain"}}
save("03-shared-room.gif", scene(shared, NOON))
asking = {"scene": "both", "friday": {"ask": "QUESTION", "clock": "1M", "detail": "Fix the backup script"},
          "eve": {"verb": "MAIL", "clock": "6M", "detail": "Sort the inbox"}, "sky": {"light": "night", "weather": "clear"}}
solo = {"scene": "eve-wait", "eve": {"ask": "QUESTION", "clock": "2M", "detail": "Plan the weekend trip", "where": "IPHONE"},
        "sky": {"light": "day", "weather": "clear"}}
save("04-needs-you.gif", beside([scene(solo, NOON, 3), scene(asking, NOON, 3)], 2))

# 5. Finished: the portraits.
done = [scene({"scene": who + "-done", who: {"clock": "3M AGO", "detail": title, "where": where}}, NOON)
        for who, title, where in (("friday", "Fix the backup script", "CODEX"), ("eve", "Plan the weekend trip", "DESKTOP"))]
save("05-done.png", beside(done, 2))

# 6. The window: every weather, by day, dusk and night.
weathers = ("clear", "partly", "cloudy", "fog", "rain", "pour", "storm", "snow", "wind")
SCALE, TILE = 5, (37, 27)
frames = []
for phase in range(4):
    sheet = Image.new("RGB", (70 + len(weathers) * TILE[0] * SCALE, 40 + 3 * TILE[1] * SCALE), "#3b2b4f")
    d = ImageDraw.Draw(sheet)
    for column, weather in enumerate(weathers):
        x = 70 + column * TILE[0] * SCALE
        label(d, x + (TILE[0] * SCALE - width(weather.upper(), 2)) // 2, 12, weather.upper(), "#e8c8ff", 2)
        for row, light in enumerate(("day", "dusk", "night")):
            pane = Image.new("RGB", TILE, "#3b2b4f")
            render.window(pane, (4, 4, 30, 22), {"light": light, "weather": weather}, phase)
            sheet.paste(pane.resize((TILE[0] * SCALE, TILE[1] * SCALE), NEAREST), (x, 40 + row * TILE[1] * SCALE))
    d = ImageDraw.Draw(sheet)
    for row, light in enumerate(("DAY", "DUSK", "NIGHT")):
        label(d, 8, 40 + row * TILE[1] * SCALE + 60, light, "#e8c8ff", 2)
    frames.append(sheet)
save("06-window.gif", frames, 400)

# 7. Occasions and 8. house events.
eid = {"scene": "idle", "sky": {"light": "dusk", "weather": "clear"}, "occasion": {"kind": "holiday", "label": "Holidays"}}
birthday = {"scene": "idle", "sky": {"light": "day", "weather": "clear"}, "occasion": {"kind": "birthday", "label": "Dad"}}
save("07-occasions.gif", beside([scene(eid, datetime(2027, 3, 10, 17, 15), 3, ("chat", False)),
                                   scene(birthday, datetime(2027, 8, 14, 10, 30), 3, ("pingpong", True))], 2))
events = [{"scene": "notice", "notice": {"title": "Doorbell", "detail": "At the front door", "icon": "bell"}},
          {"scene": "notice", "notice": {"title": "Package", "detail": "At the front door", "icon": "box"}}]
save("08-house-events.gif", beside([scene(spec, datetime(2026, 12, 7, 15, 42), 3) for spec in events], 2))

# 9. How a sprite is made: the generated sheet, the cut strip, the finished scene.
W = 1280
source = Image.open(ART / "source" / "friday-5.png").convert("RGB")
source = source.crop((0, 0, source.width, source.height // 2)).resize((W, W // 4), Image.Resampling.LANCZOS)
strip = Image.open(ART / "sprites" / "friday-terminal.png").convert("RGBA").resize((W, W // 4), NEAREST)
checker = Image.new("RGB", (W, W // 4), "#2a2f3d")
d = ImageDraw.Draw(checker)
for x in range(0, W, 16):
    for y in range(0, W // 4, 16):
        if (x // 16 + y // 16) % 2:
            d.rectangle((x, y, x + 15, y + 15), fill="#353b4c")
checker.paste(strip, (0, 0), strip)
final = [f.resize((320, 256), NEAREST) for f in render.frames(stations[0], NOON)[0]]
row = Image.new("RGB", (W, final[0].height), BACK)
for i, frame in enumerate(final):
    row.paste(frame.crop((0, 0, 312, frame.height)), (i * 320 + 4, 0))  # a gutter between the four frames
sheet = Image.new("RGB", (W + 40, 40 + 3 * 44 + source.height + checker.height + row.height), BACK)
d = ImageDraw.Draw(sheet)
y = 20
for text, picture in (("1. GENERATED SPRITE SHEET, ONE LOOP PER ROW", source),
                      ("2. CUT OUT, SHRUNK TO 80 PX, FRAME-TO-FRAME SHIMMER REMOVED", checker),
                      ("3. DRAWN INTO THE ROOM AT 160 X 128", row)):
    label(d, 20, y, text, "#ffda83", 2)
    sheet.paste(picture, (20, y + 26))
    y += 44 + picture.height
save("09-how-a-sprite-is-made.png", [sheet])