# MiniToo activity

Run `./status.py` for one JSON snapshot. For a running display use `./status.py --watch`. It writes one JSON line every five seconds and keeps its SSH and Hermes RPC connections open. Use `--interval 2` through `--interval 30` to change the polling interval. Python callers can import `snapshots()` and use `next()` for each poll. There is no delay in the generator. Wrap it in `contextlib.closing()` or call its `close()` when finished.

Each agent reports an object. `state` is `idle`, `busy`, `waiting`, `done` or `unknown`. Treat `unknown` as unavailable and avoid announcing a completion on that transition. The other fields appear when known.

| Field | Meaning |
| --- | --- |
| `verb` | One word for the newest tool step of a busy turn, such as BROWSING or CODING. THINKING before the first tool |
| `since` | Unix time the turn began, the question was asked, or the turn finished |
| `title` | The chat’s title |
| `where` | Where the ask came from: DESKTOP, IPHONE, TELEGRAM, WALKIE, TERMINAL or CODEX |
| `ask` | For `waiting`: QUESTION, APPROVE? or YOUR TURN |
| `more` | How many other chats of the same agent are also working |
| `threads` | For `busy` with several chats working: up to four of them, newest first, each with its own `verb`, `since`, `title` and `where`. The display takes turns between them |

Only status fields, tool names and chat titles are read. Titles are the only chat text that leaves its host.

## Friday

Friday comes from the latest projected turn for each unarchived Codex Desktop root chat in the Friday workspace on this Mac. The reader ignores subagent threads and superseded turns.

- **Busy.** The latest turn is in progress and the thread was updated in the last 30 minutes. The verb is the item type of the newest tool step, and an MCP call is named by its server.
- **Waiting.** Friday’s newest question has no user message after it, for up to 30 minutes. Codex projects a question sent with the user-message tool as an agent message whose id starts with `call_` and which carries `questions`. A question outranks the work around it. Friday’s chats run with approval mode `never`, so there are no command approvals to show.
- **Done.** The latest turn completed in the last ten minutes and ran for at least a minute.

Codex closes a database it is not using. A cleanly closed write-ahead database has no shared-memory file, so a read-only open fails, and the reader then opens it as immutable. Without that fallback Friday reads as `unknown` and the clock shows SYNC whenever Codex has closed its history.

## Eve

Eve comes from the default Hermes profile on a NAS, reached over SSH as the host `your-nas`. The Mac sends `eve.py` to the Hermes container on each connection, where it reads `state.db` read-only and answers each poll with one JSON object. Data stays on its owning host. Closing the watcher releases the remote connection. A remote reader also retires after 35 seconds without a poll. The reader excludes cron and subagent sessions.

- **Busy.** An interactive turn lease establishes busy until the same session records a final assistant stop after acquisition. Later user input, tool activity or a new lease restores busy. The reader also requests `session.active_list` from the existing gateway with its normal local client. A working RPC row with a finished session tail, no lease and no pending admission clears immediately. If an admission still claims work, the persistent reader allows 15 seconds for new evidence. The verb comes from the newest tool call or result in the turn. Bookkeeping tools such as tool search keep the previous verb.
- **Waiting.** Any of three signals. The newest round of tool calls includes `clarify` with no result yet: QUESTION. Conduit’s `conduit-present.json` holds an unexpired prompt whose status is `waiting`: APPROVE?. The gateway reports a waiting session: YOUR TURN. Eve’s command approvals are off (`approvals.mode: off`), so there is no approval prompt to detect. If that changes, consume Hermes’s `on_human_input_request` and `on_human_input_resolved` plugin hooks.
- **Done.** A personal chat’s final reply landed in the last ten minutes after a turn of at least a minute, and Hermes has not recorded the chat as read since.
- **Where.** The session’s source. A turn whose message carries Conduit’s phone marker reads IPHONE.

The one-shot command times out the NAS query after four seconds. Mac and NAS clients require no additional Python packages.