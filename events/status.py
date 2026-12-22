#!/usr/bin/env python3
"""Print Eve and Friday's status for the MiniToo. See README.md for coverage."""
import argparse
import contextlib
import json
import pathlib
import select
import shlex
import sqlite3
import subprocess
import sys
import time

if __package__:
    from .hermes import classify_kind
else:  # also runnable as ./events/status.py
    from hermes import classify_kind

CODEX = pathlib.Path.home() / ".codex"
FRIDAY_ROOT = "/path/to/your/agent/workspace"
HERMES_READER = pathlib.Path(__file__).with_name("hermes.py")
STATES = {"busy", "waiting", "done", "idle", "unknown"}
AGENTS = ("eve", "friday")
STALE = 1800        # an in-progress turn or an open question left this long counts as abandoned
DONE_HOLD = 600     # keep "done" on screen this long after a turn ends
DONE_MIN_TURN = 60  # and only for a turn long enough to have walked away from
# Codex item type -> the one word shown on the display. MCP calls are named by their server.
VERBS = {"commandExecution": "RUNNING", "fileChange": "CODING", "webSearch": "SEARCHING",
         "imageView": "LOOKING", "imageGeneration": "DRAWING", "subAgentActivity": "DELEGATED",
         "collabAgentToolCall": "DELEGATED"}
SERVERS = ((("home-assistant", "homeassistant", "homeclaw", "zigbee2mqtt", "mqtt", "scrypted"), "HOME"),
           (("cua", "computer-use"), "CLICKING"), (("hindsight", "bee"), "RECALLING"),
           (("bambuddy",), "PRINTER"), (("openscad",), "MODELING"), (("unifi", "proxmox"), "HOMELAB"),
           (("node_repl",), "RUNNING"), (("openaideveloperdocs",), "READING"), (("messages",), "MESSAGES"),
           (("copilot-money",), "FINANCES"))
TOOL_ITEMS = tuple(VERBS) + ("mcpToolCall", "dynamicToolCall")


def friday_work(db, thread, turn, title):
    """Use recent item types and MCP server/tool names, never arguments or work text."""
    rows = db.execute("""
        SELECT item_type,
               CASE WHEN item_type='mcpToolCall' THEN json_extract(item_json, '$.server') END,
               CASE WHEN item_type='mcpToolCall' THEN json_extract(item_json, '$.tool') END
        FROM history.thread_items WHERE thread_id=? AND turn_id=? AND item_type IN (%s)
        ORDER BY rollout_ordinal DESC LIMIT 32
    """ % ",".join("?" for _ in TOOL_ITEMS), (thread, turn, *TOOL_ITEMS)).fetchall()
    if not rows:
        return "THINKING", classify_kind(title)
    item, newest_server, _ = rows[0]
    server = (newest_server or "").lower()
    verb = VERBS.get(item) or next((v for names, v in SERVERS if any(n in server for n in names)), "WORKING")
    signals = (name for row in rows for name in row if isinstance(name, str))
    return verb, classify_kind(title, signals)


def friday_question(db, thread):
    """When Friday last put a question to the user that no later user message has answered, else None."""
    row = db.execute("""
        SELECT item_type, created_at_ms FROM history.thread_items
        WHERE thread_id=?1 AND rollout_ordinal > (SELECT max(rollout_ordinal) FROM history.thread_items
                                                  WHERE thread_id=?1) - 400
          AND (item_type='userMessage' OR (item_type='agentMessage'
               AND json_extract(item_json, '$.id') LIKE 'call_%'
               AND json_array_length(item_json, '$.questions') > 0))
        ORDER BY rollout_ordinal DESC LIMIT 1
    """, (thread,)).fetchone()
    return row[1] / 1000 if row and row[0] == "agentMessage" and row[1] else None


def codex_databases():
    """Open Codex's thread list with its history attached, read-only."""
    # Codex closes a database it is not using. A cleanly closed write-ahead database has no
    # shared-memory file, so a read-only open fails. It is complete on disk then: read it as immutable.
    state, history = ((CODEX / name).as_uri() + "?mode=ro" for name in ("state_5.sqlite", "thread_history_1.sqlite"))
    try:
        db = sqlite3.connect(state, uri=True, timeout=.3)
        db.execute("SELECT 1 FROM threads LIMIT 1")
    except sqlite3.OperationalError:
        db = sqlite3.connect(state + "&immutable=1", uri=True, timeout=.3)
    try:
        db.execute("ATTACH DATABASE ? AS history", (history,))
        db.execute("SELECT 1 FROM history.thread_turns LIMIT 1")
    except sqlite3.OperationalError:
        with contextlib.suppress(sqlite3.OperationalError):
            db.execute("DETACH DATABASE history")
        db.execute("ATTACH DATABASE ? AS history", (history + "&immutable=1",))
    db.execute("PRAGMA query_only=on")
    return db


