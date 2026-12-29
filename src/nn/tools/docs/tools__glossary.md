Owner: glossaries_manager

Parent: [glossaries\_\_AA](../../pinfo/glossaries/glossaries__AA.md) · #live · #suggest

---

The terms that mainly the tools subsystem uses. Terms that several subsystems use, and every #tag, $state and \_\_subtype, are in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md). To look a word up in all glossaries: `uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_term_find TERM`

| **Term** | **Meaning** |
| --- | --- |
| `external_tool_wrapper` | An `NN_tool` that runs an outside program with our own settings and checks. |
| `meta_tool_node` | A step in a state machine that runs a `meta_tool`. |
| `NN_node` | One step in a state machine. It does one job and reports a state. |
| `NN_tool` | A program built to the rules in [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md), for agents or people to run. |
| `tool_message_to_agent` | Text a tool writes for an agent to act on, such as an error or a refusal. |
