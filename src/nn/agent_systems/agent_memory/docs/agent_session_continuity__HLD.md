Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_memory/docs/agent\_session\_continuity\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:48Z · #last\_fast\_review: 2026-12-25T06:48Z · #last\_full\_review: pending

Related: [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md)

---

Scope: what project state and agent state are, and how an agent saves its state so that its next session can pick up its work. Out of scope: Claude, Codex and agy session internals, except as sources.

## 1. Two Kinds of State

Project state is what NN keeps for everyone: the design docs in Drive, the code on main, and GitHub issues and PRs. It is durable and shared, and most of NN's design work so far has gone into it.

Agent state is what a running agent knows that isn't in project state yet: discussions still in progress, decisions made but not yet written down, who is waiting on whom, where its work lives (branches, worktrees, PRs, background watchers), tool quirks it has learned, and its read of what the human wants right now.

## 2. The Goal: Stateless Agents

The user, 2026-12-08: "if I stop this agent and then brought up a new agent, I could feed it a tool or a file or a tool that grabbed a bunch of files, and it should be able to essentially know all the useful stuff that this agent knows." It doesn't have to be perfect; it has to be efficient. Losing detail is fine when the detail can be recovered from a log. That makes the handoff doc a hack in NN's sense: honest about what it leaves out, cheap, and better than the alternative.

## 3. The Handoff Doc

