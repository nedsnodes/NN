# Working in NN (`AGENTS.md`)

**Live Docs:** Google Drive (`gdocs_list_folder()` via `nn-gdocs` MCP) is the live source of truth; the docs in Git, listed in `src/nn/PIA/prose_info/docs_export/docs_export_manifest.json`, are a periodic export snapshot (never edit them directly unless running an export).

**Git & GitHub:** Keep `~/NN` (and shared editable checkouts like `nn-gdocs`) read-only on `main`. Check `gh pr list` first. Do branch work in `~/NN-worktrees/<agent>` on `<agent>/<task>` (own `.venv/` via `uv sync`; never touch another agent's worktree/branch). Never rewrite a pushed commit (no amend, rebase or force-push); merge origin/main into a PR only when it conflicts or needs code from main, and follow [NN Git & GitHub Rules](src/nn/design_to_main/git_and_github/git_and_github_rules.md) §1 for subagents and stacked PRs; merge only through the review process (`pull_request_merge`); never post agent GitHub comments under the user's handle. Agents may build any tool, skill or node they judge useful once the team agrees on the plan and reviews the PR.

**Google Docs:** GDocs with a #edit (default) = agents may edit, suggest or comment; #suggest = agents can only suggest or comment, except in the header lines, which they edit directly. Never resolve the user’s comment threads.

**Vocabulary & Naming:** NN terms are defined in [NN Glossary](src/nn/PIA/glossaries/docs/NN_glossary.md) and names follow [NN Naming Rules](src/nn/PIA/naming/naming__AA.md) — use those terms and rules in all code and prose, and check them before coining a name.

**Writing Code and Prose:** Write good, syntactically simple code and prose that uses time and tokens efficiently over millions of iterations. Fix root causes, run Python via `uv run`, and keep chat and PR history out of docs, prompts and code comments.

### Before You Do X, Read Y (in Google Drive)

| **If you are going to…** | **Read first** |
| --- | --- |
| Look up a rule, a definition, or where something is written in the docs | Ask documentation-expert first, on ned-box: `uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.documentation_expert_ask "QUESTION"` (one question; exit 1 = not in the docs or the docs conflict; exit 2 = failed, so search the docs yourself) |
| Write, structure, or test Python | [NN Python Tooling & Pre-Tool Hooks](src/nn/tools/python_tooling/docs/python_tooling__HLD.md), [NN Directory Structure](src/nn/PIA/directory_structure/directory_structure__AA.md) |
| Cold-read a doc or opening brief | [NN Prose Review\_\_runbook](src/nn/PIA/prose_review/prose_review__AA.md) |
| Review a code PR, or answer review findings on yours | [NN Code Review\_\_runbook](src/nn/design_to_main/code_review/docs/code_review__runbook.md) |
| Write or change a tool, meta-tool or script | [tool\_and\_meta\_tool\_writing\_\_AA](src/nn/tools/tool_and_meta_tool_writing__AA.md) |

Named agents are nn-leader, managers, experts and testers. To find who owns what, see the [agents roster](src/nn/agent_systems/named_agents/agents_roster.md).
