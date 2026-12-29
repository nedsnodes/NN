Owner: glossaries_manager

Parent: [glossaries\_\_AA](../../pinfo/glossaries/glossaries__AA.md) · #live

---

The terms that mainly the agent\_systems subsystem uses. Terms that several subsystems use, and every #tag, $state and \_\_subtype, are in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md). To look a word up in all glossaries: `uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_term_find TERM`

| **Term** | **Meaning** |
| --- | --- |
| `agent_binary` | The program an agent runs in: claude, codex or agy. |
| `agent_session` | One running conversation of an agent, from launch until it exits, hands off or crashes. Compaction doesn't end it. |
| `initial_agent_instructions` | The instructions an agent is started with, such as its `__instructions` file and its start prompt. |
| `NN_reincarnate` | Replace a named agent with a fresh one: the old one writes a handoff, stops, and the new one starts from it. |
| `one_off_prompt` | A prompt used once. |
| `session_dialog` | The conversation of one session, word for word: what the `user`, other agents and the agent itself said, without tool calls and their results. When a new session follows an old one, code writes the part of the old one's dialog that the `user` took part in to a file for the new session to read. |
| `task_brief` | The part of an agent's instructions that describes this one job. It comes last. |
| `warm_start` | Start an agent from a copy of a saved session that has already read everything the job needs. When any file it read changes, rebuild the saved session. |
