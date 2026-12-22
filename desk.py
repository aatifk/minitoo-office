#!/usr/bin/env python3
"""Drive the MiniToo from Eve and Friday's activity and house notices, or play the artwork as a demo."""
import argparse
import datetime
from contextlib import closing, suppress
import fcntl
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
import os
import re
from pathlib import Path
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import wave

from buttons import Buttons, HELPER, Remote
from events.status import current, snapshots
from resident import Rotation, TextCache, choose as choose_resident, load_catalogue

ROOT = Path(__file__).resolve().parent
DISPLAY = ROOT / "transport/display.py"
ART = ROOT / "art"
RUNTIME = ROOT / "controller"
PYTHON = ROOT / "transport/.venv/bin/python"
VERIFIED = RUNTIME / "verified-display.json"
FIFO = ROOT / "transport/upstream/runtime/commands.fifo"
LAST_TRANSFER = RUNTIME / "last-transfer.json"
TRANSPORTS = ("send", "send-square", "send-compat")
AGENTS = ("eve", "friday")  # Eve wins a simultaneous tie
CLOCKS = ("idle", "sync")  # scenes that show the time, redrawn every minute
REFRESH = 30         # seconds an agent scene stays up before it is redrawn for a new verb or minute
NOTICE_PORT = 18840  # house notices are posted here; see README.md
WEATHER = RUNTIME / "weather.json"    # Home Assistant's last weather report, for the office window
OCCASIONS = ROOT / "occasions.json"   # days the office is decorated
WEATHERS = {"sunny": "clear", "clear-night": "clear", "partlycloudy": "partly", "cloudy": "cloudy", "fog": "fog",
            "rainy": "rain", "pouring": "pour", "hail": "pour", "lightning": "storm", "lightning-rainy": "storm",
            "snowy": "snow", "snowy-rainy": "snow", "windy": "wind", "windy-variant": "wind"}
CHIMES = {"eve": (659.26, 987.77), "friday": (783.99, 523.25)}  # two notes each: Eve rises, Friday falls
LAST_CHIME = RUNTIME / "last-chime.json"
URGENT = RUNTIME / "urgent"  # touched for a new question or notice; transport/display.py reads it
NOTICE_ACCESS = ROOT / "notice-access.json"


def verified_target():
    try:
        settings = json.loads(VERIFIED.read_text())
        transport, address = settings["transport"], settings["address"]
    except FileNotFoundError:
        return None
    except (KeyError, TypeError) as exc:
        raise ValueError("Incomplete MiniToo transport settings") from exc
    if transport not in TRANSPORTS or not isinstance(address, str) or not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
        raise ValueError("Invalid verified MiniToo transport or address")
    return transport, address


