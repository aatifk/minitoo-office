#!/usr/bin/python3
"""Manage the per-user MiniToo login watcher on the Mac mini."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from desk import LAST_CHIME, TRANSPORTS, last_transfer, verified_target

ROOT = Path(__file__).resolve().parent
LABEL = "com.minitoo-office.desk"
DOMAIN = f"gui/{os.getuid()}"
JOB = f"{DOMAIN}/{LABEL}"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
TEMPLATE = ROOT / PLIST.name
VERIFIED = ROOT / "controller/verified-display.json"


def ctl(*args, check=True):
    return subprocess.run(["/bin/launchctl", *map(str, args)], capture_output=True,
                          text=True, check=check)


def loaded():
    return ctl("print", JOB, check=False).returncode == 0


def config_address():
    address = json.loads((ROOT / "transport/upstream/config.json").read_text())["mac"]
    address = str(address).upper().replace("-", ":")
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
        raise ValueError("Invalid target address in the local MiniToo transport configuration")
    return address


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = temp.name
        try:
            temp.write(data)
            temp.flush()
            os.replace(name, path)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(name)


def enable():
    if not verified_target() or not PLIST.is_file():
        raise RuntimeError("Install with --verified-transport after confirming the speaker display.")
    ctl("enable", JOB)
    if not loaded():
        ctl("bootstrap", DOMAIN, PLIST)


def install(transport):
    address = config_address()
    for dependency in (ROOT / "transport/display.py", ROOT / "transport/.venv/bin/python",
                       ROOT / "transport/upstream/runtime/MiniToo.app", ROOT / "art/desk-demo.gif"):
        if not dependency.exists():
            raise RuntimeError(f"Required runtime is missing: {dependency}")
    data = json.dumps({"transport": transport, "address": address}, indent=2).encode() + b"\n"
    template = TEMPLATE.read_bytes()
    if loaded() and (verified_target() != (transport, address) or not PLIST.exists()
                     or PLIST.read_bytes() != template):
        ctl("bootout", JOB)
    write_atomic(VERIFIED, data)
    write_atomic(PLIST, template)
    enable()


def stop():
    ctl("disable", JOB)
    if loaded():
        ctl("bootout", JOB)
        # The watcher closes the Bluetooth link first. Until it has gone, a start would find it loaded and do nothing.
        for _ in range(60):
            if not loaded():
                return
            time.sleep(.25)
        raise RuntimeError("The watcher is still shutting down. Try again in a moment.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    installer = sub.add_parser("install", help="record a visually verified transport, install at login and start")
    installer.add_argument("--verified-transport", choices=TRANSPORTS, required=True,
                           help="transport already confirmed on the target MiniToo during USB audio use")
    sub.add_parser("start", help="start the installed watcher and enable it at login")
    sub.add_parser("stop", help="stop the watcher and disable it at login")
    sub.add_parser("status", help="inspect recorded validation and launchd registration")
    args = parser.parse_args()
    if ROOT != Path.home() / ".local/share/minitoo-desk":
        raise RuntimeError("Run the installed Mac copy at ~/.local/share/minitoo-desk/service.py")
    if args.action == "install":
        install(args.verified_transport)
    elif args.action == "start":
        enable()
    elif args.action == "stop":
        stop()
    else:
        target = verified_target()
        try:
            chime = json.loads(LAST_CHIME.read_text())
        except (OSError, ValueError):
            chime = None
        print(json.dumps({"installed": PLIST.is_file(), "loaded": loaded(),
                          "verified_transport": target[0] if target else None,
                          "last_transfer": last_transfer() or None, "last_chime": chime}))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.stderr.strip() or str(exc))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        sys.exit(str(exc))