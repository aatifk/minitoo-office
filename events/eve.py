"""Run inside the existing Hermes owner. Return one small status record per poll to the Mac."""
import asyncio
import contextlib
import json
import select
import sqlite3
import sys
import time
from pathlib import Path

# Personal clients on the default profile. Cron and agent workers have their own sources.
SOURCES = {"desktop", "gui", "tui", "cli", "local", "telegram", "walkie", "api_server"}
HOME = Path("/opt/data")
PERSONAL = """s.archived=0 AND coalesce(s.profile_name,'default')='default'
          AND coalesce(s.created_source,s.source) NOT IN ('cron','subagent','tool','oneshot')
          AND s.source IN (""" + ",".join("?" for _ in SOURCES) + ")"
FINAL = """role='assistant' AND finish_reason='stop' AND (tool_calls IS NULL OR tool_calls IN ('','[]'))
          AND coalesce(active,1)=1"""
DONE_HOLD = 600     # keep "done" on screen this long after a turn ends
DONE_MIN_TURN = 60  # and only for a turn long enough to have walked away from
WHERE = {"desktop": "DESKTOP", "gui": "DESKTOP", "telegram": "TELEGRAM", "walkie": "WALKIE",
         "tui": "TERMINAL", "cli": "TERMINAL", "local": "TERMINAL"}
# Tool name -> the one word shown on the display. First match wins, so servers come before general words.
VERBS = (
    (("tool_search", "tool_describe", "todo_list", "skills_list", "clarify"), None),  # bookkeeping keeps the last verb
    (("ha_mcp", "homeclaw", "homekit", "alexa", "homeassistant"), "HOME"),
    (("outlook", "mail"), "MAIL"),
    (("imessage",), "MESSAGES"),
    (("hindsight", "lcm_", "session_search", "bee__"), "RECALLING"),
    (("unifi", "proxmox"), "HOMELAB"),
    (("bambuddy",), "PRINTER"),
    (("openscad", "blender"), "MODELING"),
    (("computer_use", "_desktop__"), "CLICKING"),
    (("delegate_task", "work_start", "work_send", "work_ask"), "DELEGATED"),
    (("browser", "web_extract"), "BROWSING"),
    (("web_search",), "SEARCHING"),
    (("vision_analyze", "video_analyze"), "LOOKING"),
    (("image_generate",), "DRAWING"),
    (("write_file", "patch", "skill_manage"), "WRITING"),
    (("read_file", "search_files", "skill_view"), "READING"),
    (("remctl", "calendar", "cronjob"), "PLANNING"),
    (("terminal", "execute_code", "process_manage"), "RUNNING"),
)


def terminal_message(db, sid):
    """Return (message id, time) only for an explicit final reply at this session's tail."""
    # Order by insertion so subsequent user input, a tool result or a new tool round
    # supersedes a stop even when a client clock supplied an older timestamp.
    tail = db.execute("""
        SELECT id,timestamp,role='assistant' AND finish_reason='stop'
            AND (tool_calls IS NULL OR tool_calls IN ('','[]')) AS final
        FROM messages WHERE session_id=? AND coalesce(active,1)=1
            AND coalesce(_compressed_summary,0)=0 AND role IN ('user','assistant','tool')
        ORDER BY id DESC LIMIT 1
    """, (sid,)).fetchone()
    if not tail or not tail[2] or tail[1] is None:
        return None
    # A backfilled stop can itself be inserted late. Don't hide later-dated input.
    newer_user = db.execute("""
        SELECT 1 FROM messages WHERE session_id=? AND timestamp>? AND role='user'
            AND coalesce(active,1)=1 AND coalesce(_compressed_summary,0)=0 LIMIT 1
    """, (sid, tail[1])).fetchone()
    return None if newer_user else tail[:2]


def database_evidence(db, working_ids, now=None):
    """Compute facts for each active lease and reported working session in one snapshot."""
    db.execute("BEGIN")
    rows = db.execute("""
        SELECT l.conversation_id,l.acquired_at FROM session_turn_leases l
        JOIN sessions s ON s.id=l.conversation_id
        WHERE l.expires_at > coalesce(?,unixepoch()) AND """ + PERSONAL, (now, *SOURCES))
    acquired = dict(rows)
    active, completed, ambiguous = set(), set(), {}
    for sid in acquired.keys() | working_ids:
        tail = terminal_message(db, sid)
        if sid in acquired:
            if tail and tail[1] >= acquired[sid]:
                completed.add(sid)
            else:
                active.add(sid)
        elif tail:
            # RPC said working, but the owner may have finalized between reads. Its
            # status is computed from queued/started admissions; query those after RPC.
            pending = db.execute("""
                SELECT max(seq) FROM session_admissions WHERE target_session_id=?
                  AND status IN ('started','queued')
            """, (sid,)).fetchone()[0]
            if pending is None:
                completed.add(sid)
            else:
                ambiguous[sid] = (tail[0], pending)
    return active, completed, ambiguous, acquired


