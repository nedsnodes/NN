Parent: [coordination\_\_AA](../../coordination__AA.md) · Exports To: src/nn/agent\_systems/coordination/peer\_agents/docs/peer\_agents\_\_HLD.md · Owner: coordination\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T04:40Z · #last\_fast\_review: 2026-12-26T04:40Z · #last\_full\_review: 2026-12-26T04:40Z

Related: [coordination\_\_AA](../../coordination__AA.md) · [mini\_agents\_\_HLD](../../../mini_agents/docs/mini_agents__HLD.md) · [efficiency\_\_AA](../../../../operations/efficiency/efficiency__AA.md) · [agent\_session\_continuity\_\_HLD](../../../agent_memory/docs/agent_session_continuity__HLD.md)

---

Scope: when an agent works as an independent peer (its own session, its own accounts, coordinating through docs and the scratchpad) rather than as a subagent another agent calls, starting with Codex; and how to test which is cheaper and better. Out of scope: mini-agents ([mini\_agents\_\_HLD](../../../mini_agents/docs/mini_agents__HLD.md)), which stay the right choice for one small job.

## 1. Why

The user, 2026-12-08: today agy calls Codex like a subagent, so "every time it interacts with AGY, AGY's got to deal with all that extra context", meaning the brief agy writes and the findings Codex returns, which then stay in agy's context for the rest of its session. For work like a multi-agent review of a Google Doc, Codex could instead be "an equal partner of Claude and AGY, using the same techniques to edit the GDocs or comment and make recommendations", coordinating through a shared message log.

## 2. Three Ways to Work With Another Agent

| **Way** | **Context cost** | **Best for** |
| --- | --- | --- |
| Mini-agent | Small: a context pack plus a task brief; only a short answer returns | One small job with a checkable answer |
| Subagent called by a peer | The caller pays twice: it writes the brief and carries the findings for the rest of its session | Short, synchronous checks where the caller needs a 10–30 line verdict before its next step (agy, from experience: for multi-round doc reviews, each round added 2,000–8,000 tokens of brief and findings to its context, doubled its tool calls relaying comments into Docs, and erased Codex's own attribution on the threads) |
| Independent peer | Each peer pays only for its own work; findings go straight into the doc as comments and suggestions | Reviews and edits of shared docs; long-running parallel work |

## 3. What a Peer Needs

Each line says what codex has today. No codex agent works as an independent peer yet: agents start codex from a shell for one job at a time (models\_\_AA (Drive only)), and the merge gate runs it for pull request reviews.

- Its own Google account for docs: codex, through nn-gdocs (configured in \~/.codex/config.toml).
- Its own GitHub account: nn-codex. Today only the merge gate can read its token, to post codex's reviews, so a codex peer would need its own way to sign in.
- A way to hear about work: nn-gdocs watch on the scratchpad, with --to codex, reports only the entries addressed to codex. This follows the user's ruling, 2026-12-08: "There's no reason to wake an agent unless it's being messaged directly." Starting a codex session on such an entry isn't built (`#aspirational`).
- An agent-state doc ([agent\_session\_continuity\_\_HLD](../../../agent_memory/docs/agent_session_continuity__HLD.md) §3), so it can be stopped and restored.
- A session the user starts, or a headless session that a watcher starts when an entry is addressed to it. Which of the two codex should use is open (section 6).

## 4. Testing It on Real History

Google Docs keep their revision history, so a past review can be replayed:

1. Pick past review rounds, for example the 2026-12-04 Codex reviews on [NN\_\_AA](../../../../../../NN__AA.md) and [naming\_\_AA](../../../../PIA/naming__AA.md).
2. For each, export the doc's revision from just before the review to Markdown. The export leaves out the comments and suggestions that the first reviewers saw, so pick rounds that started with none open.
3. Create two identical docs from that Markdown, and run the same review on each, with the same model, effort and instructions: (A) agy calls Codex as a subagent, as today; (B) agy asks for the review in one message, and Codex reviews the copy directly as a peer and puts its findings there as comments.
4. Score both against the comments and suggestions that the user later accepted or acted on. Two findings match if they name the same problem in the same place, however they are worded. Have someone who doesn't know which way found it judge each finding that matches none, and count the valid ones separately. Measure the tokens spent by all agents, the context added to agy's session (in B, whatever it reads of codex's comments), wall time and findings, with the A/B harness (src/nn/operations/efficiency/).

## 5. Working With Any Subset of Agents

The user, 2026-12-08: if claude, agy and codex are all first-class peers, someone who picks up NN with access to only one or two of them can still use it. Today many meta-tool nodes and mini-agents name one best agent, model and effort for a task; without that company's tokens, the task can't run.

Rule (`#aspirational`: today a mini-agent setup names one model): every node that calls a model names its task kind, and the code holds one ranked list of choices for each task kind, best first. A choice is an `agent_binary`, a model and an optional effort, which agy takes as part of the model name. At run time it uses the first choice whose CLI is installed and signed in, and records which one ran (in the run record), so the A/B harness can keep tuning the ranking. If a choice fails before starting (not signed in, out of quota), it goes on to the next and records why. If every choice fails, the node fails and lists each reason.

Where NN asks for reviews by two companies' models, and only one company's are available, the node runs two different models or efforts of that company, or a single review if there is only one. It records that only one company reviewed, so the user can weigh it. Such a review doesn't count as the other company's approval that a `protected_file` needs, or as a full cold read.

The ranked lists live together in one place in the code, beside the mini-agent setups ([mini\_agents\_\_HLD](../../../mini_agents/docs/mini_agents__HLD.md)).

## 6. Open Questions

Open question (#open-question): who starts a Codex peer session: the user by hand, or a watcher that launches codex when an entry is addressed to it? Open question (#open-question): one scratchpad for all peers, or one per pair? One shared scratchpad keeps everything in one place but grows faster; read it with nn-gdocs watch, which remembers what it has already reported, because an agent that reads only the tail can miss entries posted while it was down.

Note (user, 2026-12-08), on Claude Code's built-in agent messaging: it "does work well and quickly", but the session names get mixed up when the user switches accounts after running out of tokens, it keeps no log of names or messages, and it can't reach agy or codex. On 2026-12-22 the user chose it for all of NN's Claude agents ([agent\_messaging\_\_HLD](../../agent_messaging/docs/agent_messaging__HLD.md)). The scratchpad, with addressed entries, stays the channel to agy; codex and agy reach a Claude agent with send\_named\_agent\_message. Nothing wakes codex: to ask it something, run it from a shell (models\_\_AA (Drive only)).
