Index: [NN Home](./README.md) (this doc exports to docs/enforcement-ladder.md) · Owner: nn-leader · Status: #placeholder · #edit · #last-edit: 2026-12-07 · #last-fast-review: pending · #last-full-review: pending

Related: [NN Glossary](./glossary.md) · [NN Goals](./goals.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md)

---

## 1. Why NN Needs It

A rule written only as prose, for example a line in AGENTS.md, is the weakest way to make an agent follow it: the agent has to have read it, remembered it, and applied it at the right moment. The enforcement ladder lists the stronger options, so that whoever adds a rule picks the strongest practical rung instead of adding another line of text. Docs cite a rung by number, for example "Rung 1 separation of duties" in [NN GitHub Identities & Permissions](./github-identities-and-permissions.md).

A rule is a do-or-don't instruction written as text. An enforcement program is code that enforces one. Rungs are ordered by when they act, earliest first.

## 2. The Six Rungs

| Rung | Name | What it means | NN example |
| :---- | :---- | :---- | :---- |
| 1 | Impossible | Structure or permissions prevent the bad state without a deliberate override | A GitHub ruleset that refuses direct pushes to main (#aspirational) |
| 2 | Default | The right thing happens without anyone deciding | .gitignore keeps logs out of commits; pyproject.toml sets --import-mode=importlib |
| 3 | Block | A program refuses at the moment of action | A pre-tool hook (a block-and-correct hard-block, soft-block or user-block); ruff TID251 failing CI |
| 4 | Remind | A program surfaces the rule at the moment it matters and lets the action go ahead | A reminder-block |
| 5 | Detect and reverse | The unwanted action is noticed after the fact, undone, and the right way taught | A post-block; a maintenance-job |
| 6 | Text | Prose only; no enforcement | AGENTS.md lines; principles in [NN Goals](./goals.md) |

Rungs 3 to 5 are where DIC (Detect-Instruct-Correct) and block-and-correct hooks live (see [NN Glossary](./glossary.md)).

## 3. How to Use It

- When you add a do-or-don't rule, put it on the highest rung that is practical. Rung 6 is a waiting room: a rule stays there only until it is mechanized. Governing principles, like those in [NN Goals](./goals.md), stay on rung 6 by design.  
- When a rule on rung 6 keeps being broken, that is a root cause to fix by moving it up the ladder (see [NN Root Cause](./root-cause.md)).

## Gotchas

- Rung 1 is "impossible by default", not absolutely impossible: any process holding an account's credentials can do what that account can.  
- A block on file-write tools does not see writes made through the shell.  
- Rung 5 needs an undo that exists and fast detection, before the damage is used downstream.  
- AGENTS.md and CLAUDE.md are documentation, never enforcement: no program enforces them, and different machines may hold different copies.

Reference (obsolete v1, for history only): [nedsnodes enforcement ladder](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md)
