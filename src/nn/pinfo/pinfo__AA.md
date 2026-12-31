Owner: pinfo_manager

Parent: [NN\_\_AA](../../../NN__AA.md) · `#live`

Read to change: [pinfo\_\_HLD](./docs/pinfo__HLD.md) · pinfo\_\_contract (Drive only) · session\_end\_page\_corrections\_\_HLD (Drive only) · user\_dialog\_idea\_check\_\_HLD (Drive only) · user\_decision\_ask\_\_HLD (Drive only) · pull\_request\_pages\_find\_\_HLD (Drive only) · pinfo\_risky\_cases\_\_list (Drive only)

The Pinfo system: what it is, what it’s for and why

Terms are defined in [NN\_glossary](./glossaries/docs/NN_glossary.md) and [pinfo\_\_glossary](./docs/pinfo__glossary.md).

Looking for something? Use the ask-docs skill. Writing or moving a doc? [pinfo\_\_runbook](./docs/pinfo__runbook.md) says where it goes.

## Introduction

The `Pinfo system` (pinfo\_system) is NedsNodes’ (NN’s) system to handle and manage its prose information (`Pinfo`): how it organizes, writes, reviews, tests and maintains the docs, prompts, instructions and handoffs we read and write, so that they’re nearly impossible to misunderstand.

The word ‘check’ shows the potential for misunderstanding. The meaning of words changes depending on their context. For check, is the context gut, chess, poker, hockey, patterns, ui, tests, version control, bags, facts, rain, coats, restaurant, or payment?

Tell an AI agent: **"Check the backup before you delete the file."** Check that it’s complete, or it’s current, or matches the files perfectly? If you give agents an ambiguous request they do unpredictable things. If you give them a Pinfo vetted prompt, instruction or document, they are far more likely to do the thing the writer intended them to do. Pinfo prose must be:

1. Tested and iterated until it’s *almost never misunderstood.*
2. Either preserved and maintained if it’s info the project needs going forward (aka project context), or quickly forgotten if it’s only needed temporarily, for a single turn, task or session (aka session context).
3. Given to the agent at the moment they need it, just before the action that needs the `Pinfo`, or just after it, while they can still fix it. We use four techniques to do this.
   1. We create defined sequential or state machine-like steps so we know exactly what the next step will be.
   2. We use block\_and\_retry to insert the needed information just before it’s needed: code stops the action and shows the agent the rule, and the agent tries again. But many actions can not be reliably predicted, so this is an efficient but weak solution.
   3. We use undo\_and\_fix to insert the information as soon as we see a file has changed. If the change did not follow the rules, we undo it, insert the instructions and let the agent try again, fixing the mistake. Fast detection ensures that the agent that just made the change still has all its relevant context to now make the fix. Unlike prediction techniques, detection is simple and reliable.
   4. We use [AGENTS](../../../AGENTS.md) or skills. These are simple, but limited and unreliable.

**All systems are built out of 3 components, prose, code and data.** Code and data hold the details, exactly. Our Pinfo covers what code and data can’t: how to design, write, review, test, benchmark and maintain code, databases, prose, internal tools and the project as a whole. We also document how to work with external systems, such as Claude, codex, antigravity, google docs, git and GitHub, and with our development environment and team. We don’t document what our code does, because agents can read the code. We do document designs and contracts so we can test if the design criteria were met, and to ensure the high level design meets the needs and goals of the project.

Prose explains what your team needs to know or do, their context or big picture, goals, priorities, rules, approaches, judgments, limitations. But while prose can explain anything, it can’t cover everything. To be readable it has to fit into a human’s or agent’s current focus, a fraction of their maximum context. A computer can run a million lines of code, or work with terabytes of data, but a human or agent only has so much attention, and every word, sentence or paragraph (that isn’t immediately relevant) is a distraction, an efficiency and quality reducer.

**In prose, which document, section, paragraph, line, or phrase it’s written in matters.** A correctly written code module doesn’t care which module comes before it or after it. But no sentence is independent of the context around it. It takes its meaning from the paragraphs around it. Put it in a new place, and it might mean something unexpected. The closest analog to a code module is a whole document. Documents are read as standalone ‘modules’.

Each prose statement is compared with the project’s canonical term glossary (`#aspirational`). The doc has parent and children docs, like well organized code and directories. The main points come first and get the most room. Agents who have never seen a doc test whether it can be misread and independent reviewers judge whether it follows the methods of our Pinfo system. Whenever something changes, such as new facts from research or testing, a new or solved problem, a new discussion or a changed design, we decide whether the doc must change too.

**Actionable prose can be tested.** Do the agents who read our prose do what they are supposed to do? But since this is a neglected area of AI development our first step is to build or integrate benchmarks that help us AB test changes to NN.

## Principles for Good Prose

Prose is anything in a project that is written in natural language, plain or technical. Context is everything a reader brings to the next prose prompt or text they read. Context + prose determines what each sentence means to them. But more context is not always better. Agents have limited amounts of attention. The more complex their context, the more their attention is divided, so too much prose is almost as bad as too little.

Good prose is unambiguous and crisp; clear, specific, and direct. When a statement is too broad, make it more specific. Don’t soften, soft prose is neither clear nor direct. But keep every real exception and limit. Avoid ambiguous words.

**The basic unit of prose is the doc.** The doc (or web page) is to prose what a function is to code. The context for any prose is the entire document or discussion it is part of. Move a line of code from one function to another, or a prose statement from one location to another, and the meaning changes. Sentences, paragraphs and sections lean on their neighbors and overlap, so they can't be separated cleanly. Docs stand alone, or can link to other docs they depend on.

