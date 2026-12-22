"""Run inside the Hermes container. Answer each poll from the Mac with one small status record per agent."""
import asyncio
import contextlib
import json
import re
import select
import sqlite3
import sys
import time
from pathlib import Path

# Each agent's Hermes profile: its name in the sessions table and its home. One gateway serves both.
PROFILES = {"eve": ("default", Path("/opt/data")), "friday": ("friday", Path("/opt/data/profiles/friday"))}
# Personal clients. Cron, scheduled one-shots and agent workers have their own sources.
SOURCES = ("desktop", "gui", "tui", "cli", "local", "walkie", "api_server")
PERSONAL = """s.archived=0 AND coalesce(s.profile_name,'default')=?
          AND coalesce(s.created_source,s.source) NOT IN ('cron','subagent','tool','oneshot')
          AND s.source IN (""" + ",".join("?" for _ in SOURCES) + ")"
FINAL = """role='assistant' AND finish_reason='stop' AND (tool_calls IS NULL OR tool_calls IN ('','[]'))
          AND coalesce(active,1)=1"""
DONE_HOLD = 600     # keep "done" on screen this long after a turn ends
DONE_MIN_TURN = 60  # and only for a turn long enough to have walked away from
WHERE = {"desktop": "DESKTOP", "gui": "DESKTOP", "walkie": "WALKIE", "tui": "TERMINAL", "cli": "TERMINAL"}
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


# Match normalized tool/server names, not call arguments. Domain tools anywhere
# in the recent turn beat incidental shell/search steps; newest wins within a tier.
DOMAIN_TOOLS = (
    ("bookkeeping", r"lunch ?money|copilot ?(?:money|finance)|finances?|bookkeeping|cardpointers|reconcile purchases"),
    ("mail", r"outlook|gmail|smtp|(?:list|read|search|send|draft|reply) (?:mail|email)"),
    ("3dprinting", r"bambu(?:ddy|lab)?|openscad|3d print(?:ing|er)?|printer|orca ?slicer"),
    ("smarthome", r"ha mcp|home ?assistant|homeclaw|homekit|alexa|zigbee2mqtt|mqtt|scrypted|frigate"),
)
GENERAL_TOOLS = (
    ("technical", r"terminal|ssh|execute code|write file|file change|apply patch|patch|command execution|proxmox|unifi"),
    ("research", r"web search|web extract"),
)
TITLE_KINDS = (
    ("bookkeeping", r"finance|finances|financial|bookkeeping|budget|banking|lunch money|copilot money|reconciliation"),
    ("mail", r"mail|e mail|emails?|inbox|outlook|gmail"),
    ("3dprinting", r"3d print(?:ing|s|er|ers)?|bambu(?:ddy|lab)?|filament|slicer|openscad"),
    ("smarthome", r"smart home|home ?assistant|homekit|homeclaw|alexa|zigbee|frigate"),
    ("technical", r"technical|homelab|ssh|proxmox|unifi|docker|nas|firmware|networking|coding|debug(?:ging)?"),
    ("research", r"research|look ?up|investigation|literature review"),
)
DOMAIN_TOOLS, GENERAL_TOOLS, TITLE_KINDS = (
    tuple((kind, re.compile(r"\b(?:" + pattern + r")\b")) for kind, pattern in table)
    for table in (DOMAIN_TOOLS, GENERAL_TOOLS, TITLE_KINDS)
)


def normalized(signal):
    signal = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", signal or "")
    return re.sub(r"[\W_]+", " ", signal.casefold())


def match_kind(signal, table):
    return next((kind for kind, pattern in table if pattern.search(signal)), None)


def classify_kind(title, tools=()):
    """Classify the newest-to-oldest tool signals for one turn, then its title."""
    general = None
    for name in tools:
        signal = normalized(name)
        domain = match_kind(signal, DOMAIN_TOOLS)
        if domain:
            return domain
        general = general or match_kind(signal, GENERAL_TOOLS)
    return general or match_kind(normalized(title), TITLE_KINDS) or "chat"