def codex_status():
    """Describe Friday in Codex from the projected latest turn of each unarchived Friday Desktop conversation."""
    try:
        with contextlib.closing(codex_databases()) as db:
            now = time.time()
            # A finished later turn supersedes any orphan inProgress row for the same thread.
            rows = db.execute("""
                SELECT t.id, t.updated_at, coalesce(nullif(t.name,''), t.title, ''), h.turn_id, h.status,
                       h.started_at, h.completed_at, h.duration_ms
                FROM threads t JOIN history.thread_turns h ON h.thread_id=t.id
                WHERE t.cwd=? AND t.archived=0 AND t.source='vscode' AND t.agent_path IS NULL
                  AND t.updated_at>=?
                  AND h.rollout_ordinal = (
                      SELECT max(last.rollout_ordinal) FROM history.thread_turns last
                      WHERE last.thread_id=t.id
                  )
                ORDER BY t.updated_at DESC
            """, (FRIDAY_ROOT, int(now) - 86400)).fetchall()
            asking = busy = done = None
            working, threads = 0, []
            for thread, updated_at, name, turn, status, started, completed, duration in rows:
                card = {"id": thread, "title": (name.strip().splitlines() or [""])[0][:80], "where": "CODEX"}
                question = friday_question(db, thread)
                if question and now - question <= STALE:
                    # An open question outranks the work around it: that chat needs the user.
                    if not asking or question > asking["since"]:
                        asking = dict(card, state="waiting", ask="QUESTION", since=question)
                elif status == "inProgress" and now - updated_at <= STALE:
                    working += 1
                    verb, kind = friday_work(db, thread, turn, card["title"])
                    threads.append(dict(card, verb=verb, kind=kind, since=started))
                    busy = busy or dict(threads[-1], state="busy")
                elif (status == "completed" and completed and now - completed <= DONE_HOLD
                      and (duration or 0) >= DONE_MIN_TURN * 1000):
                    if not done or completed > done["since"]:
                        done = dict(card, state="done", since=completed)
            record = asking or busy or done or {"state": "idle"}
            if working > 1:
                record["more"] = working - 1
                if record is busy:
                    record["threads"] = threads[:4]  # the display takes turns between them
            return record
    except (sqlite3.Error, OSError):
        return {"state": "unknown"}


def remote_command():
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", "your-nas",
            "sudo -n /usr/bin/docker exec -i -u hermes -w /opt/hermes "
            "hermes-agent /opt/hermes/.venv/bin/python -uB "]


def hermes_records(reply):
    """The remote reader answers each poll with one JSON object per agent."""
    records = json.loads(reply)
    if not isinstance(records, dict) or any(
            not isinstance(records.get(agent), dict) or records[agent].get("state") not in STATES for agent in AGENTS):
        raise ValueError("Unrecognized Hermes status")
    return records


def chats(record):
    """How many chats a record says are still in a turn: the one it shows plus its "more"."""
    return 1 + (record.get("more") or 0) if record["state"] in ("busy", "waiting") else 0


def merged(hermes, codex):
    """Friday works in Hermes and in Codex. Show whichever matters most: asking, then working, then done."""
    records = (hermes, codex)
    for state in ("waiting", "busy", "done"):
        found = [record for record in records if record["state"] == state]
        if found:
            break
    else:
        return {"state": "unknown"} if any(r["state"] == "unknown" for r in records) else {"state": "idle"}
    record = dict(max(found, key=lambda r: r.get("since") or 0))
    if state == "done":
        return record
    record.pop("threads", None)
    record.pop("more", None)
    if state == "busy":
        # Working chats in both apps take turns on the display, newest first.
        threads = [thread for r in found for thread in (r.get("threads") or [
            {key: r[key] for key in ("id", "title", "where", "verb", "kind", "since") if key in r}])]
        threads.sort(key=lambda thread: thread.get("since") or 0, reverse=True)
        if len(threads) > 1:
            record["threads"] = threads[:4]
    total = sum(chats(r) for r in records)
    if total > 1:
        record["more"] = total - 1
    return record


def combined(hermes):
    return {"eve": hermes["eve"], "friday": merged(hermes["friday"], codex_status())}


UNREACHABLE = {"eve": {"state": "unknown"}, "friday": {"state": "unknown"}}


def current():
    """One snapshot of both agents. All Hermes state reduction runs in its container; small records cross SSH."""
    try:
        command = remote_command()
        command[-1] += "-"
        reply = subprocess.run(command, input=HERMES_READER.read_bytes(), capture_output=True,
                               timeout=4, check=True)
        hermes = hermes_records(reply.stdout.decode("ascii"))
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        hermes = UNREACHABLE
    return combined(hermes)


@contextlib.contextmanager
def hermes_connection():
    command = remote_command()
    command[-1] += "-c " + shlex.quote(HERMES_READER.read_text()) + " --watch"
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
    try:
        yield proc
    finally:
        proc.stdin.close()  # EOF shuts down the remote poll loop.
        proc.stdout.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def poll_hermes(proc):
    proc.stdin.write(b"poll\n")
    ready, _, _ = select.select([proc.stdout], [], [], 4)
    reply = proc.stdout.readline().decode("ascii") if ready else ""
    if not reply.strip():
        raise OSError("Hermes status reader disconnected")
    return hermes_records(reply)


def snapshots():
    """Yield a fresh snapshot per next() and close the SSH connection on close()."""
    while True:
        try:
            with hermes_connection() as proc:
                while True:
                    yield combined(poll_hermes(proc))
        except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            # Yield once on failure. The next explicit poll opens a new connection.
            yield combined(UNREACHABLE)


def watch(interval):
    with contextlib.closing(snapshots()) as states:
        for state in states:
            print(json.dumps(state), flush=True)
            time.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="keep one SSH and RPC connection open")
    parser.add_argument("--interval", type=int, choices=range(2, 31), metavar="2..30", default=5)
    args = parser.parse_args()
    try:
        if args.watch:
            watch(args.interval)
        else:
            print(json.dumps(current()), flush=True)
    except (KeyboardInterrupt, BrokenPipeError):
        sys.exit(0)