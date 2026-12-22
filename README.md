# minitoo-office

I have a Divoom MiniToo on my desk all the time, and I wanted to use it to see what my AI agents are up to. So now it's their office.

![A robot steals the last croissant](docs/00-heist.gif)

Eve (purple) and Friday (red) are the two agents I run at home. Both run on Hermes Agent on my NAS, and Friday also works in Codex Desktop on a Mac mini. The screen shows which of them is working, what on, and for how long.

## What it shows

![Nine stations](docs/02-stations.gif)

Every kind of work has its own spot in the room, so I can tell what's going on by where she's standing.

| Station | Shown for |
| --- | --- |
| Terminal | running commands, coding, writing |
| Filing cabinet | reading files, searching memory |
| Globe | web browsing and search |
| Wall panel | Home Assistant |
| Server rack | network and server work |
| Whiteboard | thinking, planning |
| Mail slots | email and messages |
| 3D printer | printer and modelling work |
| Helper robots | handing work to sub-agents |

The bottom of the screen has one word for the activity, the minutes so far and the task's title.

More of what it does:

- If both agents are busy they split the room.
- The buttons on the speaker work too. More on that below.
- When one needs an answer she turns around holding a "?" and the speaker chimes. Each agent has her own two notes.
- A mug appears for every 15 minutes a task has been running.
- When nobody is working they take a break, and the bottom of the screen is a clock. There are ten of these, by time of day: ping-pong at noon, a film in the evening, asleep on the sofa at night. One robot is after the croissant.
- The window shows the real weather and time of day, reported by Home Assistant.
- A doorbell ring or a detected package is acted out. Any other notice shows as a card.
- Decorations go up on the dates in `occasions.json`.
- A finished task shows the agent's portrait and a tick for ten minutes.

| | |
| --- | --- |
| ![Both working](docs/03-shared-room.gif) | ![Decorations](docs/07-occasions.gif) |
| ![Needs an answer](docs/04-needs-you.gif) | ![Doorbell and package](docs/08-house-events.gif) |

![The breaks](docs/01-breaks.gif)

![The window](docs/06-window.gif)

This is what it looks like on the desk. I filmed it with the first version of the art, before it was redrawn.

![The MiniToo on my desk](docs/on-the-desk.gif)

## The buttons

Three of the MiniToo's controls reach the Mac over USB as media keys: play/pause, and the joystick's left and right. The watcher borrows them when it has a use for them.

| On screen | Play/pause | Joystick left / right |
| --- | --- | --- |
| A "?" | Opens that chat on the Mac | Picks a chat, if more than one is active |
| Doorbell, package or other notice | Dismisses it | Dismisses it |
| Working | Opens the chat shown | Picks a chat for a minute |
| Done | Opens the chat | Clears the card |
| On a break | Normal play button | Previous or next break |

While the Mac is playing sound they go back to being music buttons, except on a notice, and play/pause still opens a "?". Volume, Return and the rest of the joystick never reach the Mac, so they work as usual. The speaker has to be connected by USB for this.

## Read this before you try it

This is shared as-is, as a reference. I'm not promising support.

**It is AI-made top to bottom.** The agents wrote the code. Friday built the first version, which showed their portraits with a status, and Eve built the office. The characters are AI-generated paintings. Friday then animated them with scripts that move parts of those paintings, so nothing wobbles from frame to frame the way generated animation does.

**The part that reads what the agents are doing is tied to my setup.** `events/status.py` reads Codex Desktop's local databases, and `events/hermes.py` runs inside my Hermes container over SSH and reads both agents' profiles. They depend on internals that change between versions. Treat them as examples and write your own; the record they have to return is described in [events/README.md](events/README.md). Without them the display shows a clock that says SYNC, plus any notices you send it.

**The rest should carry over** to any MiniToo on a Mac: the scene renderer, the sprite cutter, the notice and weather listener, the buttons, and the upload script.

It is macOS only. The MiniToo protocol is reverse-engineered and unofficial. Keep the Divoom phone app closed while this runs, or it takes the connection.

Don't use a Bluetooth microphone on the Mac while this runs (AirPods during dictation, for example). macOS treats it as a call and tells the MiniToo, which stops updating the screen and drops its USB audio until the call ends. Sometimes the call doesn't end on its own, and `sudo pkill bluetoothd` clears it.

## Setup

I have not tested these steps on a clean machine.

