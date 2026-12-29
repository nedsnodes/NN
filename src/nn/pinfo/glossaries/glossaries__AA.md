Owner: glossaries_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md)

Builds: [NN\_glossary](./docs/NN_glossary.md) · [agent\_systems\_\_glossary](../../agent_systems/docs/agent_systems__glossary.md) · [pinfo\_\_glossary](../docs/pinfo__glossary.md) · [tools\_\_glossary](../../tools/docs/tools__glossary.md) · [skills\_\_list](../../tools/skills__list.md) · [tools\_\_list](../../tools/tools__list.md)

Read to use: [naming\_\_AA](../naming__AA.md)

---

## Single-Definition Rule

Each NN term has one full definition, in its glossary entry or on another page that the entry summarizes and links to. Everywhere else, link to it instead of defining the term again. If a summary and the full definition disagree, the full definition wins: correct the summary.

## Kinds of Terms

| **Kind** | **Meaning** | **Where it is defined** |
| --- | --- | --- |
| external\_term | A term from an external system (Git, GitHub, Python, Google Docs), kept in its native spelling and meaning. Check our own terms against these so they don't conflict | Not defined by NN; link the external docs when helpful |
| common\_term | A term shared across subsystems | [NN\_glossary](./docs/NN_glossary.md), in the Project-wide section |
| SDLC\_term | A standard software-engineering term | Use one only when it is distinctive and NN means exactly what it means; otherwise use plain English ([naming\_\_AA](../naming__AA.md), section 4). Most need no entry, because people and AI models know them. If a reviewer says that readers may not know one, ask a fresh `mini_agent`, which gets nothing of `NN`, what it means. If the answer is close to what `NN` means, add no entry. If it isn't, use plain English instead. List a standard term only if NN also uses other words for it: the entry goes under the standard term, with the other words in its Term cell, and in the section that the next table gives for "any other term" |
| subsystem\_term | A term that mainly one subsystem uses | The subsystem's own glossary if it has one, otherwise its section of [NN\_glossary](./docs/NN_glossary.md) |

## Which Glossary a Term Goes In

| **If the term is a...** | **It goes in** |
| --- | --- |
| #tag or $state | [NN\_glossary](./docs/NN_glossary.md): in the Project-wide section if two or more subsystems use it, otherwise in its subsystem's section |
| file subtype (a \_\_suffix) | [NN\_glossary](./docs/NN_glossary.md): in the Project-wide section if two or more subsystems use it, otherwise in its subsystem's section |
| named program (a tool, script, hook or CLI) | [tools\_\_list](../../tools/tools__list.md); a named program is a tool, not a glossary term |
| skill (/\<skill-name\>) | [skills\_\_list](../../tools/skills__list.md) |
| any other term that `NN` defines and two or more subsystems use regularly | [NN\_glossary](./docs/NN_glossary.md), in the Project-wide section |
| any other term that mainly agent\_systems, the `Pinfo system` or tools uses, or a subsystem inside one of them | [agent\_systems\_\_glossary](../../agent_systems/docs/agent_systems__glossary.md), [pinfo\_\_glossary](../docs/pinfo__glossary.md) or [tools\_\_glossary](../../tools/docs/tools__glossary.md) |
| any other term that NN defines | [NN\_glossary](./docs/NN_glossary.md), in its subsystem's section |

## How the Glossaries Are Organized

- There are four glossaries: [NN\_glossary](./docs/NN_glossary.md), which every agent reads, and [agent\_systems\_\_glossary](../../agent_systems/docs/agent_systems__glossary.md), [pinfo\_\_glossary](../docs/pinfo__glossary.md) and [tools\_\_glossary](../../tools/docs/tools__glossary.md). When an agent starts, it also gets the glossary of its own subsystem, and a cold reader gets the one of the page's owner. glossaries\_list.json (src/nn/pinfo/glossaries) says which agents each one is for. All #tags, $states and \_\_subtypes stay in [NN\_glossary](./docs/NN_glossary.md).
- To look a term up in all of them: uv run --project \~/NN python -m nn.pinfo.glossaries.glossary\_term\_find TERM
- A subsystem gets a glossary of its own once it has five or more terms that other subsystems seldom use. Ask glossaries\_manager, who makes it. Its Parent is the subsystem's `__AA` page, which links back to it.
- In [NN\_glossary](./docs/NN_glossary.md), the Project-wide section, for project-wide terms, comes first.
- Then one section per subsystem, in alphabetical order, except that a subsystem inside another comes right after its parent, as prose\_review comes after the Pinfo system. A parent and the subsystems inside it count as one subsystem when you choose a section: a term that only they share goes in the parent's section, not in Project-wide. A subsystem with no terms yet has no section.
- When a second subsystem starts to use a term from another subsystem's section or glossary regularly, in its own docs, prompts or code and not only when it mentions the other subsystem, check whether both mean the same by it. If they do, move the entry, with its words unchanged, to the Project-wide section of [NN\_glossary](./docs/NN_glossary.md), or to the parent's section or glossary if only a parent and the subsystems inside it use the term. This is `PAC`, as a `cosmetic_change`. If they don't, suggest a new name for one of the two or both, so that nobody takes one for the other. No program notices such a term, so whoever notices it does this. It matters because [NN\_glossary](./docs/NN_glossary.md) tells each agent to read only Project-wide and its own section, and an agent isn't given the glossaries of other subsystems.
- Inside a section, or a glossary without sections, terms are in alphabetical order, ignoring #, $ and \_\_. An entry with several spellings is placed by the first one in its Term cell.
- [NN\_glossary](./docs/NN_glossary.md) links the companion lists, [tools\_\_list](../../tools/tools__list.md) and [skills\_\_list](../../tools/skills__list.md), in its header.