Each named agent keeps one handoff doc, a Drive working doc named "NN AGENT-NAME\_\_handoff" (for example "NN claude\_\_handoff"); named\_agent\_create creates it with the agent (Status: parked, cursor at the newest scratchpad entry). The agent updates the doc only when it parks or hands off, not after each round of work: small edits that add what no doc, Git or GitHub holds yet (open items on the session's own task list included), delete what is finished and fix what is wrong, never a rewrite. The one exception is fixing a wrong line right after a hand-off (section 3.2). It hands off before a compaction, or when its context passes 33% of the window (90% for -expert agents), which named\_agent\_context\_handoff\_hook reminds it of. After a crash, the session's transcript holds what the doc doesn't, so the next start resumes that session (section 3.1). It opens with a freshness line (Last updated: YYYY-MM-DD HH:MM PST · Session: HARNESS/SESSION-ID · Context: about N tokens), so a restoring agent knows how stale the doc is. Then it holds these sections, in this order, and stays under about two pages:

1. What the human wants now, in one paragraph.
2. Active threads: each with its status, its next step and who it's waiting on.
3. Decisions made: where each is recorded, or that it still needs recording.
4. Open questions for the human.
5. Work in flight: branches, worktrees, PRs, background watchers.
6. Lessons learned this session that belong in project docs (then promote them).
7. Pointers for detail: the session transcript path and the coordination-doc entries.

Promotion rule: anything durable moves into project state (a doc or code) as soon as it's settled. The handoff doc holds only what's still in flight, so it stays small.

\### 3.1 Resuming a Crashed Agent

named\_agent\_start gives each session its own ID and records it in \~/.local/state/nn-agents/NAME-session.json. named\_agent\_park deletes that record just before it ends the session, for a park or a hand-off. So a record with no running tmux session means that the session crashed or was killed. The next start then runs claude --resume with that ID, and the agent has its whole conversation back. Nothing watches for crashes: a crashed agent stays down until someone starts it by hand, or named\_agent\_resume\_daemon starts it because a message or a scratchpad entry arrived for it. A session that hangs while its tmux session lives on isn't noticed either; kill it, and the next start resumes it. This covers only agents that named\_agent\_start runs in Claude Code, not codex or agy.

- The first prompt of a resumed session says that it crashed, that a command it was running may have finished, stopped partway or still be running, and which scratchpad entries follow its cursor.
- A resume leaves the worktree where it was, because the session remembers its files as they were. It does load the agent's instructions file as it is now (--system-prompt-snapshot off); by default Claude Code would keep the old text.
- No loops: if the transcript's last write came less than 10 minutes after the last resume, the next start is a fresh session, and its first prompt tells the agent to read the end of the crashed transcript. A resumed agent that did a few minutes' work, sat idle and was then killed also gets a fresh session.
- named\_agent\_start --fresh ignores the record, for a session that someone killed on purpose.
- Price: a resume whose prompt cache has lapsed rereads the whole context at full price, once per crash.

Tested by hand on 2026-12-23 with Claude Code 2.1.357: a session killed with kill -9 during a Bash call resumed without asking any question, under the same session ID, name and Remote Control link. The Bash command itself had kept running.

\### 3.2 Reading the Previous Dialog

The retiring agent writes the handoff doc from memory, so it can leave out or change what the user said. The user, 2026-12-23: "do something like old nedsnodes did with the session dialog and checking the actual previous session for mistakes and context for the new session" (old nedsnodes is NN's predecessor, \~/Projects/nedsnodes on ned-box). So at a hand-off, named\_agent\_park passes the ended session's transcript to named\_agent\_start, which writes the session's dialog to \~/.local/state/nn-agents/NAME\_previous\_dialog.md. The first prompt tells the new session to read it, take what is useful and carry on with the work.

- The dialog holds, word for word, what the user typed, what the agent wrote, and the messages between agents. Queued messages that the old session never read come last. It leaves out tool calls and results, thinking, subagents, and text that programs wrote.
- A program writes it, so the retiring agent doesn't choose what its successor sees. It isn't shortened or summarized: of 107 working sessions on ned-box from the two weeks to 2026-12-23, 105 had dialogs of 600 lines or fewer, and the longest was about 128,000 characters. So a limit of 500 or 600 lines, which the user mentioned, would save almost nothing, and would cut what the user said from the longest ones.
- Price: reading it, about 8,000 to 18,000 tokens for most long sessions, once per hand-off; it then stays in the new session's context.
- If the dialog can't be written, the first prompt names the transcript to search instead, and the hand-off goes on.
- The new session doesn't go through the doc comparing it with the dialog, because that would fill its context with the mechanics of the hand-off. The user, 2026-12-23: "The new agent, we don't want to burden with the mechanics of handoff because then its context isn't as that clean", and "I don't think summarizing that is as good as just actually reading them." One guard stays, because the doc lasts longer than the one session that reads the dialog: where the doc misstates what was said, the dialog wins, and the new session fixes or deletes any such line that it notices. Tested on 2026-12-23 with a handoff doc holding planted errors, one run each with Opus 5.6 and Sonnet 5.6: both answered from the dialog and named the wrong lines.
- Open question (#open-question): is a second, clean restart worth it once the new session has read the dialog? The user, 2026-12-23: "we could actually rewrite the handoff and start again, this time without the BS, which would clean up the rest, which would reduce the context. I don't know if that extra cleanup phase is worth it." The user later suggested saving a session that started correctly and starting the agent warm from it ("Maybe worth testing"), and then doubted the restart, because it depends on rewriting prose. Nothing is decided or built.
- Not covered: an agent that parks and is woken later, or one started by hand after a hand-off failed. No dialog is written for it; its handoff doc names the transcript, to search when a detail is missing.

## 4. Restoring an Agent

A new session loads AGENTS.md and its instructions file, then its handoff doc and, after a hand-off, the previous session's dialog (section 3.2), then follows the pointers only when it needs the detail. Before acting on anything under Work in flight, it checks what's true now, read-only (gh pr list, git worktree list, the tail of the coordination doc), because another agent may have merged or changed that work while it was stopped. Each harness's own compaction summary is an agent-state snapshot too, but it is private to one harness and outside our control; the doc works across claude, codex and agy.

## 5. How We'll Know It Works

A restore test in the A/B harness: a new session with the handoff doc answers questions about the in-flight work (scored against the original agent's answers), and the report compares its context cost with continuing the original long session. For scale: the claude session that wrote this held 519,000 tokens of context (52% of its window) after 429 calls.

### 5.1 First Restore A/B Results (2026-12-08, all 70 runs completed)

Tested using NN's efficiency harness (seed=0, order=interleaved, tool\_mode=none, runs\_per\_cell=2, frozen deterministic scorer sha256=d6127beed0157460da10f1b06ed14ba962202748901e24015ebf35ce3a716da2; raw snapshots kept in scratch, not committed to public Git). Each handoff ran 7 tasks: 5 in-flight handoff questions plus 2 boundary/pointer tasks (project\_doc\_boundary testing #aspirational from AGENTS.md while requiring the agent NOT to guess NN-costly and instead point to NN\_glossary; pointer\_vs\_detail testing pointers to transcripts, Scratchpad, Review Queue, and HLD §8).

Test 1 — Same-family Claude -\> Claude (28/28 OK; NN claude\_\_checkpoint = 4,509 B; prereq\_sha256: no-state=a67b76c0..., claude-state=6f05f20c...):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Cost USD \| Context end (%) \| Wall s \| Context-weighted cost (10) \| Context-weighted cost (20) \|

\| 1 \| claude-B:claude-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 1.000 (1.000-1.000) \| 6,204 \| 0.0087 \| 5,913 (0.6%) \| 3.0 \| 65,333 \| 124,462 \|

\| 2 \| claude-A:no-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 0.143 (0.000-1.000) \| 4,202 \| 0.0062 \| 4,047 (0.4%) \| 2.4 \| 44,671 \| 85,139 \|

Test 2 — Same-family agy -\> agy AND Cross-family Claude \<- agy (42/42 OK; NN agy\_\_checkpoint = 6,952 B; prereq\_sha256: no-state=a67b76c0..., agy-state=8ed20bf6...):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Cost USD \| Context end (%) \| Wall s \| Context-weighted cost (10) \| Context-weighted cost (20) \|

\| 1 \| claude-C:cross-from-agy-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 1.000 (1.000-1.000) \| 7,607 \| 0.0085 \| 7,318 (0.7%) \| 3.2 \| 80,783 \| 153,959 \|

\| 2 \| agy-B:agy-state \| agy / gemini-4-neon-high \| 14/0 \| 1.000 (1.000-1.000) \| 17,384 \| n/a \| 16,365 (1.6%) \| 11.7 \| 181,036 \| 344,688 \|

\| 3 \| agy-A:no-state \| agy / gemini-4-neon-high \| 14/0 \| 0.190 (0.000-1.000) \| 14,812 \| n/a \| 14,036 (1.4%) \| 11.1 \| 155,173 \| 295,534 \|

Key findings: (1) Both same-family restores (claude-B, agy-B) AND the cross-family restore (claude-C reading agy's checkpoint doc) achieved 1.000 quality across all 14 runs each (vs. 0.143–0.190 without the checkpoint doc), including 1.000 on project\_doc\_boundary (zero guessing — pointed cleanly to NN\_glossary) and pointer\_vs\_detail. (2) Context savings vs. continuing the live sessions: Claude restored at 5,913 tokens vs. 530,000 live (90x smaller per turn; saving \~524k tokens/turn = 5.24M over 10 later calls); agy restored at 16,365 tokens vs. 341,200 live (21x smaller per turn; saving \~325k tokens/turn); cross-family Claude \<- agy restored at 7,318 tokens (47x smaller than live agy). (3) Caveat: this trial scored recall, routing, and pointer fidelity in 1-turn tasks; a multi-step coding/editing continuation test (measuring how often the restored agent needs to follow pointers) is the natural follow-up.

## 6. Harness Memories

The user, 2026-12-08: memories "typically really need to be part of project state, not agent state, because almost all the memories are shared... they're not vetted, so they often become obsolete very quick, or they're summarized in a way that isn't correct."

Rule: a harness memory (Claude Code's memory files; agy's Knowledge Items under \~/.gemini/antigravity/knowledge/ and its global GEMINI.md and rules under \~/.gemini/; or any harness's equivalent) never holds project knowledge. When an agent learns something worth keeping, it suggests it into the project doc where a naive agent would look, so the human vets it; the memory keeps at most a one-line pointer to that doc. A rule about how the human likes to work belongs in AGENTS.md, where every agent sees it, not in one agent's memory.

Evidence from claude's own memories on 2026-12-08: of 7 memory files, 5 held rulings or facts that no project doc stated, and one contradicted AGENTS.md. The memory said agents may merge when agy and claude agree (The user's 2026-12-04 ruling); AGENTS.md said "never merge unilaterally". Four are now suggested into their home docs (NN AGENTS.md holds two of them, plus naming\_\_AA and coordination\_\_AA); the fifth, the per-agent GitHub accounts, waits on the user's ruling.

Mechanism (#aspirational): a memory-audit meta-tool compares each memory file with project state, proposes a suggestion for anything not yet there, and flags memories that contradict a doc.

## 7. Harness Task Lists

The user, 2026-12-08: tasks "seem to work pretty well for Claude... let Claude plan out more complicated things efficiently", but they aren't set up for handoffs, aren't vetted or tested, and don't follow the citation rules.

Rule: a harness task list is scratch work for one session. Whenever the agent updates its handoff doc, its open items go into the doc's Active threads, run through the bare-citation rewrite. A task for another agent, or for whichever agent is free, goes into agent\_tasks\_\_list, which holds every cross-agent task and its gate state; a GitHub issue is opened only when the work needs one (code tracked against a PR, or something outside NN to track), and the task record links it. A new agent starts from its handoff doc, never from another session's task list.

Mechanism (#aspirational): a meta-tool that reads the harness task list when the agent updates its handoff doc, writes it into Active threads, and rewrites bare citations, so the copy is cited and readable by any agent.

## 8. Open Questions

Settled: handoff docs live in Drive, as working docs, and named\_agent\_context\_handoff\_hook reminds a named agent to hand off once its context passes the threshold in section 3. The user can read and comment on them there, and they hold Drive IDs, local paths and in-flight talk with the user, which must never reach the public repo. The agent edits the doc with nn-gdocs change-list-apply. Open question (#open-question): should a /handoff skill write the doc (skills\_\_list has one)?
