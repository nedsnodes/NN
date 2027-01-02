# NN Python Tooling & Pre-Tool Hooks

Owner: tools_manager

**Parent:** [**tools\_\_AA**](../../tools__AA.md)

Read to use: [setup\_\_AA](../../../operations/setup/setup__AA.md) · [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

## Core Principle: One Check in CI for Every Agent, and No Hooks

Per the guard\_worth\_adding\_rule in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md), section 6, Python import and test rules stand in pyproject.toml, and one required check in GitHub's CI enforces them for every pull request, whoever wrote it. No hook checks these rules, neither one of Git's nor one of Claude Code's. Hooks for other rules aren't meant here. How to write a tool itself (its output, exit codes, messages to agents and tests) is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md).

## 1. Standard Commands (`nedsnodes/NN`)

Because `~/NN` and `~/NN-worktrees/<worktree-name>` live on **local disk** (never SMB), each worktree uses its own isolated local `.venv/` via plain `uv`:

| **Step** | **Command** | **Notes** |
| --- | --- | --- |
| **1. Install / sync deps** | `uv sync` | Creates/updates the worktree-local `.venv/` with an editable `src/nn/` install (never share one editable venv across concurrent worktrees). Its Python is the version in .python-version at the top of the repo, which uv downloads if the machine lacks it. Leave requires-python in pyproject.toml lower: it keeps ruff from asking for syntax that an older python3 of the system, with which some hooks run, can't read |
| **2. Lint** | `uv run ruff check .` | `Checks the whole repo by ruff's default rules and TID251, which finds sys.path.insert and sys.path.append. Don't change sys.path in another way either. Only a file that must run by its path on the system's python3 may, with # noqa: TID251 and the reason on that line` |
| **3. Run unit/integration tests** | `uv run python -m nn.test_systems.affected_tests_run` | Runs only the tests that your worktree's changes can affect, or all of them when it can't tell. uv run pytest FILE runs one test file. uv run python -m nn.test\_systems.affected\_tests\_run --then-others runs all the other tests too, those of nn\_gdocs included. [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) says how a coder, who isn't to see the tests, runs it. pytest finds \*\_\_test.py files under src/, with --import-mode=importlib, and skips \*\_\_outside\_dependency\_test.py by default |
| **4. Run outside\_dependency\_tests (explicit)** | `uv run pytest -o addopts="--import-mode=importlib" <path>__outside_dependency_test.py` | These tests call real outside programs and services. ned-box runs them on a schedule ([test\_systems\_\_AA](../../../test_systems/test_systems__AA.md)). Run one yourself when you change code that relies on what it checks |
| **5. Run module** | `uv run python -m nn.<subsystem>.<module>` | Always run modules through `uv run`—never bare `python src/... There are two exceptions. A daemon that systemd watches: its .service file runs .venv/bin/python -m after a uv sync, because the watchdog needs python as the main process (maintenance__contract, section 23). And a hook: .claude/settings.json runs its file with ~/NN/.venv/bin/python if it imports the package nn, which is then main's code and not the worktree's, and otherwise with python3.` |

- A repo on a network drive: put UV\_PROJECT\_ENVIRONMENT="$HOME/.local/share/\<repo\>-venv" in front of each uv command there, and never export it in \~/.zshrc or \~/.bashrc. nn-gdocs is installed in the same way, but only from \~/NN ([machine\_setup\_\_runbook](../../../operations/setup/docs/machine_setup__runbook.md), step 3): in a worktree, that command would replace the nn-gdocs that everybody uses.

## 2. Package, Test & Enforcement Configuration (`pyproject.toml` + CI)

- **Package & test layout (settled):** One top-level package, src/nn. A program's prompt and schema, such as NAME\_\_prompt.md and NAME\_\_schema.json, lie beside its code. Tests go in the tests/ directory of their system or subsystem, as [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md) says.
- Settings in pyproject.toml whose reason isn't in the table below:
  - \[tool.ruff\]: line-length = 160. Run uv run ruff format . before you commit: main's files are all formatted (checked 2027-01-01), so it changes only yours. CI checks no line length and no formatting: it runs uv run ruff check . (whose line-length rule, E501, is off by default) and affected\_tests\_run. Why 160: long lines keep a statement on one line, so grep and line-based edits see the whole call, and past 160 almost nothing changes (measured 2026-12-08: 12,583 lines at ruff's default of 88, 10,385 at 160, 10,262 at 320).
- No type checker, and no ruff rules beyond the default ones and TID251. Measured on 2026-12-28: pyright, ty and pyrefly each report about 300 errors in our code outside tests. Of pyright's, we checked 55 random ones and all 41 variables that it calls possibly unbound, and found no fault that can happen. The hits of ruff's ARG001, PLW2901, ERA001, RET503 and B905 outside tests held none either. Look again if code on main fails in real use with an error that a checker would have found. Then try pyrefly first: it finds possibly unbound variables, as pyright does and ty didn't, and takes about 1 second for all of our code, where pyright takes 30.
- The required CI check is the job lint-and-test in .github/workflows/ci.yml. It runs ruff check, changed\_files\_check, the tests that the pull request can affect, and the check of docs\_export. All tests run on main every few hours, on ned-box. The ruleset nn-main-review-required names the job, so a new name has to go there too (see [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

| **Check** | **Enforcement Layer** | **Scope & Rule** |
| --- | --- | --- |
| **Ban `sys.path.insert` / `sys.path.append` hacks** | *ruff TID251 in the required CI check* | Import through the package nn, and run with uv run |
| **`Isolate *__outside_dependency_test.py` & prevent `sys.path` test pollution** | `pyproject.toml` (`[tool.pytest.ini_options]`) | `--import-mode=importlib` avoids pytest mutating `sys.path`; --ignore-glob=\*\_\_outside\_dependency\_test.py keeps routine `uv run pytest` fast and hermetic |