def elapsed(since, now):
    """Whole minutes since a moment, or None when the moment is unknown."""
    return max(0, int((now - since) // 60)) if since else None


def span(since, now):
    """How long, in the three characters the display has room for: blank, 4M, 59M, 2H."""
    minutes = elapsed(since, now)
    if not minutes:
        return ""
    return "%dM" % minutes if minutes < 60 else "%dH" % (minutes // 60)


def words(state, now, turn=0):
    """The text one agent's status puts on the display. Several working chats take turns, one per redraw."""
    threads = state.get("threads") or []
    if state["state"] == "busy" and len(threads) > 1:
        pick = turn % len(threads)
        state = dict(state, **threads[pick])
        count = " %d/%d" % (pick + 1, len(threads))
    else:
        count = " +%d" % state["more"] if state.get("more") else ""
    where = ((state.get("where") or "") + count).strip()
    entry = {"detail": state.get("title") or "", "where": where, "chat": state.get("id") or ""}
    if state["state"] == "waiting":
        entry.update(ask=state.get("ask") or "YOUR TURN", clock=span(state.get("since"), now))
    elif state["state"] == "done":
        minutes = elapsed(state.get("since"), now)
        entry["clock"] = "%dM AGO" % minutes if minutes else "NOW"
    else:
        entry.update(verb=state.get("verb") or "AT WORK", clock=span(state.get("since"), now),
                     cups=(elapsed(state.get("since"), now) or 0) // 15)  # a mug per quarter hour
    return entry


def sky_now(now=None):
    """What the office window shows: light from the sun's height, weather from Home Assistant's last report."""
    now = now or time.time()
    report = {}
    try:
        saved = json.loads(WEATHER.read_text())
        if now - saved["time"] < 3 * 3600:
            report = saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    elevation = report.get("elevation")
    if isinstance(elevation, (int, float)):
        light = "day" if elevation > 4 else "dusk" if elevation > -6 else "night"
    else:  # no recent report: go by the clock, with a clear sky
        hour = time.localtime(now).tm_hour
        light = "day" if 8 <= hour < 17 else "dusk" if hour in (7, 17) else "night"
    return {"light": light, "weather": WEATHERS.get(report.get("condition"), "clear")}


def occasion_today(now=None):
    """Today's entry in occasions.json, such as a birthday or Eid, or None."""
    day = datetime.date.fromtimestamp(now or time.time())
    try:
        book = json.loads(OCCASIONS.read_text())
        entry = (book.get("dates") or {}).get(day.isoformat()) or (book.get("yearly") or {}).get(day.strftime("%m-%d"))
    except (OSError, ValueError, AttributeError):
        return None
    return entry if isinstance(entry, dict) and entry.get("kind") else None


def dressed(spec, now):
    """Add what every room scene shares: the sky in the window and today's decorations."""
    spec["sky"] = sky_now(now)
    occasion = occasion_today(now)
    if occasion:
        spec["occasion"] = {"kind": occasion["kind"], "label": str(occasion.get("label") or "")[:24]}
    return spec


def plan(states, notice=None, now=None, turn=0):
    """Choose the scene and its words. A notice beats the office, which beats a finished turn."""
    now = now or time.time()
    if notice:
        return {"scene": "notice", "notice": notice}
    active = [agent for agent in AGENTS if states[agent]["state"] in ("busy", "waiting")]
    if len(active) == 2:
        # The shared room: each half shows its own agent, working or holding up her question.
        return dressed({"scene": "both", "eve": words(states["eve"], now, turn), "friday": words(states["friday"], now, turn)}, now)
    if active:
        agent = active[0]
        return dressed({"scene": agent + ("-wait" if states[agent]["state"] == "waiting" else ""),
                        agent: words(states[agent], now, turn)}, now)
    done = [agent for agent in AGENTS if states[agent]["state"] == "done"]
    if done:
        agent = max(done, key=lambda name: states[name].get("since") or 0)
        return {"scene": agent + "-done", agent: words(states[agent], now, turn)}
    if any(states[agent]["state"] == "unknown" for agent in AGENTS):
        return {"scene": "sync"}
    return dressed({"scene": "idle"}, now)


def identity(spec):
    """The scene and who in it is asking. A change here is sent at once; a change of words can wait."""
    return [spec["scene"]] + [bool((spec.get(agent) or {}).get("ask")) for agent in AGENTS]


def caption(spec):
    """One line for the transfer log, such as 'eve BROWSING 4M'."""
    if "clock_id" in spec:
        return "%s %d: %s" % (spec["scene"], spec["clock_id"], spec["text"])
    if spec["scene"] == "notice":
        return "notice " + spec["notice"].get("title", "")
    parts = [spec["scene"]]
    for agent in AGENTS:
        entry = spec.get(agent) or {}
        parts += [entry.get("ask") or entry.get("verb") or "", entry.get("clock") or ""]
    return " ".join(part for part in parts if part)


def display(*args):
    # A smooth loop the speaker does not confirm is sent twice within one command, about a minute at worst.
    limit = 90 if args[0] in TRANSPORTS else 55
    result = subprocess.run([str(DISPLAY), *map(str, args)], capture_output=True, text=True, timeout=limit)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "MiniToo display command failed")
    output = result.stdout.strip()
    if output:
        print(output, flush=True)
    return output


def helper_available():
    if not FIFO.is_fifo():
        return False
    # An abruptly killed helper can leave its FIFO behind. A non-blocking open
    # tests whether a reader exists. No command or bytes are sent to the device.
    try:
        fd = os.open(FIFO, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return False
    os.close(fd)
    return True


def last_transfer():
    try:
        return json.loads(LAST_TRANSFER.read_text())
    except (OSError, ValueError):
        return {}


def record_transfer(spec, states, send, receipt, error=None):
    saved = last_transfer()
    prior = saved.get("last_acknowledged")
    event = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "scene": spec["scene"], "agents": {agent: states[agent]["state"] for agent in AGENTS},
        "shown": caption(spec), "transport": send,
        "acknowledged": receipt.startswith("MiniToo acknowledged "),
    }
    if "clock_id" in spec:
        event["clock_id"] = spec["clock_id"]
        event["submitted"] = bool(receipt) and not error  # faces have no device receipt
    event["detail"] = (error or receipt)[:320]
    history = saved.get("recent_changes", [])
    for observation in (saved.get("latest_attempt"), event):
        if observation:
            entry = {k: observation[k] for k in ("time", "scene", "agents", "acknowledged")}
            if not history or any(history[-1][k] != entry[k] for k in ("scene", "agents", "acknowledged")):
                history.append(entry)
    state = {"latest_attempt": event, "last_acknowledged": event if event["acknowledged"] else prior,
             "recent_changes": history[-24:]}
    staged = LAST_TRANSFER.with_suffix(".tmp")
    staged.write_text(json.dumps(state) + "\n")
    staged.replace(LAST_TRANSFER)


def draw(spec, media):
    return subprocess.run([str(PYTHON), "-B", str(ART / "render.py"), "--spec", json.dumps(spec), "--out", str(media)],
                          capture_output=True, text=True, timeout=20)


def update_scene(spec, now, send):
    media = RUNTIME / ("scene.png" if spec["scene"] == "sync" else "scene.gif")
    drawn = draw(spec, media)
    if drawn.returncode:
        # Unexpected words must not blank the display: fall back to the scene's plain artwork.
        print("Drawing without words.", drawn.stderr.strip()[-300:], file=sys.stderr, flush=True)
        drawn = draw({"scene": spec["scene"]}, media)
    if drawn.returncode:
        raise RuntimeError("Could not draw the scene. " + drawn.stderr.strip()[-300:])
    receipt = display(send, media)
    print(now.isoformat(timespec="seconds"), caption(spec), flush=True)
    return receipt


def write_chime(agent):
    """Synthesize an agent's two soft bell notes as a WAV in the runtime folder and return its path."""
    rate, samples = 44100, []
    for start, length, pitch in ((0.0, 0.5, CHIMES[agent][0]), (0.17, 0.75, CHIMES[agent][1])):
        samples += [0.0] * (int((start + length) * rate) + 1 - len(samples))
        for i in range(int(length * rate)):
            t = i / rate
            tone = math.sin(2 * math.pi * pitch * t) + 0.3 * math.sin(4 * math.pi * pitch * t)
            samples[int(start * rate) + i] += 0.22 * tone * min(1.0, t / 0.008) * math.exp(-5.5 * t)
    path = RUNTIME / (agent + "-chime.wav")
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767)) for v in samples))
    return path


