Index: [NN Home](../../../../NN__AA.md) · #suggest #stable

Owner: documentation-manager · Status: #aspirational · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04

Related: Naming rules

---

The main checkout is at \~/NN.

## Inside the repo

Use standard src Python layout. [Python Packaging: src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/) modified to support our Google Docs which export to MD files.

`Google Drive and the repo use one tree, with the same directories and the same names. Drive holds the source Google Docs, which don’t go into git. The repo, on main, holds the code, tests, data and a Markdown (MD) export of each Google Doc, at the same place in the tree and never edited there. This is the target: today the Drive folder is flat and the exports go to a top-level docs/. Nothing moves until the whole plan is written.`

`An example. Lines marked (gdoc) are Google Docs in Drive and .md exports in the repo; the rest is only in the repo. In the repo, the system directories sit under src/nn/.`

`NN/`

`├── README (gdoc)`

`├── AGENTS (gdoc)`

`├── pyproject.toml`

`├── shared/`

`│    ├── docs/`

`│    │    ├── NN_home (gdoc)`

`│    │    └── NN_goals (gdoc)`

`│    └── tests/`

`└── naming/`

`├── docs/`

`│    ├── naming__aa (gdoc)`

`│    └── naming__runbook (gdoc)`

`├── tests/`

`├── bad_names__list (gdoc)`

`└── name_vetting/`

`├── docs/`

`│    └── name_vetting__aa (gdoc)`

`├── tests/`

`│    └── name_vetting__test.py`

`├── name_clarity_check__prompt (gdoc)`

`├── name_vetting.py`

`└── name_vetting__schema.json`

Everything a system is made of lives together under src/nn/\<system\>/. The parts that do the work sit in the system's own directory: code, schemas, data, and the prose that agents act on (prompts, skills, agent instructions, lists). Two subdirectories hold the rest: docs/ for prose that only explains, and tests/ for its tests. Subsystems are subdirectories of their system, laid out the same way.

The expert that owns each system is listed in the roster:  [NN Agents Roster](../../agent_systems/named_agents/agents_roster.md). The worktree folders names correspond to these names, less their final agent type suffix. While remote control names can change we don’t plan to change their worktree folder names. Put the agent worktrees at `~/NN-worktrees/`.

[NN Machine Setup (Mac & ned-box)](../../operations/setup/setup__AA.md)

Directory names follow [NN Naming Rules](../naming/naming__AA.md)

## How subsystems use our directory structure:

Subsystems are placed in the directory tree under the appropriate highest level system. A file goes in the lowest directory that covers every system it is part of. What counts is what a file is part of, not who uses it: every system follows the naming rules, but the naming rules are part of the naming system. A quick test: if we deleted this system, would this file go with it?

- Part of one subsystem: the file sits in that subsystem's directory, src/nn/\<system\>/\<subsystem\>/, or in its docs/ or tests/. An agent loads one directory to see everything about the subsystem, and its owner sees everything in one place.
- Part of several subsystems of one system: the file sits in that system's directory, and uses the \_\_shared subtype (for example src/nn/code\_review/review\_loop\_\_shared.py).
- Part of several top-level systems: the file sits in src/nn/shared/, or in its docs/ or tests/. nn-leader owns shared/ (the user, 2026-12-21).
- Tests follow the code: a module's tests are \<module\>\_\_test.py in the tests/ of its system or subsystem. A test that spans several subsystems goes in their system's tests/, and one that spans several top-level systems goes in src/nn/shared/tests/. pytest runs with --import-mode=importlib, so co-located tests with the same base name in different directories don't collide, and nothing is added to sys.path.

## Notes

Don’t run bare pytest or python src/my\_pkg/foo.py, hitting ModuleNotFoundError, and "fixing" it by injecting sys.path.insert(...)
