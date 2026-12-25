Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · #suggest #stable

Owner: directory\_structure\_manager · Status: #raw · #last\_edit: 2026-12-25T06:02Z · #last\_fast\_review: 2026-12-25T06:43Z · #last\_full\_review: 2026-12-05T01:05Z

Related: [naming\_\_AA](../naming/naming__AA.md) · [documentation\_\_AA](../prose_info/documentation__AA.md) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [NN Agents Roster](../../agent_systems/named_agents/agents_roster.md) · [setup\_\_AA](../../operations/setup/setup__AA.md) · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md)

---

NN's directory structure: where files and docs go, and who owns them

The main checkout is at \~/NN.

## Inside the repo

We use the standard Python src layout, changed to make room for the Markdown (MD) exports of our Google Docs. See [Python Packaging: src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/).

Google Drive and the repo use one tree, with the same directories and the same names. Drive holds the source Google Docs, which don’t go into git. The repo, on main, holds the code, tests, data and a Markdown (MD) export of each Google Doc, at the same place in the tree and never edited there. A system’s folder in Drive, such as NN/PIA/naming/, is src/nn/PIA/naming/ in the repo; NN\_\_AA and AGENTS are at the top of both. Retired docs go in archived/, which is only in Drive, under the path they came from, such as archived/PIA/docs/.

An example. Lines marked (gdoc) are Google Docs in Drive and .md exports in the repo; the other files are only in the repo. Directories are in both, and some files are left out. In the repo, common/ and the system directories sit under src/nn/.

`NN/`

`├── README.md`

`├── NN__AA (gdoc)`

`├── AGENTS (gdoc)`

`├── pyproject.toml`

`├── common/  (what is part of several systems)`

`│    ├── docs/`

`│    │    ├── NN_principles (gdoc)`

`│    │    └── root_cause (gdoc)`

`│    ├── tests/`

`│    │    └── prompt_file__common__test.py`

`│    ├── claude_api_price__common.py`

`│    └── prompt_file__common.py`

`└── PIA/`

`├── PIA_prose_information_architecture__AA (gdoc)`

`├── naming/`

`│    ├── naming__AA (gdoc)`

`│    └── docs/`

`│         ├── file_subtypes__glossary (gdoc)`

`│         └── tags__glossary (gdoc)`

`└── prose_info/`

`├── documentation__AA (gdoc)`

`├── docs/`

`│    └── runbook_writing__runbook (gdoc)`

`└── documentation_expert/`

`├── docs/`

`│    └── documentation_expert__HLD (gdoc)`

`├── tests/`

`│    └── documentation_expert__test.py`

`├── documentation_expert__system__prompt (gdoc)`

`└── documentation_expert_ask.py`

Everything a system is made of lives together under src/nn/\<system\>/, except common components, which are part of several systems and live in src/nn/common/. The parts that do the work sit in the system's own directory: code, schemas, data, and the prose that agents load or use exactly as written (prompts, skills, agent instructions, lists). The system's \_\_AA page sits there too, so it is the first thing you see. Two subdirectories hold the rest: docs/ for the other prose, such as designs, contracts and runbooks, and tests/ for its tests. Each system's contract is \<system\>\_\_contract, a Google Doc in its docs/, beside the design. A small subsystem gets a section in its parent's contract; one with its own tester (the named agent that owns a system’s tests; see the roster) gets its own file. Subsystems are subdirectories of their system, laid out the same way. Every file in the repo has one owner: the manager of the lowest system or subsystem whose directory it is in, or, for a tests/ directory, that system’s tester if it has one. The manager has the directory's name plus \_manager, so maintenance\_manager owns src/nn/operations/maintenance/. Every system and subsystem has a manager. nn-leader owns src/nn/common/, including its tests/, and misc\_manager owns everything else outside a system's directory.

The manager that owns each system is listed in the roster:  [NN Agents Roster](../../agent_systems/named_agents/agents_roster.md). An agent's worktree has the agent's full name, such as \~/NN-worktrees/tools\_manager.

Directory names follow [naming\_\_AA](../naming/naming__AA.md)

## How subsystems use our directory structure:

Subsystems are placed in the directory tree under the appropriate highest level system. A file goes in the lowest directory that covers every system it is part of. What counts is what a file is part of, not who uses it: every system follows the naming rules, but the naming rules are part of the naming system. A quick test: if we deleted this system, would this file go with it?

- Part of one subsystem: the file sits in that subsystem's directory, src/nn/\<system\>/\<subsystem\>/, or in its docs/ or tests/. An agent loads one directory to see everything about the subsystem, and its owner sees everything in one place.
- Part of several subsystems of one system: the file sits in that system’s directory, or in its docs/ or tests/. Shared Python code uses the \_\_common subtype.
- Part of several top-level systems: the file sits in src/nn/common/, or in its docs/ or tests/ (for example src/nn/common/prompt\_file\_\_common.py). nn-leader owns common/.
- Tests follow the code: a module's tests are \<module\>\_\_test.py in the tests/ of its system or subsystem. A test that spans several subsystems goes in their system's tests/, and one that spans several top-level systems goes in src/nn/common/tests/. pytest runs with --import-mode=importlib, so co-located tests with the same base name in different directories don't collide, and nothing is added to sys.path.