def play(sound):
    """Play a chime to its end through the Mac's current output, the MiniToo over USB. True when it played."""
    for _ in range(2):
        try:
            if subprocess.run(["/usr/bin/afplay", str(sound)], capture_output=True, timeout=20).returncode == 0:
                return True
        except subprocess.TimeoutExpired:
            pass  # afplay once stalled while starting. A second try is cheap.
    return False


def announce(states, chimed, sounds):
    """Chime once when an agent starts waiting on the user. The screen is easy to miss; a sound is not."""
    for agent in AGENTS:
        state = states[agent]
        if state["state"] == "waiting":
            asked = state.get("since") or True
            if chimed.get(agent) != asked:
                chimed[agent] = asked
                # Played here, before the scene is sent, so the sound never starts during a Bluetooth transfer.
                played = play(sounds[agent])
                if not played:
                    print("The chime did not play for", agent, file=sys.stderr, flush=True)
                LAST_CHIME.write_text(json.dumps({
                    "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                    "agent": agent, "ask": state.get("ask"), "played": played}) + "\n")
        elif state["state"] != "unknown":
            chimed.pop(agent, None)  # a status hiccup must not repeat the chime for the same question


def flag_urgent():
    """Tell an upload under way to skip its slow retry: a question or notice is waiting behind it."""
    with suppress(OSError):
        URGENT.touch()


class Notices:
    """House notices posted to the watcher. The newest one owns the screen until it expires."""

    def __init__(self):
        self.wake = threading.Event()
        self._lock = threading.Lock()
        self._current = None

    def post(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Send a JSON object")
        if payload.get("clear"):
            entry = None
        else:
            entry = {key: str(payload.get(key) or "")[:120] for key in ("title", "detail", "icon", "source")}
            if not entry["title"].strip():
                raise ValueError("A notice needs a title")
            entry = (entry, time.monotonic() + min(600, max(5, int(payload.get("seconds") or 45))))
        with self._lock:
            self._current = entry
        if entry:
            flag_urgent()
        self.wake.set()

    def current(self):
        with self._lock:
            if self._current and time.monotonic() >= self._current[1]:
                self._current = None
            return self._current[0] if self._current else None


def save_weather(payload):
    """Keep Home Assistant's weather report for the office window."""
    if not isinstance(payload, dict):
        raise ValueError("Send a JSON object")
    try:
        elevation = float(payload.get("elevation"))
    except (TypeError, ValueError):
        elevation = None
    report = {"time": time.time(), "condition": str(payload.get("condition") or "")[:32], "elevation": elevation}
    staged = WEATHER.with_suffix(".tmp")
    staged.write_text(json.dumps(report) + "\n")
    staged.replace(WEATHER)


def notice_access(path=None):
    """Only explicit IPv4 interfaces and caller addresses; a missing file stays local."""
    try:
        config = json.loads((path or NOTICE_ACCESS).read_text())
    except FileNotFoundError:
        config = {}
    if not isinstance(config, dict) or set(config) - {"bind", "trusted"}:
        raise ValueError("Notice access needs bind and trusted address lists")
    result = []
    for key, default in (("bind", ["127.0.0.1"]), ("trusted", [])):
        values = config.get(key, default)
        if not isinstance(values, list) or (key == "bind" and not values):
            raise ValueError("Notice %s must be an address list" % key)
        addresses = []
        for value in values:
            if not isinstance(value, str):
                raise ValueError("Notice addresses must be IPv4 literals")
            address = ipaddress.IPv4Address(value)
            if address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255":
                raise ValueError("Notice addresses must name specific interfaces or callers")
            addresses.append(str(address))
        result.append(tuple(dict.fromkeys(addresses)))
    return result[0], frozenset(result[1])


def notice_authorized(caller, authorization, trusted, token):
    """CGNAT/private space is not identity. Ignore forwarded client-IP headers."""
    if ipaddress.ip_address(caller).is_loopback or caller in trusted:
        return True
    return bool(token) and hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode())


def serve_notices(notices, access=None, port=NOTICE_PORT):
    """Accept only configured callers or a bearer token on specific IPv4 interfaces."""
    binds, trusted = access if access is not None else notice_access()
    token = os.environ.get("MINITOO_NOTICE_TOKEN", "")
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def do_POST(self):
            try:
                if not notice_authorized(self.client_address[0], self.headers.get("Authorization", ""), trusted, token):
                    return self.answer(403)
                route = self.path.rstrip("/")
                if route not in ("/notice", "/weather"):
                    return self.answer(404)
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 2048:
                    raise ValueError("Send a small JSON body")
                payload = json.loads(self.rfile.read(length))
                if route == "/weather":
                    save_weather(payload)
                else:
                    notices.post(payload)
                self.answer(204)
            except (ValueError, TypeError, OSError) as exc:
                self.answer(400, str(exc))

        def answer(self, code, text=""):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    servers = []
    try:
        for host in binds:
            servers.append(ThreadingHTTPServer((host, port), Handler))
    except OSError:
        for server in servers:
            server.server_close()
        raise
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return servers


def send_notice(args):
    payload = {"title": args.text[0], "detail": " ".join(args.text[1:]), "icon": args.icon,
               "seconds": args.seconds, "source": args.source} if args.text else {"clear": True}
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("MINITOO_NOTICE_TOKEN", "")
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request("http://%s:%d/notice" % (args.host, NOTICE_PORT),
                                     data=json.dumps(payload).encode(), method="POST", headers=headers)
    urllib.request.urlopen(request, timeout=5).close()


def close_display():
    try:
        display("close")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print("Closing MiniToo:", exc, file=sys.stderr, flush=True)


def resident_settings(address):
    if address:  # only the verified login watcher targets this card, not manual demos
        try:
            return load_catalogue()
        except (OSError, ValueError) as exc:
            print(f"Using live scenes: {exc}", file=sys.stderr, flush=True)
    return None, {}


def update_resident(spec, device_id, rotation, titles):
    """Send only if the face or its title changed. A selection has no device receipt."""
    clock_id, text = spec["clock_id"], spec["text"]
    selecting = clock_id != rotation.clock_id
    changed = titles.changed(clock_id, text)
    if not selecting and not changed:
        return ""
    command = "face" if selecting else "face-text"
    args = ["--text=" + text] if changed else []
    receipt = display(command, device_id, clock_id, *args)
    if selecting:
        rotation.selected(spec["scene"], clock_id, time.monotonic())
    if changed:
        titles.submitted(clock_id, text)
    return receipt


def open_chat(address):
    """Bring the chat on the display up on this Mac."""
    try:
        subprocess.run(["/usr/bin/open", address], capture_output=True, timeout=10, check=True)
        print("Opened", address.split("?")[0], flush=True)
    except (OSError, subprocess.SubprocessError) as exc:
        print("Could not open the chat:", exc, file=sys.stderr, flush=True)


def show_updates(updates, deadline, send, address=None, notices=None, buttons=None):
    previous = shown = latest = poll_error = None
    sent_at = retry_at = 0.0
    delay = 5
    turn = 0  # count live renders, so the fallback still alternates working chats
    connected = False
    wake = notices.wake if notices else threading.Event()
    stopped = threading.Event()
    chimed, sounds = {}, {agent: write_chime(agent) for agent in AGENTS}
    remote, on_screen = Remote(), None
    rotation = Rotation()
    device_id, catalogue = resident_settings(address)
    titles = TextCache(RUNTIME / "resident-text.json") if catalogue else None

    def poll():
        # SSH/SQLite can take seconds. Give the display thread its own loop clock.
        nonlocal latest, poll_error
        asking = set()
        try:
            with closing(updates):
                for snapshot in updates:
                    now_asking = {agent for agent in AGENTS if snapshot[agent]["state"] == "waiting"}
                    if now_asking - asking:
                        flag_urgent()
                    asking = now_asking
                    latest = snapshot
                    wake.set()
                    if stopped.wait(5):
                        break
        except Exception as exc:
            poll_error = exc  # preserve the watcher's error/restart behavior
            wake.set()

    reader = threading.Thread(target=poll, name="desk-activity", daemon=True)
    reader.start()
    try:
        while deadline is None or time.monotonic() < deadline:
            wake.clear()
            if poll_error is not None:
                raise poll_error
            states = latest
            notice = notices.current() if notices else None
            if states is None and not notice:
                wake.wait(5 if deadline is None else max(0, min(5, deadline - time.monotonic())))
                continue
            states = states or {agent: {"state": "unknown"} for agent in AGENTS}
            announce(states, chimed, sounds)
            visible, place = states, None
            if buttons:
                stamp = time.time()
                visible, place = remote.view(states, stamp)
                for button in buttons.take():
                    action = remote.press(button, states, notice, on_screen, stamp)
                    if action == "clear":
                        notices.post({"clear": True})
                        notice = notices.current()
                    elif action:
                        open_chat(action)
                    visible, place = remote.view(states, stamp)
                    shown = None  # what was picked goes out now, not at the next redraw
                buttons.claim(remote.claims(states, notice, buttons.playing))
            now = datetime.datetime.now().astimezone()
            tick = time.monotonic()
            if connected and not helper_available():
                connected, previous, shown = False, None, None
                rotation.reset()
            resident = choose_resident(states, notice, now, catalogue) if catalogue else None
            clock = None
            if resident:
                spec, variants = resident
                if tick >= retry_at:
                    clock = rotation.target(spec["scene"], variants, tick)
                if clock:
                    spec["clock_id"] = clock["clock_id"]
                pending = bool(clock)
            else:
                spec = plan(visible, notice, now.timestamp(), turn if place is None else place)
                spec = remote.dress(spec, now.timestamp())
                scene = identity(spec)
                key = json.dumps([spec, now.strftime("%Y%m%d%H%M") if spec["scene"] in CLOCKS else ""], sort_keys=True)
                settled = (scene == shown and spec["scene"] not in CLOCKS + ("notice",) and tick - sent_at < REFRESH)
                pending = key != previous and not settled
            if pending and tick >= retry_at:
                receipt = ""
                transport = "face" if resident else send
                try:
                    if not connected:
                        display("connect", *(["--mac", address] if address else []))
                        connected = True
                    if resident:
                        receipt = update_resident(spec, device_id, rotation, titles)
                        previous, shown = None, None  # the last live upload is no longer on screen
                    else:
                        rotation.interrupt()  # even an upload without a receipt may replace a face
                        receipt = update_scene(spec, now, send)
                        if address and not receipt.startswith("MiniToo acknowledged "):
                            raise RuntimeError("Missing MiniToo transfer receipt. " + receipt)
                        previous, shown, sent_at = key, scene, time.monotonic()
                        on_screen = spec
                        turn += 1
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    if address:
                        record_transfer(spec, states, transport, receipt, str(exc))
                    print(f"MiniToo unavailable. Retrying in {delay}s. {exc}", file=sys.stderr, flush=True)
                    # Keep a working link: reconnecting makes the speaker chime.
                    if not helper_available():
                        close_display()
                        connected = False
                        rotation.reset()
                    previous, shown = None, None
                    retry_at, delay = time.monotonic() + delay, min(delay * 2, 120)
                else:
                    if address and receipt:
                        record_transfer(spec, states, transport, receipt)
                    retry_at, delay = 0.0, 5
            tick = time.monotonic()
            until = tick + 5  # also checks notice expiry and helper health when activity is quiet
            if resident:
                due = rotation.due(spec["scene"])
                if due is not None:
                    until = min(until, max(due, retry_at))
            if retry_at > tick:
                until = min(until, retry_at)
            if deadline is not None:
                until = min(until, deadline)
            wake.wait(max(0, until - tick))
    finally:
        stopped.set()
        if buttons:
            buttons.close()
        if connected:
            close_display()
        reader.join(timeout=6)


def showcase(send):
    try:
        display("connect")
        display(send, ART / "desk-demo.gif")
    finally:
        close_display()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo", "live", "watch", "status", "notice"])
    parser.add_argument("text", nargs="*", help="notice: a title, then optional detail. No text clears the notice")
    parser.add_argument("--icon", choices=["bell", "box", "info"], default="info", help="notice picture")
    parser.add_argument("--seconds", type=int, default=45, help="how long a notice holds the screen (5 to 600)")
    parser.add_argument("--source", default="", help="name in the notice header; HOME when omitted")
    parser.add_argument("--host", default="127.0.0.1", help="where the watcher runs, for a notice sent from elsewhere")
    parser.add_argument("--preview-seconds", type=int, default=0)
    parser.add_argument("--live-seconds", type=int, default=0, help="Return to the looping demo after this many seconds; 0 runs until stopped")
    parser.add_argument("--timed-writes", action="store_true", help="Use paced Bluetooth writes when this firmware omits image acknowledgements")
    parser.add_argument("--transport", choices=TRANSPORTS, help="Media transport for a manual demo or live test")
    args = parser.parse_args()
    if args.mode == "notice":
        send_notice(args)
        return
    if args.text:
        parser.error("Only notice takes text")
    if args.timed_writes and args.transport:
        parser.error("Choose either --timed-writes or --transport")
    send = args.transport or ("send-compat" if args.timed_writes else "send")
    address = None
    if args.mode == "watch":
        if args.transport or args.timed_writes or args.preview_seconds or args.live_seconds:
            parser.error("The login watcher uses the hardware-validated settings")
        try:
            target = verified_target()
        except (OSError, ValueError) as exc:
            print(f"MiniToo watcher is inactive. {exc}", file=sys.stderr)
            return
        if target is None:
            print("MiniToo watcher is inactive until a transport is verified.", file=sys.stderr)
            return
        send, address = target
    if args.live_seconds < 0:
        parser.error("--live-seconds must be zero or positive")
    if not 0 <= args.preview_seconds <= 300:
        parser.error("--preview-seconds must be between 0 and 300")
    if args.mode == "status":
        states = current()
        try:
            target = verified_target()
        except (OSError, ValueError):
            target = None
        _, catalogue = resident_settings(target[1] if target else None)
        selection = choose_resident(states, None, datetime.datetime.now(), catalogue)
        spec = selection[0] if selection else plan(states)
        shown = spec["text"] if selection else caption(spec)
        print(json.dumps({"eve": states["eve"]["state"], "friday": states["friday"]["state"],
                          "scene": spec["scene"], "shown": shown, "resident": bool(selection), "detail": states}))
        return
    RUNTIME.mkdir(exist_ok=True)
    with (RUNTIME / "running.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("The desk display is already running")
        lock.seek(0)
        lock.truncate()
        print(os.getpid(), file=lock, flush=True)
        if args.mode == "demo":
            showcase(send)
            return
        if args.preview_seconds:
            showcase(send)
            time.sleep(args.preview_seconds)
        deadline = time.monotonic() + args.live_seconds if args.live_seconds else None
        notices, servers = Notices(), []
        try:
            servers = serve_notices(notices)
        except (OSError, ValueError) as exc:
            print(f"House notices are off. {exc}", file=sys.stderr, flush=True)
        buttons = None
        if address:
            try:
                buttons = Buttons(notices.wake)
            except OSError as exc:
                print(f"The buttons keep their usual jobs. {exc}", file=sys.stderr, flush=True)
        try:
            show_updates(snapshots(), deadline, send, address, notices, buttons)
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
        if args.mode == "live" and deadline is not None:
            showcase(send)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))