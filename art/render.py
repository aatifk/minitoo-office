"""Draw the MiniToo's native 160 x 128 scenes: Eve and Friday at work in their office, on a break, or done.

A scene is described by a small spec, for example
    {"scene": "eve", "eve": {"verb": "BROWSING", "clock": "4M", "detail": "Chat title", "where": "DESKTOP", "cups": 1}}
Scenes: eve, friday, both, eve-wait, friday-wait, eve-done, friday-done, idle, sync, notice.
In "both", an entry with "ask" is that agent holding up her question while the other keeps working.
Run with --spec and --out to draw one scene. Run without arguments to rebuild the sample artwork.
The animation strips in sprites/ are cut from the sheets in source/ by sprites.py.

A station with a painted loop in smooth/loops/ (smooth/BRIEF.md) plays that instead when one agent is working
alone, at 80 ms a frame. --out is then written as a full-colour animated PNG, whatever the file is called.
"""
import argparse
import json
import sys
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from idle import MONTHS, WEEKDAYS, idle_clock, twelve
from PIL import Image, ImageChops, ImageDraw, ImageOps
from pixel_font import centre, clean, fit, label, right, width, wrap

ROOT = Path(__file__).resolve().parent
RES = Image.Resampling
PORTRAITS = {
    "friday": (ROOT / "friday-minitoo.png",
               [(31,319),(29,300),(30,267),(36,245),(47,227),(59,219),(83,216),(109,217),
                (127,212),(131,201),(119,209),(110,212),(96,210),(88,206),(82,209),(69,201),
                (65,196),(60,185),(60,174),(55,181),(55,168),(44,166),(52,160),(46,151),
                (43,140),(47,132),(43,123),(43,116),(48,108),(55,103),(61,88),(64,66),
                (70,53),(77,45),(83,33),(101,19),(118,13),(133,4),(146,0),(201,0),(222,8),
                (236,18),(245,32),(250,47),(255,57),(255,78),(260,97),(256,114),(249,132),
                (245,149),(237,166),(229,173),(218,178),(213,176),(213,195),(218,200),
                (226,204),(229,230),(239,237),(274,245),(286,251),(293,261),(295,282),(296,319)]),
    "eve": (ROOT / "eve-minitoo.png",
            [(44,319),(56,312),(71,307),(89,304),(102,296),(119,288),(122,270),(127,264),
             (128,242),(115,243),(101,237),(96,245),(86,240),(82,248),(77,241),(79,234),
             (68,238),(70,234),(55,236),(62,231),(66,224),(56,227),(49,219),(45,208),
             (46,202),(36,207),(24,201),(35,202),(43,193),(32,197),(23,191),(34,192),
             (41,186),(40,177),(33,167),(26,155),(25,144),(30,132),(38,124),(47,116),
             (55,99),(61,92),(50,95),(58,90),(64,74),(73,61),(84,51),(95,40),(107,32),
             (124,23),(139,16),(153,12),(170,12),(183,16),(196,24),(206,34),(210,43),
             (220,44),(235,54),(246,69),(254,88),(258,105),(265,123),(266,140),(273,157),
             (274,166),(269,179),(264,185),(260,195),(251,201),(253,209),(263,211),
             (255,214),(247,212),(250,219),(239,217),(232,225),(224,228),(218,235),
             (207,238),(199,236),(201,251),(205,253),(210,267),(220,275),(235,282),
             (248,285),(263,288),(275,292),(286,299),(294,312),(297,319)]),
}
MOTIF = {
    "friday": {"light":"#ffda83","accent":"#e34452","shadow":"#85404c","room":"#31151f","line":"#582634","screen":"#2a121b","rail":"#50131f",
               "wall":"#4b2531","lower":"#3f1f2a","floor":"#2a1820"},
    "eve": {"light":"#e8c8ff","accent":"#b16af0","shadow":"#71498a","room":"#291933","line":"#472b5c","screen":"#21132e","rail":"#342044",
            "wall":"#3b2b4f","lower":"#312443","floor":"#231a31"},
}
INK = "#14091c"  # dark text on a lit band
HOUSE = {"light":"#fff1c9","accent":"#ffb23e","shadow":"#8a5a1c","room":"#0b1f2a","line":"#1c4558","screen":"#07151d"}


@lru_cache(maxsize=None)
def portrait(name):
    path, outline = PORTRAITS[name]
    with Image.open(path) as source:
        side = min(source.size)
        left = (source.width - side) // 2
        portrait = source.crop((left, 0, left + side, side)).convert("RGBA").resize((90, 90), RES.LANCZOS)
    silhouette = Image.new("L", (320, 320), 0)
    ImageDraw.Draw(silhouette).polygon(outline, fill=255)
    portrait.putalpha(silhouette.resize(portrait.size, RES.LANCZOS))
    return portrait



