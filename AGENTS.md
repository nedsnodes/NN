# Working in NN (`AGENTS.md`)

**Index:** [NN Home](docs/README.md) · **Live Docs:** Google Drive (`gdocs_list_folder()` via `nn-gdocs` MCP) is the live source of truth; `docs/*.md` in Git is a periodic export snapshot (never edit `docs/*.md` directly unless running an export).

### Always-On Invariants
- **Git & GitHub:** Keep `~/NN` (and shared editable checkouts like `nn-gdocs`) read-only on `main`. Check `gh pr list` first. Do branch work in `~/NN-worktrees/<agent>-<task>` on `<agent>/<task>` (own `.venv/` via `uv sync`; never touch another agent's worktree/branch). Never rewrite a pushed commit (no amend, rebase or force-push); merge `origin/main` into a PR only when it conflicts, and follow [NN Git & GitHub Rules](docs/git-and-github-rules.md) §1 for subagents and stacked PRs; merge only when the author and a reviewer from another model family both agree, never unilaterally; never post agent GitHub comments under the human's handle. Agents may build any tool, skill or node they judge useful once the team agrees on the plan and reviews the PR.
- **Google Docs:** Always verify `gdocs_whoami` is your own agent account (`agy`, `claude`, `codex`). `#placeholder` = unedited by the human (direct edit only when verified unedited; fail closed to Suggested Edits). `#aspirational` (target design — verify what actually exists today) and `#live` = Suggested Edits + comments only. Never touch `What is NedsNodes (NN)` or resolve the human's comment threads.
- **Vocabulary & Naming:** NN terms are defined in [NN Glossary](docs/glossary.md) and names follow [NN Naming Rules](docs/naming-rules.md) — use those terms and rules in all code and prose, and check them before coining a name.
- **NN Engineering:** Apply the 2-Condition Guard Rule (price failures over the project's remaining days, per NN-cost, before guarding them or declining to), fix root causes, test every error path, run Python via `uv run` (never bare `pytest`, `python src/...`, or `sys.path` hacks), and keep standing text free of chat/PR history.

### Before You Do X, Read Y
| If you are going to… | Read first |
| --- | --- |
| Edit or create Google Docs | [NN Google Docs__runbook](docs/google-docs__runbook.md) |
| Write, structure, or test Python | [NN Python Tooling & Pre-Tool Hooks](docs/python-tooling-and-pre-tool-hooks.md), [NN Directory Structure](docs/directory-structure.md) |
| Choose any public name, `#tag`, or `$state` | [NN Naming Rules](docs/naming-rules.md), [NN Tags__glossary](docs/tags__glossary.md), [NN File Subtypes__glossary](docs/file-subtypes__glossary.md) |
| Call another agent or watch a scratchpad | [NN Working with Other Agents__hld](docs/working-with-other-agents__hld.md) |
| Cold-read a doc or opening brief | [NN Prose Review__runbook](docs/prose-review__runbook.md) |
| Review a code PR | [NN Code Review__runbook](docs/code-review__runbook.md) |
| Design a CPC node or resolve an edge case | [NN Goals](docs/goals.md), [NN Glossary](docs/glossary.md) |
| Write or change a tool, cpc-tool or script | [NN Tool Writing__runbook](docs/tool-writing__runbook.md) |
