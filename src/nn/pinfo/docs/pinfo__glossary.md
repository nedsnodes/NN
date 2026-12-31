Owner: glossaries_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md) · #live

---

The terms that mainly the `Pinfo system`, with prose\_review, uses. Terms that several subsystems use, and every #tag, $state and \_\_subtype, are in [NN\_glossary](../glossaries/docs/NN_glossary.md). To look a word up in all glossaries: `uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_term_find TERM`

| **Term** | **Meaning** |
| --- | --- |
| `cold_read_cell` | One reviewer in a cold read: one mini-agent with one prompt. Most look for one kind of problem. One with a general\_prompt looks for anything that is wrong. |
| `cold_read_record` | The folder that keeps the reports from one cold read. |
| `cold_read_target` | The text being cold-read. |
| `reader_context` | How much the reader already knows about `NN`, from most to least. Writers and reviewers both work from it. `ordered_one_of`: `#normal_context`, `#minimal_context`, `#zero_context`. Default: `#normal_context`. |
| `text_kind` | What kind of text this is. `one_of`: prose (for people and models to understand), code (to run), data (to parse). No default. |
