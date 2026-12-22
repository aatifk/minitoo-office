"""The MiniToo's play/pause key and joystick, put to work by the watcher (Python 3.9). See README.md, Buttons."""
import json
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import quote, urlencode

HELPER = Path(__file__).resolve().parent / "transport/buttons"
CONNECTIONS = Path.home() / "Library/Application Support/Hermes/connections.json"
DEVICE = json.dumps({"VendorID": 0x4c4a, "ProductID": 0x4e55})
USAGE = {"play": 0xCD, "prev": 0xB6, "next": 0xB5}
NOTHING = 0x700000000        # a keyboard usage that types nothing: macOS drops a key mapped to it
SEATS = ("friday", "eve")    # left to right, as they sit on the screen
PROFILES = {"friday": "friday", "eve": "default"}
FOCUS = 60                   # seconds a chat picked with the joystick stays up
CHOSEN = 600                 # seconds a break picked with the joystick stays up


class Buttons:
    """Presses from the helper, and which keys macOS should leave to us. Without the helper, nothing changes."""

    def __init__(self, wake):
        self.wake, self.playing = wake, False
        self._lock, self._presses, self._claimed, self._fresh = threading.Lock(), [], frozenset(), True
        self._helper = subprocess.Popen([str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._read, name="desk-buttons", daemon=True).start()

    def _read(self):
        for line in self._helper.stdout:
            self.heard(line.strip())
        print("The button helper has stopped", file=sys.stderr, flush=True)

    def heard(self, word):
        with self._lock:
            if word in USAGE:
                if word not in self._claimed:
                    return                      # macOS has already acted on it
                self._presses.append(word)
            elif word == "attached":
                self._fresh = True              # a replug or the KVM brings a new device without our mapping
            elif word.startswith("audio "):
                self.playing = word == "audio 1"
            else:
                if word.startswith("open ") and word != "open 0x0":
                    print("The buttons can't be read:", word, file=sys.stderr, flush=True)
                return
        self.wake.set()

    def take(self):
        with self._lock:
            presses, self._presses = self._presses, []
        return presses

    def claim(self, keys):
        """Have macOS ignore exactly these keys. The helper still hears them."""
        keys = frozenset(keys)
        with self._lock:
            if keys == self._claimed and not self._fresh:
                return
            self._claimed, self._fresh = keys, False
        mapping = [{"HIDKeyboardModifierMappingSrc": 0xC00000000 + USAGE[key], "HIDKeyboardModifierMappingDst": NOTHING}
                   for key in sorted(keys)]
        try:
            subprocess.run(["/usr/bin/hidutil", "property", "--matching", DEVICE, "--set",
                            json.dumps({"UserKeyMapping": mapping})], capture_output=True, timeout=5, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            print("Could not take over the buttons:", exc, file=sys.stderr, flush=True)

    def close(self):
        self.claim(())
        self._helper.stdin.close()


def cards(states):
    """Every chat that is working or asking, in screen order: (agent, place in her list, chat)."""
    found = []
    for agent in SEATS:
        state = states[agent]
        if state["state"] in ("busy", "waiting"):
            threads = (state.get("threads") if state["state"] == "busy" else None) or [state]
            found += [(agent, place, name(thread)) for place, thread in enumerate(threads)]
    return found


def name(card):
    return card.get("id") or card.get("title") or ""


def link(agent, entry):
    """The address that opens a chat on this Mac, or None when it isn't known."""
    chat = entry.get("chat")
    if not chat:
        return None
    if entry.get("where", "").startswith("CODEX"):
        return "codex://threads/" + quote(chat, safe="")
    owner = {"profile": PROFILES[agent]}
    try:
        primary = json.loads(CONNECTIONS.read_text())["primary"]
        if primary != "local":
            owner = dict(connection=primary, **owner)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "hermes://open/%s?%s" % (quote(chat, safe=""), urlencode(owner))


class Remote:
    """What the user has picked with the buttons, laid over what the display would show by itself."""

    def __init__(self):
        self.focus, self.focus_until = None, 0.0
        self.story, self.story_until = None, 0.0     # [when it was first pushed, steps from that moment's break]
        self.dismissed, self.asking = {}, set()

    def present(self, states):
        """The states without a finished turn the user has already waved away."""
        return {agent: {"state": "idle"} if state["state"] == "done" and self.dismissed.get(agent) == state.get("since")
                else state for agent, state in states.items()}

    def view(self, states, now):
        """(states, place) to draw: the picked chat alone, or everything. place is None unless one is picked."""
        states = self.present(states)
        asking = {(agent, state.get("since")) for agent, state in states.items() if state["state"] == "waiting"}
        if asking - self.asking or now >= self.focus_until:
            self.focus = None                        # a new question brings everyone back
        self.asking = asking
        for agent, place, chat in cards(states):
            if (agent, chat) == self.focus:
                return {other: state if other == agent else {"state": "idle"} for other, state in states.items()}, place
        self.focus = None
        return states, None

    def dress(self, spec, now):
        """Name the break the user chose, for the renderer. Work clears the choice."""
        if spec["scene"] != "idle" or now >= self.story_until:
            self.story = None
        elif self.story:
            spec["pick"] = list(self.story)
        return spec

    def claims(self, states, notice, playing):
        """The keys that are ours now. The rest stay the Mac's media keys."""
        if notice:
            return {"play", "prev", "next"}
        states = self.present(states)
        kinds = {state["state"] for state in states.values()}
        if playing:
            return {"play"} if "waiting" in kinds else set()
        found = cards(states)
        if found:
            return {"play", "prev", "next"} if len(found) > 1 else {"play"}
        if "done" in kinds:
            return {"play", "prev", "next"}
        return set() if "unknown" in kinds else {"prev", "next"}

    def press(self, key, states, notice, spec, now):
        """Act on one press, given what is on the screen. Returns "clear", an address to open, or None."""
        if notice:
            return "clear"
        spec = spec or {"scene": ""}
        shown = {agent: spec[agent] for agent in SEATS if spec.get(agent)}
        if key == "play":
            if not shown:
                return None
            agent = max(shown, key=lambda a: (bool(shown[a].get("ask")), states[a].get("since") or 0))
            return link(agent, shown[agent])
        step = 1 if key == "next" else -1
        found = [(agent, chat) for agent, _, chat in cards(states)]
        if found:
            seen = [(agent, entry.get("chat") or entry.get("detail")) for agent, entry in shown.items()]
            seen = [card for card in seen if card in found]
            if self.focus not in found and len(seen) > 1:
                self.focus = seen[-1] if step > 0 else seen[0]      # lean towards the one on that side
            else:
                start = self.focus if self.focus in found else seen[0] if seen else found[-step]
                self.focus = found[(found.index(start) + step) % len(found)]
            self.focus_until = now + FOCUS
        elif spec["scene"].endswith("-done"):
            agent = spec["scene"].split("-")[0]
            self.dismissed[agent] = states[agent].get("since")
        elif spec["scene"] == "idle":
            if not self.story or now >= self.story_until:
                self.story = [now, 0]
            self.story[1] += step
            self.story_until = now + CHOSEN
        return None
