Owner: tools_manager

Parent: [tools\_\_AA](../tools__AA.md)

Read to use: [tools\_\_AA](../tools__AA.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md) · [gdocs\_tools\_\_runbook](../gdocs_tools/docs/gdocs_tools__runbook.md)

Read to change: tools\_\_contract (Drive only)

---

# How NN's Own Tools Work, and How to Change Them

For whoever changes, reviews or tests our own tools, such as gdocs\_tools\_coder and tools\_test\_manager. To find or run a tool, see [tools\_\_AA](../tools__AA.md). The table below lists the pages on how they work. nn\_gdocs has no design page: its promises are in tools\_\_contract (Drive only), and its README says how to set it up and use it.

## Rules for Changing the Code

- Before you change a promise in tools\_\_contract (Drive only), or let an agent do something that neither the code nor the contract allows today, get tools\_manager's yes.
- Add no Python package to the pyproject.toml at the top of the repo, not even to its dev group: use Python's standard library, and if that can't do the job, ask tools\_manager. The reason: the `merge gate` runs uv sync on `NN` as the Unix `user` that holds the signing keys, so a package's code could read them. Ask tools\_manager too before you add one to nn\_gdocs's own pyproject.toml: the `merge gate` installs those only as the Unix `user` nn-merge-test, which has no keys, but on agents' machines they run as the agents' own Unix `user`, who can read key files there.
- Run nn\_gdocs's tests in your own worktree, never in \~/NN: uv leaves a .venv there.
- To run ruff and all tests that run by default on a worktree at once, usually in a minute or two, nn\_gdocs's tests included: \~/.local/state/nn-agents/tools-manager/tests\_parallel.sh WORKTREE on ned-box, where WORKTREE is a path there. It exits 0 only if all passed. With gdocs as a second argument, it runs only ruff and nn\_gdocs's tests.
- Try a script that rewrites many docs on a throwaway doc first, one with bulleted, numbered and nested lists, and compare the lists before and after.
- Don't build hints that reach a coder right after it has written its code: in a test on past pull requests (2027-01-01), about one in five of a program's hints was right, and a model that searched the project cost about as much as it saved.
- When you change browser\_use\_runbook\_hook\_\_prompt (Drive only) or section 14 of tools\_\_contract (Drive only), check that the two still agree: no test checks that the prompt says to ask the `user` before using Chrome.

## Pages on How Our Tools Work

| **Doc** | **What it covers** |
| --- | --- |
| tools\_\_contract (Drive only) | What our tools promise to their callers. Its introduction names the tools that it covers so far |
| [meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md) | The design of meta-tools |
| [meta\_tool\_adoption\_\_HLD](../meta_tools/docs/meta_tool_adoption__HLD.md) | How an agent finds and picks a meta-tool when it needs one |
| [doc\_change\_watcher\_\_HLD](../gdocs_tools/docs/doc_change_watcher__HLD.md) | How our checks run on a Google Doc soon after it changes |
| program\_run\_log\_\_HLD (Drive only) | How every run of an `NN` program is logged and summed up, how the log of unusual events works, and what the logs can't see |
| [changed\_files\_check\_\_HLD](../changed_files_check/docs/changed_files_check__HLD.md) | How plain code checks the files that an agent has just made or changed |
| changed\_files\_database\_\_HLD (Drive only) | A proposal: a database of files, and a daemon, for changed\_files\_check |

## Which Page a Subject Belongs In

- Keep pages on our own tools apart from pages on outside tools. A wrapper that we wrote around an outside program is our own tool.
- [python\_tooling\_\_HLD](../python_tooling/docs/python_tooling__HLD.md) also covers hooks, which aren't tools. Leave it where it is.
