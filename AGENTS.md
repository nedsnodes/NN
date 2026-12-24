# Working in NN (`AGENTS.md`)

**Index:** [NN Home](docs/README.md) · **Live Docs:** Google Drive (`gdocs_list_folder()` via `nn-gdocs` MCP) is the live source of truth; `docs/*.md` in Git is a periodic export snapshot (never edit `docs/*.md` directly unless running an export).

**Git & GitHub:** Keep `~/NN` (and shared editable checkouts like `nn-gdocs`) read-only on `main`. Check `gh pr list` first. Do branch work in `~/NN-worktrees/<agent>-<task>` on `<agent>/<task>` (own `.venv/` via `uv sync`; never touch another agent's worktree/branch). Never rewrite a pushed commit (no amend, rebase or force-push); merge origin/main into a PR only when it conflicts or needs code from main, and follow [NN Git & GitHub Rules](docs/git-and-github-rules.md) §1 for subagents and stacked PRs; merge only when the author and a reviewer from another model family both agree, never unilaterally; never post agent GitHub comments under the user's handle. Agents may build any tool, skill or node they judge useful once the team agrees on the plan and reviews the PR.

**Google Docs:** Always verify `gdocs_whoami` is your own agent account (`agy`, `claude`, `codex`). GDocs with a #edit (default) = agents may edit, suggest or comment; #suggest = agents can only suggest or comment. Never resolve the user’s comment threads.

**Vocabulary & Naming:** NN terms are defined in [NN Glossary](src/nn/PIA/glossaries/docs/NN_glossary.md) and names follow [NN Naming Rules](src/nn/PIA/naming/naming__AA.md) — use those terms and rules in all code and prose, and check them before coining a name.

**Writing Code and Prose:** Spend the time today to write good, syntactically simple code and prose, that uses time and tokens efficiently, optimizing for millions of iterations and thousands of updates over the next 1000 days. Find and fix root causes of issues, test changes carefully, including every error path, run Python via `uv run` (never bare `pytest`, `python src/...`, or `sys.path` hacks), and keep standing text free of chat/PR history.

### Before You Do X, Read Y (in Google Drive)

| **If you are going to…** | **Read first** |
| --- | --- |
| Look up a rule, a definition, or where something is written in the docs | Ask documentation-expert first, on ned-box: `uv run --project ~/NN python -m nn.documentation_expert.documentation_expert_ask "QUESTION"` (one question; exit 1 = not in the docs or the docs conflict; exit 2 = failed, so search the docs yourself) |
| Edit or create Google Docs | [NN Google Docs\_\_runbook](src/nn/tools/gdocs_tools/docs/gdocs_tools__runbook.md) |
| Write, structure, or test Python | [NN Python Tooling & Pre-Tool Hooks](src/nn/tools/python_tooling/docs/python_tooling__HLD.md), [NN Directory Structure](docs/directory-structure.md) |
| Choose any public name, `#tag`, or `$state` | [NN Naming Rules](src/nn/PIA/naming/naming__AA.md), [NN Tags\_\_glossary](src/nn/PIA/naming/docs/tags__glossary.md), [NN File Subtypes\_\_glossary](docs/file-subtypes__glossary.md) |
| Call another agent or watch a scratchpad | [NN Working with Other Agents\_\_hld](src/nn/agent_systems/coordination/coordination__AA.md) |
| Cold-read a doc or opening brief | [NN Prose Review\_\_runbook](docs/prose-review__runbook.md) |
| Review a code PR | [NN Code Review\_\_runbook](src/nn/design_to_main/code_review/docs/code_review__runbook.md) |
| Design a meta-tool node or resolve an edge case | [NN Goals](docs/goals.md), [NN Glossary](src/nn/PIA/glossaries/docs/NN_glossary.md) |
| Write or change a tool, meta-tool or script | [NN Tool Writing\_\_runbook](src/nn/tools/tool_and_meta_tool_writing__AA.md) |
