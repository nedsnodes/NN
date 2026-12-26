Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_memory/docs/agent\_session\_continuity\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T11:23Z · #last\_fast\_review: 2026-12-26T06:44Z · #last\_full\_review: 2026-12-26T06:44Z

Related: [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md)

---

Scope: what project state and agent state are, and how an agent saves its state so that its next session can pick up its work. Out of scope: Claude, Codex and agy session internals, except as sources.

## 1. Two Kinds of State

Project state is what NN keeps for everyone: the design docs in Drive, the code on main, and GitHub issues and PRs. It is durable and shared, and most of NN's design work so far has gone into it.

Agent state is what a running agent knows that isn't in project state yet: discussions still in progress, decisions made but not yet written down, who is waiting on whom, where its work lives (branches, worktrees, PRs, background watchers), tool quirks it has learned, and its read of what the human wants right now.

## 2. The Goal: Stateless Agents

The user, 2026-12-08: "if I stop this agent and then brought up a new agent, I could feed it a tool or a file or a tool that grabbed a bunch of files, and it should be able to essentially know all the useful stuff that this agent knows." It doesn't have to be perfect; it has to be efficient. Losing detail is fine when the detail can be recovered from a log. So the handoff doc is a cheap solution with its limits stated: it leaves out what a log can give back, and it costs far less than keeping one session open for ever.

## 3. The Handoff Doc

