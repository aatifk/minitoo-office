"""Resident scene catalogue, loop scheduling and last-submitted titles (Python 3.9)."""
import json
import random
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

CATALOGUE = Path(__file__).with_name("catalogue.json")
LOOP = 120 * 42 / 1000
# Tolerate scheduling jitter, but skip a seam rather than cut well into a clip.
SEAM_TOLERANCE = .10
AGENTS = ("eve", "friday")  # Eve wins a simultaneous question


def load_catalogue(path=CATALOGUE):
    """Only IDs reserved by this desk project can be enabled for resident writes."""
    try:
        book = json.loads(path.read_text())
    except FileNotFoundError:
        return None, {}
    ids, available = set(), {}
    try:
        device_id = book["device_id"]
        if type(device_id) is not int or device_id <= 0:
            raise ValueError("Invalid resident device ID")
        for name, variants in book["scenes"].items():
            for variant in variants:
                clock_id = variant["clock_id"]
                if (type(clock_id) is not int or not 2101 <= clock_id <= 2243 or clock_id % 10 not in (1, 2, 3)
                        or clock_id in ids or type(variant["resident"]) is not bool
                        or type(variant["weight"]) is not int or variant["weight"] <= 0
                        or not isinstance(variant["title"], str) or not variant["title"]):
                    raise ValueError("Invalid resident variant for " + name)
                ids.add(clock_id)
                if variant["resident"]:
                    available.setdefault(name, []).append(variant)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid resident catalogue") from exc
    return device_id, available


TITLE_WIDTH = 24
DANGLING = {"A", "AN", "AND", "AT", "BY", "FOR", "FROM", "IN", "OF", "ON", "OR", "THE", "TO", "WITH", "-", "&", "+", "/"}


def clean_title(title):
    """One short line of capitals the speaker can draw; fold accents, strip controls, end on a whole word."""
    ascii_title = unicodedata.normalize("NFKD", title.upper()).encode("ascii", "ignore").decode("ascii")
    words = re.sub(r"[^A-Z0-9&+/'?.:-]", " ", ascii_title).split()
    if not words:
        return ""
    if len(words[0]) >= TITLE_WIDTH:
        return words[0][:TITLE_WIDTH]
    kept = []
    for word in words:
        if len(" ".join(kept + [word])) > TITLE_WIDTH:
            break
        kept.append(word)
    while len(kept) > 1 and kept[-1] in DANGLING:
        kept.pop()
    return " ".join(kept)


def choose(states, notice, now, catalogue):
    """A ready resident scene and its variants, or None to keep the live renderer."""
    if notice:
        return None
    waiting = [agent for agent in AGENTS if states[agent]["state"] == "waiting"]
    busy = [agent for agent in AGENTS if states[agent]["state"] == "busy"]
    title = ""
    if waiting:
        agent = max(waiting, key=lambda name: states[name].get("since") or 0)
        scene = agent + "-ask"
    elif len(busy) == 2:
        scene = "shared-office"
    elif busy:
        agent = busy[0]
        scene = agent + "-" + (states[agent].get("kind") or "chat")
        if scene not in catalogue:
            scene = agent + "-chat"  # e.g. Eve on mail: no mail desk of her own, so her general scene
        title = states[agent].get("title") or ""
    elif all(states[agent]["state"] == "idle" for agent in AGENTS):
        scene = ("idle-lounge", "idle-chess")[(now.hour * 60 + now.minute) // 15 % 2]
    else:
        return None  # preserve done and sync
    variants = catalogue.get(scene)
    if variants:
        return {"scene": scene, "text": clean_title(title) or clean_title(variants[0]["title"])}, variants
    return None


class Rotation:
    def __init__(self, pick=random.choices):
        self.pick = pick
        self.reset()

    def reset(self):
        """A fresh connection needs a face selection regardless of what was shown before."""
        self.selected_at = self.boundary = None
        self.interrupt()

    def interrupt(self):
        """A live upload replaces the face, without lifting the selection rate limit."""
        self.scene = self.clock_id = None

    def due(self, scene):
        if self.scene == scene:
            return self.boundary
        return None if self.selected_at is None else self.selected_at + LOOP

    def target(self, scene, variants, now):
        """Start with work; sample once at each later seam, not on every status poll."""
        due = self.due(scene)
        if due is not None and now < due:
            return None
        if self.scene != scene:
            return variants[0]
        if now - due > SEAM_TOLERANCE:
            self.boundary = due + (int((now - due) / LOOP) + 1) * LOOP
            return None
        self.boundary += LOOP
        return self.pick(variants, weights=[v["weight"] for v in variants], k=1)[0]

    def selected(self, scene, clock_id, now):
        self.scene, self.clock_id, self.selected_at = scene, clock_id, now
        self.boundary = now + LOOP


class TextCache:
    def __init__(self, path):
        self.path = path
        try:
            stored = json.loads(path.read_text())
            self.last = {key: value for key, value in stored.items() if isinstance(value, str)}
        except (OSError, ValueError, AttributeError):
            self.last = {}

    def changed(self, clock_id, text):
        return self.last.get(str(clock_id)) != text

    def submitted(self, clock_id, text):
        """No device acknowledgement exists; remember a successful local submission only."""
        self.last[str(clock_id)] = text
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
                staged = Path(stream.name)
                try:
                    json.dump(self.last, stream, sort_keys=True)
                    stream.write("\n")
                    stream.close()
                    staged.replace(self.path)
                finally:
                    staged.unlink(missing_ok=True)
        except OSError as exc:
            # Do not repeatedly write the card if local persistence has a problem.
            print(f"Could not save MiniToo text cache: {exc}", file=sys.stderr, flush=True)