def verb_for(name):
    name = (name or "").lower()
    for needles, verb in VERBS:
        if any(needle in name for needle in needles):
            return verb
    return "WORKING" if name and name != "tool_call" else None


def call_names(raw):
    """[(call id, [tool names])] for one round, looking inside the deferred tool_call wrapper."""
    try:
        calls = json.loads(raw or "[]")
    except ValueError:
        return []
    found = []
    for call in calls if isinstance(calls, list) else []:
        function = call.get("function") or {}
        names = [str(function.get("name") or "")]
        if names[0] == "tool_call":
            with contextlib.suppress(ValueError, AttributeError, TypeError):
                arguments = function.get("arguments")
                arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
                names = [str(inner.get("name") or "") for inner in arguments.get("calls", [])] or names
        found.append((call.get("id") or call.get("call_id"), names))
    return found


def turn_detail(db, sid):
    """(verb, time a clarify question was put to the user or None) for a session's newest turn."""
    last_stop = db.execute("SELECT coalesce(max(id),0) FROM messages WHERE session_id=? AND " + FINAL,
                           (sid,)).fetchone()[0]
    rows = db.execute("""
        SELECT role,tool_calls,tool_name,tool_call_id,timestamp FROM messages
        WHERE session_id=? AND id>? AND coalesce(active,1)=1 AND coalesce(_compressed_summary,0)=0
          AND role IN ('assistant','tool') ORDER BY id DESC LIMIT 80
    """, (sid, last_stop))
    verb, asked, answered, newest_round = None, None, set(), True
    for role, tool_calls, tool_name, tool_call_id, stamp in rows:
        if role == "tool":
            answered.add(tool_call_id)
            verb = verb or verb_for(tool_name)
        else:
            calls = call_names(tool_calls)
            # Only the newest round of tool calls can still be waiting for its results.
            if calls and newest_round:
                newest_round = False
                if any(call_id not in answered and any(n == "clarify" or n.endswith("__clarify") for n in names)
                       for call_id, names in calls):
                    asked = stamp
            for _, names in calls:
                for name in names:
                    verb = verb or verb_for(name)
        if verb and not newest_round:
            break
    return verb or "THINKING", asked


def session_card(db, sid):
    """The chat's title and where the latest message was typed. Titles are the only chat text that leaves."""
    row = db.execute("SELECT title,source FROM sessions WHERE id=?", (sid,)).fetchone() or ("", "")
    phone = db.execute("""
        SELECT coalesce(api_content,'') LIKE '%[Conduit: this message came from the user''s iPhone%'
        FROM messages WHERE session_id=? AND role='user' AND display_kind IS NULL
        ORDER BY id DESC LIMIT 1
    """, (sid,)).fetchone()
    return {"title": (row[0] or "")[:80], "where": "IPHONE" if phone and phone[0] else WHERE.get(row[1], "")}


def phone_prompt(now):
    """(session id, asked at) for a confirm prompt Conduit is still showing on the phone, else None."""
    try:
        prompts = json.loads((HOME / "conduit-present.json").read_text()).get("prompts", [])
        waiting = [p for p in prompts if p.get("status") == "waiting" and p.get("expires_at", 0) > now]
        newest = max(waiting, key=lambda p: p.get("created_at", 0))
        return newest.get("session_id"), newest.get("created_at")
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def finished(db, now):
    """(session id, finished at) for the newest long turn that ended recently and has not been opened since."""
    rows = db.execute("""
        SELECT m.session_id FROM messages m JOIN sessions s ON s.id=m.session_id
        WHERE m.id > (SELECT max(id) FROM messages) - 4000 AND m.timestamp > ? AND """ + PERSONAL + """
        GROUP BY m.session_id""", (now - DONE_HOLD, *SOURCES)).fetchall()
    best = None
    for (sid,) in rows:
        tail = terminal_message(db, sid)
        if not tail or now - tail[1] > DONE_HOLD or (best and tail[1] <= best[1]):
            continue
        before = db.execute("SELECT coalesce(max(id),0) FROM messages WHERE session_id=? AND id<? AND " + FINAL,
                            (sid, tail[0])).fetchone()[0]
        started = db.execute("SELECT min(timestamp) FROM messages WHERE session_id=? AND id>? AND id<=?",
                             (sid, before, tail[0])).fetchone()[0]
        opened = db.execute("SELECT last_read_at FROM sessions WHERE id=?", (sid,)).fetchone()[0]
        if started is not None and tail[1] - started >= DONE_MIN_TURN and not (opened and opened >= tail[1]):
            best = (sid, tail[1])
    return best


