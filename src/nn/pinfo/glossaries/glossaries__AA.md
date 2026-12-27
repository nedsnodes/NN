Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · Exports To: src/nn/PIA/glossaries/glossaries\_\_AA.md · Owner: glossaries\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T21:50Z · #last\_fast\_review: 2026-12-26T04:44Z · #last\_full\_review: 2026-12-26T04:43Z

Builds: [NN\_glossary](./docs/NN_glossary.md) · [skills\_\_list](../../tools/skills__list.md) · [tools\_\_list](../../tools/tools__list.md)

Related: [naming\_\_AA](../naming__AA.md) · [agents\_roster](../../agent_systems/named_agents/agents_roster.md)

---

## Single-Definition Rule

Each NN term has one full definition, in its glossary entry or on another page that the entry summarizes and links to. Everywhere else, link to it instead of defining the term again. If a summary and the full definition disagree, the full definition wins: correct the summary.

## Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external\_term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| common\_term | A term shared across subsystems | [NN\_glossary](./docs/NN_glossary.md), in the Common section |
| SDLC\_term | A standard software-engineering term | Use one only when NN means exactly what it means; otherwise use plain English ([naming\_\_AA](../naming__AA.md), section 4). List it only when NN also uses other words for it: the entry goes under the standard term, with the other words in its Term cell |
| subsystem\_term | A term used in only one subsystem | That subsystem's section of [NN\_glossary](./docs/NN_glossary.md) |

## Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [NN\_glossary](./docs/NN_glossary.md): in the Common section if two or more subsystems use it, otherwise in its subsystem's section |
| file subtype (a \_\_suffix) | [NN\_glossary](./docs/NN_glossary.md): in the Common section if two or more subsystems use it, otherwise in its subsystem's section |
| named program (a tool, script, hook or CLI) | [tools\_\_list](../../tools/tools__list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [skills\_\_list](../../tools/skills__list.md) |
| any other term that NN defines and two or more subsystems use | [NN\_glossary](./docs/NN_glossary.md), in the Common section |
| any other term that NN defines | [NN\_glossary](./docs/NN_glossary.md), in its subsystem's section |

## How NN\_glossary Is Organized

- The Common section, for project-wide terms, comes first.
- Then one section per subsystem, in alphabetical order. A subsystem with no terms yet has no section.
- Entries already in [NN\_glossary](./docs/NN_glossary.md) stay in the section they are in, even when another subsystem starts using the term.
- Inside a section, terms are in alphabetical order, ignoring #, $ and \_\_. An entry with several spellings is placed by the first one in its Term cell.
- [NN\_glossary](./docs/NN_glossary.md) links the companion lists, [tools\_\_list](../../tools/tools__list.md) and [skills\_\_list](../../tools/skills__list.md), in its header.

## Writing an Entry

- [NN\_glossary](./docs/NN_glossary.md) is `#suggest`: any agent may add, change, rename or remove an entry with a Suggested Edit. The user accepts or rejects it. Only the header and `PAC` are edited directly, and a change to what a term means is `PAC` only if the user approved it.
- Name the term by [naming\_\_AA](../naming__AA.md), so it is unique for grep and clear to a fresh reader.
- If the full definition or rule is under 250 words, it may sit in the glossary. If it is kept on another page, whatever its length, the entry gives a correct summary of under 60 words and ends "See \<link\>".
- List every way the term is written in its Term cell, separated by commas.
- If you find two definitions of one term, keep the one in the place this page gives, and replace the other with a link.
- Agents add rows to [tools\_\_list](../../tools/tools__list.md) and [skills\_\_list](../../tools/skills__list.md) directly.
