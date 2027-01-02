Owner: directory_structure_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md) · #live

To use or change directory\_structure, read: [naming\_\_AA](../naming__AA.md) · [docs\_system\_\_AA](../docs_system/docs_system__AA.md) · [agents\_roster](../../agent_systems/named_agents/agents_roster.md) · [setup\_\_AA](../../operations/setup/setup__AA.md) (what is where on our machines)

To change how directory\_structure itself works (its rules, code or tests), also read: [path\_rules\_\_HLD](./docs/path_rules__HLD.md) · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md)

---

NN's directory structure: where files and docs go, and who owns them

Google Drive and the repo use one tree, with the same directories and names. Drive holds the source Google Docs. The repo holds code, tests, data and a Markdown export of many of the docs, which is never edited there. The `NN` folder in Drive matches src/nn/ in the repo: pinfo/docs\_system/ in Drive is src/nn/pinfo/docs\_system/ in the repo. Only two docs at the top of the `NN` folder are at the top of the repo instead: [NN\_\_AA](../../../../NN__AA.md) and AGENTS. [docs\_system\_\_AA](../docs_system/docs_system__AA.md) says which texts are written in Drive and which in the repo. Every tool that we build for `NN` lives in this repo, so that `NN` is run on its own tools. Don't split a part off into its own repo before somebody needs it without `NN`.

## Where does a file go?

Ask what the file is part of, not who uses it. If we deleted a subsystem and the file would go with it, the file is part of that subsystem. If it would stay because it also belongs to another, it is part of both. Then put it in the lowest directory that covers everything it is part of.

- Part of one subsystem: in that subsystem's directory. A subsystem inside another one is a subdirectory of it, and so is each `NN_module` with several files. A smaller `NN_module` inside that one is a subdirectory of it in turn.
- Part of several subsystems inside a larger one: in the larger one's directory.
- Part of several top-level subsystems, or of smaller ones inside different top-level subsystems: in src/nn/common/. A test that spans several top-level subsystems goes in src/nn/common/tests/, unless it is an `end_to_end_test` (see below).
- Part of no subsystem, such as pyproject.toml: at the top of the repo, or of the `NN` folder in Drive. maintenance\_manager says whether it belongs there.

In that directory, code, data and five kinds of prose (prompts, messages, skills, instructions and lists) sit at the top, beside the subsystem's \_\_AA page. Prose of other kinds, such as designs, contracts and runbooks, goes in docs/. An `agent_eval`'s JSON file goes beside its prompt. An `end_to_end_test` is a tool of test\_systems, so it goes in src/nn/test\_systems/, whatever it tests. Other tests and their data go in tests/, and a module's tests are MODULE\_\_test.py, or MODULE\_\_outside\_dependency\_test.py if they check that a real outside program or online service still behaves as our code expects. The directory of an `NN_module`, such as a tool with several files, is named after it and laid out in the same way, with its own docs/ and tests/. An `NN_module` with a single code file gets none: its prose and tests go where those of the `NN_module` or subsystem around it go. Move old code into such directories only with its next larger job. A Python file of code that several files use has the \_\_common subtype.

To check a path before you make the file, run this in your worktree, with the PATH from the repo's top, such as src/nn/tools/NAME.py: uv run python -m nn.tools.changed\_files\_check check\_path PATH. It names each rule that the path breaks, and the right path if only one is possible. It can't tell whether you chose the right subsystem. If a rule seems wrong for your file, follow it and tell directory\_structure\_manager.

## Who owns a file?

The manager of the lowest subsystem whose directory it is in, or for tests/ that subsystem's test\_manager, if the roster lists one, otherwise its parent subsystem's test\_manager, and if there is none either, test\_systems\_manager. maintenance\_manager owns src/nn/common/ and what is outside every subsystem, and maintenance\_test\_manager owns the tests in src/nn/common/tests/. [agents\_roster](../../agent_systems/named_agents/agents_roster.md) lists them all.

## Outside the repo

What belongs to one machine isn't in Git. On ned-box it goes in these folders:

- \~/.config/: settings and secrets. Secrets never go in the repo or in Drive. Personal details never go in the repo, which is public, or in a doc that is exported there.
- \~/.local/state/NN\_logs/: logs and records to keep for good, in the same folders as src/nn/, such as NN\_logs/tools/gdocs\_tools/.
- \~/.local/state/TOOL/: what a tool must remember between runs.
- \~/.local/state/nn-agents/NAME: an agent's own files that must outlive its worktree.
- \~/.local/share/: installed environments.
- \~/.cache/: only what can be made again, because it isn't backed up. This includes a repo that you clone for an experiment: elsewhere in the home folder it would make each backup slower. Save what can't be cloned again, such as results, logs and your own changes, in NN\_logs/, or where the experiment's subsystem says.
- \~/Projects/PROJECT/: the checkout of a project other than `NN` that we work on. Its worktrees go in \~/Projects/PROJECT-worktrees/. Keep the project's files, and anything private about it, out of `NN`'s repo, which is public, and out of its Google Docs, many of which are exported there.

\~/NN, \~/NN-worktrees and \~/NN-test hold only checkouts of the repo.

## Temporary files

- Scratch files go in the temporary folder that your session's instructions name, not in /tmp. Delete each one as soon as it isn't needed, even after a failure. The folder is emptied after your session closes.
- Working files that you need after the session go in your worktree. Commit what belongs in the repo, and put the rest in the worktree's temp/, which Git ignores. What must outlive the worktree goes in \~/.local/state/nn-agents/NAME.
- A text that only agents read, and only while a task lasts, is a Markdown file, not a Google Doc. Don't commit it: keep it in your session's temporary folder, your worktree's temp/ or \~/.local/state/nn-agents/NAME, by the same rules.
- A Google Doc for one task goes in temp/ in Drive's `NN` folder, in the same folders as the tree, such as temp/pinfo/docs\_system/. When the task ends, the owner named in the doc's header puts it in the Drive trash.
