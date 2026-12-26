Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/tools/tools\_\_AA.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:08Z · #last\_fast\_review: 2026-12-25T09:13Z · #last\_full\_review: 2026-12-26T04:41Z

---

The tools we build, the outside tools we use, and how to write one. A tool is a program that an agent, another program or a person runs. To find one, look in [tools\_\_list](./tools__list.md) first; it says how to run it.

In the table, [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) and [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) are about outside tools, and the other docs are about our own. Two docs are here although their subject isn't tools: [skills\_\_list](./skills__list.md), because a skill often tells an agent which tool to run, and the part of [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) on hooks.

| **Doc** | **What it covers** |
| --- | --- |
| [tools\_\_list](./tools__list.md) | The programs NN has or needs |
| tools\_\_contract (Drive only) | What our tools promise to their callers. So far it covers only nn-gdocs |
| tools\_\_test\_plan (Drive only) | How our tools are tested |
| tools\_risky\_cases\_\_list (Drive only) | The cases most likely to go wrong, for the tools tester, who reads it only after making its own list of them, so that this one doesn't narrow its view |
| [skills\_\_list](./skills__list.md) | The skills NN needs (a skill is instructions for an agent, not a program) |
| [tool\_and\_meta\_tool\_writing\_\_AA](./tool_and_meta_tool_writing__AA.md) | How to write a tool |
| [technique\_choice\_\_runbook](./docs/technique_choice__runbook.md) | How to choose the form of something you need to write: a tool, a meta-tool, a prompt, a skill, a runbook or a rule |
| [meta\_tools\_\_AA](./meta_tools/meta_tools__AA.md) | Commands that replace several tool calls, with or without an AI step |
| [meta\_tools\_\_HLD](./meta_tools/docs/meta_tools__HLD.md) | The design of meta-tools |
| [meta\_tool\_adoption\_\_HLD](./meta_tools/docs/meta_tool_adoption__HLD.md) | How an agent finds and picks a meta-tool when it needs one |
| [gdocs\_tools\_\_runbook](./gdocs_tools/docs/gdocs_tools__runbook.md) | How to edit our Google Docs |
| [gdocs\_content\_bridge\_\_HLD](./gdocs_tools/docs/gdocs_content_bridge__HLD.md) | Separating what a Google Doc says from how Google stores it |
| doc\_change\_watcher\_\_HLD (Drive only) | How our checks run on a Google Doc soon after it changes (design, not built) |
| [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) | uv, ruff, pytest and the hooks |
| [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) | How agents use a web browser |

## Notes

- The user: internal and external tools are quite different subjects, so keep them apart.
- The user: Python isn't a top-level subject; python\_tooling could merge into the tools docs. Hooks are a different subject from tools. (Neither is done or planned yet: don't merge or move these docs because of this note.)