## Writing an Entry

- Any agent may add, change, rename or remove an entry. If the glossary's header has `#suggest`, make a Suggested Edit, which the `user` accepts or rejects: only the header and `PAC` are then edited directly, and a change to what a term means is `PAC` only if the `user` approved it. Without that tag, edit the entry directly.
- Name the term by [naming\_\_AA](../naming__AA.md), so it is unique for grep and clear to a fresh reader. Before you add it, run glossary\_term\_find with the name, and again with a few words that its definition would use: it searches the names and the meanings in all glossaries. Look for entries that mean nearly the same or are spelled much like it. If one already means what you need, use that term, and add no new one. If one comes close but doesn't cover your case, suggest a wider meaning for it, unless you really need two terms. If a reader could take one for the other, choose another name.
- Write and test the definition as "What Makes a Definition Good" says.
- Then compare the new or changed entry with all others: uv run --project \~/NN python -m nn.pinfo.glossaries.glossary\_conflict\_check --term TERM. It lists the entries that conflict with it or are easily confused with it. For each one, read both entries, and if the finding is right, drop the new entry if the other one already means the same, or else change its name or wording until the two can't be taken for each other. If it finds nothing, go on, but keep what your own search found: it misses about a third of the conflicts.
- If the full definition or rule is under 250 words, it may sit in the glossary. A longer one goes on the page that [pinfo\_\_runbook](../docs/pinfo__runbook.md) gives for it. If it is kept on another page, whatever its length, the entry gives a correct summary of under 60 words and ends "See \<link\>".
- List every way the term is written in its Term cell, separated by commas. If an entry tells agents not to use a word, it gives the word to use instead.
- If you find two full definitions of one term that mean the same, keep the one in the place this page gives, and replace the other with a link. If neither is in that place, move the better one there, and replace both with links. If they differ in meaning, first check whether they describe two different things, which need two names ([naming\_\_AA](../naming__AA.md), section 2). If they describe one thing, suggest the one that `NN` follows in practice.
- Agents add, change and remove rows directly in [tools\_\_list](../../tools/tools__list.md) and [skills\_\_list](../../tools/skills__list.md).

## What Makes a Definition Good

A definition is good if an agent that reads it can tell what the term covers and what it doesn't.

- Write it plainly and directly. Say what the thing is or does, with plain verbs instead of labels. For example, the entry for an `__HLD` page says "Read it to change the subsystem". It doesn't call the page a "maker document", which would leave readers wondering who the makers are.
- Choose words that can't be taken two ways. For example, we call a problem that has never happened and that nothing predicts "speculative", not "hypothetical", because a hypothetical problem may also be a likely one. Use a standard software term only if it is distinctive and means exactly what you mean ([naming\_\_AA](../naming__AA.md), section 4).
- If the term covers a few cases, up to about seven, name them all instead of leaving them to the reader's imagination. Where you can, list them with `one_of`, `any_of` or `ordered_one_of`, which [NN\_glossary](./docs/NN_glossary.md) defines.
- A list is complete unless the definition says that it isn't, as in the `NN_state` entry: "A step may add its own." So don't end a list with "etc." or "and so on". "Such as" introduces examples, never the whole list.
- If readers could easily take the term for something else, say what it isn't, as in the `user_task` entry: "Not one of Claude Code's own tasks."
- Every `one_of` and `ordered_one_of` gives its default or says "No default". Give a default only where forgetting to choose does no harm. For example, a doc without a `doc_readiness` tag counts as #not\_user\_approved, so nobody takes it for a doc that the user has approved. Where a forgotten choice would be a mistake that we want to notice, write "No default".

Test each new definition, and each one whose meaning you change, before you suggest it:

1. Write two to five wordings that really differ, among them a shorter and a longer one. If somebody has criticized the definition, at least one must meet the criticism.
2. Write five or six examples with their right answers, some of them near misses, in a JSON file.

3\. Put all the wordings in the JSON field "wordings" of that file, and run uv run --project \~/NN python -m nn.pinfo.prose\_review.glossary\_definition\_check --cases CASES.json on ned-box. Its --help shows the form of the file. To test a single wording, use the field "definition" instead. With neither field, the tool tests the wording that [NN\_glossary](./docs/NN_glossary.md) has now. Each wording gets three fresh readers, one model each from Claude, OpenAI and Google, so you needn't ask any model by hand.

4\. For each wording, read which examples a reader got wrong or called unclear, how each reader explains the entry, which words can be taken in two ways, and which entries it could be confused with. The tool doesn't judge the explanations: you do.

5\. When a reader gets an example wrong or calls it unclear, first check your own answer. Drop the example if yours was wrong, or if agents won't really meet such a case. Otherwise the wording fails if two or three readers got that example wrong. If only one did, test that wording once more: it fails if the reader from the same company gets the same example wrong again. A wording also fails if a reader explains it back wrongly, or names a second meaning that would lead an agent to do the wrong thing.

6\. Suggest the wording that passes. If several do, take the shortest that says all you mean. If none does, write new ones that rule out the misreadings, and test again. If the third round fails too, the term probably stands for two things, or has a bad name: ask pinfo\_manager.

## Deferred

- A check of how other subsystems' docs and code use a term, which would notice when a second subsystem starts to use it, or uses it in another sense. Until there is one, whoever notices such a term acts (see "How the Glossaries Are Organized"). It would take about $15 to build and $2 for each run, both estimates.
