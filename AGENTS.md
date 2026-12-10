# Working in NN (`AGENTS.md`)

**Index:** [NN Home](docs/README.md) · **Live Docs:** Google Drive (`gdocs_list_folder()` via `nn-gdocs` MCP) is the live source of truth; `docs/*.md` in Git is a periodic export snapshot (never edit `docs/*.md` directly unless running an export).

**Git & GitHub:** Keep `~/NN` (and shared editable checkouts like `nn-gdocs`) read-only on `main`. Check `gh pr list` first. Do branch work in `~/NN-worktrees/<agent>-<task>` on `<agent>/<task>` (own `.venv/` via `uv sync`; never touch another agent's worktree/branch). Never rewrite a pushed commit (no amend, rebase or force-push); merge origin/main into a PR only when it conflicts or needs code from main, and follow NN Git & GitHub Rules §1 for subagents and stacked PRs; merge only when the author and a reviewer from another model family both agree, never unilaterally; never post agent GitHub comments under the human's handle. Agents may build any tool, skill or node they judge useful once the team agrees on the plan and reviews the PR.

**Google Docs:** Always verify `gdocs_whoami` is your own agent account (`agy`, `claude`, `codex`). GDocs with a #edit (default) = agents may edit, suggest or comment after prose review; #suggest = agents can only suggest or comment. Never resolve the user’s comment threads. Only hard stops wait for the user: unrestorable deletes, force-push or history rewrite on a shared branch (main or another agent's branch), secrets/scopes, merge-gate changes, new spend over $20/day. Publishing docs to the public repo is fine. Never write Claude Code auto-memory; put durable rules in docs or skills.

**Vocabulary & Naming:** NN terms are defined in [NN Glossary](docs/glossary.md) and names follow [NN Naming Rules](docs/naming-rules.md) — use those terms and rules in all code and prose, and check them before coining a name; a new name gets its glossary entry, as a suggestion, in the same round. Call the human owner "the user", never by name.

**Writing Code and Prose:** Spend the time today to write good, syntactically simple code and prose, that uses time and tokens efficiently, optimizing for millions of iterations and thousands of updates over the next 1000 days. Find and fix root causes of issues, test changes carefully, including every error path, run Python via `uv run` (never bare `pytest`, `python src/...`, or `sys.path` hacks), and keep standing text free of chat/PR history.

**Shell Habits:** Never pkill -f or pgrep -f an unbracketed pattern from a Bash tool call; use the bracket form `[n]n-gdocs` (otherwise the pattern matches the tool's own shell, so pkill kills it and the rest of the command never runs). Check a command's exit code before parsing its JSON, and keep `2>&1` out of the JSON. Use .get(), or print the keys, before indexing a result. Add `|| true` where grep, pgrep or which finding nothing is a normal answer. Run ruff format before ruff format --check. Re-read a file just before Edit or Write if another process may have changed it.

### Before You Do X, Read Y (in Google Drive)

| **If you are going to…** | **Read first** |
| --- | --- |
| Look up a rule, a definition, or where something is written in the docs | Ask documentation-expert first, on ned-box: `uv run --project ~/NN python -m nn.documentation_expert.documentation_expert_ask "QUESTION"` (one question; exit 1 = not in the docs or the docs conflict; exit 2 = failed, so search the docs yourself) |
| Edit or create Google Docs | [NN Google Docs\_\_runbook](docs/google-docs__runbook.md) |
| Write, structure, or test Python | [NN Python Tooling & Pre-Tool Hooks](docs/python-tooling-and-pre-tool-hooks.md), [NN Directory Structure](docs/directory-structure.md) |
| Choose any public name, `#tag`, or `$state` | [NN Naming Rules](docs/naming-rules.md), [NN Tags\_\_glossary](docs/tags__glossary.md), [NN File Subtypes\_\_glossary](docs/file-subtypes__glossary.md) |
| Call another agent or watch a scratchpad | [NN Working with Other Agents\_\_hld](docs/working-with-other-agents__hld.md) |
| Cold-read a doc or opening brief | [NN Prose Review\_\_runbook](docs/prose-review__runbook.md) |
| Review a code PR | [NN Code Review\_\_runbook](docs/code-review__runbook.md) |
| Design a meta-tool node or resolve an edge case | [NN Goals](docs/goals.md), [NN Glossary](docs/glossary.md) |
| Write or change a tool, meta-tool or script | [NN Tool Writing\_\_runbook](docs/tool-writing__runbook.md) |
