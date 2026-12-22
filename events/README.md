# MiniToo activity

Run `./status.py` for one JSON snapshot. For a running display use `./status.py --watch`. It writes one JSON line every five seconds and keeps its SSH and Hermes RPC connections open. Use `--interval 2` through `--interval 30` to change the polling interval. Python callers can import `snapshots()` and use `next()` for each poll. There is no delay in the generator. Wrap it in `contextlib.closing()` or call its `close()` when finished.

Each agent reports an object. `state` is `idle`, `busy`, `waiting`, `done` or `unknown`. Treat `unknown` as unavailable and avoid announcing a completion on that transition. The other fields appear when known.

| Field | Meaning |
| --- | --- |
| `verb` | One word for the newest tool step of a busy turn, such as BROWSING or CODING. THINKING before the first tool |
| `kind` | Busy work category for resident scenes: bookkeeping, mail, research, chat, technical, 3dprinting or smarthome |
| `since` | Unix time the turn began, the question was asked, or the turn finished |
| `title` | The chat’s title |
| `id` | The chat’s id, so a button can open it |
| `where` | Where the ask came from: DESKTOP, IPHONE, WALKIE, TERMINAL or CODEX |
| `ask` | For `waiting`: QUESTION, APPROVE? or YOUR TURN |
| `more` | How many other chats of the same agent are also working, across both of Friday's apps |
| `threads` | For `busy` with several chats working: up to four of them, newest first, each with its own `verb`, `kind`, `since`, `title` and `where`. Live scenes take turns between them; resident scenes use the primary chat |

Only status fields, tool names and chat titles are read. Titles are the only chat text that leaves its host. The work-kind table in `hermes.py` prefers domain-specific tool names across the recent turn (for example Lunch Money, Outlook, Bambu or Home Assistant), then general tool signals (shell/edits or web search/extract), then title keywords, then `chat`. The newest recognized signal in each tier wins. Shell command lines and tool arguments do not classify the work; Hermes unwraps only tool names from deferred calls.

## Friday

Friday works in two places, and the display shows both. Her Hermes profile (`friday`, in the same NAS container as Eve) is read exactly as Eve's is below, over the same connection. Codex Desktop on this Mac is read locally. The Mac merges the two records: a question in either app beats work in either, work beats a finished turn, and a finished turn beats idle. When both apps are working, their chats take turns on the display, newest first, and `more` counts chats in both. Friday reads as `unknown` only when neither app is active and one of them can't be read.

### Friday in Codex

Codex supplies the latest projected turn for each unarchived Codex Desktop root chat in the Friday workspace on this Mac. The reader ignores subagent threads and superseded turns. `where` is CODEX.

- **Busy.** The latest turn is in progress and the thread was updated in the last 30 minutes. The verb is the item type of the newest tool step, and an MCP call is named by its server. The kind uses up to 32 recent tool items of that turn: types (such as `commandExecution`, `fileChange` and `webSearch`) and MCP `server`/`tool` fields, where present.
- **Waiting.** Friday’s newest question has no user message after it, for up to 30 minutes. Codex projects a question sent with the user-message tool as an agent message whose id starts with `call_` and which carries `questions`. A question outranks the work around it. Friday’s chats run with approval mode `never`, so there are no command approvals to show.
- **Done.** The latest turn completed in the last ten minutes and ran for at least a minute.

Codex closes a database it is not using. A cleanly closed write-ahead database has no shared-memory file, so a read-only open fails, and the reader then opens it as immutable. Without that fallback Friday reads as `unknown` and the clock shows SYNC whenever Codex has closed its history.

## Hermes: Eve and Friday

Eve is the `default` Hermes profile and Friday is the `friday` profile. Both run in one container and gateway on a NAS, reached over SSH as the host `your-nas`. The Mac sends `hermes.py` to that container on each connection. The reader opens each profile's `state.db` read-only, holds one gateway connection per profile, and answers each poll with one JSON object per agent. Data stays on its owning host. Closing the watcher releases the remote connection. A remote reader also retires after 35 seconds without a poll. Sessions count only when they belong to that profile and come from a personal client (Desktop, Walkie, terminal or the API). Cron, scheduled one-shots, tool and subagent sessions are excluded, and so are the hidden sessions behind a shared bot room.

- **Busy.** An interactive turn lease establishes busy until the same session records a final assistant stop after acquisition. Later user input, tool activity or a new lease restores busy. The reader also requests `session.active_list` from the profile's gateway with its normal local client. A working RPC row with a finished session tail, no lease and no pending admission clears immediately. If an admission still claims work, the persistent reader allows 15 seconds for new evidence. The verb comes from the newest tool call or result in the turn. Bookkeeping tools such as tool search keep the previous verb.
- **Waiting.** Any of three signals. The newest round of tool calls includes `clarify` with no result yet: QUESTION. Hermes's own prompt record (`state_meta`, `gateway.prompts.v1.<chat>`: ids, times and state, no command text) holds an open approval that hasn't expired: APPROVE?. The gateway reports a waiting session for any other reason: YOUR TURN.
- **Done.** A personal chat’s final reply landed in the last ten minutes after a turn of at least a minute, and Hermes has not recorded the chat as read since.
- **Where.** The client that created the session: DESKTOP for the desktop app (including `local` sessions it created), WALKIE or TERMINAL. A turn whose message carries Conduit’s phone marker reads IPHONE.

The one-shot command times out the NAS query after four seconds. If the NAS can't be reached, Eve reads as `unknown` and Friday falls back to Codex. Mac and NAS clients require no additional Python packages.