# ---- The office: each kind of work has its own station, so where she stands says what she is doing.
STATIONS = {
    "terminal": ("RUNNING", "CODING", "WRITING", "WORKING", "AT WORK", "CLICKING"),
    "cabinet": ("READING", "RECALLING", "FINANCES"),
    "mail": ("MAIL", "MESSAGES"),
    "printer": ("PRINTER", "MODELING"),
    "globe": ("BROWSING", "SEARCHING", "LOOKING"),
    "panel": ("HOME",),
    "rack": ("HOMELAB",),
    "whiteboard": ("THINKING", "PLANNING", "DRAWING"),
    "helpers": ("DELEGATED",),
}
STATION = {verb: station for station, verbs in STATIONS.items() for verb in verbs}
BEAT = 400                # milliseconds per frame. Every pixel loop is four frames, so two loops share a screen in step
LOOPS = ROOT / "smooth/loops"  # Friday's painted loops: <agent>-<station>-work.png and -habit.png
FAST = 80                 # milliseconds per frame of a smooth loop; the room around it keeps BEAT
ROUND = 4 * BEAT // FAST  # smooth frames in one round of the room's four beats; a loop lasts whole rounds
SMOOTH_MAX = 110          # frames; the speaker's player holds about 150
HOLD = 24                 # summed RGB change a moving pixel needs before it is redrawn
# What the two do when neither is working: little stories by time of day, a new one every quarter hour.
# Each needs a painted strip, smooth/loops/idle-<name>.png (smooth/breaks/BRIEF.md); one without is skipped.
STORIES = ((5, 11, ("pastry", "heist")), (11, 18, ("pingpong", "plane", "checkmate")), (18, 22, ("film",)), (22, 29, ("blanket",)))
WET = {"rain", "storm", "snow"}
PACE = {"blanket": 100, "film": 100}  # milliseconds per frame for a story that needs more time than FAST gives it
BREAKS = ("chat", "chess")  # the first two, in pixels: always in turn in the morning and evening
BREAK_WINDOW = {"chat": 40, "chess": 64, "pingpong": 36, "blanket": 125, "plane": 36, "checkmate": 39, "pastry": 42, "heist": 42, "window": 66, "film": 125}  # left edge of the window, where the wall is clearest; 66 if not listed
EVENTS = {"bell": "doorbell", "box": "package"}  # house notices the two act out together
DUSK = {"wall": "#27305e", "lower": "#212952", "floor": "#181e40", "seam": "#2f3a70",
        "rail": "#071a44", "line": "#285aa4", "ink": "#c7f6ff", "soft": "#b3d6f7"}
# The sky used to change only the window. Give daylight its own interior palette,
# keeping the same rose / lilac / blue hues and leaving dusk, night and UI alone.
DAY_ROOM = {
    "friday": {"wall": "#cba1ad", "lower": "#ad808f", "floor": "#b593a2", "shadow": "#89616d"},
    "eve": {"wall": "#b4a2c8", "lower": "#9483ac", "floor": "#aa97b4", "shadow": "#79658e"},
    "lounge": {"wall": "#a5bad1", "lower": "#859dbb", "floor": "#a4b0c4", "seam": "#738ba9"},
}
# Lift sprite midtones gently in ambient daylight, without washing out highlights
# or adding blur, new pixels, or a veil over the sky and text. Alpha stays exact.
DAY_TONES = [round(255 * (value / 255) ** 0.74) for value in range(256)]


def sky_light(sky):
    return sky.get("light") if sky.get("light") in SKY else "day"


def room_palette(theme, name, sky):
    return dict(theme, **DAY_ROOM[name]) if sky_light(sky) == "day" else theme


def room_sprite(picture, sky):
    if sky_light(sky) != "day":
        return picture
    lit = picture.convert("RGB").point(DAY_TONES * 3).convert("RGBA")
    lit.putalpha(picture.getchannel("A"))
    return lit


@lru_cache(maxsize=None)
def strip(name):
    return Image.open(ROOT / "sprites" / (name + ".png")).convert("RGBA")


def pose(name, index, frame_width=80, mirror=False):
    picture = strip(name).crop((index * frame_width, 0, (index + 1) * frame_width, 80))
    return ImageOps.mirror(picture) if mirror else picture


def smooth_strip(name, across=80):
    """One painted loop as frames 80 high and `across` wide, or nothing when there is no usable strip."""
    try:
        with Image.open(LOOPS / (name + ".png")) as source:
            sheet = source.convert("RGBA")
    except FileNotFoundError:
        return []
    except (OSError, ValueError, SyntaxError) as error:  # such as a strip still being copied in
        print(f"Ignoring smooth loop {name}: {error}", file=sys.stderr)
        return []
    if sheet.height != 80 or sheet.width % across:
        print(f"Ignoring smooth loop {name}: {sheet.width} x {sheet.height} is not a row of {across} x 80 frames", file=sys.stderr)
        return []
    return [sheet.crop((x, 0, x + across, 80)) for x in range(0, sheet.width, across)]