Each named agent keeps one handoff doc, a Drive working doc named "AGENT-NAME\_\_handoff" (for example "claude\_\_handoff (Drive only)"); named\_agent\_create creates it with the agent (Status: parked, cursor at the newest scratchpad entry). The agent updates the doc only when it parks or hands off, not after each round of work: small edits that add what no doc, Git or GitHub holds yet (open items on the session's own task list included), delete what is finished and fix what is wrong, never a rewrite. The one exception is a wrong line: whenever the agent notices one, it fixes or deletes it at once. It hands off before a compaction, or when its context passes 33% of the window (90% for -expert agents), which named\_agent\_context\_handoff\_hook reminds it of. After a crash, the session's transcript holds what the doc doesn't, so the next start of a Claude agent usually resumes that session; section 3.1 lists the exceptions. A codex or agy agent isn't resumed: it starts again from its handoff doc, and what the doc lacks is only in the old session's own log. Its first line says when it was last updated, so a restoring agent knows how stale it is, and holds two things that the tools read: Status (active or parked) and the cursor, which is the header of the last scratchpad entry that the agent handled. The agent sets both when it parks or hands off; the new session sets Status back to active. Then the doc holds these sections, in this order, and stays under about two pages:

1. First actions on waking: what to do first, and what waits for whom.
2. What the human wants now, in one paragraph.
3. Active threads: each with its status, its next step and who it's waiting on.
4. Decisions made: where each is recorded, or that it still needs recording.
5. Open questions for the human.
6. Work in flight: branches, worktrees, PRs, background watchers.
7. Lessons learned this session that aren't in a project doc yet.
8. Pointers for detail: the session transcript path and the `NN_scratchpad` entries.

Promotion rule: anything durable moves into project state (a doc or code) as soon as it's settled. An item stays in the handoff doc only until a doc, Git or GitHub holds it; then the agent deletes it. A decision or lesson that waits for the user's yes to a suggestion stays until the user answers. If the answer is no, the agent deletes it.

If Drive refuses the update, the agent doesn't park: named\_agent\_park would refuse too, because the doc still says Status: active. It tries again, and tells nn-leader if Drive keeps refusing. A hand-off may go on, because the new session gets the old one's dialog (section 3.2) and can bring the doc up to date.

### 3.1 Resuming a Crashed Agent

named\_agent\_start gives each session its own ID and records it in \~/.local/state/nn-agents/NAME-session.json. named\_agent\_park deletes that record just before it ends the session, for a park or a hand-off. So a record with no running tmux session means that the session crashed or was killed. The next start then runs claude --resume with that ID, and the agent has its whole conversation back. Nothing watches for crashes: a crashed agent stays down until someone starts it by hand, or named\_agent\_resume\_daemon starts it because a message or a scratchpad entry arrived for it. A session that hangs while its tmux session lives on isn't noticed either; kill it, and the next start resumes it. This covers only agents that named\_agent\_start runs in Claude Code, not codex or agy.

- The first prompt of a resumed session says that it crashed, that a command it was running may have finished, stopped partway or still be running, and which scratchpad entries follow its cursor.
- A resume leaves the worktree where it was, because the session remembers its files as they were. It does load the agent's instructions file as it is now (--system-prompt-snapshot off); by default Claude Code would keep the old text.
- No loops: if the transcript's last write came less than 10 minutes after the last resume, the next start is a fresh session, and its first prompt tells the agent to read the end of the crashed transcript. A resumed agent that did a few minutes' work, sat idle and was then killed also gets a fresh session.
- named\_agent\_start --fresh ignores the record, for a session that someone killed on purpose.
- Price: a resume whose prompt cache has lapsed rereads the whole context at full price, once per crash.

Tested by hand on 2026-12-23 with Claude Code 2.1.357: a session killed with kill -9 during a Bash call resumed without asking any question, under the same session ID, name and Remote Control link. The Bash command itself had kept running.

### 3.2 Reading the Previous Dialog

The retiring agent writes the handoff doc from memory, so it can leave out or change what the user said. The user, 2026-12-23: "do something like old nedsnodes did with the session dialog and checking the actual previous session for mistakes and context for the new session" (old nedsnodes is NN's predecessor, \~/Projects/nedsnodes on ned-box). So at a hand-off, named\_agent\_park passes the ended session's transcript to named\_agent\_start, which writes the session's dialog to \~/.local/state/nn-agents/NAME\_previous\_dialog.md. The first prompt tells the new session to read it, take what is useful and carry on with the work.

- The dialog holds, word for word, what the user typed, what the agent wrote, and the messages between agents. Queued messages that the old session never read come last. It leaves out tool calls and results, thinking, subagents, and text that programs wrote. It isn't the glossary's session\_dialog, which leaves out repetition too.
- A program writes it, so the retiring agent doesn't choose what its successor sees. It isn't shortened or summarized: of 107 working sessions on ned-box from the two weeks to 2026-12-23, 105 had dialogs of 600 lines or fewer, and the longest was about 128,000 characters. So a limit of 500 or 600 lines, which the user mentioned, would save almost nothing, and would cut what the user said from the longest ones. Even the longest is about 32,000 tokens, a tenth of the hand-off threshold, so nothing handles a dialog that doesn't fit.
- Price: reading it, about 8,000 to 18,000 tokens for most long sessions, once per hand-off; it then stays in the new session's context.
- If the dialog can't be written, the first prompt names the transcript to search instead, and the hand-off goes on.
- The new session doesn't go through the doc comparing it with the dialog, because that would fill its context with the mechanics of the hand-off. The user, 2026-12-23: "The new agent, we don't want to burden with the mechanics of handoff because then its context isn't as that clean", and "I don't think summarizing that is as good as just actually reading them." One guard stays, because the doc lasts longer than the one session that reads the dialog: where the doc misstates what was said, the dialog wins, and the new session fixes or deletes any such line that it notices, whenever that is. Tested on 2026-12-23 with a handoff doc holding planted errors, one run each with Opus 5.6 and Sonnet 5.6: both answered from the dialog and named the wrong lines.
- Open question (#open-question): is a second, clean restart worth it once the new session has read the dialog? The user, 2026-12-23: "we could actually rewrite the handoff and start again, this time without the BS, which would clean up the rest, which would reduce the context. I don't know if that extra cleanup phase is worth it." The user later suggested saving a session that started correctly and starting the agent warm from it ("Maybe worth testing"), and then doubted the restart, because it depends on rewriting prose. Nothing is decided or built.
- A start by hand, such as after a hand-off failed, does the same with named\_agent\_start NAME ACCOUNT --previous\_transcript PATH, which always starts a new session.
- Not covered: an agent that parks and is woken later. No dialog is written for it; its handoff doc names the transcript, to search when a detail is missing.

## 4. Restoring an Agent

A new session loads AGENTS.md and its instructions file, then its handoff doc and, after a hand-off, the previous session's dialog (section 3.2), then follows the pointers only when it needs the detail. Before acting on anything under Work in flight, it checks what's true now, read-only (gh pr list, git worktree list, the end of `NN_scratchpad`), because another agent may have merged or changed that work while it was stopped. Each harness's own compaction summary is an agent-state snapshot too, but it is private to one harness and outside our control; the doc works across claude, codex and agy.

## 5. How We'll Know It Works

A restore test in the A/B harness: a new session with the handoff doc answers questions about the in-flight work (scored against the original agent's answers), and the report compares its context cost with continuing the original long session. For scale: the claude session that wrote this held 519,000 tokens of context (52% of its window) after 429 calls.

### 5.1 First Restore Test (2026-12-08)

70 runs, each one turn without tools, scored by a fixed script: five questions about work in flight, and two about where to look something up. The score is the share of right answers.

With the handoff doc, every variant scored 1.000: Claude (Sonnet 5.5) reading a Claude agent's doc, agy (Gemini 4 Neon) reading agy's, and Claude reading agy's. Without it, Claude scored 0.143 and agy 0.190.

The restored sessions held 5,913 tokens (Claude), 16,365 (agy) and 7,318 (Claude from agy's doc). The live sessions they replaced held 530,000 (Claude) and 341,200 (agy).

Two limits. The test asked only for recall and pointers, so a test in which the restored agent goes on with real work of several steps is still to be done. And it is older than the previous dialog (section 3.2), which now adds about 8,000 to 18,000 tokens to a hand-off, so today's restored session is several times larger than these, though still far smaller than the live one.

## 6. Harness Memories

The user, 2026-12-08: memories "typically really need to be part of project state, not agent state, because almost all the memories are shared... they're not vetted, so they often become obsolete very quick, or they're summarized in a way that isn't correct."

Rule: a harness memory (Claude Code's memory files; agy's Knowledge Items under \~/.gemini/antigravity/knowledge/ and its global GEMINI.md and rules under \~/.gemini/; or any harness's equivalent) never holds project knowledge. When an agent learns something worth keeping, it writes it in the project doc where a naive agent would look; if that doc is #suggest, it makes a suggestion, and the user decides. The memory doesn't hold even a pointer to that doc: [agent\_memory\_to\_docs\_\_HLD](./agent_memory_to_docs__HLD.md) says why, how each harness's memory was turned off for NN, and what is left. A rule about how the human likes to work belongs in AGENTS.md, where every agent sees it, not in one agent's memory.

Evidence: on 2026-12-08 Claude had ten memories for NN. Most held rules or facts that no project doc stated, two contradicted each other, and one contradicted AGENTS.md. By 2026-12-25 every rule in them was in a doc or had been dropped. When agents may merge is in the merge skill.

## 7. Harness Task Lists

The user, 2026-12-08: tasks "seem to work pretty well for Claude... let Claude plan out more complicated things efficiently", but they aren't set up for handoffs, aren't vetted or tested, and don't follow the citation rules.

Rule: a harness task list is scratch work for one session. Whenever the agent updates its handoff doc, its own open items go into the doc's Active threads, with each bare citation, such as "PR 12", turned into the item's title with a link. bare\_citation\_rewrite ([tools\_\_list](../../../tools/tools__list.md)) does that. A task for another agent, or for whichever agent is free, goes into agent\_tasks\_\_list (Drive only), which holds every cross-agent task and its gate state; a GitHub issue is opened only when the work needs one (code tracked against a PR, or something outside NN to track), and the task record links it. A new agent starts from its handoff doc, never from another session's task list.

Mechanism (`#aspirational`): a meta-tool that reads the harness task list when the agent updates its handoff doc, writes it into Active threads, and rewrites bare citations, so the copy is cited and readable by any agent.

## 8. Open Questions

Settled: handoff docs live in Drive, as working docs, and named\_agent\_context\_handoff\_hook reminds a named agent to hand off once its context passes the threshold in section 3. The user can read and comment on them there, and they hold Drive IDs, local paths and in-flight talk with the user, which must never reach the public repo. The agent edits the doc with nn-gdocs change-list-apply. Open question (#open-question): should a /handoff skill write the doc? [skills\_\_list](../../../tools/skills__list.md) lists one as planned.
