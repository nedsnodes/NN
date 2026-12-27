Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · #suggest #stable

Owner: directory\_structure\_manager · Status: #live · #last\_edit: 2026-12-27T04:33Z · #last\_fast\_review: 2026-12-26T23:07Z · #last\_full\_review: 2026-12-05T01:05Z · #last\_user\_approval: 2026-12-25T20:00Z

Related: [naming\_\_AA](../naming__AA.md) · [documentation\_\_AA](../docs_system/documentation__AA.md) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [agents\_roster](../../agent_systems/named_agents/agents_roster.md) · [setup\_\_AA](../../operations/setup/setup__AA.md) · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md) · [path\_rules\_\_HLD](./docs/path_rules__HLD.md)

---

NN's directory structure: where files and docs go, and who owns them

The main checkout is at \~/NN.

## Inside the repo

We use the standard Python src layout, changed to make room for the Markdown (MD) exports of our Google Docs. See [Python Packaging: src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/).

Google Drive and the repo use one tree, with the same directories and the same names. Drive holds the source Google Docs, which don’t go into git. The repo, on main, holds the code, tests, data and a Markdown (MD) export of many of the Google Docs ([documentation\_\_AA](../docs_system/documentation__AA.md), section 4, says which stay only in Drive), at the same place in the tree and never edited there. A subsystem’s folder in Drive, such as NN/PIA/prose\_info/, is src/nn/PIA/prose\_info/ in the repo; NN\_\_AA and AGENTS are at the top of both. A Google Doc needed only for one task goes in temp/ at the top of the NN folder in Drive, not beside the lasting docs. temp/ has the same folders as the rest of the tree, so a doc for a task about prose\_info goes in temp/PIA/prose\_info/. Make a folder there only when you have something to put in it. When the task ends, the owner named in the doc's header puts the doc in the Drive trash. What will still be needed after the task goes on its proper page from the start, not in temp/. Two kinds of doc in temp/ are not for one task, so they stay when a task ends and don't go in a subsystem's folder: named agents' handoffs, together in temp/handoffs/, and the shared scratchpad and its archives, at the top of temp/. Nothing in temp/ is exported to the repo or deleted automatically. The repo has its own temp/, which Git ignores (see Temporary files). A retired doc goes in the Drive trash, once anything still useful in it is on its proper page, and its export is deleted from the repo. nn-gdocs trash first saves a copy of its text in \~/.local/state/NN\_logs/tools/gdocs\_tools/trashed\_docs/ on ned-box.

An example. Lines marked (gdoc) are Google Docs in Drive and .md exports in the repo; the other files are only in the repo. Directories are in both, and some files are left out. In the repo, common/ and the subsystem directories sit under src/nn/.

`NN/`

`├── README.md`

`├── NN__AA (gdoc)`

`├── AGENTS (gdoc)`

`├── pyproject.toml`

`├── common/  (what is part of several top-level subsystems)`

`│    ├── docs/`

`│    │    ├── NN_principles (gdoc)`

`│    │    └── root_cause (gdoc)`

`│    ├── tests/`

`│    │    └── prompt_file__common__test.py`

`│    ├── claude_api_price__common.py`

`│    └── prompt_file__common.py`

`└── PIA/`

`├── PIA_prose_information_architecture__AA (gdoc)`

`├── naming__AA (gdoc)`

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

Everything a subsystem is made of lives together under src/nn/\<subsystem\>/, except common components, which are part of several top-level subsystems and live in src/nn/common/. The parts that do the work sit in the subsystem's own directory: code, schemas, data, and the prose that agents load or use exactly as written (prompts, skills, agent instructions, lists). The subsystem's `__AA` page sits there too, so it is the first thing you see. Two subdirectories hold the rest: docs/ for the other prose, such as designs, contracts and runbooks, and tests/ for its tests. Each subsystem's contract is \<subsystem\>`__contract`, a Google Doc in its docs/, beside the design. A small subsystem gets a section in its parent's contract; one with its own tester (the named agent that owns a subsystem’s tests; see the roster) gets its own file. A subsystem inside another one is a subdirectory of it, laid out the same way. Every file in the repo has one owner: the manager of the lowest subsystem whose directory it is in, or, for a tests/ directory, that subsystem’s tester if it has one. The manager is named after the subsystem ([naming\_\_AA](../naming__AA.md), section 2), so maintenance\_manager owns src/nn/operations/maintenance/. Every subsystem has a manager. nn-leader owns src/nn/common/, including its tests/, and misc\_manager owns everything else outside a subsystem's directory.

