Owner: pinfo_manager

Parent: [NN\_\_AA](../../../NN__AA.md) · `#aspirational`

The Pinfo system: what it is, what it’s for and why

Terms are defined in [NN\_glossary](./glossaries/docs/NN_glossary.md).

## Introduction

**Check?** It's how you pay, and it's the bill. It's a threat in chess, a pass in poker and a hit in hockey. It's a square on a tablecloth and a mark in a box. You check your bag by handing it over, check your temper by holding it back, and check your facts by looking them up. You check in to a hotel, check out a book, check out a stranger, and if the story checks out, it's true. Rain checks, coat checks, background checks, checks and balances.

In software it gets worse. There are type checks, spell checks, health checks and checkboxes. You check in code to save it and check out code to get it. An unchecked box is empty, an unchecked error is ignored, and unchecked growth is out of control.

Now tell an AI agent: **"Check the backup before you delete the old files."** Check that it exists? That it's current? That it opens? Or that the old files are backed up, but not where you’d think to look? In our small test, we gave several agents only that sentence and compared their plans in pairs: 94% of the pairs differed. When we spelled out what to do, all the plans matched. *Agents can guess what you want to do, but if you know, tell them!*

**Prose, code and data are the three foundations of all systems.** Code and data hold the details, exactly. Prose says what the code or data can’t: What else you need to know or do first or afterwards, the context or big picture, what it’s for, goals, limitations, what’s ready for production, or just testing, or still needs work, missing or undecided. But while prose can explain anything, it can’t cover everything. To be readable it has to fit into a human’s or agent’s current focus, a fraction of their maximum context. A computer can run a million lines of code, or work with terabytes of data, but a human or agent only has so much attention, and every word, sentence or paragraph (that isn’t immediately relevant) is a distraction, an efficiency and quality reducer.

**In prose, which document, section, paragraph, line, or phrase it’s written in matters.** A correctly written code module doesn’t care which module comes before it or after it. But no sentence is independent of the context around it. It takes its meaning from the paragraphs around it. Put it in a new place, and it might mean something unexpected. The closest analog to a code module is a whole document. Documents are read as standalone ‘modules’.

The Pinfo system (pinfo\_system) is NedsNodes’ (NN’s) method for organizing, writing, testing, reviewing and maintaining Pinfo (NN\_pinfo), short for prose information: the docs, prompts, instructions and handoffs we write. The SDLC term, information architecture (IA), often blurs the information with the method. We use Pinfo for the information and Pinfo system for the method.

Our Pinfo covers what code and data can’t: how to design, write, review, test, benchmark and maintain code, databases, prose, internal tools and the project as a whole. We also document how to work with external systems, such as Claude, codex, antigravity, git and GitHub, and with our development environment and team. We don’t document what our code does, because agents can read the code. We do document designs so we can test if the design criteria were met, and to ensure the high level design meets the needs and goals of the project.

Each prose statement is checked to match the project’s canonical term glossary. Each statement also has one canonical document, and any copy of it elsewhere cites that document. The doc has parent and children docs, like well organized code and directories. The main points come first and get the most room. Agents who have never seen a doc test whether it can be misread and independent reviewers judge whether it follows the methods of our Pinfo system. Whenever things change, new discussions, new facts emerge from research or testing, new problems arise, or old problems are solved, or if designs change, we check if the doc needs to match that change.

**Actionable prose can be tested.** Do the agents who read our prose do what they are supposed to do? But since this is a neglected area of AI development our first step is to build benchmarks that can test how effective our Pinfo system is, and compare us to other solutions we can find.

## Principles for Good Prose

Prose is anything in a project that is written in natural language, plain or technical.

Context is everything a reader brings to a sentence, and it determines what the sentence means to them. For an agent, that’s every token in its window: its instructions, the files it has read and the conversation so far. Within a doc, it’s the paragraphs around the sentence. All of it competes for the same limited attention, so too much context hurts, just as too little does.

Good prose is unambiguous and crisp; clear, specific, and direct. When a statement is too broad, make it more specific. Don’t soften, soft prose is neither clear nor direct. Avoid ambiguous words.

**The basic unit of prose is the doc.** The doc (or web page) is to prose what a function is to code. Sentences, paragraphs and sections lean on their neighbors and overlap, so they can't be separated cleanly. Docs stand alone, or can link to other docs they depend on.

**How long should a doc be?** Agents can read long docs, and a longer doc gives each sentence in that doc more context, but also dilutes the context of the agent. Shorter is usually better to save tokens, but length tells the reader what matters. Length = Weight. A doc that covers important and less important stuff with the same number of  words is a bad document. Less important (but still useful Pinfo) should be referred to briefly and demoted to a child document. When a document for agents grows past 4,000 words, move the long sections that most of its readers don’t need to child documents, unchanged. Leave in the place of each its main point, and when to open the child. Don’t cut facts that some job needs only to get below the number. If most readers need every section, let the document grow. That number is high on purpose, because the hard part is writing good documents. They can be condensed later, when it’s time to optimize. [pinfo\_\_runbook](./docs/pinfo__runbook.md) has the steps for moving a section to a child document.

