# Working in NN (`AGENTS.md`)

**Docs Index:** [NN Home](docs/README.md) · **Live Docs Notice:** During early NN 2.0 design, **Google Drive** is the live source of truth for NN docs, while `docs/*.md` in Git is a periodic export snapshot (fine for quick offline reading, but always check live Google Drive before editing docs or relying on changing policy). Call `gdocs_list_folder()` via `nn-gdocs` MCP (using the shared folder configured in your MCP env or task brief) to resolve doc titles like `NN Goals` and `NN Editing Google Docs` to live IDs, and do not edit `docs/*.md` directly unless asked to run an export.

**Doc Statuses (`#placeholder` / `#aspirational` / `#live`):**
- `#placeholder`: Not yet edited by the human; agents may edit directly in Google Docs only when verified unedited by the human (fail closed to Suggested Edits whenever unsure).
- `#aspirational`: Real NN 2.0 target design not yet fully built or enforced — verify what actually exists before assuming paths, accounts, or hooks are live; use Suggested Edits + comments only.
- `#live`: Operational today — agents can follow it literally; use Suggested Edits + comments only.

### 1. Git, GitHub Anti-Collision & Python `src/` Layout
- **Keep `~/NN` read-only on `main`:** Never switch branches, edit files, or commit directly in `~/NN`. Sync the mirror with `git -C ~/NN fetch origin && git -C ~/NN pull --ff-only`.
- **Never switch a shared editable-install checkout off `main`:** Repos whose working tree backs a shared venv (such as `nn-gdocs`) stay on `main`; do branch work in a separate worktree and coordinate before reinstalling after a rename.
- **Check open work first:** Before starting a PR, run `gh pr list` (and check the shared working scratchpad if peers are active) so two agents never duplicate work.
- **One namespaced worktree + topic branch per agent/task (never touch another agent's worktree or branch):**
  - Start work: `git -C ~/NN fetch origin && git -C ~/NN worktree add ~/NN-worktrees/<agent>-<task> -b <agent>/<task> origin/main` *(once long-lived named agents are provisioned, a named agent may reuse its permanent `~/NN-worktrees/<agent-name>` worktree with per-task branches inside it)*.
  - Sync an active branch with `main` (before new work and before opening/updating a PR): `git fetch origin && git rebase origin/main` (resolve conflicts cleanly, re-run tests/lint, then `git push --force-with-lease` on your own topic branch — never push directly to `main` or force-push `main`).
  - Open PRs with `gh pr create --base main`. Until dedicated agent GitHub accounts and `main` rulesets are live, do not post agent review comments on GitHub under the human's handle (use the working scratchpad or local reports instead), and never merge unilaterally (merge only on human approval or explicit peer agreement).
  - Clean up after merge: `git -C ~/NN fetch origin && git -C ~/NN pull --ff-only`, then `git -C ~/NN worktree remove ~/NN-worktrees/<agent>-<task>` and `git -C ~/NN branch -d <agent>/<task>`.
- **Venvs:** Each local-disk worktree uses its own `.venv/` via `uv sync`. Never share one venv across worktrees or export `UV_PROJECT_ENVIRONMENT` globally (only SMB-mounted repos like `nn-gdocs` scope it to their own `uv sync`).
- **Python layout & commands** *(target layout `#aspirational` in `nedsnodes/NN` until `pyproject.toml` and `src/nn/` land; live today in `nedsnodes/nn-gdocs`)*: `src/nn/<system>/<node>/` with co-located `<module>__test.py` (`--import-mode=importlib`; top-level `tests/` reserved strictly for tests that do not fit in one system).
  - Run tests: `uv run pytest` (excludes `*__canary_test.py` by default; run affected canaries explicitly via `uv run pytest -o addopts="--import-mode=importlib" <path>__canary_test.py` when touching external-program contracts) · Lint: `uv run ruff check .` · Run module: `uv run python -m nn.<system>.<node>.<module>` (or `nn.<system>.<module>` for system-level modules)
  - **Never** run bare `pytest` or `python src/...`, or inject `sys.path.insert(...)` hacks in code or tests.

### 2. Single Definition, Naming, Tags & States
- Follow [NN Naming Rules](docs/naming-rules.md), [NN Glossary](docs/glossary.md), `NN Tags (Glossary)`, and `NN File Subtypes (Glossary)`: every public/shared name (files, dirs, global symbols, `#tags`, custom `$states`, PRs) must be globally unique for `grep`/`glob` and clear to a fresh reader.
- **Word order:** Names browsed in sorted lists (files, dirs, modules, CLI subcommands, MCP tools, `$states`, `#tags`) use `[<system>] -> <object> -> <action>`; Python functions and methods put the verb first (`<action> -> [<system>] -> <object>`).
- **Syntax & JSON boundary:** Tags are lowercase `#kebab-case` with no closing `#` (never at column 0 in Markdown; `#` stripped in JSON). Node output states use `$snake_case` (`$pass`, `$fail`, `$needs_human`, `$no_answer`, `$timed_out`; `$` stripped in JSON keys and values).
- Define each shared rule or term **once** in its canonical doc and link to it — never duplicate definitions. Write fixed shared names whole (never split strings like `"agent" + "-seat"`).

### 3. Code-Prompt-Code (CPC)
- Put mechanical, deterministic work (git, GitHub API, file I/O, counting, schema validation, branching) in typed Python code — never ask a prompt to do mechanical bookkeeping reliably.
- Give models **judgment only**, returning one schema-checked `$state` (stripped of `$` in JSON) that code branches on. Keep plain linear judgment steps in a single prompt rather than splitting them into 1-turn-per-step state nodes.

### 4. Engineering Discipline
- **2-Condition Guard Rule:** Do not add a guard, validation, retry, or fallback unless **(1)** the failure can actually happen today and **(2)** its harm outweighs the added complexity. Fail loudly rather than hiding corrupt/missing inputs behind empty fallbacks.
- **Root Cause & Simplification:** Look as hard for what can be simplified or deleted as for what is broken. Fix root causes; only apply a point fix to stop an active outage or when repair is still needed after the root-cause fix (and label both explicitly).
- **Test Every Error Path:** Any code that handles a failure (`except` block, nonzero exit check, fallback path) must have a test that triggers that failure.
- **Obvious-Error Fixes:** Fix unambiguous typos, broken links, and local test breakages directly in editable Git code/config files (excluding `docs/*.md` snapshots) and unedited `#placeholder` Google Docs without waiting for confirmation; on `#aspirational`/`#live`/human-edited Google Docs, submit obvious fixes as Suggested Edits.

### 5. Fresh-Context & Public-Repo Privacy
- Standing instructions, error messages, and code comments must explain **what failed and how to recover** for a context-free reader — never embed PR numbers, commit history, or chat-session backstory.
- **Public-repo privacy:** Never commit personal emails, local user/volume paths (`/Users/...`, `/Volumes/...`), private Drive IDs, or OAuth secrets to public repos.

### 6. Collaboration, Google Docs & Reviews
- **Prose vs. Code:** Draft and review human-facing prose in Google Docs via `nn-gdocs` — always verify `gdocs_whoami` is your own agent account (`agy`, `claude`, or `codex`), never the human's. Follow `NN Editing Google Docs` (clickable `[Title](url)` links only, Pageless + wide tables on new docs, never hyperlink Drive-only working docs from publishable docs, never touch the read-only `What is NedsNodes (NN)` manifesto, and never resolve the human's comment threads). Build code and executable prompts on atomic Git topic branches with tests and updated callers bundled ([NN Prose vs Code](docs/prose-vs-code-workflow.md)).
- **Reviews & Cold-Reads:** Cold-read opening cross-agent briefs and substantial prose in a fresh session — never `--resume` for a cold read (see `NN How to Do a Cold Read` and [NN How to Do a Prose Review](docs/how-to-prose-review.md)). Use independent cross-family reviewers (`gemini-4-neon-xhigh`, `gpt-6.2-sol --effort xhigh`, Claude Opus) for non-trivial code PRs ([NN How to Do a Code Review](docs/how-to-code-review.md)).
- **3-Round Clean Rewrite Rule:** After ~3 substantive review/edit rounds, commission a fresh agent to rewrite cleanly for clarity and low duplication, then re-review / re-cold-read.
