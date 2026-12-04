# NN Glossary

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Starter draft (seeded from predecessor repo, trimmed for NN 2.0) · **Related:** [What is NedsNodes (NN)](../README.md) · [NN Naming Rules](./naming-rules.md)
**Predecessor Repo Full Glossaries:** [Project Glossary](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-glossary.md) · [SDLC Terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [Enforcement Ladder](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md) · [AI-Native SDLC Notes](https://github.com/nedsnodes/nedsnodes/blob/main/docs/cross-project/nedsnodes-ai-native-software-development-notes.md)

---

## Single-Definition Rule

Define each shared NN term **once** here (or in its subsystem glossary once subsystems grow) and link to it—never copy slightly different definitions across docs. Legacy infrastructure terms from old `nedsnodes` (tmux fleet, `merge-lane`, `ned-box` handoff daemons) are intentionally omitted here; see the predecessor links above if needed.

---

## 1. Core NN Architecture & CPC Terms

| Term | Meaning in NN 2.0 |
| :---- | :---- |
| **NN (NedsNodes)** | Modular, highly automated SDLC 2.0 system combining four intelligences: **AI**, **BI/CPC** (Blended Intelligence / Code-Prompt-Code), **CI** (Code Intelligence), and **HI** (Human Intelligence). |
| **CPC (Code-Prompt-Code)** | Blending deterministic code and focused LLM prompts so rules scale like code: mechanical steps (git, I/O, counting, branching, schema checks) run in code; the model handles only judgment and returns a schema-checked `$state`. *(Note: empirical measurements in old `nedsnodes` showed linear multi-step judgment belongs in one prompt, not split into 1-turn-per-step state nodes.)* |
| **Node (`state-node`)** | One modular step in an NN state machine (code, AI, CPC, human, or nested state machine) that does one job and reports a named `$state` through a typed JSON interface. |
| **State Machine** | JSON-defined graph wiring nodes together by routing each node's reported `$state` to the next node or terminal outcome. |
| **`$state` (Output State)** | One of a fixed, schema-checked set of named results a node can report (e.g., `$pass`, `$fail`, `$needs_human`) that code branches on. |
| **Long-Lived Named Agent** | A persistent, subject-owned agent (e.g., owning one subsystem) whose initial remote-control session name (e.g., Claude Code remote-control) sets its permanent Git worktree folder (`~/NN-worktrees/<initial-name>`) while its display name may change. See [NN Roster](./named-agents-roster.md). |

## 2. Review & Context Discipline Terms

| Term | Meaning in NN 2.0 |
| :---- | :---- |
| **Fresh-Reader** | A reader (human or naive AI session) with **zero prior conversation context**, seeing only the target doc/name plus the glossary. |
| **Cold-Read** | Sending prose, a spec, or an opening cross-agent brief to a genuinely fresh session (never `--resume`) to catch missing context, undefined terms, contradictions, or broken paths. See [NN How to Do a Prose Review](./how-to-prose-review.md). |
| **Fast Cold-Read / Full Cold-Read** | **Fast:** single workhorse pass (e.g., `gemini-4-neon-high`) for speed + solid quality. **Full:** cross-family panel (Google + OpenAI + Claude) where each model family brings a distinct outside worldview. |
| **3-Round Clean Rewrite Rule** | After ~3 non-trivial review/edit rounds on code or prose, commission a fresh agent to rewrite it cleanly for clarity and low duplication, then re-review / re-cold-read. |
| **Detect-Instruct-Correct** | Instead of trying to anticipate every failure up front, detect the failure, revert/stop cleanly, add the missing rule/prompt/guard, and retry. |

## 3. Engineering & SDLC Discipline Terms (Carried from `nedsnodes-sdlc-terms.md`)

| Term | Meaning in NN 2.0 |
| :---- | :---- |
| **Canonical Location** | The one authoritative place a rule, definition, or artifact lives; all other places link to it. |
| **2-Condition Guard Rule** | Add a guard, validation, retry, or fallback **only** when (1) the failure can actually happen today and (2) its harm outweighs the added complexity. Never hide corrupt/missing input behind silent empty fallbacks. |
| **Enforcement Ladder** | Six rungs from strongest to weakest: (1) impossible by structure/permissions, (2) default in tools/templates, (3) block at tool/gate, (4) remind at point of use, (5) detect and remediate, (6) prose text alone (`AGENTS.md`). |
| **Root Cause vs. Point Fix** | Always fix the underlying **root cause**; use a **point fix** only to stop an active outage or when still needed after the root-cause fix (and name both explicitly). |
| **Obvious-Error Fix** | Standing pre-approval to fix unambiguous, low-risk mistakes (typos, broken links, crashed runs) without waiting for extra back-and-forth. |
| **Finding vs. False Positive** | A **finding** is a concrete, verifiable defect in code or prose; a **false positive** is a reviewer claim that doesn't hold against the actual files/runtime. |
| **Workaround** | A temporary bypass that leaves the underlying defect intact; must be labeled explicitly and paired with a root-cause issue (GHI). |
| **GHI (GitHub Issue)** | Tracked issue in GitHub capturing a real bug, task, or design item before or alongside a PR. |
| **Flaky Test / Failure / Outage** | **Failure:** reproducible broken behavior. **Flaky test:** non-deterministic test that fails without a code change (treat as a bug, not noise). **Outage:** active breakage blocking real work. |
