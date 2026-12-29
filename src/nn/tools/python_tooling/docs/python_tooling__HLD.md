# NN Python Tooling & Pre-Tool Hooks

Owner: tools_manager

**Parent:** [**tools\_\_AA**](../../tools__AA.md)

Read to use: [setup\_\_AA](../../../operations/setup/setup__AA.md) · [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

## Core Principle: One Cross-CLI Enforcement Layer (No Ceremonial Hooks)

Per the guard\_worth\_adding\_rule in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md), section 6, Python import and test rules are enforced by **`pyproject.toml` + `ruff` (`TID251`) in pre-commit + a required GitHub CI check**—one layer that covers `claude`, `agy`, `codex`, and humans uniformly. Claude Code `PreToolUse` hooks are strictly optional for interactive speed, not the enforcement gate. How to write a tool itself (its output, exit codes, messages to agents and tests) is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md).

## 1. Standard Commands (`nedsnodes/NN`)

*(Procedural table ordered by workflow step, per the lookup-tables-only alphabetical rule.)*

Because `~/NN` and `~/NN-worktrees/<worktree-name>` live on **local disk** (never SMB), each worktree uses its own isolated local `.venv/` via plain `uv`:

| **Step** | **Command** | **Notes** |
| --- | --- | --- |
| **1. Install / sync deps** | `uv sync` | Creates/updates the worktree-local `.venv/` with an editable `src/nn/` install (never share one editable venv across concurrent worktrees) |
| **2. Lint** | `uv run ruff check .` | Runs lint + `TID251` (`banned-api` banning `sys.path` mutations) across `src/nn/` and any future `tests/` |
| **3. Run unit/integration tests** | `uv run python -m nn.test_systems.affected_tests_run` | Runs only the tests that your worktree's changes can affect, or all of them when it can't tell. uv run pytest FILE runs one test file. uv run python -m nn.test\_systems.affected\_tests\_run --then-others runs all the other tests too, those of nn\_gdocs included. [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) says how to run it if you write the code and may not see its tests. pytest finds \*\_\_test.py files under src/, with --import-mode=importlib, and skips \*\_\_outside\_dependency\_test.py by default |
| **4. Run outside\_dependency\_tests (explicit)** | `uv run pytest -o addopts="--import-mode=importlib" <path>__outside_dependency_test.py` | Explicit opt-in for \*\_\_outside\_dependency\_test.py contract tests calling real external programs/APIs |
| **5. Run module** | `uv run python -m nn.<subsystem>.<module>` | Always run modules through `uv run`—never bare `python src/... There are two exceptions. A daemon that systemd watches: its .service file runs .venv/bin/python -m after a uv sync, because the watchdog needs python as the main process (maintenance__contract, section 23). And a hook: .claude/settings.json runs its file with python3 or ~/NN/.venv/bin/python.` |

- **SMB-mounted repos exception (e.g., `nn-gdocs` on a network drive):** Prefix `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/<repo>-venv"` **only** on that repo's `uv sync` command and invoke its CLI by full venv path—never export `UV_PROJECT_ENVIRONMENT` globally in `~/.zshrc` or `~/.bashrc`.

## 2. Package, Test & Enforcement Configuration (`pyproject.toml` + CI)

- **Package & test layout (settled):** Single top-level package `src/nn/<subsystem>/<node>/` with \<node\>\_\_prompt.md and \<node\>\_\_schema.json beside each node's code. Tests go in the tests/ directory of their system or subsystem, as [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md) says.
- **Required pyproject.toml settings:**
  - `[tool.pytest.ini_options]`: `testpaths = ["src"]`, `python_files = ["*__test.py"]`, `addopts = ["--import-mode=importlib", "--ignore-glob=*__outside_dependency_test.py"]`.
  - `[tool.ruff.lint]`: enable `TID251` (`flake8-tidy-imports.banned-api`) banning `sys.path.insert` / `sys.path.append`.
  - \[tool.ruff\]: line-length = 160. Run uv run ruff format . before every push, as a local habit. CI checks no line length and no formatting: it runs uv run ruff check . (whose line-length rule, E501, is off by default) and affected\_tests\_run. Why 160: long lines keep a statement on one line, so grep and line-based edits see the whole call, and past 160 almost nothing changes (measured 2026-12-08: 12,583 lines at ruff's default of 88, 10,385 at 160, 10,262 at 320).
- No type checker, and no ruff rules beyond the default ones and TID251. Measured on 2026-12-28: pyright, ty and pyrefly each report about 300 errors in our code outside tests. Of pyright's, we checked 55 random ones and all 41 variables that it calls possibly unbound, and found no fault that can happen. The hits of ruff's ARG001, PLW2901, ERA001, RET503 and B905 outside tests held none either. Look again if code on main fails in real use with an error that a checker would have found. Then try pyrefly first: it finds possibly unbound variables, as pyright does and ty didn't, and takes about 1 second for all of our code, where pyright takes 30.
- **Required CI status check contract:** Define one GitHub Actions CI workflow (e.g., `.github/workflows/ci.yml` with job `lint-and-test` running uv run ruff check . and affected\_tests\_run) and bind its exact check name into the `nn-main-review-required` ruleset (see [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

| **Check** | **Enforcement Layer** | **Scope & Rule** |
| --- | --- | --- |
| **Ban `sys.path.insert` / `sys.path.append` hacks** | `ruff` `TID251` in pre-commit + required GitHub CI check *(optional Claude `PreToolUse` for speed)* | Covers `claude`, `agy`, `codex`, and humans uniformly; fix package imports cleanly via `pyproject.toml` `src/nn/` layout |
| **`Isolate *__outside_dependency_test.py` & prevent `sys.path` test pollution** | `pyproject.toml` (`[tool.pytest.ini_options]`) | `--import-mode=importlib` avoids pytest mutating `sys.path`; --ignore-glob=\*\_\_outside\_dependency\_test.py keeps routine `uv run pytest` fast and hermetic |
