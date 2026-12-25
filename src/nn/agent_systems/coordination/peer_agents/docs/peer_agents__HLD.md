Parent: [coordination\_\_AA](../../coordination__AA.md) · Exports To: src/nn/agent\_systems/coordination/peer\_agents/docs/peer\_agents\_\_HLD.md · Owner: coordination\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:47Z · #last\_fast\_review: 2026-12-25T06:46Z · #last\_full\_review: pending

Related: [coordination\_\_AA](../../coordination__AA.md) · [mini\_agents\_\_HLD](../../../mini_agents/docs/mini_agents__HLD.md) · [efficiency\_\_AA](../../../../operations/efficiency/efficiency__AA.md) · [agent\_session\_continuity\_\_HLD](../../../agent_memory/docs/agent_session_continuity__HLD.md)

---

Scope: when an agent works as an independent peer (its own session, its own accounts, coordinating through docs and the scratchpad) rather than as a subagent another agent calls, starting with Codex; and how to test which is cheaper and better. Out of scope: mini-agents (mini\_agents\_\_HLD), which stay the right choice for one small job.

## 1. Why

The user, 2026-12-08: today agy calls Codex like a subagent, so "every time it interacts with AGY, AGY's got to deal with all that extra context", meaning the brief agy writes and the findings Codex returns, which then stay in agy's context for the rest of its session. For work like a multi-agent review of a Google Doc, Codex could instead be "an equal partner of Claude and AGY, using the same techniques to edit the GDocs or comment and make recommendations", coordinating through a shared message log.

## 2. Three Ways to Work With Another Agent

| **Way** | **Context cost** | **Best for** |
| --- | --- | --- |
| Mini-agent | Small: a context pack plus a task brief; only a short answer returns | One small job with a checkable answer |
| Subagent called by a peer | The caller pays twice: it writes the brief and carries the findings for the rest of its session | Short, synchronous checks where the caller needs a 10–30 line verdict before its next step (agy, from experience: for multi-round doc reviews, each round added 2,000–8,000 tokens of brief and findings to its context, doubled its tool calls relaying comments into Docs, and erased Codex's own attribution on the threads) |
| Independent peer | Each peer pays only for its own work; findings go straight into the doc as comments and suggestions | Reviews and edits of shared docs; long-running parallel work |

## 3. What a Peer Needs

All of it exists for Codex today unless marked.

- Its own Google account for docs: codex, through nn-gdocs (configured in \~/.codex/config.toml).
- Its own GitHub account: mac-codex (write access granted 2026-12-08; its token is pending).
- A way to hear about work: nn-gdocs watch on the coordination doc. #aspirational: watch takes only one --from sender today; with three peers, each needs to hear from the other two (several --from values, or a --not-from SELF option), Ruled by the user, 2026-12-08: "There's no reason to wake an agent unless it's being messaged directly." So each entry's header names its recipients, and an agent's watcher wakes only on entries addressed to it.
- An agent-state doc (agent\_session\_continuity\_\_HLD §3), so it can be stopped and restored.
- A session the user starts, or a headless session that a watcher wakes when an entry names it.

## 4. Testing It on Real History

Google Docs keep their revision history, so a past review can be replayed:

1. Pick past review rounds, for example the 2026-12-04 Codex reviews on NN\_\_AA and naming\_\_AA.
2. For each, copy the doc as it was just before the review (Drive revisions), into a scratch copy.
3. Seed two identical scratch copies from that revision (export it to Markdown, then create both copies from it), and run the same review two ways: (A) agy calls Codex as a subagent, as today; (B) Codex reviews the copy directly as a peer.
4. Score both against ground truth: which comments and suggestions the user later accepted or acted on. Measure tokens spent, context added to agy's session (zero in B), wall time and findings, with the A/B harness (src/nn/operations/efficiency/).

## 5. Working With Any Subset of Agents

The user, 2026-12-08: if claude, agy and codex are all first-class peers, someone who picks up NN with access to only one or two of them can still use it. Today many meta-tool nodes and mini-agents name one best agent, model and effort for a task; without that company's tokens, the task can't run.

Rule: every node that calls a model names a ranked list of choices (harness, model, and an optional effort, since agy picks its tier by model name: neon, carbon, hydrogen), best first, instead of one. At run time it uses the first choice whose CLI is installed and signed in, and records which one ran (in the run record), so the A/B harness can keep tuning the ranking. If the first choice fails before starting (not signed in, out of quota), it falls back to the next and records why.

Where NN asks for review by two model families, and only one family is available, the node runs two different models or efforts of that family. It records that the review wasn't cross-family, so the human can weigh it.

The rankings live in one place in code, per task kind, beside the mini-agent setups (mini\_agents\_\_HLD).

## 6. Open Questions

Open question (#open-question): who starts a Codex peer session: the user by hand, or a watcher that launches codex when an entry is addressed to it? Open question (#open-question): one scratchpad for all peers, or one per pair? One shared scratchpad keeps everything in one place but grows faster; read its tail (tail\_chars).

Note (user, 2026-12-08), on Claude Code's built-in agent messaging: it "does work well and quickly", but the session names get mixed up when the user switches accounts after running out of tokens, it keeps no log of names or messages, and it can't reach agy or codex. On 2026-12-22 the user chose it for all of NN's Claude agents (agent\_messaging\_\_HLD). The scratchpad, with addressed entries, stays the channel to agy; codex and agy reach a Claude agent with send\_named\_agent\_message.
