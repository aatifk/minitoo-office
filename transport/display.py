#!/Users/YOU/.local/share/minitoo-desk/transport/.venv/bin/python
"""Send original stills and animated art to the MiniToo, over its display channel."""
import argparse
from collections import Counter
from compression import zstd
import fcntl
import json
from math import gcd
from pathlib import Path
from functools import reduce
import struct
import sys
import tempfile
import time
from urllib.parse import quote_plus

from PIL import Image, ImageOps, ImageSequence
from audio_routes import CoreAudio, restore_after_reconnect, snapshot

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from resident import clean_title, load_catalogue

sys.path.insert(0, str(ROOT / "upstream"))
import minitoo  # pinned GitHub transport; no Codex account calls on this path

SIZE = (160, 128)
BLOCK = 256
PAUSE = 5
FAST_MS = 10   # pacing between image blocks; a smooth loop of about 220 blocks lands in under 4 s
SAFE_MS = 40   # pacing of the one retry when the speaker does not confirm a fast upload
SETTLE = 3     # seconds a fast upload waits for the receipt once the last block is written
RUNTIME = minitoo.RUN
LOG_MOST, LOG_KEEP = 32 << 20, 1 << 20  # bytes of helper log on disk before the old part is freed, and what stays
URGENT = ROOT.parent / "controller/urgent"  # the watcher touches this when a question or notice arrives


