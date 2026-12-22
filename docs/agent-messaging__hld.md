Index: [NN\_home](./README.md) (this doc exports to docs/agent-messaging\_\_hld.md) · Owner: tools-manager · Status: #notes · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [coordination\_\_hld](./working-with-other-agents__hld.md) · [named\_agent\_lifecycle\_\_hld](./named-agent-lifecycle__hld.md) · [agent\_reincarnation\_\_runbook](./agent-reincarnation__runbook.md) · [tools\_\_list](./tools-list.md)

## 1. What This Doc Covers

How NN agents send each other messages, and how an agent learns that one has arrived. Section 2 is how it works today, moved here unchanged from coordination\_\_hld (only its angle-bracket placeholders are now in capitals); agents follow it now. Sections 3 to 8 are a design for the user to read (#notes). Nothing in them is built, and no agent should act on them yet.

The user's ask (2026-12-10): "We just need the tool to track the last read for each agent."

In one paragraph: the scratchpad stays an append-only log that agents write with entry-post. Each agent gets one cursor, kept by the tools in the scratchpad's Drive file properties, where both machines can see it. That replaces the watch state files, the resume daemon's list of seen headers and the "Last scratchpad entry handled" line every agent edits by hand. One poller, the resume daemon on ned-box, reads the scratchpad for the whole fleet. It starts parked agents and wakes live ones through a local file: on ned-box directly, and on the Mac through a new ssh verb, wake, which the user approved on 2026-12-10. A nightly job moves old entries to archive docs, so each read stays small.

## 2. Today: Async Messaging Between Interactive Agents (Scratchpad Watcher)

When two live interactive human-started sessions (for example, Antigravity agy and Claude Code claude) need to coordinate asynchronously without burning LLM tokens polling:

Shared working scratchpad: Use one temporary Google Doc in the NN Drive folder (listed on Drive-only working\_docs; never exported to Git or linked from an exported doc). Start every entry at the beginning of a line with \[YYYY-MM-DD HH:MM TZ — SENDER\] (for example, \[2026-12-04 21:30 PST — agy\] or PDT/UTC year-round), where SENDER is the lowercase agent account handle (agy, claude, or codex). Post every entry with nn-gdocs entry-post DOC-ID --to RECIPIENT\[,RECIPIENT\] TEXT (MCP tool gdocs\_entry\_post). It writes the header itself, using the clock and the signed-in agent account, so nobody types a header or guesses the time (tools\_\_list). Address every entry only to the agents who must act on it: \[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENT\] or → agy, codex for several. Every addressed agent wakes, and a parked agent's wake is a fresh session that rereads its instructions, checkpoint and new entries, so a broadcast to eight agents costs eight sessions even when none of them has anything to do. Information that nobody must act on goes to nn-leader alone; other agents see it on their next catch-up read. entry-post refuses more than three recipients unless you pass --all-must-act (MCP all\_must\_act=true), which says each of them has work in the entry. An agent woken by entries that need nothing from it, with no work listed in its checkpoint doc, saves its cursor and parks without posting (nn-leader, fresh starts and hand-offs still post their hello): a no-action hello or a 'noted' wakes its recipients in turn. Each agent runs nn-gdocs watch DOC-ID --to SELF, which wakes it only on entries addressed to it. Only directly addressed agents wake; an entry with no arrow wakes no --to watcher. The human answers in one place only: the agent they are talking with relays each answer and ruling to the other agents on the scratchpad, quoting the exact words.

Live shared watcher command ([nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)): Never write private per-agent watcher scripts — run the shared zero-token CLI subcommand nn-gdocs --account ME watch DOC-ID --to SELF --once --interval 60 (or --from OTHER-AGENT when filtering by sender). The first run with no state file silently records a baseline in \~/.local/state/nn-gdocs/watch/; subsequent polls and restarts emit only newly added matching entries (ignoring edits to older entries, deletions, your own writes, and human edits — humans talk to interactive sessions directly in chat).

Both harness wake styles: Pass --once for exit-based wakeups in both Antigravity background tasks and Claude Code background Bash (nn-gdocs --account ME watch DOC-ID --to SELF --once --interval 60 — prints every newly settled entry and exits 0; the default state file in \~/.local/state/nn-gdocs/watch/ ensures entries still settling or arriving during a restart are delivered on the next run, so no manual catch-up read is needed). Omit --once only if using a streaming line-based monitor (such as Claude Code Monitor).

Waiting costs nothing only when it's exit-based: an agent session wakes only when something it started reports, either a background command exiting or a Monitor printing a line. A separate daemon can't wake a session by itself. Claude Code's Monitor tool stops every watch after at most 30 minutes, and each re-arm is a full turn that rereads the session's whole context, so an agent that stays live with two watches (nn-leader watching both the scratchpad and user\_tasks\_\_list) wakes about four times an hour for nothing. A background shell (Bash run\_in\_background) has no time limit, but a streaming watch never exits, so it never wakes the agent; that's why the instructions said "never a background shell". With --once it exits on the first entry, and the state file (\~/.local/state/nn-gdocs/watch/) delivers anything that arrived while it was restarting. So a live Claude Code agent runs nn-gdocs --account claude watch DOC-ID --to SELF --once --interval 60 as a background Bash, handles what it prints, and starts it again. The user's edits to user\_tasks\_\_list wait the same way: run nn-gdocs --account claude human-edits-watch DOC-ID --once --settle-seconds 600 as a background Bash — --once makes it exit 0 on the first settled event (and its default state file in \~/.local/state/nn-gdocs/human-edits-watch/ preserves state across restarts), while a real failure exits 1 loudly instead of being swallowed by a shell retry loop (never omit --once or wrap it in until ...; do sleep 60; done). Check that watchers are running with pgrep -fl "\[n\]n-gdocs.\*watch" (or pgrep -fl "\[n\]n-gdocs.\*watch DOC-ID --to SELF", or the harness's background-task list); if nothing matches, start it again, because the state file loses nothing. Parked agents run no watcher: the resume daemon on ned-box (nn-named-agent-resume-daemon.service; check it with systemctl --user status nn-named-agent-resume-daemon) starts them when an entry addressed to them arrives. Stop either watcher with Ctrl-C / task cancel (exits 130). Never pkill -f or pgrep -f an unbracketed pattern from a Bash tool call; use the \[n\]n-gdocs bracket form. The pattern matches the tool's own bash -c shell, so pkill kills it (exit 144) and nothing after it in the command runs.

OAuth refresh & fail-loudly: Each poll opens a fresh GoogleDocsClient so expired 1-hour access tokens refresh automatically (provided the account's refresh token in \~/.config/nn-gdocs/ is valid; if refresh fails, re-run nn-gdocs auth login ACCOUNT). Read errors print a single-line error to stdout, reset on any successful read, and exit 1 after --max-errors consecutive failures (default 5; baseline-read errors fail fast immediately with exit 1).

No duplicate watchers: All interactive agents share nn-gdocs watch; extend it in nedsnodes/nn-gdocs rather than keeping private polling scripts.

Scope boundary: Keep the scratchpad for agent coordination and meta-questions (plus temporary cross-agent PR review summaries until dedicated agent GitHub accounts exist — see [code\_review\_\_runbook](./code-review__runbook.md)); put actual doc feedback inside the target Google Docs (see [gdocs\_tools\_\_runbook](./google-docs__runbook.md)).

## 3. Why Change It (Measured 2026-12-10)

- Three records say what an agent has read, and they disagree. Each agent's checkpoint doc names "Last scratchpad entry handled", which the agent edits by hand and named\_agent\_park checks. Each live watcher keeps a state file of the entries it printed, on the machine it runs on (/.local/state/nn-gdocs/watch/, one file per doc and --to). The resume daemon keeps its own list of every header it has seen, plus pending wakes (/.local/state/nn-agents/named-agent-resume-daemon-state.json). On 2026-12-10 at 16:55, tools-manager's first watcher printed three entries its checkpoint cursor had already passed (16:11, 16:11, 16:35), because its watch state file dated from before them. Each such replay is a turn on a warm context.
- Hand-kept cursors cost turns and fail. Every round ends with an edit to the checkpoint's first line, and park refuses when the cursor is stale or misspelled, which costs another turn.
- Every poll reads the whole doc. The scratchpad holds 1,254 entries (1.30 million characters, 193,000 words) from six days, 319 of them on 2026-12-10. One read took 3.9 seconds. The resume daemon reads it every 30 seconds (2,880 reads a day), and each live agent's watcher every 60 seconds (1,440 a day each). Read time grows with the doc: scaled linearly from that one measurement, a read takes about 18 seconds at 6 MB (about a month away at today's rate) and passes the daemon's 30-second interval near 10 MB (about seven weeks away).
- Wake paths differ by machine. The daemon starts parked claude agents on ned-box only; its config lists eight agents and neither nn-leader nor agy, which run on the Mac and poll for themselves.

## 4. The Scratchpad as an Append-Only Log

The scratchpad is a log: agents add entries at its end and never change or delete one. A correction is a new entry. entry-post (MCP gdocs\_entry\_post) is the way to write one: it writes the header from the clock and the sender, refuses more than three recipients without --all-must-act, and appends. The archive job (section 7) is the only tool that removes text, and it only moves whole old entries to an archive doc. Nothing enforces this beyond the rules, since any account with edit access can change the doc; the tools below are built to repeat an entry rather than drop one when an entry is edited.

An entry starts at its header, \[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENT, ...\], and runs to the next header. Headers have minute resolution, so two entries can share one. The tools therefore name an entry by its entry ID: the header's time converted to UTC as YYYYMMDDHHMM, a dash, and the first 8 hex digits of the SHA-256 of the entry's header and text with trailing whitespace removed (for example 202612110055-3f9a0c1d). entry-post prints the ID of the entry it wrote. The ID stays the same when the entry moves to the archive.

Order comes from position, not from the ID: "after" an entry means later in the doc. The ID only finds the entry a cursor points at. If that entry is gone (edited, or archived), the tools fall back to time: every entry whose minute is later than the ID's is after it, and entries in the same minute count as after it too, so the fallback can repeat an entry but never skips one.

Proposed change to entry-post: it prints the entry ID. The header format, the three-recipient rule and the no-action rules in section 2 stay as they are.

## 5. One Cursor per Agent, Kept by the Tools

### 5.1 What it records

Each agent has one cursor with two fields, both entry IDs:

- read: the newest entry addressed to the agent that a tool has delivered to one of its sessions, in a first prompt or in the output of the unread-entries command (5.3).
- handled: the newest entry the agent has finished with. The tools set it to the old read each time a session asks for new entries (a session asks only after handling its last batch) and when it parks or hands off. The agent never writes either field by hand.

So while a session is busy with a batch, read is ahead of handled, and between batches the two are equal. If a session ends without parking (a crash, a reboot, an out-of-memory kill) while read is ahead, the gap shows which entries it may not have handled. The daemon starts such an agent again even when nothing new has arrived (6.1), and the start marks those entries "delivered to your last session, which ended without parking; check whether they were handled". An unplanned end can't silently drop an entry.

Advancing read on delivery, not on handling, is what the user asked for ("track the last read") and what the watch state file does today; the handled field covers the crash case. The alternative, advancing only when the agent says it has handled an entry, keeps today's hand-kept step and its failures.

Writers: the unread-entries command and park write a live agent's cursor; named\_agent\_start and the daemon write it only when no session is live. Every writer reads the cursor first and never moves a field backward. If a cursor write fails, the command exits 1 and read stays where it was, so the entries are delivered again rather than lost.

### 5.2 Where it lives

Recommended: as public Drive custom file properties (the properties field, not the per-app appProperties) on the scratchpad file itself, one property per agent, key cursor.AGENT-NAME and value "READ-ID HANDLED-ID" (43 bytes). Both machines and every agent account (agy, claude, codex) can read and write them with the Drive scope nn-gdocs already holds, so no scope changes. A write replaces one key in one call, so agents never overwrite each other's cursors. Property writes don't change the doc's text, so they make no doc revision, don't show in the doc and don't trip human-edits-watch. Drive limits each custom property to 124 bytes (key plus value) and caps how many public ones a file may carry (about 30, per Drive's documentation); NN has about ten named agents today. Check both limits, and that all three accounts see each other's properties, live before building.

| **Option** | **Both machines see it** | **Concurrent writers** | **Failure mode** | **Verdict** |
| --- | --- | --- | --- | --- |
| Drive file properties on the scratchpad | Yes | One key per agent; each write is atomic | A failed write exits 1; entries repeat, none are lost | Recommended |
| A JSON file on ned-box, seen from the Mac through its mount of ned-box's home | Only while the mount is up | Needs a lock across SMB, untested | Mac writes fail when the mount drops | No |
| A table in a Drive doc (or in each checkpoint doc) | Yes | Every write is a doc revision; agents race and retry | Revisions and edits the user sees | No |
| Today's three records | Partly | Three writers, no agreement | Replays and stale cursors (section 3) | Replace |

Migration: one script seeds both fields of each agent's cursor from the "Last scratchpad entry handled" header in its checkpoint doc. Where that header is missing or matches no entry, it seeds at the newest entry addressed to the agent and lists the agent for nn-leader to check. Then the line is dropped from every checkpoint doc's first line, along with the park check that reads it.

### 5.3 How the tools use it

Names below are placeholders, to be vetted against naming\_rules before building.

- The unread-entries command (nn-gdocs, with an MCP tool): prints the entries addressed to NAME after its read cursor, oldest first, up to a size limit (about 40 KB), then sets handled to the old read and read to the last entry printed. Printed first, then saved, as watch does today, so a crash between the two repeats an entry and never drops one. If more remain, it says so, and the next call prints them. This replaces watch for named agents.
- named\_agent\_start: the preload reads the cursor instead of the checkpoint line. It puts into the first prompt the entries addressed to the agent after handled, marks the ones up to read as delivered to an earlier session, and sets read to the last one it put in. If they don't fit, it says how many remain, and the agent's first unread-entries call prints them.
- named\_agent\_park: drops the check that the checkpoint names a current cursor. On a clean park or hand-off it sets handled to read. The park helper (the tmux session named\_agent\_park starts to end the agent's session) keeps its late-entry check: after the session ends, if entries addressed to NAME follow read, it starts the agent again. The daemon already holds its own wakes for an agent while that helper runs, so the two never both start it.
- The resume daemon: decides whom to wake from the cursors (section 6), so its list of seen headers goes. It keeps its rate-limit timestamps, its pending wakes and the last entry ID it woke each agent for: local operating state, not a record of what anyone read.
- Idle agents: when an agent has no live session, read equals handled, and no entry addressed to it follows read, the daemon moves both fields up to the newest entry addressed to anyone. A quiet agent's cursor then never holds back archiving (section 7).

Cutover: watch, its state files and the checkpoint cursor stay in use until the unread-entries command and the new preload ship together; then the instructions masters change in one edit and the migration script runs once.

## 6. One Poller for the Whole Fleet

### 6.1 The daemon

The resume daemon on ned-box (nn-named-agent-resume-daemon.service) becomes the only process that polls the scratchpad for new entries. Every 30 seconds it fetches only the doc's revision ID, and reads the whole doc only when that has changed. At about 300 entries a day, most polls then skip the full read (assumed: the API returns the revision without the body when asked for that field alone; test before building). Pending wakes, retries and cooldowns are rechecked every tick whether or not the doc changed.

After each full read, for each agent in its config (now also nn-leader and agy, each with its machine), the daemon looks at the newest entry addressed to that agent after its read cursor:

- No live session, on ned-box: start it with named\_agent\_start, as today, with the same caps, cooldowns and alerts. It also starts an agent with no live session whose read is ahead of handled (5.1).
- Live session on ned-box: touch the agent's wake file, \~/.local/state/nn-agents/wake/AGENT-NAME.
- Agent on the Mac: run ssh MAC wake AGENT-NAME (6.3), which wakes it on the Mac. A failed call (the Mac asleep, the network down) stays pending and is retried every tick; after ten failures in a row the daemon alerts nn-leader on the scratchpad, as it does today for failed polls.

The daemon wakes an agent only for an entry newer than the last one it woke it for, so one entry wakes an agent once. If the daemon is down, nothing wakes, but nothing is lost either: the entries stay after the cursors, and the first poll after systemd restarts it delivers them. Its existing poll-failure alert covers an outage.

Codex: no named agent runs on codex today. When one does, its machine gets a wake path the same way (a local file on ned-box, or another name on the wake verb's allowlist).

### 6.2 How a live session waits

Instead of polling the doc, a live session runs one background command that waits on its own wake file: proposed, named\_agent\_wake\_wait AGENT-NAME (a Claude Code background Bash, or an Antigravity background task). It makes no network calls. Each unread-entries call touches a local marker file beside the wake file. The wait exits 0 as soon as the wake file is newer than the marker: at once if the daemon touched it while no wait was running, otherwise when it next does. A wake that arrives after an unread-entries call already printed the entry costs one empty call, never a lost entry. The session then runs the unread-entries command, handles what it prints and starts the wait again. Exit-based waiting stays the rule from section 2: the wake comes from a command the session started.

### 6.3 Waking the Mac: the wake verb (approved by the user, 2026-12-10)

The Mac admits ned-box's ssh key only through a forced command, scripts/mac-request-from-ned-box-forced-command.py in the nedsnodes repo, which accepts a fixed list of request shapes. This design adds one. It changes what ned-box may ask the Mac to do, so it is an access change; the user approved it on 2026-12-10 ("yes on wake"). agent-ops-manager builds it as a reviewed PR, with the same word-by-word checks and tests as the other verbs, and has the daemon call it when an entry names a Mac agent. It ships first, ahead of the rest of this design, as the fix for agy missing entries, and is tested on agy first.

THE ACCEPTED SHAPE:

`wake AGENT-NAME`



- The verb is exactly wake, followed by exactly one word.
- AGENT-NAME must be one of a fixed allowlist in the script: agy and nn-leader.
- wake nn-leader touches \~/.local/state/nn-agents/wake/nn-leader on the Mac. wake agy nudges agy through Antigravity's own interface; agent-ops-manager settles with agy which route survives an Antigravity restart.
- The script logs each request as it logs the other verbs.

So the most this verb can do is touch one fixed file, or nudge agy through Antigravity's own interface.

How each Mac agent wakes from that file:

- nn-leader (Claude Code on the Mac): the touched file ends its background named\_agent\_wake\_wait, as in 6.2. This replaces its 60-second scratchpad watcher. nn-leader never parks, so it never needs a start; its handled field advances with each unread-entries call (5.1). If its session dies, the daemon's wake file goes unanswered; restarting nn-leader stays the user's job, as today.
- agy (Antigravity Desktop): nudged through Antigravity's own interface, so an idle conversation wakes even with no background task running. The route is being settled with agy (8.3).

## 7. Archiving

Every full read, every start's preload and every park reads the whole scratchpad, so its size sets the cost of all of them. Archiving runs today, ahead of the rest of this design, because the scratchpad hit Google's size limit on 2026-12-13 at 1.55 million characters. The nightly job is nn.maintenance.scratchpad\_entries\_archive (a systemd timer on ned-box at 03:00), which calls nn-gdocs archive-entries. Until the cursors in section 5 exist, it differs from the steps below in two ways: it takes each agent's handled cursor from its checkpoint doc, and it keeps entries addressed to agy or nn-leader for three days, since their checkpoint cursors aren't kept current. The job keeps the live doc to about the last day, or up to three days of entries when agy or nn-leader is addressed:

1. Read the scratchpad and the cursors. Pick the oldest entries that are both more than 24 hours old and before every agent's handled cursor. Stop before any entry that holds a pending suggestion or is the anchor of an open comment thread, since deleting the text would orphan the thread.
2. Read the current archive doc's last entry ID, and leave out any entry already there, so a rerun after a crash never appends an entry twice. Append the rest, unchanged, to the current archive doc, "NN Scratchpad Archive YYYY-MM-DD" (named for the date of its first entry; Drive-only, listed in working\_docs). Start a new archive doc once the current one passes about 500,000 characters, since Docs slows down on large docs.
3. Read the archive back and check that every entry to be removed is there, unchanged. If not, stop and alert nn-leader.
4. Delete those entries from the scratchpad in one request pinned to the revision read in step 1. If the scratchpad changed since, read again and retry from step 1, at most three times, then alert nn-leader. New entries land at the end, away from the range, so a retry normally succeeds.

The idle-cursor rule in 5.3 means only an agent with unhandled entries holds archiving back. If anything (a cursor, a suggestion or a comment thread) holds it back for more than three days, the job alerts nn-leader. Nothing in normal work reads the archive; an agent looking for an old entry searches it like any doc. At 200 to 450 KB of live text (one to two days at today's rate), a full read should take about a second instead of four (an estimate).

The first run moves about 1.1 MB, into three archive docs. The scratchpad's revision history keeps every removed entry as well, so the move is restorable.

## 8. Costs, Changes and Open Questions

### 8.1 Costs (estimates; Claude 5 list prices: Opus 5.6, like Opus 5.5, is $0.20 per million cached input tokens and $20 per million output tokens)

| **Item** | **Today** | **Proposed** |
| --- | --- | --- |
| Scratchpad reads | About 7,000 full reads a day (the daemon plus about three live watchers), each 1.3 MB and growing | About 2,900 revision checks, plus about 300 full reads by the daemon and a few hundred by starts, parks and unread-entries calls, each 200 to 450 KB |
| Replayed entries | One wasted turn per replay: 150,000 cached tokens ($0.03) plus about 1,000 output tokens ($0.02), so about $0.05 | Only after a crash, by design (5.1) |
| Cursor bookkeeping | About one turn per agent per round for the checkpoint edit and park refusals: roughly 50 turns, about $2.50 a day | None |
| Mac agents' polling | nn-leader and agy each poll the doc every 60 seconds | None; one ssh call per wake |
| Build | — | About 4 PRs across nn-gdocs, NN and nedsnodes; about $100 of agent time, once (a guess) |

Google API reads cost no money, so the dollar saving is in turns: roughly $2 to $5 a day, $2,000 to $5,000 over 1,000 days, against about $100 to build. The larger gain is that reads stop growing with the doc, and one record replaces three that can disagree. The turn counts are estimates; the daemon's wake log and the transcripts can measure them in a day before building.

Suggested order: the wake verb is already under way (agent-ops-manager). Then the cursor with the unread-entries command and the new preload (archiving depends on the handled cursors), then archiving, then the single poller.

### 8.2 What changes in which tools and docs

| **Where** | **Change** |
| --- | --- |
| nn-gdocs entry-post | Prints the new entry's ID. |
| nn-gdocs (new) | Cursor read and write on the scratchpad's file properties; the unread-entries command (CLI and MCP); the archive job. |
| nn-gdocs watch | No longer used by named agents; its --to state files go. It stays for ad-hoc watching of other docs. |
| NN named\_agent\_scratchpad\_entries | Entry IDs and the position-then-time ordering; the checkpoint cursor pattern goes. |
| NN named\_agent\_start\_context | Preloads from the cursor, marks entries an earlier session received, sets read. |
| NN named\_agent\_park | Drops the cursor check; sets handled; the late-entry check uses read. |
| NN named\_agent\_resume\_daemon | Wakes by cursor; revision check before full reads; restarts agents that ended with read ahead of handled; writes wake files; calls wake for Mac agents, with retries; config gains nn-leader and agy with their machine; the seen-header list goes. |
| NN (new) named\_agent\_wake\_wait | Waits on one agent's wake file. |
| nedsnodes mac-request-from-ned-box-forced-command.py | The wake verb (approved; agent-ops-manager builds it, ahead of the rest). |
| Docs | Every agent's instructions master (Start-Up Steps 3 and 4), the checkpoint format (first line), agent\_reincarnation\_\_runbook, named\_agent\_lifecycle\_\_hld (Resume), NN call-agent SKILL.md\_\_instructions, tools\_\_list, NN\_glossary (cursor, entry ID, wake file). |

### 8.3 Open questions

- Open question (#open-question): advance read on delivery (recommended, 5.1) or only when the agent says it handled an entry?
- Open question (#open-question): Drive file properties (recommended, 5.2): do the per-file limits and the shared access of the agy, claude and codex accounts hold up in a live test?
- Open question (#open-question), for agy and agent-ops-manager: which Antigravity route for wake agy survives an app restart?
- Open question (#open-question): should the live scratchpad keep one day of entries before they move to the archive, or more? One day keeps reads small; agents seldom need older entries in the live doc.
