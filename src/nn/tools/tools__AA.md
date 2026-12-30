Owner: tools_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to change: [tools\_\_HLD](./docs/tools__HLD.md) · [tools\_manager\_\_runbook](./docs/tools_manager__runbook.md) · [changed\_files\_check\_\_HLD](./changed_files_check/docs/changed_files_check__HLD.md) · program\_run\_log\_\_HLD (Drive only) · [doc\_change\_watcher\_\_HLD](./gdocs_tools/docs/doc_change_watcher__HLD.md)

---

The tools we build, the outside tools we use, and how to write one. A tool is a program that an agent, another program or a person runs. To find one, look in [tools\_\_list](./tools__list.md) first; it says how to run it. The terms of this subsystem are in [tools\_\_glossary](./docs/tools__glossary.md).

In the table, [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) and [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) are about outside tools. Two things in the table aren't about tools: [skills\_\_list](./skills__list.md), which is there because a skill often tells an agent which tool to run, and the part of [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) on hooks. The rest is about our own tools. If a tool fails, [operations\_\_AA](../operations/operations__AA.md) says whom to tell.

| **Doc** | **What it covers** |
| --- | --- |
| [tools\_\_list](./tools__list.md) | The programs NN has or needs |
| [skills\_\_list](./skills__list.md) | The skills NN needs (a skill is instructions for an agent, not a program) |
| [tool\_and\_meta\_tool\_writing\_\_AA](./tool_and_meta_tool_writing__AA.md) | How to write a tool |
| [technique\_choice\_\_runbook](./docs/technique_choice__runbook.md) | How to choose the form of something you need to write: a tool, a meta-tool, a prompt, a skill, a runbook or a rule |
| [meta\_tools\_\_AA](./meta_tools/meta_tools__AA.md) | Commands that replace several tool calls, with or without an AI step |
| [gdocs\_tools\_\_runbook](./gdocs_tools/docs/gdocs_tools__runbook.md) | How to edit our Google Docs |
| [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) | uv, ruff, pytest and the hooks |
| [browser\_use\_\_runbook](./browser_use/docs/browser_use__runbook.md) | How agents use a web browser |

If you change our own tools, or review or test their code, start at [tools\_\_HLD](./docs/tools__HLD.md): it has the rules for that, and a table of the pages on how our tools work.
