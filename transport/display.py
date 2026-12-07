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

from PIL import Image, ImageOps, ImageSequence
from audio_routes import CoreAudio, restore_after_reconnect, snapshot

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "upstream"))
import minitoo  # pinned GitHub transport; no Codex account calls on this path

SIZE = (160, 128)
BLOCK = 256
PAUSE = 5
RUNTIME = minitoo.RUN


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


def upload(payload, compatibility=False):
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
        minitoo.fifo_write("raw " + (bytes([0x8b, 0]) + size).hex(" "))
        if compatibility:
            return send_without_ready(batch, len(chunks), log, mark, size)
        deadline = time.monotonic() + 6
        sending = False
        while time.monotonic() < deadline:
            replies = log_since(log, mark)
            announced, blocks = minitoo.image_acknowledgements(replies)
            if not sending and announced:
                minitoo.fifo_write(f"rawfile {batch.name} 40")
                sending = True
                deadline = time.monotonic() + len(chunks) * 0.05 + 12
            if sending and (all(i in blocks for i in range(len(chunks)))
                            or minitoo.image_upload_completed(replies, len(chunks))):
                return len(chunks), True
            time.sleep(0.1)
    if not sending:
        raise TimeoutError("MiniToo did not acknowledge the image announcement")
    raise TimeoutError(f"Only {len(blocks)} of {len(chunks)} block receipts; display unverified")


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
        elif args.action == "face":
            if min(args.device_id, args.clock_id) <= 0:
                raise ValueError("Use the device and face IDs from this MiniToo's Divoom account")
            request = {"Command": "Channel/SetClockSelectId", "DeviceId": args.device_id,
                       "ClockId": args.clock_id, "ParentClockId": 0, "ParentItemId": "",
                       "PageIndex": 0, "LcdIndependence": 0, "LcdIndex": 0, "Language": "en"}
            minitoo.fifo_write("json " + json.dumps(request, separators=(",", ":")))
            print("Face selection sent")
        else:
            payload = encode(args.art, square_still=args.action == "send-square")
            receipt = RUNTIME / "desk-last-upload"
            if receipt.exists():
                time.sleep(min(PAUSE, max(0, PAUSE - (time.time() - receipt.stat().st_mtime))))
            try:
                blocks, acknowledged = upload(payload, compatibility=args.action in ("send-compat", "send-square"))
            finally:
                receipt.touch()
            if acknowledged:
                print(f"MiniToo acknowledged {args.art.name}: {payload[1]} frames, {blocks} blocks")
            else:
                print(f"Mac wrote {args.art.name}: {payload[1]} frames, {blocks} blocks. "
                      "No final device receipt; verify the speaker screen.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