class Agent:
    """One agent's profile, its gateway connection and its grace timers."""

    def __init__(self, profile, home):
        self.profile, self.home, self.client, self.grace = profile, home, None, {}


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


def database_evidence(db, profile, working_ids, now=None):
    """Compute facts for each active lease and reported working session in one snapshot."""
    db.execute("BEGIN")
    rows = db.execute("""
        SELECT l.conversation_id,l.acquired_at FROM session_turn_leases l
        JOIN sessions s ON s.id=l.conversation_id
        WHERE l.expires_at > coalesce(?,unixepoch()) AND """ + PERSONAL, (now, profile, *SOURCES))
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
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        if not isinstance(function, dict):
            continue
        names = [str(function.get("name") or "")]
        if names[0] == "tool_call":
            with contextlib.suppress(ValueError, AttributeError, TypeError):
                arguments = function.get("arguments")
                arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
                names = [str(inner.get("name") or "") for inner in arguments.get("calls", [])] or names
        found.append((call.get("id") or call.get("call_id"), names))
    return found


def turn_detail(db, sid, title):
    """(verb, kind, time the user was asked or None) for a session's newest turn."""
    last_stop = db.execute("SELECT coalesce(max(id),0) FROM messages WHERE session_id=? AND " + FINAL,
                           (sid,)).fetchone()[0]
    rows = db.execute("""
        SELECT role,tool_calls,tool_name,tool_call_id,timestamp FROM messages
        WHERE session_id=? AND id>? AND coalesce(active,1)=1 AND coalesce(_compressed_summary,0)=0
          AND role IN ('assistant','tool') ORDER BY id DESC LIMIT 80
    """, (sid, last_stop))
    verb, asked, answered, newest_round = None, None, set(), True
    names_seen = []
    for role, tool_calls, tool_name, tool_call_id, stamp in rows:
        if role == "tool":
            answered.add(tool_call_id)
            verb = verb or verb_for(tool_name)
            names_seen.append(tool_name)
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
                    names_seen.append(name)
    return verb or "THINKING", classify_kind(title, names_seen), asked


PROMPTS = "gateway.prompts.v1."      # state_meta keys, one per chat


def session_card(db, sid):
    """The chat's title and where the latest message was typed. Titles are the only chat text that leaves."""
    title, source, created = db.execute("SELECT title,source,created_source FROM sessions WHERE id=?",
                                        (sid,)).fetchone() or ("", "", "")
    phone = db.execute("""
        SELECT coalesce(api_content,'') LIKE '%[Conduit: this message came from the user''s iPhone%'
        FROM messages WHERE session_id=? AND role='user' AND display_kind IS NULL
        ORDER BY id DESC LIMIT 1
    """, (sid,)).fetchone()
    # A "local" session belongs to whichever client created it: the desktop app or a terminal.
    client = created if source == "local" else source
    return {"id": sid, "title": (title or "")[:80], "where": "IPHONE" if phone and phone[0] else WHERE.get(client, "")}


def open_approval(db, profile, now):
    """(session id, asked at) for the newest command approval Hermes is still waiting on, else None.

    Hermes keeps a small record of each prompt (ids and times, no command text) in state_meta."""
    newest = None
    try:
        for sid, value in db.execute("""
                SELECT s.id, m.value FROM state_meta m JOIN sessions s ON s.id=substr(m.key,?)
                WHERE m.key >= ? AND m.key < ? AND """ + PERSONAL,
                (len(PROMPTS) + 1, PROMPTS, PROMPTS[:-1] + "/", profile, *SOURCES)):
            for prompt in json.loads(value):
                if (prompt.get("kind") == "approval" and prompt.get("state") == "open"
                        and (prompt.get("deadline_at") or 0) > now
                        and (newest is None or prompt["created_at"] > newest[1])):
                    newest = (sid, prompt["created_at"])
    except (sqlite3.Error, ValueError, AttributeError, KeyError, TypeError):
        return None                 # the gateway's own "waiting" still shows YOUR TURN
    return newest


