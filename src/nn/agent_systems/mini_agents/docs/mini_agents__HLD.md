Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/mini\_agents/docs/mini\_agents\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:47Z · #last\_fast\_review: 2026-12-25T06:48Z · #last\_full\_review: pending

Related: [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [cold\_read\_\_HLD](../../../PIA/prose_review/cold_read/docs/cold_read__HLD.md) · [agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md) · [coordination\_\_AA](../../coordination/coordination__AA.md)

---

Scope: what a mini-agent is, how its context is built, how it's started on each CLI, and what it returns. Out of scope: named agents and long-running sessions.

## 1. What a Mini-Agent Is

A mini-agent is a minimal-context agent: it has the context it needs to do its job, and as little other context as possible. A tool or a larger agent starts one for a single job. It's rung 3 of the cost ladder in efficiency\_\_AA (Calls: Why Fewer Is Cheaper): used when a step needs judgment that plain code or a single prompt can't give. Its calls re-read only its own small context, and only its short answer reaches the agent that started it. The user named it on 2026-12-08; it replaces the Glossary's earlier term "fresh-agent".

## 2. Context Built for the Job, Not Forked

A mini-agent isn't a fork of a larger session. Its context is written for the job, in two parts:

1. A context pack: the stable part, shared by every mini-agent of the same kind. For example: NN\_glossary and naming\_\_AA for a cold reader. Code assembles it from a mini-agent setup (a list of files and doc sections), in a fixed order, and records its sha256. Because it's byte-identical every time, the provider's cache serves it cheaply on every start after the first.
2. A task brief: the part that changes each time: the job, the target (a doc, a diff, a question), and the answer format. It always comes after the context pack, so it never breaks the cached prefix.

Why not fork: a fork only saves tokens when the provider caches the parent's prefix, and a context pack gets the same cache benefit through supported CLI flags. A pack holds only what the job needs, while a fork carries everything its parent happened to read. Session files are undocumented and differ per CLI (agy keeps its state in a database, not its log), so editing them by hand is fragile. Measured support: cold\_read\_\_HLD §6–7 and efficiency\_\_AA §8.

Start fresh: a mini-agent is always a new session that reads complete instructions and does one task. Resuming a saved session wouldn't help it, because the model is sent the same text either way. Resume a session only when it holds costly work that a prompt can't reproduce, such as documentation-expert's reading of every doc; that agent isn't a mini-agent. The user set this on 2026-12-10, with a high bar for "complete": "I would even do a full code read on them". So each kind's pack gets the full review that a code change gets.

No AGENTS.md in a pack: its rules are for agents that use Git, Drive and Python. A kind that needs some of them, such as the writing rules, gets those from a prompt file listed in its setup. This isn't done yet (#aspirational): the cold-read, code-review and public-name-vetting setups still list AGENTS.md. Each setup's owner removes it, one setup at a time, with the checks in section 5.

Keeping other instruction files out: by default, Claude Code also loads the repo's AGENTS.md and the user's \~/.claude/CLAUDE.md. Tested on 2026-12-22 with Claude Code 2.1.357, headless, in an NN worktree: --system-prompt-file alone still loads both files. Adding any one of --safe-mode, --restricted, --setting-sources "" or the claudeMdExcludes setting keeps both out. mini\_agent\_start passes --safe-mode and --restricted, so neither file reaches a mini-agent. With the same small system prompt and question, a run with both flags took 978 input tokens, against 4,949 with --system-prompt-file alone. Starting claude in a new folder with its own small AGENTS.md can't replace a pack: Claude Code didn't load that file, whether or not the folder was a Git repo (cause unknown). --bare is untested, because it didn't accept this machine's sign-in.

Where pack text comes from: every file in a pack has a master in Google Docs, so the user can review it. The pack is built from the files exported from those masters into the repo. Fixes go to the master, never to the pack or the exported file.

Cold-read a changed pack before using it: join the new pack and a sample task brief in one file, and run the /cold-read skill's tool, cold\_read\_change\_list\_write, on that file with --zero-context. That reader knows exactly what the mini-agent will know, so a term it can't follow is a term the mini-agent can't follow. The kind's owner does this whenever the pack's sha256 changes, and settles the findings before the new pack is used. Nothing enforces this yet: mini\_agent\_start builds the pack at each run from the files in the repo, so a merged export changes it at once, and nobody tells the owner. Open question (#open-question): how does the owner learn of the change in time? Recommendation: the docs export names, in its pull request, each setup whose files it changes.

## 3. Starting One on Each CLI

| **CLI** | **Context pack** | **Task brief** |
| --- | --- | --- |
| claude | --system-prompt-file PACK-FILE, with --safe-mode and --restricted (tools off, or a read-only allow-list) | on stdin |
| codex | at the start of the prompt, in an empty temp git repo (so it loads no repo AGENTS.md) (#aspirational: mini\_agent\_start runs only claude today) | after the pack, in the same prompt |
| agy | at the start of the prompt (Gemini caches identical leading text automatically) (#aspirational) | after the pack |

## 4. What It Returns

A mini-agent returns a compact answer in the format its task brief names: a JSON object with an output\_state from the node's schema-checked $states, plus findings or text kept as short as the job allows. It never returns its working notes. The caller checks the answer against the schema and treats anything else as a failed run.

## 5. How We'll Know It Works

The A/B harness (src/nn/operations/efficiency/) compares a job done by the big agent itself with the same job done by a mini-agent: quality, tokens spent, and context added to the big agent's session. The first candidates are the cold read and the judgment step of the bare-citation rewrite.

For each change to a pack, run these checks on the current pack and then on the new one. If one fails, undo the change and record why in this doc. No pack shrinks for token savings alone.

Every kind: the harness's 6-task A/B has three arms: AGENTS.md alone, AGENTS.md plus the full glossary and naming rules, and the new pack. It passes when the new pack scores no lower than the second arm on any task.

cold-read: the planted-defect A/B in prose\_review\_\_AA finds as many planted defects as before, with no more wrong findings.

public-name-vetting: a replay of past briefs gives the same verdicts.

code-review: a replay of past PRs with known findings finds as many of them, with no more wrong findings.

## 6. Open Questions

A mini-agent setup lives beside each node as NODE\_\_mini\_agent\_setup.json, owned by the node's owner. It names a default model and effort, the ordered files the context pack is built from, the claude tools allowed and a timeout; mini\_agent\_start (src/nn/agent\_systems/mini\_agents/mini\_agent\_start/) builds the pack and runs the job. The setups so far are cold\_read, code\_review and failed\_calls\_digest, each in its own system’s directory under src/nn/ (NAME\_\_mini\_agent\_setup.json). Open question (#open-question): which model each kind of mini-agent uses by default (the cheapest model good enough for its job).

Open question (#open-question): which instruction files codex and agy load when they start a mini-agent. Codex has a home file, \~/.codex/AGENTS.md, that an empty temp git repo may not keep out, so test this before mini\_agent\_start runs codex.

Still to measure (efficiency\_manager): time to first token, total time, tokens and cost for three ways to start the same mini-agent: fresh from a prompt file, resuming a saved session, and handing the prompt to an idle session started earlier.

Planned: a meta-tool that picks out the NN\_glossary terms a mini-agent needs for its job, so its context stays small (moved from NN\_glossary at the user's request).