def smooth_figures(name):
    """Work, then the habit, then the resting pose until the room's beat comes round, so the loop has no seam."""
    work = smooth_strip(name + "-work")
    if not work:
        return []
    for figures in (work + smooth_strip(name + "-habit"), work):
        length = -(-len(figures) // ROUND) * ROUND
        if length <= SMOOTH_MAX:
            return figures + [work[0]] * (length - len(figures))
        print(f"Smooth loop {name} is too long: {len(figures)} frames", file=sys.stderr)
    return []


def shared_figures(name, asking):
    """One agent's loop for the shared room, ending on the pose it started from, or nothing.

    A question is her still. Otherwise a -shared strip drawn for half a screen, then her work loop alone: two
    habits at once would double the upload, past anything the speaker has been shown to take (118 KB). So a work
    loop that only closes through its habit, like the printer's, needs a -shared strip."""
    figures = [] if asking else smooth_strip(name + "-shared")
    figures = figures or smooth_strip(name + "-work")
    return figures if figures and figures[0].tobytes() == figures[-1].tobytes() else []


def fill_loop(figures, length):
    """Whole plays of a loop, then its resting pose, for `length` frames."""
    figures = figures * max(1, length // len(figures))
    return figures + [figures[0]] * (length - len(figures))


def walls(d, x0, x1, t, seam=None):
    """A wall with a darker lower panel and a floor for furniture to stand on."""
    d.rectangle((x0, 21, x1, 100), fill=t["wall"])
    d.rectangle((x0, 72, x1, 89), fill=t["lower"])
    for x in range(x0 + 7, x1, 16):
        d.line((x, 73, x, 89), fill=t["wall"])
    d.line((x0, 72, x1, 72), fill=seam or t["shadow"])
    d.rectangle((x0, 90, x1, 100), fill=t["floor"])
    d.line((x0, 90, x1, 90), fill=seam or t["shadow"])


def furnishings(d, t):
    """A shelf for the mugs and a plant fill the room when one agent has it to herself."""
    d.line((5, 62, 39, 62), fill=t["shadow"])
    d.line((5, 63, 39, 63), fill=t["lower"])
    d.line((8, 63, 8, 66), fill=t["shadow"])
    d.line((36, 63, 36, 66), fill=t["shadow"])
    d.polygon(((137, 83), (149, 83), (147, 92), (139, 92)), fill="#686374")
    d.line((137, 83, 149, 83), fill="#8d8798")
    for x0, y0, x1, y1 in ((143, 82, 136, 69), (143, 82, 143, 64), (143, 82, 150, 68), (143, 82, 133, 76), (143, 82, 153, 75)):
        d.line((x0, y0, x1, y1), fill="#4f8a5b", width=2)
    d.point(((136, 69), (143, 64), (150, 68)), fill="#7cc48a")


SKY = {"day": "#6fb7e8", "dusk": "#d9825b", "night": "#12183a"}
OVERCAST = {"day": "#8794a8", "dusk": "#86707a", "night": "#1d2238"}
SNOWY = {"day": "#8ea0bd", "dusk": "#8d7186", "night": "#232a4a"}
FLASH = {"day": "#c4cde0", "dusk": "#b9a6b0", "night": "#59628a"}
CLOUD = {"day": "#eef2f8", "dusk": "#e9b9a2", "night": "#3b4468"}


def window(im, box, sky, phase):
    """A window onto the real sky: the light outside follows the sun, and the weather is the weather."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0 + 1, y1 - y0 + 1
    light = sky_light(sky)
    weather = sky.get("weather") or "clear"
    grey = weather in ("cloudy", "fog", "rain", "pour", "storm")
    flash = weather == "storm" and phase % 2 == 0
    pane = Image.new("RGB", (w, h), FLASH[light] if flash else SNOWY[light] if weather == "snow" else (OVERCAST if grey else SKY)[light])
    d = ImageDraw.Draw(pane)
    if not grey and weather != "snow":
        if light == "night":
            d.ellipse((w - 10, 2, w - 4, 8), fill="#f4f1d0")
            d.ellipse((w - 8, 1, w - 2, 7), fill=SKY["night"])
            for i, (sx, sy) in enumerate(((3, 3), (9, 9), (14, 2), (6, 13), (19, 12))):
                if (phase + i) % 4:
                    d.point((sx * w // 28, sy * h // 17), fill="#f4f1d0")
        elif light == "dusk":
            d.rectangle((0, h * 2 // 3, w, h), fill="#f2b36b")
            d.pieslice((w // 2 - 5, h - 6, w // 2 + 5, h + 4), 180, 360, fill="#ffe27a")
        else:
            d.ellipse((w - 10, 2, w - 4, 8), fill="#ffe27a")
    if weather in ("partly", "cloudy", "wind", "rain", "pour", "storm"):
        drift = phase * 2 if weather == "wind" else 0
        for cx, cy, size in ((4, 4, 4), (w // 2, 2, 5)) + (((w - 9, 6, 4),) if weather != "partly" else ()):
            cx = (cx + drift) % w
            d.ellipse((cx - size, cy, cx + size, cy + size), fill=CLOUD[light])
            d.ellipse((cx - 1, cy - 2, cx + size + 2, cy + size - 1), fill=CLOUD[light])
    if weather == "wind":
        for i, y in enumerate((h - 7, h - 4, h - 2)):
            x = (i * 9 + phase * 5) % w
            d.line((x, y, x + 6, y), fill="#ffffff")
    if weather == "fog":
        d.rectangle((0, 0, w, h), fill=CLOUD[light] if light != "night" else "#30375a")
        for i, y in enumerate((3, h // 2, h - 4)):
            x = (i * 11 + phase * 2) % w
            d.line((x, y, x + 9, y), fill=OVERCAST[light])
    if weather in ("rain", "pour", "storm"):
        for i in range(14 if weather == "rain" else 26):
            x, y = (i * 5 + phase * 2) % w, (i * 7 + phase * 4) % h
            d.line((x, y, x - 1, y + 2), fill="#cfe3ff")
        if flash:
            cx = w // 2 + (3 if phase else -4)
            d.line((cx + 2, 0, cx - 2, h // 2 - 1, cx + 2, h // 2 - 1, cx - 1, h - 2), fill="#fff3a0", width=2)
    if weather == "snow":
        for i in range(16):
            x, y = (i * 7 + (phase if i % 2 else -phase)) % w, (i * 5 + phase * 3) % (h - 2)
            d.rectangle((x, y, x + (i % 3 == 0), y + (i % 3 == 0)), fill="#ffffff")
        d.rectangle((0, h - 2, w, h), fill="#ffffff")
    d = ImageDraw.Draw(im)
    d.rectangle((x0 - 2, y0 - 2, x1 + 2, y1 + 2), fill="#8d8798")
    im.paste(pane, (x0, y0))
    d.line(((x0 + x1) // 2, y0, (x0 + x1) // 2, y1), fill="#8d8798")
    d.line((x0, (y0 + y1) // 2, x1, (y0 + y1) // 2), fill="#8d8798")
    d.line((x0 - 3, y1 + 3, x1 + 3, y1 + 3), fill="#b8b2c6")


CRESCENT = ("001110", "011100", "111000", "110000", "110000", "111000", "011100", "001110")


def garland(d, kind, phase, keep_clear):
    """Decorations along the top of the wall on an occasion: lanterns for a holiday (with crescents for Eid), bunting for a birthday."""
    clear_from, clear_to = keep_clear
    d.line((0, 22, 159, 22), fill="#c9c2d6")
    if kind in ("eid", "holiday"):
        for i, x in enumerate(range(9, 156, 18)):
            if clear_from - 7 <= x <= clear_to + 3:
                continue
            drop = 24 + (i % 2) * 3
            colour = ("#ffcf5c", "#3ec6b0", "#ff8a5c")[i % 3]
            d.line((x + 2, 22, x + 2, drop), fill="#c9c2d6")
            if kind == "eid" and i % 3 == 1:  # every third one is a crescent
                for row, line in enumerate(CRESCENT):
                    for col, on in enumerate(line):
                        if on == "1":
                            d.point((x - 1 + col, drop + 1 + row), fill="#ffcf5c")
                continue
            d.rectangle((x + 1, drop, x + 3, drop + 1), fill="#ffcf5c")
            d.rectangle((x, drop + 2, x + 4, drop + 7), fill=colour)
            d.rectangle((x + 1, drop + 3, x + 3, drop + 6), fill="#fff6d6" if (phase + i) % 2 else colour)
            d.point((x + 2, drop + 8), fill="#ffcf5c")
    elif kind == "birthday":
        for i, x in enumerate(range(2, 158, 8)):
            if clear_from - 9 <= x <= clear_to + 3:
                continue
            colour = ("#ff5c7a", "#ffcf5c", "#5cc8ff", "#7ee081")[i % 4]
            d.polygon(((x, 23), (x + 6, 23), (x + 3, 28 + (phase + i) % 2)), fill=colour)


def cake(d, x, y, phase):
    d.rectangle((x, y + 4, x + 8, y + 8), fill="#f7d6e0")
    d.line((x, y + 6, x + 8, y + 6), fill="#ff5c7a")
    d.line((x + 4, y + 1, x + 4, y + 3), fill="#fff6d6")
    d.point((x + 4, y - phase % 2), fill="#ffcf5c")


def mugs(d, x, y, step, count, t, phase):
    """One mug for every quarter hour of the turn. The newest is still steaming."""
    for i in range(count):
        cx = x + i * step
        d.rectangle((cx, y, cx + 4, y + 5), fill=t["light"])
        d.line((cx + 1, y, cx + 3, y), fill="#6b4226")
        d.line((cx + 5, y + 1, cx + 5, y + 3), fill=t["light"])
        if i == count - 1:
            d.point((cx + 1 + phase % 2, y - 2), fill=t["light"])
            d.point((cx + 3 - phase % 2, y - 3), fill=t["light"])


def loop_for(entry, asking):
    return "ask" if asking else STATION.get(clean(entry.get("verb")), "terminal")


def half_footer(d, x, t, entry, asking):
    """Half a screen: the word, the minutes if they fit, and two short lines of title."""
    ink = INK if asking else t["light"]
    d.rectangle((x, 101, x + 79, 127), fill=t["accent"] if asking else t["screen"])
    d.line((x, 101, x + 79, 101), fill=t["accent"])
    clock = clean(entry.get("clock"))
    word = fit(entry.get("ask") if asking else entry.get("verb") or "AT WORK", 72)
    if width(word) + 4 + width(clock) > 72:
        clock = ""  # the word matters more
    label(d, x + 4, 103, word, ink)
    if clock:
        right(d, x + 75, 103, clock, ink)
    for i, line in enumerate(wrap(entry.get("detail"), 72)):
        label(d, x + 4, 111 + 8 * i, line, ink)


def office(spec, phase, figure=None):
    """One frame of the office: one agent with the room to herself, or both with half each.

    figure replaces the four-frame sprite: a picture for one agent alone, {agent: picture} for both."""
    scene = spec["scene"]
    shared = scene == "both"
    people = [("friday", 0, 80), ("eve", 80, 80)] if shared else [(scene.split("-")[0], 0, 160)]
    im = Image.new("RGB", (160, 128), "#11141e")
    d = ImageDraw.Draw(im)
    cast = []
    sky, occasion = spec.get("sky") or {}, (spec.get("occasion") or {}).get("kind")
    for who, x0, span in people:
        entry = spec.get(who) or {}
        asking = bool(entry.get("ask")) if shared else scene.endswith("-wait")
        cast.append((who, x0, span, entry, asking, MOTIF[who]))
        walls(d, x0, x0 + span - 1, room_palette(MOTIF[who], who, sky))
    glass = (64, 25, 96, 39) if shared else (8, 27, 34, 45)  # the one clear patch of wall in each layout
    garland(d, occasion, phase, (glass[0], glass[2]))
    window(im, glass, sky, phase)
    d = ImageDraw.Draw(im)
    if not shared:
        who = cast[0][0]
        furnishings(d, room_palette(MOTIF[who], who, sky))
    for who, x0, span, entry, asking, t in cast:
        loop = loop_for(entry, asking)
        # In the shared room the two face each other. A question card must stay readable, so it is never mirrored.
        turned = shared and who == "eve" and loop != "ask"
        smooth = figure.get(who) if isinstance(figure, dict) else figure
        if smooth is not None:
            picture = ImageOps.mirror(smooth) if turned else smooth
        else:
            picture = pose(f"{who}-{loop}", phase, mirror=turned)
        picture = room_sprite(picture, sky)
        im.paste(picture, (x0 + (span - 80) // 2, 18), picture)
    d = ImageDraw.Draw(im)
    for who, x0, span, entry, asking, t in cast:
        count = 0 if asking else min(int(entry.get("cups") or 0), 3 if shared else 4)
        if not shared:
            mugs(d, 8, 56, 8, count, t, phase)       # on the shelf
        elif who == "friday":
            mugs(d, 3, 94, 8, count, t, phase)       # on the floor, in her outer corner
        else:
            mugs(d, 151, 94, -8, count, t, phase)
        # Rails above and below the room.
        d.rectangle((x0, 0, x0 + span - 1, 20), fill=t["accent"] if asking else t["rail"])
        d.line((x0, 20, x0 + span - 1, 20), fill=t["accent"])
        ink = INK if asking else t["light"]
        if shared:
            label(d, 3 if who == "friday" else 95, 3, who.upper(), ink, 2)
            half_footer(d, x0, t, entry, asking)
        else:
            label(d, 6, 3, who.upper(), ink, 2)
            where = fit(entry.get("where"), 70)
            if asking:
                if phase % 2 == 0:
                    label(d, 150, 3, "!", INK, 2)
                if where:
                    right(d, 143, 8, where, INK)
                footer(d, t, clean(entry.get("ask")) or "YOUR TURN", entry.get("clock"), entry.get("detail"), loud=True)
            else:
                for i in range(3):
                    d.line((139 + i * 5, 13 - i * 2, 139 + i * 5, 14), fill=t["accent"] if (phase + i) % 4 else t["shadow"], width=3)
                if where:
                    right(d, 132, 8, where, t["accent"])
                footer(d, t, clean(entry.get("verb")) or "AT WORK", entry.get("clock"), entry.get("detail"))
        if asking and phase % 2 == 0:
            # A blinking frame, so "needs you" reads from across the room.
            d.rectangle((x0, 0, x0 + span - 1, 127), outline=t["light"])
            d.rectangle((x0 + 1, 1, x0 + span - 2, 126), outline=t["light"])
    if shared:
        if not any(asking for *_, asking, _ in cast):
            label(d, 77, 3, "+", "#f7eade", 2)
        d.line((80, 21, 80, 127), fill="#5f5161")
    return im


def office_frames(spec):
    return [office(spec, index) for index in range(4)], [BEAT] * 4


def change(a, b):
    """How far each pixel differs between two pictures: its summed RGB difference, capped at 255."""
    red, green, blue = ImageChops.difference(a, b).split()
    return ImageChops.add(ImageChops.add(red, green), blue)


def steady(pictures):
    """Soft edges shimmer by a shade or two every frame, which would triple the upload.

    Keep a pixel's shown colour until it has changed by more than HOLD, so no pixel is ever further off than
    that. A pixel back at its colour in the first frame is always shown exactly, so a small drift cannot leave a
    ghost on the resting pose and the loop closes on the picture it opened with."""
    shown = [pictures[0]]
    for picture in pictures[1:]:
        moved = change(picture, shown[-1]).point([255 * (value > HOLD) for value in range(256)])
        home = change(picture, pictures[0]).point([255] + [0] * 255)
        frame = shown[-1].copy()
        frame.paste(picture, mask=ImageChops.lighter(moved, home))
        shown.append(frame)
    return shown


def break_now(spec, when):
    """The break for this quarter hour: (name, painted). Neighbouring quarters differ if there is a choice.

    spec["pick"] is a choice made with the joystick: [when it was first pushed, steps from the break showing then]."""
    if spec.get("pick"):
        pushed, steps = spec["pick"]
        first = break_now(dict(spec, pick=None), datetime.fromtimestamp(pushed).astimezone())
        names = [name for _, _, names in STORIES for name in names] + ["window"]
        choice = [(name, True) for name in names if (LOOPS / f"idle-{name}.png").is_file()]
        choice += [(name, False) for name in BREAKS]
        return choice[(choice.index(first) + steps) % len(choice)]
    if when.tzinfo is not None:
        when = when.astimezone()
    hour = when.hour if when.hour >= 5 else when.hour + 24
    names = next(names for first, last, names in STORIES if first <= hour < last)
    if (spec.get("sky") or {}).get("weather") in WET and hour < 22:
        names = names + ("window",)
    painted = [name for name in names if (LOOPS / f"idle-{name}.png").is_file()]
    choice = [(name, True) for name in painted]
    if not painted or (hour < 22 and (len(painted) < 2 or not 11 <= hour < 18)):   # late at night one quiet scene is enough
        choice += [(name, False) for name in BREAKS]
    return choice[(when.toordinal() * 96 + when.hour * 4 + when.minute // 15) % len(choice)]


def smooth_break(spec, when):
    """(frames, milliseconds) for this quarter hour's story, or None for one of the old breaks."""
    name, painted = break_now(spec, when)
    figures = smooth_strip("idle-" + name, 160) if painted else []
    pace = PACE.get(name, FAST)
    whole = 4 * BEAT // pace                                    # frames in one round of the room's four beats
    length = -(-len(figures) // whole) * whole
    if not figures or length > SMOOTH_MAX:
        return None
    figures += [figures[-1]] * (length - len(figures))
    pictures = [lounge(spec, when, index * pace // BEAT % 4, (name, figure)) for index, figure in enumerate(figures)]
    return steady(pictures), [pace] * length


def smooth_frames(spec):
    """(frames, milliseconds) when everyone in the room has a smooth loop for what she is doing, otherwise None."""
    if spec["scene"] == "both":
        cast = {}
        for who in MOTIF:
            entry = spec.get(who) or {}
            cast[who] = shared_figures(f"{who}-{loop_for(entry, bool(entry.get('ask')))}", bool(entry.get("ask")))
        if not all(cast.values()):                      # one painted, one pixelled would look like a mistake
            return None
        length = -(-max(map(len, cast.values())) // ROUND) * ROUND
        if length > SMOOTH_MAX:
            return None
        cast = {who: fill_loop(figures, length) for who, figures in cast.items()}
        pictures = [office(spec, index * FAST // BEAT % 4, {who: figures[index] for who, figures in cast.items()})
                    for index in range(length)]
        return steady(pictures), [FAST] * length
    who, _, asking = spec["scene"].partition("-")
    if who not in MOTIF or asking not in ("", "wait"):  # a done card is a still
        return None
    figures = smooth_figures(f"{who}-{loop_for(spec.get(who) or {}, bool(asking))}")
    if not figures:
        return None
    pictures = [office(spec, index * FAST // BEAT % 4, figure) for index, figure in enumerate(figures)]
    return steady(pictures), [FAST] * len(pictures)


def lounge(spec, when, index, story=None):
    """Nobody is working: the two take a break together, and the footer keeps the time.

    story is (name, picture) for a painted break; otherwise one of the first two."""
    if when.tzinfo is not None:
        when = when.astimezone()
    t = DUSK
    sky = spec.get("sky") or {}
    room = room_palette(t, "lounge", sky)
    occasion = spec.get("occasion") or {}
    im = Image.new("RGB", (160, 128), "#11141e")
    d = ImageDraw.Draw(im)
    walls(d, 0, 159, room, seam=room["seam"])
    scene = story[0] if story else break_now(spec, when)[0]
    if not story and scene not in BREAKS:                       # its strip couldn't be used
        scene = BREAKS[when.minute // 15 % len(BREAKS)]
    x = BREAK_WINDOW.get(scene, 66)
    garland(d, occasion.get("kind"), index, (x, x + 28))
    window(im, (x, 26, x + 28, 42), sky, index)
    picture = room_sprite(story[1] if story else pose("idle-" + scene, index, frame_width=160), sky)
    im.paste(picture, (0, 18), picture)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 79, 20), fill=MOTIF["friday"]["rail"])
    d.rectangle((80, 0, 159, 20), fill=MOTIF["eve"]["rail"])
    d.line((0, 20, 79, 20), fill=MOTIF["friday"]["accent"])
    d.line((80, 20, 159, 20), fill=MOTIF["eve"]["accent"])
    label(d, 3, 3, "FRIDAY", MOTIF["friday"]["light"], 2)
    label(d, 77, 3, "+", t["ink"], 2)
    label(d, 95, 3, "EVE", MOTIF["eve"]["light"], 2)
    d.rectangle((0, 101, 159, 127), fill=t["rail"])
    d.line((0, 101, 159, 101), fill=t["line"])
    time, half = twelve(when)
    label(d, label(d, 6, 104, time, t["ink"], 3) + 1, 104, half, t["soft"])
    date = f"{when.day:02d} {MONTHS[when.month - 1]}"
    if occasion.get("label"):
        # The occasion takes the weekday's place: a name beside a cake, or the greeting.
        name = fit(occasion["label"], 56 if occasion.get("kind") == "birthday" else 66)
        right(d, 153, 105, name, "#ffcf5c")
        if occasion.get("kind") == "birthday":
            cake(d, 153 - width(name) - 12, 103, index)
        right(d, 153, 116, WEEKDAYS[when.weekday()] + " " + date, t["soft"])
    else:
        right(d, 153, 105, WEEKDAYS[when.weekday()], t["soft"])
        right(d, 153, 116, date, t["soft"])
    return im


def house_event(entry, phase, when, figure=None):
    """A doorbell or a parcel: the two act it out in the house's own colours, with the news below."""
    t = HOUSE
    room = {"wall": "#16384a", "lower": "#102c3b", "floor": "#0a1c26", "shadow": t["line"]}
    im = Image.new("RGB", (160, 128), "#11141e")
    d = ImageDraw.Draw(im)
    walls(d, 0, 159, room)
    picture = figure or pose("event-" + EVENTS[entry.get("icon")], phase, frame_width=160)
    im.paste(picture, (0, 18), picture)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 159, 20), fill=t["accent"])
    label(d, 6, 3, fit(entry.get("source") or "HOME", 90, 2), INK, 2)
    right(d, 153, 7, " ".join(twelve(when)), INK)
    d.rectangle((0, 101, 159, 127), fill=t["accent"])
    label(d, 6, 102, fit(entry.get("title") or "NOTICE", 148, 2), INK, 2)
    label(d, 6, 118, fit(entry.get("detail"), 148), INK)
    if phase % 2 == 0:
        d.rectangle((0, 0, 159, 127), outline=t["light"])
        d.rectangle((1, 1, 158, 126), outline=t["light"])
    return im


def smooth_event(spec, when):
    """(frames, milliseconds) for a doorbell or a parcel with a painted strip, otherwise None."""
    entry = spec.get("notice") or {}
    figures = smooth_strip("event-" + EVENTS[entry["icon"]], 160) if entry.get("icon") in EVENTS else []
    length = -(-len(figures) // ROUND) * ROUND
    if not figures or length > SMOOTH_MAX:
        return None
    figures += [figures[-1]] * (length - len(figures))
    pictures = [house_event(entry, index * FAST // BEAT % 4, when, figure) for index, figure in enumerate(figures)]
    return pictures, [FAST] * length                            # drawn with few colours, so steady() has nothing to save


# ---- The finished turn keeps the portrait: a face, a tick on her monitor, and how long ago.
def backdrop(d, theme):
    d.rectangle((0, 20, 159, 104), fill=theme["room"])
    d.rectangle((5, 26, 153, 88), outline=theme["line"])
    d.line((6, 30, 152, 30), fill=theme["line"])
    d.line((6, 79, 152, 79), fill=theme["line"])
    for i in (32, 68, 111):
        d.line((i, 30, i, 79), fill=theme["line"])
    d.rectangle((0, 90, 159, 103), fill="#252331")
    d.line((0, 90, 159, 90), fill=theme["shadow"])
    d.line((0, 99, 159, 99), fill="#383040")


def monitor(d, theme):
    x, y = 93, 48
    d.rectangle((x + 3, y + 2, x + 48, y + 37), fill="#10141e")
    d.rectangle((x, y, x + 45, y + 34), fill=theme["shadow"])
    d.rectangle((x + 1, y + 1, x + 44, y + 32), fill="#343445")
    d.line((x + 2, y + 1, x + 43, y + 1), fill=theme["accent"])
    d.rectangle((x + 4, y + 4, x + 40, y + 27), fill=theme["screen"])
    d.rectangle((x + 17, y + 35, x + 27, y + 39), fill="#494251")
    d.rectangle((x + 12, y + 39, x + 32, y + 41), fill=theme["shadow"])
    d.line((104, 64, 111, 71, 126, 56), fill=theme["light"], width=3)  # the tick
    d.polygon(((89, 92), (132, 92), (136, 95), (85, 95)), fill="#686374")


def footer(d, t, verb, clock, detail, loud=False):
    """A big word readable at arm's length, how long it has been, and one small line saying which chat."""
    d.rectangle((0, 101, 159, 127), fill=t["accent"] if loud else t["screen"])
    d.line((0, 101, 159, 101), fill=t["accent"])
    ink = INK if loud else t["light"]
    clock = clean(clock)
    y = 102 if loud else 103  # the loud frame has a border to stay clear of
    label(d, 6, y, fit(verb, 146 - (width(clock, 2) + 8 if clock else 0), 2), ink, 2)
    if clock:
        right(d, 153, y, clock, ink, 2)
    label(d, 6, y + 16, fit(detail, 148), ink)


def done_card(who, entry):
    t = MOTIF[who]
    im = Image.new("RGB", (160, 128), "#11141e")
    d = ImageDraw.Draw(im)
    backdrop(d, t)
    face = portrait(who)
    im.paste(face, (6, 19), face)
    d = ImageDraw.Draw(im)
    monitor(d, t)
    d.rectangle((0, 0, 159, 20), fill=t["rail"])
    d.line((0, 20, 159, 20), fill=t["accent"])
    label(d, 6, 3, who.upper(), t["light"], 2)
    where = fit(entry.get("where"), 70)
    if where:
        right(d, 153, 8, where, t["accent"])
    footer(d, t, "DONE", entry.get("clock"), entry.get("detail"))
    return im


def bell(d,t,phase):
    swing=(-2,0,2,0)[phase%4]
    d.polygon(((80,26),(70,34),(67,52),(62,56),(98,56),(93,52),(90,34)),fill=t["accent"])
    d.rectangle((60,56,100,59),fill=t["light"])
    d.ellipse((76+swing,59,84+swing,66),fill=t["light"])
    if phase%2==0:
        d.arc((44,30,64,56),110,250,fill=t["light"])
        d.arc((96,30,116,56),290,70,fill=t["light"])

def parcel(d,t,phase):
    d.rectangle((60,32,100,62),fill=t["accent"],outline=t["light"])
    d.rectangle((77,32,83,62),fill=t["light"])
    d.line((61,42,99,42),fill=t["shadow"])
    if phase%2==0: d.line((54,65,106,65),fill=t["light"])

def notice_mark(d,t,phase):
    d.ellipse((62,27,98,63),outline=t["accent"],width=3)
    if phase%2==0: label(d,79,35,"!",t["light"],3)

NOTICE_ICONS = {"bell":bell,"box":parcel,"info":notice_mark}


def notice(entry,phase,when):
    """A house alert takes the whole screen in its own colours, so it never looks like either agent."""
    t=HOUSE
    im=Image.new("RGB",(160,128),t["room"]);d=ImageDraw.Draw(im)
    d.rectangle((0,0,159,19),fill=t["accent"])
    label(d,6,3,fit(entry.get("source") or "HOME",90,2),INK,2)
    right(d,153,7," ".join(twelve(when)),INK)
    NOTICE_ICONS.get(entry.get("icon"),notice_mark)(d,t,phase)
    title=clean(entry.get("title")) or "NOTICE"
    size=2 if width(title,2)<=150 else 1
    centre(d,74 if size==2 else 78,fit(title,150,size),t["light"],size)
    lines=[""]
    for word in clean(entry.get("detail")).split():
        trial=(lines[-1]+" "+word).strip()
        if width(trial)<=150: lines[-1]=trial
        elif len(lines)<2: lines.append(fit(word,150))
        else: break
    for i,line in enumerate(lines):
        centre(d,96+11*i,line,t["accent"])
    if phase%2==0:
        d.rectangle((0,0,159,127),outline=t["accent"]);d.rectangle((1,1,158,126),outline=t["accent"])
    return im


def frames(spec,when=None):
    """Return (frames, milliseconds per frame) for a scene spec."""
    when=when or datetime.now().astimezone()
    scene=spec["scene"]
    if scene=="sync":
        return [idle_clock(when,scene)],[1000]
    if scene=="idle":
        return [lounge(spec,when,i) for i in range(4)],[800]*4
    if scene=="notice":
        entry=spec.get("notice") or {}
        draw=house_event if entry.get("icon") in EVENTS else notice
        return [draw(entry,p,when) for p in range(4)],[450]*4
    if scene.endswith("-done"):
        who=scene.split("-")[0]
        return [done_card(who,spec.get(who) or {})],[1000]
    return office_frames(spec)


def save_gif(imgs,path,durations):
    imgs[0].save(path,save_all=True,append_images=imgs[1:],duration=durations,loop=0,disposal=1,optimize=True)


def save(spec,path,when=None):
    painted={"idle":smooth_break,"notice":smooth_event}.get(spec["scene"])
    smooth=painted(spec,when or datetime.now().astimezone()) if painted else smooth_frames(spec)
    if smooth:
        # A GIF's 256 colours would band the soft edges, so these travel as an animated PNG.
        imgs,durations=smooth
        imgs[0].save(path,format="PNG",save_all=True,append_images=imgs[1:],duration=durations,loop=0)
        return
    imgs,durations=frames(spec,when)
    if len(imgs)==1: imgs[0].save(path)
    else: save_gif(imgs,path,durations)


SAMPLES = (
    {"scene":"idle","sky":{"light":"night","weather":"clear"}},
    {"scene":"idle","sky":{"light":"day","weather":"snow"},"occasion":{"kind":"birthday","label":"Sam"}},
    {"scene":"friday","friday":{"verb":"CODING","clock":"12M","detail":"Redesign local photo cleanup","where":"CODEX"},"sky":{"light":"day","weather":"clear"}},
    {"scene":"eve","eve":{"verb":"BROWSING","clock":"34M","detail":"Divoom MiniToo Mac setup","where":"DESKTOP","cups":2},"sky":{"light":"night","weather":"rain"}},
    {"scene":"eve","eve":{"verb":"HOME","clock":"2M","detail":"Kitchen lights schedule","where":"IPHONE"},"sky":{"light":"dusk","weather":"clear"}},
    {"scene":"friday","friday":{"verb":"THINKING","clock":"1M","detail":"Fix kitchen trash cabinet rail","where":"CODEX"},"sky":{"light":"day","weather":"partly"}},
    {"scene":"eve","eve":{"verb":"DELEGATED","clock":"6M","detail":"Overnight reports","where":"DESKTOP"},"sky":{"light":"day","weather":"cloudy"}},
    {"scene":"friday","friday":{"verb":"HOMELAB","clock":"9M","detail":"Investigate Mac network drops","where":"CODEX"},"sky":{"light":"night","weather":"storm"}},
    {"scene":"eve","eve":{"verb":"MAIL","clock":"3M","detail":"Overnight reports","where":"DESKTOP"},"sky":{"light":"day","weather":"fog"}},
    {"scene":"friday","friday":{"verb":"PRINTER","clock":"1H","detail":"Lack table brackets","where":"CODEX","cups":4},"sky":{"light":"dusk","weather":"partly"}},
    {"scene":"eve","eve":{"verb":"READING","clock":"5M","detail":"Find the Costco receipt","where":"TELEGRAM"},"sky":{"light":"day","weather":"clear"},"occasion":{"kind":"eid","label":"Eid Mubarak"}},
    {"scene":"both","friday":{"verb":"CODING","clock":"32M","detail":"Redesign local photo cleanup","cups":2},
     "eve":{"verb":"READING","clock":"4M","detail":"Divoom MiniToo Mac setup"},"sky":{"light":"day","weather":"rain"}},
    {"scene":"both","friday":{"verb":"SEARCHING","clock":"3M","detail":"Identify Prime Visa charge"},
     "eve":{"ask":"QUESTION","clock":"1M","detail":"Divoom MiniToo Mac setup"},"sky":{"light":"night","weather":"clear"}},
    {"scene":"eve-wait","eve":{"ask":"APPROVE?","clock":"2M","detail":"Restart Home Assistant","where":"IPHONE"},"sky":{"light":"day","weather":"wind"}},
    {"scene":"eve-done","eve":{"clock":"3M AGO","detail":"Divoom MiniToo Mac setup","where":"DESKTOP"}},
    {"scene":"idle","sky":{"light":"dusk","weather":"clear"},"occasion":{"kind":"eid","label":"Eid Mubarak"}},
    {"scene":"notice","notice":{"title":"DOORBELL","detail":"Someone is at the front door","icon":"bell"}},
    {"scene":"notice","notice":{"title":"PACKAGE","detail":"At the front door","icon":"box"}},
    {"scene":"notice","notice":{"title":"Phone case","detail":"Delivered this afternoon","icon":"info","source":"EVE"}},
)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spec",type=json.loads,help="scene spec as JSON")
    parser.add_argument("--out",type=Path,help="where to write the scene (.gif, or .png for a still)")
    args=parser.parse_args()
    if args.spec:
        if not args.out: parser.error("--spec needs --out")
        save(args.spec,args.out)
        raise SystemExit
    now=datetime.now().astimezone()
    samples=[]; showcase=[]
    for number,spec in enumerate(SAMPLES):
        # Step a quarter hour per sample so the break scenes show both of their settings.
        imgs,durations=frames(spec,now.replace(minute=(number*15)%60))
        samples.append(imgs[0])
        # Every scene gets about three seconds of its loop, on the common beat.
        beat=[img for img,ms in zip(imgs,durations) for _ in range(max(1,round(ms/BEAT)))]
        showcase.extend((beat*8)[:8])
    save_gif(showcase,ROOT/"desk-demo.gif",[BEAT]*len(showcase))
    # The iPhone picker crops the center 80–84% of square GIFs.
    square_showcase = []
    for frame in showcase:
        square = Image.new("RGB", (200, 200), "#11141e")
        square.paste(frame, (20, 36))
        square_showcase.append(square)
    save_gif(square_showcase, ROOT/"Desk Duo.gif", [BEAT]*len(square_showcase))
    save_gif([frame.resize((480,384),RES.NEAREST) for frame in showcase],ROOT/"desk-preview.gif",[BEAT]*len(showcase))
    rows=(len(samples)+3)//4
    sheet=Image.new("RGB",(160*4+12*5,128*rows+12*(rows+1)),"#080b12")
    for i,pic in enumerate(samples):
        sheet.paste(pic,(12+(i%4)*172,12+(i//4)*140))
    sheet=sheet.resize((sheet.width*2,sheet.height*2),RES.NEAREST)
    sheet.save(ROOT/"contact-sheet.png")