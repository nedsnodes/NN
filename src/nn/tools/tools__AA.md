Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/tools/tools\_\_AA.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T08:34Z · #last\_fast\_review: 2026-12-26T16:53Z · #last\_full\_review: 2026-12-26T04:41Z

---

The tools we build, the outside tools we use, and how to write one. A tool is a program that an agent, another program or a person runs. To find one, look in [tools\_\_list](./tools__list.md) first; it says how to run it.

In the table, [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) and [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) are about outside tools, and the other docs are about our own, with two exceptions, whose subject isn't tools: [skills\_\_list](./skills__list.md), because a skill often tells an agent which tool to run, and the part of [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) on hooks.

| **Doc** | **What it covers** |
| --- | --- |
| [tools\_\_list](./tools__list.md) | The programs NN has or needs |
| tools\_\_contract (Drive only) | What our tools promise to their callers. Its introduction names the tools that it covers so far |
| tools\_\_test\_plan (Drive only) | How our tools are tested |
| tools\_risky\_cases\_\_list (Drive only) | The cases most likely to go wrong, for the tools tester, who reads it only after making its own list of them, so that this one doesn't narrow its view |
| [skills\_\_list](./skills__list.md) | The skills NN needs (a skill is instructions for an agent, not a program) |
| [tool\_and\_meta\_tool\_writing\_\_AA](./tool_and_meta_tool_writing__AA.md) | How to write a tool |
| [technique\_choice\_\_runbook](./docs/technique_choice__runbook.md) | How to choose the form of something you need to write: a tool, a meta-tool, a prompt, a skill, a runbook or a rule |
| [meta\_tools\_\_AA](./meta_tools/meta_tools__AA.md) | Commands that replace several tool calls, with or without an AI step |
| [meta\_tools\_\_HLD](./meta_tools/docs/meta_tools__HLD.md) | The design of meta-tools |
| [meta\_tool\_adoption\_\_HLD](./meta_tools/docs/meta_tool_adoption__HLD.md) | How an agent finds and picks a meta-tool when it needs one |
| [gdocs\_tools\_\_runbook](./gdocs_tools/docs/gdocs_tools__runbook.md) | How to edit our Google Docs |
| [doc\_change\_watcher\_\_HLD](./gdocs_tools/docs/doc_change_watcher__HLD.md) | How our checks run on a Google Doc soon after it changes |
| program\_run\_log\_\_HLD (Drive only) | How every run of an NN program is logged and summed up, and what the log can't see |
| changed\_files\_check\_\_HLD (Drive only) | How plain code checks the files that an agent has just made or changed |
| changed\_files\_database\_\_HLD (Drive only) | A proposal: a database of files, and a daemon, for changed\_files\_check |
| [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) | uv, ruff, pytest and the hooks |
| [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) | How agents use a web browser |

## Notes

- The user: internal and external tools are quite different subjects, so keep them apart.
- The user: Python isn't a top-level subject; python\_tooling could merge into the tools docs. Hooks are a different subject from tools. (Neither the merge nor a move of the hooks is done or planned yet, so leave these docs where they are.)

## Working on our tools

For whoever changes them, usually tools\_manager.

- Go ahead without asking in two cases: the code breaks a promise in tools\_\_contract (Drive only) and the fix makes a write safer; or you add a small read-only field or option, with its contract line and test. Ask nn-leader about any other change that lets an agent do something it can't do today, and before you change a promise.
- NN gets no runtime dependencies: the merge gate runs uv sync on NN as the user that holds the signing keys.
- Run nn\_gdocs's tests in your own worktree, never in \~/NN: uv leaves a .venv there.
- To run all checks of a worktree at once, in under a minute, nn\_gdocs's tests included: \~/.local/state/nn-agents/tools-manager/tests\_parallel.sh WORKTREE on ned-box. With gdocs as a second argument, it runs only ruff and nn\_gdocs's tests.
- Try a bulk rewrite of docs on a throwaway doc first, with numbered and nested lists in it.
- All Claude agents share one read quota for Google Docs, so space out the reads in a script that reads many docs.
- Don't use Drive's revisions to find out when a doc's text was edited: a revision's Markdown export shows pending suggestions as if they were in the text.
- Run nn-gdocs check-table-widths by hand, after a bulk edit or when the user mentions a wide table. It has no schedule.
