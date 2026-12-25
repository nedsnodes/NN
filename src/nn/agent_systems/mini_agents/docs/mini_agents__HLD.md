Index: [NN\_home](../../../../../NN__AA.md) (this doc exports to docs/mini-agent\_\_hld.md) · Owner: agent-ops-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [efficiency\_\_hld](../../../operations/efficiency/efficiency__AA.md) · public\_name\_vetting\_\_hld (Drive only) · [cold\_read\_\_hld](../../../PIA/prose_review/cold_read/docs/cold_read__HLD.md) · [project\_and\_agent\_state\_\_hld](../../agent_memory/docs/project_and_agent_state__HLD.md) · [coordination\_\_hld](../../coordination/coordination__AA.md)

---

Scope: what a mini-agent is, how its context is built, how it's started on each CLI, and what it returns. Out of scope: named agents and long-running sessions.

## 1. What a Mini-Agent Is

A mini-agent is a minimal-context agent: it has the context it needs to do its job, and as little other context as possible. A tool or a larger agent starts one for a single job. It's rung 3 of the cost ladder in efficiency\_\_hld (Calls: Why Fewer Is Cheaper): used when a step needs judgment that plain code or a single prompt can't give. Its calls re-read only its own small context, and only its short answer reaches the agent that started it. The user named it on 2026-12-08; it replaces the Glossary's earlier term "fresh-agent".

## 2. Context Built for the Job, Not Forked

A mini-agent isn't a fork of a larger session. Its context is written for the job, in two parts:

1. A context pack: the stable part, shared by every mini-agent of the same kind. For example: AGENTS.md, NN\_glossary and naming\_rules for a cold reader. Code assembles it from a mini-agent setup (a list of files and doc sections), in a fixed order, and records its sha256. Because it's byte-identical every time, the provider's cache serves it cheaply on every start after the first.
2. A task brief: the part that changes each time: the job, the target (a doc, a diff, a question), and the answer format. It always comes after the context pack, so it never breaks the cached prefix.

Why not fork: a fork only saves tokens when the provider caches the parent's prefix, and a context pack gets the same cache benefit through supported CLI flags. A pack holds only what the job needs, while a fork carries everything its parent happened to read. Session files are undocumented and differ per CLI (agy keeps its state in a database, not its log), so editing them by hand is fragile. Measured support: cold\_read\_\_hld §6–7 and efficiency\_\_hld §8.

## 3. Starting One on Each CLI

| **CLI** | **Context pack** | **Task brief** |
| --- | --- | --- |
| claude | --system-prompt-file PACK-FILE (tools off, or a read-only allow-list) | on stdin |
| codex | at the start of the prompt, in an empty temp git repo (so it loads no repo AGENTS.md) (#aspirational: mini\_agent\_start runs only claude today) | after the pack, in the same prompt |
| agy | at the start of the prompt (Gemini caches identical leading text automatically) (#aspirational) | after the pack |

## 4. What It Returns

A mini-agent returns a compact answer in the format its task brief names: a JSON object with an output\_state from the node's schema-checked $states, plus findings or text kept as short as the job allows. It never returns its working notes. The caller checks the answer against the schema and treats anything else as a failed run.

## 5. How We'll Know It Works

The A/B harness (src/nn/efficiency/) compares a job done by the big agent itself with the same job done by a mini-agent: quality, tokens spent, and context added to the big agent's session. The first candidates are the cold read and the judgment step of the bare-citation rewrite.

## 6. Open Questions

A mini-agent setup lives beside each node as NODE\_\_mini\_agent\_setup.json, owned by the node's owner. It names a default model and effort, the ordered files the context pack is built from, the claude tools allowed and a timeout; mini\_agent\_start (src/nn/mini\_agents/mini\_agent\_start/) builds the pack and runs the job. The first setups are code\_review and public\_name\_vetting, under src/nn/mini\_agents/. Open question (#open-question): which model each kind of mini-agent uses by default (the cheapest model good enough for its job).