1. **Our documents don’t document code.** They say what code and data can’t. If agents want to know what’s in the code, they read it. Code describes code better than any document. However, we do document designs, the prose precursor to code and data systems. Exception: our internal tools have man pages, --help text, and errors and warnings written to tell agents how to use them.
2. **Minimize the number of words (and documents) that must be read to build the necessary context for the job at hand.** Keep documents clear and focused, and push off details to child documents. This enables work to be done with just the needed context, which is important because an agent with less to read, that is a smaller context, stays more focused, and does its job better and faster.
3. **The right context.** Facts are rarely meaningful by themselves: a rule may need its reason, its exceptions and its limitations, in short, its context. So statements that depend on each other are kept together, like the lines of a function. A sentence takes its meaning from its paragraph, and the paragraph from its doc, so choosing where prose should go is choosing a context. Between docs, a link signals what else should be read, and as agents have learned for code, sharing a directory, or part of a file name, can help too.
4. **Canonical statements.** Each statement has one canonical place. Repeat it elsewhere only when necessary, say when an agent would otherwise have to read a whole doc to learn one sentence. A copy cites the canonical place, in a link or a footnote or (perhaps better) a purpose built citation system, so that the two are easy to keep in sync. NN’s [citations\_\_best\_practices](./docs_system/docs/citations__best_practices.md) are `#aspirational`.
5. **Accurate at the moment it’s read.** The world, company, project, team and system change, so the text is synchronized, in real time, as changes are detected, or at least in regular maintenance cycles.
6. **Unlike code on main, or being prepared for main, not all prose is ‘live’.** Some documents are live and working, like [AGENTS](../../../AGENTS.md) or skills. But prose is key to planning, so many documents or sections are `#aspirational`, or `#placeholder`. Or `#reviewed` or `#archived`. Or just `#raw_notes`. The status and review status of prose is critical metadata, and needs careful treatment, and systems to keep it up to date.

**Use the best form: prose, code or data.** Each does things the others do badly or not at all. Ideally, exact behavior is in code and facts are in data. Prose holds what fits in neither, and much of that is processes, references, plans and meta, rather than facts. Prose is the broadest, most strategic and hardest to write clearly. These three work together, and one can often be used to check another.

## What belongs in Pinfo

`Pinfo` contains both `NN`'s prose, and the prose that enables `NN` to write, review, test, organize and maintain that prose.

- Prose stays in `Pinfo` only if it will be needed in the future to use, run, advise or change the system. Use temp for what is needed only until a turn or task is finished, then remove it. [directory\_structure\_\_AA](./directory_structure/directory_structure__AA.md) says where temp is.
- Look forward, not back. Leave out how something came to be and who decided it. If a test or some research taught us something, write only what we learned. Give a reason only if a reader would apply the rule wrongly without it.

## Prose gives Code context

Suppose a program deletes customers' files after 365 days, and someone suggests 30 to save space. Is that safe? Perhaps a contract requires 365. So NN's prose isn't documentation in the old sense, which mostly described code. Agents can read code. They need what it can't say.

**Key SDLC components have useful counterparts for prose**

| **Component** | **For code** | **For prose, in NN** |
| --- | --- | --- |
| **Structure** | Modules, with walls between them | Every subsystem's page has the same sections, and statements that depend on each other are kept together |
| **Definitions** | Types and declarations | [NN\_glossary](./glossaries/docs/NN_glossary.md). Each term has one meaning across NN |
| **Formalization** | A language with exact rules | Predefined kinds of docs, sections, metadata and various tags to indicate state or status. Agents get guidance for the kind of prose they are writing. |
| **Testing** | Tests | Cold reads test whether documents are clear to agents who have never seen them. All docs need to be cold-read, except those that [prose\_review\_\_AA](./prose_review/prose_review__AA.md) exempts. Some skills or actionable statements can also be tested under a variety of conditions or contexts. |
| **Review** | Compilers, linters and reviewers | Prose\_reviewers: agents or programs, each looking for one kind of problem. A judge who weighs what they find is `#aspirational` |
| **Maintenance** | Bug fixes and refactoring | When a long session ends, a copy of the agent proposes corrections. After the `user` talks with an agent, a program looks for ideas that no page holds. Changed pages are cold-read again. Each day, an agent finds what made the hardest tasks hard. The causes that come up most often are removed by changing a page, tool or test, and we count whether they come up less (`#aspirational`). |
| **Benchmarks** | Tests that provide measurements that can be compared | Fresh agents do the same jobs with the old and the new text, and we compare results that can be counted. So far we do this for single texts; benchmarks that AB test changes to `NN` as a whole are `#aspirational` |

## Child Pages

Open only the page that your job needs.

- [pinfo\_\_runbook](./docs/pinfo__runbook.md): which sections a subsystem's doc has, how to find something, where to put it, and when to split a long page
- [docs\_system\_\_AA](./docs_system/docs_system__AA.md): how docs are written, given a header and a status, and exported to Git
- [naming\_\_AA](./naming__AA.md): how to name anything, including tags
- [glossaries\_\_AA](./glossaries/glossaries__AA.md): how terms are defined and kept consistent
- [directory\_structure\_\_AA](./directory_structure/directory_structure__AA.md): the directory tree that Google Drive and the repo share
- [prose\_review\_\_AA](./prose_review/prose_review__AA.md): cold reads and other reviews of prose
- [pinfo\_\_glossary](./docs/pinfo__glossary.md): the terms of this subsystem
