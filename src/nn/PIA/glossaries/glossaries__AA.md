Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · Exports To: src/nn/PIA/glossaries/glossaries\_\_AA.md · Owner: glossaries\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T04:49Z · #last\_fast\_review: pending · #last\_full\_review: pending

Builds: [NN\_glossary](./docs/NN_glossary.md) · [skills\_\_list](../../tools/skills__list.md) · [tools\_\_list](../../tools/tools__list.md)

Related: [naming\_\_AA](../naming/naming__AA.md) · [agents\_roster](../../agent_systems/named_agents/agents_roster.md)

---

## Single-Definition Rule

Define each defined NN term in exactly one glossary, and link if that definition is needed elsewhere, to minimize drift.

## Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external-term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| project-term | A term shared across systems | [NN\_glossary](./docs/NN_glossary.md), in the Common section |
| SDLC-term | A standard software-engineering term used with its standard meaning | Listed only when NN gives it a specific meaning, or other words for the same thing appear in NN |
| system-term | A term only one system's named agent needs | That system's section of [NN\_glossary](./docs/NN_glossary.md) |

## Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [NN\_glossary](./docs/NN_glossary.md) |
| file subtype (a \_\_suffix) | [NN\_glossary](./docs/NN_glossary.md) |
| named program (a tool, script, hook or CLI) | [tools\_\_list](../../tools/tools__list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [skills\_\_list](../../tools/skills__list.md) |
| term used in multiple systems | [NN\_glossary](./docs/NN_glossary.md) › In the section most relevant to that term. |

## How NN\_glossary Is Organized

- The Common section, for project-wide terms, comes first.
- Then one section per system, in alphabetical order. A system with no terms yet has no section.
- Inside a section, terms are in alphabetical order, ignoring #, $ and \_\_.
- [NN\_glossary](./docs/NN_glossary.md) links the companion lists, tools\_\_list and skills\_\_list, in its header.

## Writing an Entry

- Name the term by [naming\_\_AA](../naming/naming__AA.md), so it is unique for grep and clear to a fresh reader.
- If a term's complete definition or rule fits in under 250 words, it may sit in the glossary. Otherwise the entry gives a correct summary of under 60 words, and ends "See \<link\>" to the page that holds the full rule.
- List every way the term is written in its Term cell, separated by commas.
