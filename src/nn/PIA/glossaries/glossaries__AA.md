Index: [NN\_\_AA](../../../../docs/README.md) (this doc exports to docs/glossary\_\_hld.md) · Owner: documentation-manager · Status: #raw · #edit · #last-edit: 2026-12-22 · #last-fast-review: pending · #last-full-review: pending

Builds: [NN\_glossary](./docs/NN_glossary.md) · [skills\_\_list](../../../../docs/skills-list.md) · [tools\_\_list](../../../../docs/tools-list.md)

Related: [naming\_rules](../../../../docs/naming-rules.md) · [NN Agents Roster](../../../../docs/named-agents-roster.md)

---

## Single-Definition Rule

Define each defined NN term in exactly one glossary, and link if that definition is needed elsewhere, to minimize drift.

## Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external-term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| project-term | A term shared across systems | [NN\_glossary](./docs/NN_glossary.md), in the Shared section |
| SDLC-term | A standard software-engineering term used with its standard meaning | Listed only when NN gives it a specific meaning, or other words for the same thing appear in NN |
| system-term | A term only one system's named agent needs | That system's section of [NN\_glossary](./docs/NN_glossary.md), or a separate system glossary once the section is split out |

## Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [NN\_glossary](./docs/NN_glossary.md) |
| file subtype (a \_\_suffix) | [NN\_glossary](./docs/NN_glossary.md) |
| named program (a tool, script, hook or CLI) | [tools\_\_list](../../../../docs/tools-list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [skills\_\_list](../../../../docs/skills-list.md) |
| term used in multiple systems | [NN\_glossary](./docs/NN_glossary.md) › In the section most relevant to that term. |

## How NN\_glossary Is Organized

- The Shared section, for project-wide terms, comes first.
- Then one section per system, in alphabetical order. A system with no terms yet has no section.
- Inside a section, related terms sit together.
- [NN\_glossary](./docs/NN_glossary.md) links the companion lists, tools\_\_list and skills\_\_list, in its header.
- When one agent's section grows large enough that readers outside that system no longer need it, move it to its own "NN \<System\> Glossary" doc and list it with the companion glossaries.

## Writing an Entry

- Name the term by [naming\_rules](../../../../docs/naming-rules.md), so it is unique for grep and clear to a fresh reader.
- If a term's complete definition or rule fits in under 250 words, it may sit in the glossary. Otherwise the entry gives a correct summary of under 60 words, and ends "See \<link\>" to the page that holds the full rule.
- List every way the term is written in its Term cell, separated by commas.