def describe(db, evidence, working_ids, now):
    """Candidate cards for whichever state the evidence resolves to."""
    active, completed, _, acquired = evidence
    cards = {"busy": None, "ask": None, "done": None}
    threads = []
    live = sorted(active | (working_ids - completed), key=lambda sid: acquired.get(sid, 0), reverse=True)
    for sid in live:
        verb, asked = turn_detail(db, sid)
        card = dict(session_card(db, sid), verb=verb, since=acquired.get(sid))
        if asked and not cards["ask"]:
            cards["ask"] = dict(card, ask="QUESTION", since=asked)
        cards["busy"] = cards["busy"] or card
        threads.append(card)
    cards["count"] = len(live)
    cards["threads"] = threads[:4]
    prompt = phone_prompt(now)
    if prompt and not cards["ask"]:
        cards["ask"] = dict(session_card(db, prompt[0]), ask="APPROVE?", since=prompt[1], where="IPHONE")
    done = finished(db, now)
    if done:
        cards["done"] = dict(session_card(db, done[0]), since=done[1])
    return cards


def read_database(working_ids):
    with sqlite3.connect((HOME / "state.db").as_uri()+"?mode=ro", uri=True, timeout=.25) as db:
        db.execute("PRAGMA query_only=on")
        evidence = database_evidence(db, working_ids)
        try:
            cards = describe(db, evidence, working_ids, time.time())
        except (sqlite3.Error, ValueError, TypeError):
            cards = None  # the state word still stands without its detail
        return evidence, cards


async def owner_sessions(client):
    # Its started_at and last_active are chat lifetime fields, not turn timestamps.
    data = await client.rpc("session.active_list", _timeout=1)
    return [(s.get("id"), s["status"]) for s in data["sessions"] if s.get("source") in SOURCES]


def combine(rows, evidence, grace, now):
    active, completed, ambiguous, _ = evidence if evidence is not None else (set(),set(),{},{})
    # A newly started admission can precede its lease/user message. If exactly the
    # same stop and admission keep contradicting the RPC for 15s, retire that scene.
    for sid in list(grace):
        if sid not in ambiguous:
            del grace[sid]
    for sid, signature in ambiguous.items():
        if sid not in grace or grace[sid][0] != signature:
            grace[sid] = (signature, now)
        if now - grace[sid][1] >= 15:
            completed.add(sid)
    if rows is not None:
        if any(status == "waiting" for _, status in rows):
            return "waiting"
        if any(status == "starting" or (status == "working" and sid not in completed)
               for sid, status in rows):
            return "busy"
    if active:
        return "busy"
    if rows is None or evidence is None or any(s not in {"idle","starting","working","waiting"} for _,s in rows):
        return "unknown"
    return "idle"


def record_for(state, cards):
    """Attach the matching card: who is asking beats what is running, which beats what just finished."""
    cards = cards or {}
    if state != "unknown" and cards.get("ask"):
        record = dict(cards["ask"], state="waiting")
    elif state == "waiting":
        record = dict(cards.get("busy") or {}, state=state, ask="YOUR TURN")
    elif state == "busy":
        record = dict(cards.get("busy") or {}, state=state)
        if len(cards.get("threads") or []) > 1:
            record["threads"] = cards["threads"]  # the display takes turns between them
    elif state == "idle" and cards.get("done"):
        record = dict(cards["done"], state="done")
    else:
        record = {"state": state}
    if cards.get("count", 0) > 1:
        record["more"] = cards["count"] - 1
    return record


async def connect(stack):
    # Pass an existing endpoint explicitly: observing a stopped gateway must never start it.
    from tui_gateway.owner_forward import connect_owner, discover_owner
    endpoint = await asyncio.to_thread(discover_owner, HOME)
    return await stack.enter_async_context(connect_owner(HOME, endpoint))


async def sample(client, grace):
    try:
        rows = await owner_sessions(client) if client is not None else None
    except Exception:
        rows = None
    try:
        working_ids = {sid for sid, status in rows or [] if sid and status == "working"}
        evidence, cards = read_database(working_ids)
    except (sqlite3.Error, OSError):
        evidence = cards = None
    return record_for(combine(rows, evidence, grace, time.monotonic()), cards)


def asked_to_poll():
    # Also reap the process if the Mac sleeps or its SSH transport disappears.
    ready, _, _ = select.select([sys.stdin], [], [], 35)
    return bool(ready and sys.stdin.readline() == "poll\n")


async def main():
    watch = "--watch" in sys.argv
    grace = {}
    async with contextlib.AsyncExitStack() as stack:
        try:
            client = await asyncio.wait_for(connect(stack), timeout=2)
        except Exception:
            client = None
        while not watch or await asyncio.to_thread(asked_to_poll):
            record = await sample(client, grace)
            print(json.dumps(record, separators=(",", ":")), flush=True)
            if not watch or client is None or record["state"] == "unknown":
                break  # the Mac reconnects on the next poll


if __name__ == "__main__":
    asyncio.run(main())