def encode(path, *, square_still=False):
    size = (128, 128) if square_still else SIZE
    frames, durations = [], []
    with Image.open(path) as source:
        for frame in ImageSequence.Iterator(source):
            picture = ImageOps.pad(frame.convert("RGB"), size, method=Image.Resampling.NEAREST)
            frames.append(picture.tobytes())
            if square_still:
                durations.append(1000)
                break
            durations.append(max(40, int(frame.info.get("duration", 200))))
    interval = reduce(gcd, durations)
    if interval < 40 or sum(d // interval for d in durations) > 200:
        interval = Counter(durations).most_common(1)[0][0]
    timed = [frame for frame, duration in zip(frames, durations)
             for _ in range(max(1, round(duration / interval)))]
    if len(timed) > 255 or interval > 65535:
        raise ValueError("Animation is longer than the MiniToo frame or timing limit")
    packed = zstd.compress(b"".join(timed), options={
        zstd.CompressionParameter.compression_level: 19 if square_still else 17,
        zstd.CompressionParameter.window_log: 17,
        zstd.CompressionParameter.content_size_flag: int(not square_still),
    })
    return struct.pack(">BBHBBI", 0x25, len(timed), interval, size[1] // 16, size[0] // 16, len(packed)) + packed


def log_since(path, offset):
    with path.open("rb") as stream:
        stream.seek(offset)
        return stream.read().decode("utf-8", errors="replace")


def trim_log(path):
    """Free the old part of the helper's log, which grows by about 150 KB with every smooth upload.

    The helper holds the file open at its own position and only starts a new one when Bluetooth reconnects, so it
    can't be cut or replaced. Punching a hole keeps every position valid and needs no reconnect (or its chime)."""
    try:
        status = path.stat()
        if status.st_blocks * 512 < LOG_MOST:
            return
        end = (status.st_size - LOG_KEEP) // 4096 * 4096
        with path.open("r+b") as stream:
            fcntl.fcntl(stream.fileno(), 99, struct.pack("=IIqq", 0, 0, 0, end))   # F_PUNCHHOLE on macOS
    except (OSError, ValueError) as error:
        print(f"Bluetooth log not trimmed: {error}", file=sys.stderr)


def send_without_ready(batch, count, log, offset, size):
    """Firmware variants accept data after a short settle and can omit READY."""
    deadline = time.monotonic() + 6
    announcement = "tx[0]: 01 08 00 8b 00 " + size.hex(" ")
    while time.monotonic() < deadline:
        output = log_since(log, offset)
        if "write failed:" in output or "delegate: channel closed" in output:
            raise OSError("Bluetooth link failed while writing the image announcement")
        _, found, after = output.partition(announcement)
        if found and "sendFrames: done elapsed=" in after:
            break
        time.sleep(0.05)
    else:
        raise TimeoutError("The Mac did not confirm writing the image announcement")
    time.sleep(0.2)
    mark = log.stat().st_size
    minitoo.fifo_write(f"rawfile {batch.name} 12")
    deadline = time.monotonic() + count * 0.04 + 12
    marker = f"sendFrames: count={count} delay=12ms\n"
    last_write = f"tx[{count - 1}]:"
    finished = None
    while time.monotonic() < deadline:
        output = log_since(log, mark)
        if "write failed:" in output or "delegate: channel closed" in output:
            raise OSError("Bluetooth connection or write failed during the image transfer")
        _, found, batch_log = output.partition(marker)
        if found and "sendFrames: done elapsed=" in batch_log and last_write in batch_log:
            # The final status can arrive before the last write's pacing delay ends.
            last_output = batch_log.partition(last_write)[2]
            if any(p[3:-3] == bytes([4, 0xbd, 0x55, 0x13, 1, 5, 0])
                   for p in minitoo.received_packets(last_output)):
                return count, True
            if finished is None:
                finished = time.monotonic()
            elif time.monotonic() - finished >= 3:
                return count, False
        time.sleep(0.1)
    raise TimeoutError("The Mac did not confirm writing all image blocks")


def upload_completed(replies, count, delay):
    """The speaker's end-of-image status for a batch sent at this pacing.

    The pinned helper's image_upload_completed only knows 40 ms. The status can also arrive while the helper
    is still pacing after the last block, so look from that block on and require the batch to have finished."""
    _, found, batch_log = replies.partition(f"sendFrames: count={count} delay={delay}ms\n")
    _, last, after = batch_log.partition(f"tx[{count - 1}]:")
    return bool(found and last) and "sendFrames: done elapsed=" in after and any(
        p[3:-3] == bytes([4, 0xbd, 0x55, 0x13, 1, 5, 0]) for p in minitoo.received_packets(after))


def overtaken(since):
    """Whether something more pressing than this image turned up after it started."""
    try:
        return URGENT.stat().st_mtime >= since
    except OSError:
        return False


def send_blocks(batch, count, log, size, delay):
    """Announce one image and stream its blocks. Return None when confirmed, else why not and whether all were written."""
    mark = log.stat().st_size
    minitoo.fifo_write("raw " + (bytes([0x8b, 0]) + size).hex(" "))
    deadline = time.monotonic() + 6
    sending = written = False
    blocks = set()
    while time.monotonic() < deadline:
        replies = log_since(log, mark)
        if "write failed:" in replies or "delegate: channel closed" in replies:
            raise OSError("Bluetooth connection or write failed during the image transfer")
        announced, blocks = minitoo.image_acknowledgements(replies)
        if not sending and announced:
            minitoo.fifo_write(f"rawfile {batch} {delay}")
            sending = True
            deadline = time.monotonic() + count * 0.05 + 12
        if sending:
            if all(i in blocks for i in range(count)) or upload_completed(replies, count, delay):
                return None
            _, _, batch_log = replies.partition(f"sendFrames: count={count} delay={delay}ms\n")
            if not written and "sendFrames: done elapsed=" in batch_log:
                written = True
                if delay == FAST_MS:
                    deadline = min(deadline, time.monotonic() + SETTLE)
        time.sleep(0.1)
    if not sending:
        raise TimeoutError("MiniToo did not acknowledge the image announcement")
    return f"Only {len(blocks)} of {count} block receipts; display unverified", written


def upload(payload, compatibility=False):
    """Send one image and return (blocks, acknowledged, note).

    The normal path paces blocks at FAST_MS. If the helper wrote them all and the speaker did not confirm,
    it sends the same image once more at SAFE_MS, unless a question or notice has arrived meanwhile.
    Anything else fails at once, leaving the watcher to back off."""
    started = time.time()
    size = struct.pack("<I", len(payload))
    chunks = [bytes([0x8b, 1]) + size + struct.pack("<H", index) + payload[pos:pos + BLOCK]
              for index, pos in enumerate(range(0, len(payload), BLOCK))]
    log = RUNTIME / "bluetooth.log"
    if not (RUNTIME / "commands.fifo").is_fifo():
        raise RuntimeError("Connect the MiniToo before sending an image")
    mark = log.stat().st_size
    # The helper opens the batch asynchronously, so keep it alive until all replies arrive.
    with tempfile.NamedTemporaryFile(mode="w", dir=RUNTIME, suffix=".frames") as batch:
        for chunk in chunks:
            print(chunk.hex(" "), file=batch)
        batch.flush()
        if compatibility:
            minitoo.fifo_write("raw " + (bytes([0x8b, 0]) + size).hex(" "))
            return (*send_without_ready(batch, len(chunks), log, mark, size), "")
        failed = send_blocks(batch.name, len(chunks), log, size, FAST_MS)
        if not failed:
            trim_log(log)
            return len(chunks), True, ""
        reason, written = failed
        if not written:  # a retry would only queue behind a helper that is still writing
            raise TimeoutError(reason)
        print(f"Unconfirmed at {FAST_MS} ms, retrying at {SAFE_MS} ms. {reason}", file=sys.stderr)
        if not overtaken(started):
            time.sleep(PAUSE)  # the speaker may still be decoding what it received
        if overtaken(started):
            raise TimeoutError(f"Not retried: a question or notice is waiting. {reason}")
        failed = send_blocks(batch.name, len(chunks), log, size, SAFE_MS)
        if not failed:
            return len(chunks), True, f" (retried at {SAFE_MS} ms)"
        raise TimeoutError(failed[0])


def fifo_identity():
    try:
        status = (RUNTIME / "commands.fifo").stat()
        return status.st_dev, status.st_ino, status.st_birthtime
    except FileNotFoundError:
        return None


def connect(mac):
    minitoo.setup(mac)
    address = minitoo.config()["mac"]
    previous_fifo = fifo_identity()
    try:
        audio = CoreAudio()
        defaults = snapshot(audio)
    except (OSError, AttributeError) as error:
        print(f"Audio defaults unavailable during display connection: {error}", file=sys.stderr)
        defaults = {}
    minitoo.start()
    # The helper creates its FIFO only after RFCOMM opens. A running helper
    # reuses it; a stale helper gets a fresh FIFO just like a first connection.
    current_fifo = fifo_identity()
    if defaults and current_fifo is not None and current_fifo != previous_fifo:
        restore_after_reconnect(audio, defaults, address)


def clock_request(action, device_id, clock_id, text=None):
    request = {"Command": action, "DeviceId": device_id, "ClockId": clock_id}
    if text is not None:
        request.update(DeviceType=5, ClockType=2, EffectClockId=824, UpdateTime=1, NameEn="Desk", NameCn="Desk",
                       AppList=[{"AppID": 566, "DivoomAppType": 0, "Config": "&UserMessage2=" + quote_plus(text)}])
    else:
        request.update(ParentClockId=0, ParentItemId="", PageIndex=0, LcdIndependence=0, LcdIndex=0, Language="en")
    minitoo.fifo_write("json " + json.dumps(request, separators=(",", ":")))


def show_face(args):
    if min(args.device_id, args.clock_id) <= 0:
        raise ValueError("Use the device and face IDs from this MiniToo's Divoom account")
    if args.text is not None:
        device_id, scenes = load_catalogue()
        if args.device_id != device_id or not any(args.clock_id == v["clock_id"] for vs in scenes.values() for v in vs):
            raise ValueError("Text is only for this MiniToo's installed desk faces")
        if not args.text or clean_title(args.text) != args.text:
            raise ValueError("Use one cleaned desk title, at most 24 characters")
        clock_request("Device/GetClockInfo", args.device_id, args.clock_id, args.text)
    if args.action == "face":
        clock_request("Channel/SetClockSelectId", args.device_id, args.clock_id)
        print("Face selection sent")
    else:
        print("Face text sent")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    connect_parser = commands.add_parser("connect", help="connect to an already paired MiniToo")
    connect_parser.add_argument("--mac", help="Bluetooth Classic address of this MiniToo")
    for action, help_text in (("send", "display media with required device receipts"),
                              ("send-compat", "display media with timed writes for firmware that omits READY"),
                              ("send-square", "send a single 128x128 still using the Divoom Stats codec and timing"),
                              ("inspect", "encode media locally")):
        p = commands.add_parser(action, help=help_text)
        p.add_argument("art", type=Path)
    face = commands.add_parser("face", help="select an owned clock using known IDs")
    face.add_argument("device_id", type=int)
    face.add_argument("clock_id", type=int)
    face.add_argument("--text", help="update the owned desk face's title before selecting it")
    text = commands.add_parser("face-text", help="update the title on an installed desk face")
    text.add_argument("device_id", type=int)
    text.add_argument("clock_id", type=int)
    text.add_argument("--text", required=True)
    commands.add_parser("close", help="gracefully stop this display helper")
    args = parser.parse_args()

    if args.action == "inspect":
        payload = encode(args.art)
        print(f"{SIZE[0]}x{SIZE[1]}, {payload[1]} frames, {len(payload)} encoded bytes")
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with (RUNTIME / "desk.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "connect":
            connect(args.mac)
            print("Display control connected")
        elif args.action == "close":
            if (RUNTIME / "commands.fifo").is_fifo():
                minitoo.fifo_write("quit")
        elif args.action in ("face", "face-text"):
            show_face(args)
        else:
            payload = encode(args.art, square_still=args.action == "send-square")
            receipt = RUNTIME / "desk-last-upload"
            if receipt.exists():
                time.sleep(min(PAUSE, max(0, PAUSE - (time.time() - receipt.stat().st_mtime))))
            try:
                blocks, acknowledged, note = upload(payload, compatibility=args.action in ("send-compat", "send-square"))
            finally:
                receipt.touch()
            if acknowledged:
                print(f"MiniToo acknowledged {args.art.name}: {payload[1]} frames, {blocks} blocks{note}")
            else:
                print(f"Mac wrote {args.art.name}: {payload[1]} frames, {blocks} blocks. "
                      "No final device receipt; verify the speaker screen.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
