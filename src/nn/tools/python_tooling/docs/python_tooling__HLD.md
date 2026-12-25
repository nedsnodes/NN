# NN Python Tooling & Pre-Tool Hooks

**Parent:** [**tools\_\_AA**](../../tools__AA.md) *· Exports To: src/nn/tools/python\_tooling/docs/python\_tooling\_\_HLD.md* · `Owner: tools_manager` · `Status: #raw · #suggest` · #last\_fast\_review: 2026-12-05T01:03Z · #last\_full\_review: 2026-12-05T01:03Z Related: [NN AGENTS.md](../../../../../AGENTS.md) · [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [NN Directory Structure](../../../PIA/directory_structure/directory_structure__AA.md) · [NN Machine Setup (Mac & ned-box)](../../../operations/setup/setup__AA.md) · [NN File Subtypes\_\_glossary](../../../PIA/naming/docs/file_subtypes__glossary.md)

---

## Core Principle: One Cross-CLI Enforcement Layer (No Ceremonial Hooks)

**Per the 2-condition guard rule in** [**NN Glossary**](../../../PIA/glossaries/docs/NN_glossary.md), Python import and test rules are enforced by **`pyproject.toml` + `ruff` (`TID251`) in pre-commit + a required GitHub CI check**—one layer that covers `claude`, `agy`, `codex`, and humans uniformly. Claude Code `PreToolUse` hooks are strictly optional for interactive speed, not the enforcement gate. How to write a tool itself (its output, exit codes, messages to agents and tests) is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md).

**Removal trigger for `AGENTS.md` Section 1:** Remove the temporary Commands block from [NN AGENTS.md](../../../../../AGENTS.md) once `pyproject.toml`, pre-commit (`ruff` `TID251`), and the required GitHub CI workflow are live on `nedsnodes/NN`, keeping **this document** as the canonical human/agent reference.

## 1. Standard Commands (`nedsnodes/NN`)

*(Procedural table ordered by workflow step, per the lookup-tables-only alphabetical rule.)*

Because `~/NN` and `~/NN-worktrees/<worktree-name>` live on **local disk** (never SMB), each worktree uses its own isolated local `.venv/` via plain `uv`:

| **Step** | **Command** | **Notes** |
| --- | --- | --- |
| **1. Install / sync deps** | `uv sync` | Creates/updates the worktree-local `.venv/` with an editable `src/nn/` install (never share one editable venv across concurrent worktrees) |
| **2. Lint** | `uv run ruff check .` | Runs lint + `TID251` (`banned-api` banning `sys.path` mutations) across `src/nn/` and any future `tests/` |
| **3. Run unit/integration tests** | `uv run pytest` | Discovers \*\_\_test.py files under src/ using `--import-mode=importlib`; skips \*\_\_outside\_dependency\_test.py by default |
| **4. Run outside\_dependency\_tests (explicit)** | `uv run pytest -o addopts="--import-mode=importlib" <path>__outside_dependency_test.py` | Explicit opt-in for \*\_\_outside\_dependency\_test.py contract tests calling real external programs/APIs |
| **5. Run module** | `uv run python -m nn.<subsystem>.<module>` | Always run modules through `uv run`—never bare `python src/...` |

- **SMB-mounted repos exception (e.g., `nn-gdocs` on a network drive):** Prefix `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/<repo>-venv"` **only** on that repo's `uv sync` command and invoke its CLI by full venv path—never export `UV_PROJECT_ENVIRONMENT` globally in `~/.zshrc` or `~/.bashrc`.

## 2. Package, Test & Enforcement Configuration (`pyproject.toml` + CI)

- **Package & test layout (settled):** Single top-level package `src/nn/<subsystem>/<node>/` with \<node\>\_\_prompt.md and \<node\>\_\_schema.json beside each node's code. Tests go in the tests/ directory of their system or subsystem, as directory\_structure\_\_AA says.
- **Required `pyproject.toml` settings (to add in the first code PR):**
  - `[tool.pytest.ini_options]`: `testpaths = ["src"]`, `python_files = ["*__test.py"]`, `addopts = ["--import-mode=importlib", "--ignore-glob=*__outside_dependency_test.py"]`.
  - `[tool.ruff.lint]`: enable `TID251` (`flake8-tidy-imports.banned-api`) banning `sys.path.insert` / `sys.path.append`.
  - \[tool.ruff\]: line-length = 160. Run uv run ruff format . before every push, as a local habit. CI checks no line length and no formatting: it runs uv run ruff check . (whose line-length rule, E501, is off by default) and uv run pytest (the user, 2026-12-10: "I'm fine with 160 characters, but it seems like should simply not check for line limits at all."). Why 160: long lines keep a statement on one line, so grep and line-based edits see the whole call, and past 160 almost nothing changes (measured 2026-12-08: 12,583 lines at ruff's default of 88, 10,385 at 160, 10,262 at 320). The user, 2026-12-08: "longer line limits are superior ... make it whatever is most efficient for agents to work on."
- **Required CI status check contract (to add in the first code PR):** Define one GitHub Actions CI workflow (e.g., `.github/workflows/ci.yml` with job `lint-and-test` running `uv run ruff check .` and `uv run pytest`) and bind its exact check name into the `nn-main-review-required` ruleset (see [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

| **Check** | **Enforcement Layer** | **Scope & Rule** |
| --- | --- | --- |
| **Ban `sys.path.insert` / `sys.path.append` hacks** | `ruff` `TID251` in pre-commit + required GitHub CI check *(optional Claude `PreToolUse` for speed)* | Covers `claude`, `agy`, `codex`, and humans uniformly; fix package imports cleanly via `pyproject.toml` `src/nn/` layout |
| **`Isolate *__outside_dependency_test.py` & prevent `sys.path` test pollution** | `pyproject.toml` (`[tool.pytest.ini_options]`) | `--import-mode=importlib` avoids pytest mutating `sys.path`; --ignore-glob=\*\_\_outside\_dependency\_test.py keeps routine `uv run pytest` fast and hermetic |
