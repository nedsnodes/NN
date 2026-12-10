Index: [NN Home](./README.md) (this doc exports to docs/glossary\_\_hld.md) · Owner: documentation-manager · Status: #placeholder · #edit · #last-edit: 2026-12-09 · #last-fast-review: pending · #last-full-review: pending

Builds: [NN Glossary](./glossary.md) · [NN Tags\_\_glossary](./tags__glossary.md) · [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) · [NN Skills List](./skills-list.md) · [NN Tools List](./tools-list.md)

Related: [NN Naming Rules](./naming-rules.md) · [NN Agents Roster](./named-agents-roster.md) · [NN Weak Names](./weak-names.md)

---

## 1. Purpose

This is the high-level design (HLD) for NN's glossaries: why we keep them, which glossary each term belongs in, how a glossary is organized, and how to write an entry. The glossaries it builds are linked above. Each of those links back here.

## 2. Single-Definition Rule

Define each shared NN term once, in exactly one glossary, and link to that definition everywhere else. Two definitions in two places will drift apart, and then readers and agents cannot tell which is right.

## 3. Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external-term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| project-term | A term shared across systems | [NN Glossary](./glossary.md), in the NN section |
| SDLC-term | A standard software-engineering term used with its standard meaning | Listed only when NN gives it a specific meaning, or other words for the same thing appear in NN |
| system-term | A term only one system's named agent needs | That agent's section of [NN Glossary](./glossary.md), or a separate system glossary once the section is split out |

## 4. Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [NN Tags\_\_glossary](./tags__glossary.md) |
| file subtype (a \_\_suffix) | [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) |
| named program (a tool, script, hook or CLI) | [NN Tools List](./tools-list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [NN Skills List](./skills-list.md) |
| term used across systems | [NN Glossary](./glossary.md) › NN (nn-leader) section |
| term only one named agent's system needs | [NN Glossary](./glossary.md) › that named agent's section |

When it is unclear which system a term belongs to, propose one and say why. Put a term in a specific system's section only if only that system's expert needs to know it; otherwise it is a project-term.

## 5. How NN Glossary Is Organized

- One section for project-wide terms, owned by nn-leader, comes first.
- Then one section per named agent (from [NN Agents Roster](./named-agents-roster.md)) that owns terms, in alphabetical order by agent name. An agent with no terms yet has no section; add it when its first term arrives.
- Inside a section, rows are sorted alphabetically by term.
- [NN Glossary](./glossary.md) lists every companion and system glossary with a link, each described simply as the list of phrases it contains.
- When one agent's section grows large enough that readers outside that system no longer need it, move it to its own "NN \<System\> Glossary" doc and list it with the companion glossaries.

## 6. Writing an Entry

- Name the term by [NN Naming Rules](./naming-rules.md), so it is unique for grep and clear to a fresh reader. Put a weak or conflicting name on [NN Weak Names](./weak-names.md).
- 30/60 rule (user, 2026-12-09): if a term's complete definition or rule fits in under 60 words, it may sit in the glossary. Otherwise the entry gives a correct summary of under 30 words, not an oversimplified one, and ends "See \<link\>" to the page that holds the full rule. Build on other defined terms where that helps, but never define two terms in terms of each other. A glossary defines terms; rules longer than that belong in an HLD or runbook.
- When no page holds a term's full rule yet, write that page (or a section of an HLD) first; never cut the only copy down to a summary. Examples of such pages: [NN Root Cause](./root-cause.md), [NN Enforcement Ladder](./enforcement-ladder.md), [NN Citations](./citations.md), NN Agent Instructions.
- Alternate names go in parentheses after the term, and appear nowhere else.

## Gotchas

- Notes to the agents cleaning up a glossary are not glossary text. Put them in a comment, not in the doc body.
- Copy from the obsolete v1 nedsnodes glossary only after checking that the term still applies in NN 2.0.
