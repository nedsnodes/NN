# Working in NN (`AGENTS.md`)

**Docs Index:** [NN Home](docs/README.md)

### 1. Commands & Python `src/` Layout
- Install / sync deps: `uv sync` — creates a local `.venv/` in each worktree (`~/NN` and `~/NN-worktrees/*` are on local disk). Never share one venv across worktrees, and never set `UV_PROJECT_ENVIRONMENT` for NN; only repos on SMB mounts (like `nn-gdocs`) scope it to their own `uv sync`, never exported globally.
- Run tests: `uv run pytest` · Lint: `uv run ruff check src tests`
- Run module: `uv run python -m <pkg>`
- **Never** run bare `pytest` or `python src/...`, or inject `sys.path.insert(...)` hacks in code or tests.

### 2. Single Definition, Naming & Glossary
- Follow [NN Naming Rules](docs/naming-rules.md) and [NN Glossary](docs/glossary.md): every public/shared name (files, dirs, global symbols, `$states`, `#tags`, PRs) must be globally unique for `grep`/`glob` and clear to a fresh reader.
- Define each shared rule or term **once** in its canonical doc and link to it—never duplicate definitions. Flag contradictions between docs instead of silently overriding one.
- Write fixed shared names whole (never split strings like `"agent" + "-seat"`).

### 3. Code-Prompt-Code (CPC)
- Put mechanical, deterministic work (git, GitHub API, file I/O, counting, schema validation, branching) in typed Python code—never ask a prompt to do mechanical bookkeeping reliably.
- Give models **judgment only**, returning one schema-checked `$state` that code branches on. Keep plain linear judgment steps in a single prompt rather than splitting them into 1-turn-per-step state nodes.

### 4. Engineering Discipline
- **2-Condition Guard Rule:** Do not add a guard, validation, retry, or fallback unless **(1)** the failure can actually happen today and **(2)** its harm outweighs the added complexity. Fail loudly rather than hiding corrupt/missing inputs behind empty fallbacks.
- **Root Cause & Simplification:** Look as hard for what can be simplified or deleted as for what is broken. Fix root causes; only apply a point fix to stop an active outage or when repair is still needed after the root-cause fix (and label both explicitly).
- **Test Every Error Path:** Any code that handles a failure (`except` block, nonzero exit check, fallback path) must have a test that triggers that failure.
- **Obvious-Error Fixes:** Fix unambiguous typos, broken links, and local test breakages directly without waiting for confirmation.

### 5. Fresh-Context & No History in Standing Text
- Standing instructions, error messages, and code comments must explain **what failed and how to recover** for a context-free reader—never embed PR numbers, commit history, or chat-session backstory.
- **Public-repo privacy:** Never commit personal emails, local user/volume paths (`/Users/...`, `/Volumes/...`), private Drive IDs, or OAuth secrets to public repos.

### 6. Collaboration, Reviews & Topic Branches
- **Prose vs. Code:** Draft and review human-facing prose in Google Docs via `nn-gdocs` (always using your own agent account, never the human's); build code and executable prompts on atomic Git topic branches with tests and updated callers bundled. See [NN Prose vs Code](docs/prose-vs-code-workflow.md).
- **Reviews & Cold-Reads:** Cold-read opening cross-agent briefs and all substantial prose before finalizing ([NN How to Do a Prose Review](docs/how-to-prose-review.md)). Use independent cross-family reviewers for non-trivial code PRs ([NN How to Do a Code Review](docs/how-to-code-review.md)).
- **3-Round Clean Rewrite Rule:** After ~3 substantive review/edit rounds, commission a fresh agent to rewrite cleanly for clarity and low duplication, then re-review / re-cold-read.