The manager that owns each subsystem is listed in the roster:  [agents\_roster](../../agent_systems/named_agents/agents_roster.md). An agent's worktree has the agent's full name, such as \~/NN-worktrees/tools\_manager.

Directory names follow [naming\_\_AA](../naming__AA.md)

## How subsystems use our directory structure:

A top-level subsystem has its own directory under src/nn/. Any other subsystem goes inside the directory of the subsystem it is part of. A file goes in the lowest directory that covers every subsystem it is part of. What counts is what a file is part of, not who uses it: every subsystem follows the naming rules, but the naming rules are part of `PIA`. A quick test: if we deleted this subsystem, would this file go with it?

- Part of one subsystem: the file sits in that subsystem's directory, such as src/nn/PIA/prose\_info/, or in its docs/ or tests/. An agent loads one directory to see everything about the subsystem, and its owner sees everything in one place.
- Part of several subsystems inside one larger subsystem: the file sits in the larger one’s directory, or in its docs/ or tests/. Shared Python code uses the `__common` subtype.
- Part of several top-level subsystems: the file sits in src/nn/common/, or in its docs/ or tests/ (for example src/nn/common/prompt\_file\_\_common.py). nn-leader owns common/.
- Tests follow the code: a module's tests are \<module\>\_\_test.py in the tests/ of its subsystem. A test that spans several subsystems inside a larger one goes in the larger one's tests/, and one that spans several top-level subsystems goes in src/nn/common/tests/. pytest runs with --import-mode=importlib, so co-located tests with the same base name in different directories don't collide, and nothing is added to sys.path.

## Outside the repo

Some files belong to one machine and must not be in Git, such as secrets, logs and installed programs. They go outside the repo, in these folders on ned-box. [setup\_\_AA](../../operations/setup/setup__AA.md), section 2, gives the permissions of the folders that hold secrets.

- \~/.config/: settings and secrets. Secrets never go in the repo or in Drive.
- \~/.local/state/NN\_logs/: logs, raw test results, session records and copies of trashed Google Docs, kept for good. It has the same folders as the rest of the tree, so the logs of prose\_review go in \~/.local/state/NN\_logs/PIA/prose\_review/. Make a folder only when you have something to put in it. Some tools still write their logs elsewhere in \~/.local/state/, and older logs stay where they are.
- \~/.local/state/nn-agents/NAME: an agent's own working files, where NAME is the agent's name.
- \~/.local/state/TOOL/: what a tool must remember between runs.
- \~/.local/share/: installed environments, such as nn-gdocs-venv.
- \~/.cache/: only what can be made again, because it isn't backed up.
- /usr/local/bin/nn-merge-gate and /var/lib/nn-merge-gate: the merge gate, which runs as its own Unix user.
- \~/NN, \~/NN-worktrees and \~/NN-test: only checkouts of the repo (the main one, the agents' worktrees, and the one that the end-to-end tests run from), so don't put these files there.

## Temporary files

- Put scratch files in your session's own temporary folder. In Claude Code, that is the scratchpad directory named in your session's instructions. For a named agent on ned-box, it is inside \~/.local/state/nn-agents/claude\_tmp/NAME, where NAME is the agent's name. That folder is on disk and backed up every hour. Don't put them in /tmp yourself: on ned-box, /tmp isn't backed up, and files older than 10 days are deleted from it.
- The tool or agent that makes a temporary file deletes it as soon as it is no longer needed, even after a failure. An example is a copy of the repo made to compare two versions. After a named agent's session closes, a cleanup job deletes what is left in its temporary folder (maintenance\_\_contract (Drive only), section 12).
- If only agents will read a text, and only while a task lasts, write it as a Markdown file, not as a Google Doc. Keep it in your session's temporary folder, or, if it will be needed after the session, where the next point says.
- Don't keep anything in your session's temporary folder that you will need after the session. If it belongs in the repo, commit it in your worktree. If it is only about the work in one worktree, put it in temp/ at the top of that worktree, which Git ignores. That temp/ has the same folders as the rest of the tree too, such as temp/PIA/prose\_info/. If it must outlive the worktree, put it in \~/.local/state/nn-agents/NAME instead.
- Some tools write files inside the repo that shouldn't be committed, such as .venv/ and \_\_pycache\_\_/. List those in .gitignore. Apart from those files and temp/, put nothing in the repo that shouldn't be committed.
