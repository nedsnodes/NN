# Working in NN (`AGENTS.md`)

**Index:** [NN Home](docs/README.md) · **Live Docs:** Google Drive (`gdocs_list_folder()` via `nn-gdocs` MCP) is the live source of truth; `docs/*.md` in Git is a periodic export snapshot (never edit `docs/*.md` directly unless running an export).

### Always-On Invariants
- **Git & GitHub:** Keep `~/NN` (and shared editable checkouts like `nn-gdocs`) read-only on `main`. Check `gh pr list` first. Do branch work in `~/NN-worktrees/<agent>-<task>` on `<agent>/<task>` (own `.venv/` via `uv sync`; never touch another agent's worktree/branch). Sync via `git fetch origin && git rebase origin/main` + `git push --force-with-lease`; never merge unilaterally or post agent GitHub comments under the human's handle.
- **Google Docs:** Always verify `gdocs_whoami` is your own agent account (`agy`, `claude`, `codex`). `#placeholder` = unedited by the human (direct edit only when verified unedited; fail closed to Suggested Edits). `#aspirational` (target design — verify what actually exists today) and `#live` = Suggested Edits + comments only. Never touch `What is NedsNodes (NN)` or resolve the human's comment threads.
- **Vocabulary & Naming:** NN terms are defined in [NN Glossary](docs/glossary.md) and names follow [NN Naming Rules](docs/naming-rules.md) — use those terms and rules in all code and prose, and check them before coining a name.
- **NN Engineering:** Apply the 2-Condition Guard Rule (only guard failures that can happen today whose harm outweighs complexity), fix root causes, test every error path, run Python via `uv run` (never bare `pytest`, `python src/...`, or `sys.path` hacks), and keep standing text free of chat/PR history.

### Before You Do X, Read Y (in Google Drive)
| If you are going to… | Read first |
| --- | --- |
| Edit or create Google Docs | `NN Editing Google Docs` |
| Write, structure, or test Python | `NN Python Tooling & Pre-Tool Hooks`, [NN directory structure](docs/directory-structure.md) |
| Choose any public name, `#tag`, or `$state` | [NN Naming Rules](docs/naming-rules.md), `NN Tags (Glossary)`, `NN File Subtypes (Glossary)` |
| Call another agent or watch a scratchpad | [NN Calling Other Agents](docs/calling-other-agents.md) |
| Cold-read a doc or opening brief | `NN How to Do a Cold Read`, [NN How to Do a Prose Review](docs/how-to-prose-review.md) |
| Review a code PR | [NN How to Do a Code Review](docs/how-to-code-review.md) |
| Design a CPC node or resolve an edge case | `NN Goals`, [NN Glossary](docs/glossary.md) |
