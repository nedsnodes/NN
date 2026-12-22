Index: [NN\_home](./README.md) (this doc exports to docs/glossary\_\_hld.md) · Owner: documentation-manager · Status: #aspirational · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Builds: [NN\_glossary](./glossary.md) · [tags\_\_glossary](./tags__glossary.md) · [file\_subtypes\_\_glossary](./file-subtypes__glossary.md) · [skills\_\_list](./skills-list.md) · [tools\_\_list](./tools-list.md)

Related: [naming\_rules](./naming-rules.md) · [NN Agents Roster](./named-agents-roster.md) · [weak\_names\_\_list](./weak-names.md)

---

## Single-Definition Rule

Define each defined NN term in exactly one glossary, and link if that definition is needed elsewhere, to minimize drift.

## Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external-term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| project-term | A term shared across systems | [NN\_glossary](./glossary.md), in the NN section |
| SDLC-term | A standard software-engineering term used with its standard meaning | Listed only when NN gives it a specific meaning, or other words for the same thing appear in NN |
| system-term | A term only one system's named agent needs | That agent's section of [NN\_glossary](./glossary.md), or a separate system glossary once the section is split out |

## Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [tags\_\_glossary](./tags__glossary.md) |
| file subtype (a \_\_suffix) | [file\_subtypes\_\_glossary](./file-subtypes__glossary.md) |
| named program (a tool, script, hook or CLI) | [tools\_\_list](./tools-list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [skills\_\_list](./skills-list.md) |
| term used in multiple systems | [NN\_glossary](./glossary.md) › In the section most relevant to that term. |

## How NN\_glossary Is Organized

- One section for project-wide terms, owned by nn-leader, comes first.
- Then one section per named agent (from [NN Agents Roster](./named-agents-roster.md)) that owns terms, in alphabetical order by agent name. An agent with no terms yet has no section; add it when its first term arrives.
- Inside a section, rows are sorted alphabetically by term.
- [NN\_glossary](./glossary.md) lists every companion and system glossary with a link, each described simply as the list of phrases it contains.
- When one agent's section grows large enough that readers outside that system no longer need it, move it to its own "NN \<System\> Glossary" doc and list it with the companion glossaries.

## Writing an Entry

- Name the term by [naming\_rules](./naming-rules.md), so it is unique for grep and clear to a fresh reader.
- If a term's complete definition or rule fits in under 250 words, it may sit in the glossary. Otherwise the entry gives a correct summary of under 60 words, and ends "See \<link\>" to the page that holds the full rule.
- Alternate names go in parentheses after the term.