def finished(db, profile, now):
    """(session id, finished at) for the newest long turn that ended recently and has not been opened since."""
    rows = db.execute("""
        SELECT m.session_id FROM messages m JOIN sessions s ON s.id=m.session_id
        WHERE m.id > (SELECT max(id) FROM messages) - 4000 AND m.timestamp > ? AND """ + PERSONAL + """
        GROUP BY m.session_id""", (now - DONE_HOLD, profile, *SOURCES)).fetchall()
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


def describe(db, agent, evidence, working_ids, now):
    """Candidate cards for whichever state the evidence resolves to."""
    active, completed, _, acquired = evidence
    cards = {"busy": None, "ask": None, "done": None}
    threads = []
    live = sorted(active | (working_ids - completed), key=lambda sid: acquired.get(sid, 0), reverse=True)
    for sid in live:
        card = session_card(db, sid)
        verb, kind, asked = turn_detail(db, sid, card["title"])
        card.update(verb=verb, kind=kind, since=acquired.get(sid))
        if asked and not cards["ask"]:
            cards["ask"] = dict(card, ask="QUESTION", since=asked)
        cards["busy"] = cards["busy"] or card
        threads.append(card)
    cards["count"] = len(live)
    cards["threads"] = threads[:4]
    prompt = open_approval(db, agent.profile, now)
    if prompt and not cards["ask"]:
        cards["ask"] = dict(session_card(db, prompt[0]), ask="APPROVE?", since=prompt[1])
    done = finished(db, agent.profile, now)
    if done:
        cards["done"] = dict(session_card(db, done[0]), since=done[1])
    return cards


def read_database(agent, working_ids):
    with sqlite3.connect((agent.home / "state.db").as_uri()+"?mode=ro", uri=True, timeout=.25) as db:
        db.execute("PRAGMA query_only=on")
        evidence = database_evidence(db, agent.profile, working_ids)
        try:
            cards = describe(db, agent, evidence, working_ids, time.time())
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


async def attach(stack, agent):
    # Pass an existing endpoint explicitly: observing a stopped gateway must never start it.
    from tui_gateway.owner_forward import connect_owner, discover_owner
    try:
        endpoint = await asyncio.wait_for(asyncio.to_thread(discover_owner, agent.home), timeout=2)
        agent.client = await asyncio.wait_for(stack.enter_async_context(connect_owner(agent.home, endpoint)), timeout=2)
    except Exception:
        agent.client = None


async def sample(agent):
    try:
        rows = await owner_sessions(agent.client) if agent.client is not None else None
    except Exception:
        rows = None
    try:
        working_ids = {sid for sid, status in rows or [] if sid and status == "working"}
        evidence, cards = read_database(agent, working_ids)
    except (sqlite3.Error, OSError):
        evidence = cards = None
    return record_for(combine(rows, evidence, agent.grace, time.monotonic()), cards)


def asked_to_poll():
    # Also reap the process if the Mac sleeps or its SSH transport disappears.
    ready, _, _ = select.select([sys.stdin], [], [], 35)
    return bool(ready and sys.stdin.readline() == "poll\n")


async def main():
    watch = "--watch" in sys.argv
    agents = {name: Agent(*profile) for name, profile in PROFILES.items()}
    async with contextlib.AsyncExitStack() as stack:
        await asyncio.gather(*(attach(stack, agent) for agent in agents.values()))
        while not watch or await asyncio.to_thread(asked_to_poll):
            records = {name: await sample(agent) for name, agent in agents.items()}
            print(json.dumps(records, separators=(",", ":")), flush=True)
            if not watch or any(agent.client is None or records[name]["state"] == "unknown"
                                for name, agent in agents.items()):
                break  # the Mac reconnects on the next poll


if __name__ == "__main__":
    asyncio.run(main())