1. **Our documents are never documentation of code.** They say what code and data can’t, and don’t duplicate or summarize either. If agents want to know what’s in the code, they read it. Code describes code better than any document. However, we do document designs. They explain why and how we built the code, and let us test whether it does what we meant. Exception: our internal tools have man pages, --help text, and errors and warnings written to tell agents how to use them.
2. **Minimize the number of words (and documents) that must be read (or found) to build the necessary context for the job at hand.** Keep documents clear and focused, and push off details to child documents. This enables work to be done with just the needed context, which is important because an agent with less to read, that is a smaller context, stays more focused, and does its job better and faster.
3. **One meaning.** Each statement can be understood in only one way. Each key term is defined in our glossary or exactly matches the standard SDLC usage.
4. **The right context.** Facts rarely are meaningful by themselves, a rule may need its reason, its exceptions and limitations - its context.  So statements that depend on each other are kept together, like the lines of a function. A sentence takes its meaning from its paragraph, and the paragraph from its doc, so choosing where prose should go is choosing a context. Between docs, a link signals what else should be read, and as agents have learned for code, sharing a directory, or part of a file name, can help too.
5. **Canonical statements.** Each statement has one canonical place. It may be repeated wherever that helps, so that nobody has to read a whole doc to learn one sentence. A copy cites the canonical place, in a link or a footnote or (perhaps better) a purpose built citation system, so that the two are easy to keep in sync. NN’s [citations\_\_best\_practices](./docs_system/docs/citations__best_practices.md) are `#aspirational`.
6. **Accurate at the moment it’s read.** The world, company, project,  team, and the system change, and so the text is synchronized, in real time, as changes are detected, or at least in regular maintenance cycles.
7. **Unlike code on main, or being prepared for main, not all prose is ‘live’.** Some documents are live and working, like [AGENTS](../../../AGENTS.md) or skills. But prose is key to planning, so many documents or sections are `#aspirational`, or `#placeholder`. Or `#reviewed` or `#archived`. Or just `#raw_notes`. The status and review status of prose is critical metadata, and needs careful treatment, and systems to keep it up to date.
8. **In proportion.** Every token read takes a share of the reader's attention, so length is weight, importance and emphasis at the same time. What matters most comes first and gets the most room, sometimes more than the minimum to convey the literal meaning clearly. A doc that spends most of its words on a side or secondary point hides its key ones. Detail goes in the child doc, or better yet in code and data, which can hold everything forever perfectly. Except on the key points, the shorter of two versions that say the same thing is better.
9. **In its best form: prose, code or data.** Each does things the others do badly or not at all. Ideally, exact behavior is in code and facts are in data. Prose holds what fits in neither, and much of that is processes, references, plans and meta, rather than facts. Prose is the broadest, most strategic and hardest to write clearly. These three work together, and one can often be used to check another.

## Prose gives Code context

Suppose a program deletes customers' files after 365 days, and someone suggests 30 to save space. Is that safe? Perhaps a contract requires 365. So NN's prose isn't documentation in the old sense, which mostly described code. Agents can read code. They need what it can't say.

**Key SDLC components have useful counterparts for prose**

| **Component** | **For code** | **For prose, in NN** |
| --- | --- | --- |
| **Structure** | Modules, with walls between them | Every subsystem's page has the same sections, and statements that depend on each other are kept together |
| **Definitions** | Types and declarations | [NN\_glossary](./glossaries/docs/NN_glossary.md). Each term has one meaning across NN |
| **Formalization** | A language with exact rules | Predefined kinds of docs, sections, metadata and various tags to indicate state or status. Agents get guidance for the kind of prose they are writing. |
| **Testing** | Tests | Cold read tests if documents are readable by minimal-context agents. All docs need to be cold-read. Some skills or actionable statements can also be tested under a variety of conditions or contexts. |
| **Review** | Compilers, linters and reviewers | Judges: agents or programs, each looking for categories of problems. `#aspirational` |
| **Maintenance** | Bug fixes and refactoring | `#aspirational` |
| **Benchmarks** | Tests that provide measurements that can be compared | `#aspirational` |

## To go deeper

| **Page** | **What it covers** |
| --- | --- |
| [pinfo\_\_runbook](./docs/pinfo__runbook.md) | Which sections a subsystem's page has, how to find something, and where to put it |
| [docs\_system\_\_AA](./docs_system/docs_system__AA.md) | How docs are written, given a header and a status, and exported to Git. It links to [citations\_\_best\_practices](./docs_system/docs/citations__best_practices.md) |
| [naming\_\_AA](./naming__AA.md) | How to name anything, including tags |
| [glossaries\_\_AA](./glossaries/glossaries__AA.md) | How terms are defined and kept consistent |
| [directory\_structure\_\_AA](./directory_structure/directory_structure__AA.md) | The directory tree that Google Drive and the repo share |
| [prose\_review\_\_AA](./prose_review/prose_review__AA.md) | Cold reads and other reviews of prose |
| [pinfo\_\_HLD](./docs/pinfo__HLD.md) | The plan for finding and fixing problems in prose automatically. Not built or approved yet |
