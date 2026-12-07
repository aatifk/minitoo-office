#!/usr/bin/env python3
"""Render the MiniToo idle clock. Usage: python idle.py OUTPUT.png [ISO_DATETIME]."""
import argparse
from datetime import datetime

from PIL import Image, ImageDraw
from pixel_font import FONT, label

INK = "#c7f6ff"
BG = "#071a44"
GOLD = "#ffda83"
LILAC = "#e8c8ff"
SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abdeg", "3": "abcdg", "4": "bcfg",
    "5": "acdfg", "6": "acdefg", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}
WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

def twelve(when):
    """The time in 12-hour form: ("9:05", "PM")."""
    return f"{when.hour % 12 or 12}:{when.minute:02d}", "AM" if when.hour < 12 else "PM"


def horizontal(y):
    return [(4,y+3),(7,y),(22,y),(25,y+3),(22,y+6),(7,y+6)]

def vertical(x,y):
    return [(x+3,y),(x+6,y+3),(x+6,y+15),(x+3,y+18),(x,y+15),(x,y+3)]

SHAPES = {
    "a":horizontal(0), "g":horizontal(20), "d":horizontal(40),
    "f":vertical(1,4), "b":vertical(22,4), "e":vertical(1,24), "c":vertical(22,24),
}

def text_width(value):
    return sum(len(FONT[ch].split("/")[0])+1 for ch in value)-1

def idle_clock(when, status="idle"):
    """Use local wall time and date. An aware datetime is converted to host time."""
    if when.tzinfo is not None:
        when=when.astimezone()
    im=Image.new("RGB",(160,128),BG)
    d=ImageDraw.Draw(im)
    d.rectangle((2,2,157,125),outline="#285aa4")
    d.rectangle((3,3,156,21),fill="#183777")
    d.rectangle((3,3,77,21),fill="#521b31")
    d.line((3,21,77,21),fill="#a43c45")
    d.rectangle((93,3,156,21),fill="#362146")
    d.line((93,21,156,21),fill="#79499c")
    label(d,8,6,"FRIDAY",GOLD,2)
    label(d,82,6,"+",INK,2)
    label(d,95,6,"EVE",LILAC,2)
    d.rectangle((8,27,151,94),fill="#0c2859",outline="#3478ac")
    # Recessed display edge, with a separate inner field for the seven-segment digits.
    d.rectangle((11,30,148,91),fill="#091f48",outline="#193c6d")
    time_digits=twelve(when)[0].replace(":","").rjust(4)
    for digit,x in zip(time_digits,(13,43,82,112)):
        for segment,shape in SHAPES.items():
            color=INK if segment in SEGMENTS.get(digit,"") else "#112d53"
            d.polygon([(x+dx,38+dy) for dx,dy in shape],fill=color)
    d.rectangle((76,52,79,55),fill="#72cfef")
    d.rectangle((76,69,79,72),fill="#72cfef")
    d.line((7,101,152,101),fill="#27558c")
    date=f"{WEEKDAYS[when.weekday()]} {when.day:02d} {MONTHS[when.month-1]} {when.year}"
    label(d,9,110,date,"#b3d6f7")
    label(d,137,30,twelve(when)[1],"#72cfef")
    d.rectangle((111,106,149,120),fill="#163a59",outline="#317387")
    label(d,130-text_width(status.upper())//2,110,status.upper(),INK)
    return im

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("when",nargs="?",type=datetime.fromisoformat)
    parser.add_argument("--status", choices=("idle","sync"), default="idle")
    args=parser.parse_args()
    idle_clock(args.when or datetime.now().astimezone(), args.status).save(args.output)