Owner: tools_manager

Parent: [tools\_\_AA](../tools__AA.md)

Read to use: [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md) · [gdocs\_tools\_\_runbook](../gdocs_tools/docs/gdocs_tools__runbook.md)

---

# Working on NN's Tools

For tools\_manager, and for whoever else changes, reviews or tests our own tools, such as gdocs\_tools\_coder and tools\_test\_manager. To find or run a tool, see [tools\_\_AA](../tools__AA.md).

## Rules and Tips

- Go ahead without asking in two cases: the code breaks a promise in tools\_\_contract (Drive only) and the fix makes a write safer; or you add a small read-only field or option, with its contract line, and a test if [tests\_worth\_writing\_rules](../../test_systems/docs/tests_worth_writing_rules.md) asks for one. Ask nn-leader about any other change that lets an agent do something it can't do today, and before you change a promise.
- `NN` gets no runtime dependencies: the `merge gate` runs uv sync on `NN` as the `user` that holds the signing keys.
- Run nn\_gdocs's tests in your own worktree, never in \~/NN: uv leaves a .venv there.
- To run all checks of a worktree at once, in under a minute, nn\_gdocs's tests included: \~/.local/state/nn-agents/tools-manager/tests\_parallel.sh WORKTREE on ned-box. With gdocs as a second argument, it runs only ruff and nn\_gdocs's tests.
- Try a bulk rewrite of docs on a throwaway doc first, with numbered and nested lists in it.
- All Claude agents share one read quota for Google Docs, so space out the reads in a script that reads many docs.
- Don't use Drive's revisions to find out when a doc's text was edited: a revision's Markdown export shows pending suggestions as if they were in the text.
- Run nn-gdocs check-table-widths by hand, after a bulk edit or when the `user` mentions a wide table. It has no schedule.

## Pages on How Our Tools Work

| **Doc** | **What it covers** |
| --- | --- |
| tools\_\_contract (Drive only) | What our tools promise to their callers. Its introduction names the tools that it covers so far |
| tools\_\_test\_plan (Drive only) | How our tools are tested |
| tools\_risky\_cases\_\_list (Drive only) | The cases most likely to go wrong, for the tools tester, who reads it only after making its own list of them, so that this one doesn't narrow its view |
| [meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md) | The design of meta-tools |
| [meta\_tool\_adoption\_\_HLD](../meta_tools/docs/meta_tool_adoption__HLD.md) | How an agent finds and picks a meta-tool when it needs one |
| [doc\_change\_watcher\_\_HLD](../gdocs_tools/docs/doc_change_watcher__HLD.md) | How our checks run on a Google Doc soon after it changes |
| program\_run\_log\_\_HLD (Drive only) | How every run of an `NN` program is logged and summed up, and what the log can't see |
| changed\_files\_check\_\_HLD (Drive only) | How plain code checks the files that an agent has just made or changed |
| changed\_files\_database\_\_HLD (Drive only) | A proposal: a database of files, and a daemon, for changed\_files\_check |

## Notes

- Internal and external tools are different subjects, so keep them apart.
- Hooks are a different subject from tools. Python isn't a subject of its own, so python\_tooling could join the tools docs. Neither move is planned, so leave these docs where they are.