You need a Mac with the MiniToo paired, Xcode Command Line Tools, and Python 3.14 for the upload script (it uses the standard library's zstd). The watcher itself runs on the system Python 3.9.

```sh
git clone https://github.com/aatifk/minitoo-office ~/.local/share/minitoo-desk
cd ~/.local/share/minitoo-desk

# The Bluetooth helper is someone else's project and is not included here.
git clone https://github.com/giperfast/codex-minitoo transport/upstream
git -C transport/upstream checkout 89bbe1e95a431a1a379fdafb81491ba0ba541541
(cd transport/upstream && bash build.sh && python3 minitoo.py setup)

python3.14 -m venv transport/.venv
transport/.venv/bin/pip install pillow

# The button helper. Without it the buttons keep their usual jobs.
swiftc -O transport/buttons.swift -o transport/buttons

# Two files carry an absolute path.
sed -i '' "s#/Users/YOU#$HOME#g" transport/display.py com.minitoo-office.desk.plist

./desk.py demo
```

`desk.py demo` plays a quick loop of the scenes in the older four-frame look. `desk.py live` follows the status readers until you stop it. Once the screen looks right, `./service.py install --verified-transport send` installs a login item that keeps it running. The buttons only work under that login item.

Play/pause opens chats through `hermes://` and `codex://` links. Change `link()` in `buttons.py` for your own apps.

The folder has to be `~/.local/share/minitoo-desk`; `service.py` checks for it.

### Notices and weather

The watcher listens on IPv4 port 18840, **loopback only by default**. Edit `notice-access.json` beside `desk.py` to add only the Mac's specific LAN/Tailscale addresses to `bind`, and the exact IPv4 addresses of permitted callers (for example, Home Assistant) to `trusted`. Restart the watcher after changing it. Missing configuration stays loopback-only; malformed configuration disables the listener. Wildcards, hostnames and CIDR ranges are rejected. An address anywhere in `100.64.0.0/10` is not proof of membership in your tailnet.

Loopback and explicitly trusted callers need no token. Every other caller receives 403 unless the watcher has a non-empty `MINITOO_NOTICE_TOKEN` environment variable and the request supplies an `Authorization` header containing `Bearer`, a space and the same token. The notice CLI uses the same variable. Provision tokens through your normal credential manager/launcher, not this repository. Use a private encrypted path (such as Tailscale) for token traffic; this HTTP listener does not provide TLS. Keep the allowlist in step with device re-enrolment/IP changes; subnet-router SNAT makes the router, not the original device, the apparent caller, so do not trust its LAN IP blindly.

Only POST `/notice` (post or clear a bounded text notice) and `/weather` (change the window's weather/light) are supported. There is no arbitrary scene selector, shell command or status-reader API. The listener does not drive the SSH-based activity readers.

```sh
./desk.py notice "Package" "At the front door" --icon box --seconds 120
curl -X POST http://YOUR-MAC-IP:18840/notice -H 'Content-Type: application/json' \
  -d '{"title": "Doorbell", "detail": "At the front door", "icon": "bell"}'
curl -X POST http://YOUR-MAC-IP:18840/weather -H 'Content-Type: application/json' \
  -d '{"condition": "snowy", "elevation": 12}'
```

`icon` is `bell`, `box` or `info`. `condition` is a Home Assistant weather state and `elevation` is the sun's, in degrees. [home-assistant/minitoo_desk.yaml](home-assistant/minitoo_desk.yaml) has the two REST commands; call them from your own automations.

### Tests

Run `python3 -m unittest test_notices test_buttons -v` from this folder. `test_notices` covers exact-address configuration, denied CGNAT/private sources, bearer tokens, forwarded-header spoofing, notice/weather HTTP routes, notice limits and scene priority. `test_buttons` covers what each button does on each screen. Neither needs Bluetooth, SSH or a speaker.

## Making your own characters and stations

![How a sprite is made](docs/09-how-a-sprite-is-made.png)

1. Generate a sprite sheet: a grid of frames on a flat dark background, one four-frame loop per row. Give the image model your character's portrait plus an existing sheet from `art/source` as the style reference, so the scale and outfit stay the same.
2. Put it in `art/source` and name its rows in `SHEETS` in `art/sprites.py`.
3. Run `art/sprites.py` with `transport/.venv/bin/python`. It removes the background, shrinks each frame to 80 px, and keeps the first frame everywhere except where something really moves, which removes much of the shimmer between generated frames.
4. Map your verbs to the new station in `STATIONS` in `art/render.py`.

Both scripts need Pillow, so run them with `transport/.venv/bin/python`. This draws one scene without a speaker:

```sh
transport/.venv/bin/python art/render.py --out test.gif \
  --spec '{"scene": "eve", "eve": {"verb": "BROWSING", "clock": "4M", "detail": "A title"}}'
```

That gives you a four-frame pixel loop. The smooth ones replace it when a matching strip is in `art/smooth/loops`: a PNG of frames side by side, 80 px high with soft edges, played at 80 ms a frame.

- `<agent>-<station>-work.png` and an optional `-habit.png` (a coffee sip, a stretch) use frames 80 px wide.
- `idle-<name>.png` for a break and `event-doorbell.png` or `event-package.png` use frames 160 px wide. List a new break in `STORIES` in `art/render.py`.
- Start and end on the same frame, and stay under 100 frames.

Take a strip out and that scene falls back to pixels. The scripts that drew mine aren't included, because they are tied to my paintings.

`docs/build.py` rebuilds the pictures on this page.

A pixel scene is 4 to 12 KB and reaches the display in about a second. A smooth one is roughly 40 to 140 KB and takes about three to seven. Nobody walks between stations: the speaker loops one clip, so every change is a new upload.

## Credits

The Bluetooth transport is [giperfast/codex-minitoo](https://github.com/giperfast/codex-minitoo), which builds on [bugzmanov/divoom-minitoo](https://github.com/bugzmanov/divoom-minitoo). The full-screen media format comes from [psiberfunk/minitoo-toolbox-macos](https://github.com/psiberfunk/minitoo-toolbox-macos), which began as a fork of [alvinunreal/divoom-minitoo-osx](https://github.com/alvinunreal/divoom-minitoo-osx). Thanks to all four. None of their code is in this repository.

Not affiliated with Divoom, OpenAI or Nous Research.

## Licence

MIT. See [LICENSE](LICENSE). The artwork is AI-generated; use it freely.