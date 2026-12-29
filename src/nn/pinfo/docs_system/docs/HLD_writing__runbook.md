Owner: pinfo_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [pinfo\_\_runbook](../../docs/pinfo__runbook.md) · [AA\_writing\_\_runbook](./AA_writing__runbook.md) · [runbook\_writing\_\_runbook](./runbook_writing__runbook.md)

---

How to write a design page (`__HLD`): the steps

When to read this: before you write a design, or move text on how a system works inside from its `__AA` into its design. To add or change one rule in a design, check the rule against the code, and then do only the steps from "Write the rest" to the end, for that rule. The cold-read skill says whether the page then needs a cold read.

Who does it: the manager of the system, or an agent that the manager asks, but never the system's coder, test\_manager or test\_coder ([agents\_roster](../../../agent_systems/named_agents/agents_roster.md) lists them), who may only comment on the page.

Done when: the page passes the test with a mini-agent and has been cold-read, none of your other pages still explains how the system works inside, and you have asked the managers of any other pages that do.

A design is read by someone who is about to change the system, or to review or test its code. It is the source for how the system works and why: code, messages and --help are made from it. A rule that agents follow when they use or run the system stands on their page, its `__AA` or a runbook. The design links to it there, and gives its reason and what the code does about it. An agent that only uses the system isn't sent to it. A system here is a subsystem of NN, or a tool with rules of its own.

## Steps

1. Choose the place. Look first for a design that covers the system, and extend it. If there is none, make it a section in the `__HLD` of the system above it, up to about 500 words. If it is longer, or grows longer later, or that system has no `__HLD`, make an `__HLD` of its own. To make a new page, create the Google Doc as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says, give it the header that [docs\_system\_\_AA](../docs_system__AA.md), section 5, describes, link to it from its parent page, and ask docs\_manager to add it to the export to Git.
2. Collect what is true today. Read the code, the messages and the pages about the system. Check each statement that you take over from a page against the code. Where pages and code say different things, ask the manager which is meant, because the code may have a bug, and have the other put right. If the code is wrong, the design says what is meant, and under "Not built yet" that the code doesn't do it yet. Reasons and plans can't be checked in the code, so ask whoever wrote them if you doubt them. If the system isn't built yet, collect what it must do from whoever asked for it, and leave out the checks against the code.
3. Write a title in normal words, then one or two sentences: who should read the page, what is built and what isn't yet, and which page is enough for someone who only uses the system. In the header, the system's `__AA` stands in the line for each `subsystem_consumer`, and its contract and the designs it depends on stand in the line for those who change the system ([docs\_system\_\_AA](../docs_system__AA.md), section 5, has the wording of both). Don't link its test plan there: the system's manager and coder never read it. Leave out a header line that would have no links. A section in the design of another system gets a heading, and no title or header lines of its own.
4. Next on the page, before any detail, answer three questions in this order:
   - What is the job, or the rule?
   - What makes it happen without anyone remembering it? Name the hook, timer, check or message. If the answer is "an agent has to remember", the design has a gap: say so on the page, under "Not built yet", with what would close it, if you know.
   - Who has to read about it, to use it and to change it, and where does each of them read?
5. Write the rest, leaving out what doesn't apply:
   - Parts: what each part does, what it doesn't do, and who owns it.
   - Rules that code or a message enforces, or should: a table, as in the example below, with a row only for a rule that has a case (see Cases below), or that code enforces already and somebody who changes the system would break without the row. If there is no such rule, leave the table out. Leave out the column "What the code does" if the contract says it for every rule in the table. What neither code nor a message should enforce goes under Decisions, with its reason. The rule has the same name here, in the code and in its message. If the names differ, have them made the same. Write "no code checks this" in the rule's row where that is so.
   - What holds for several rules, such as a kind of file that they all leave out: once, above the table. If one file, command or message can break several rules whose actions can't both be done, say here which action wins.
   - Decisions: what we do and why, and the other way that a reader would think of, with the reason against it. If nobody knows the reason, write that.
   - Not built yet: what is planned, marked as planned, and the gaps from step 4.
   - Cases: each rule names the real case behind it in a few words: something that went wrong, or a case that you can show will happen in ordinary use. A mistake counts too if it was made before the rule existed, or was caught before it reached main. Say so in the rule's row. One that the code can't see, such as a file in Drive when the code reads only Git, is no case for that code. So check that the code would really have caught each case that you cite. What the rule is good for isn't a case. If you have none, leave a new rule out ([NN\_principles](../../../common/docs/NN_principles.md), section 2). If code enforces a rule already and nobody knows its case, say that in its row, or in one sentence for all such rules that have no row. The rule stays for now. The system's manager takes it out of the code, its message and this page once it is at least 60 days old and a log of its findings shows none in the last 60 days, unless there is a good reason to keep it. A number that was measured says how and when, and a guess says that it is one.
6. Take the design's own text off the other pages. A page on using the system keeps only what its reader has to do. If another manager owns a page, ask that manager to change it. And leave out of the design what belongs elsewhere:
   - How to use the system: its `__AA`. Steps for running it, such as handling its alerts: its `__runbook`.
   - The wording of messages: the file that holds them. What the code promises to its callers: the `__contract`.
   - Nowhere: the story of how the design came about, and what anyone can see at once in the code.
7. Test it.
   - Try each rule on real files, commands or messages from the last week. Put one that breaks the rule in the table's last column, and give it to whoever writes the tests. If nothing broke it, write "none found", and add a made-up example only if the rule is hard to understand without one.
   - Give a mini-agent (the call-agent skill says how) only the page and two or three real changes that somebody may want to make. Write down beforehand what it should find. For each change, ask what an agent must know before it makes the change, and what the change could break, but not how to design it. If it misses something that matters for that change, make the page say it clearly, and test again with a new mini-agent. If a rule, as this page states it, gives a wrong result on a real file, command or message, change the rule here, and have its code and message changed too. If the rule is right and only its code is wrong, have the code fixed. The page passes when nothing that matters is missed.
   - Then cold-read the page (the cold-read skill). If you change a rule because of a finding, test that rule again.

## Example of a Rule

| **Rule** | **What it says** | **Why, with the case** | **What the code does** | **Example** |
| --- | --- | --- | --- | --- |
| known\_subtype | In a file name, a double underscore comes only before a subtype that [NN\_glossary](../../glossaries/docs/NN_glossary.md) defines. Names that Python requires, such as \_\_init\_\_.py, are exempt | The subtype tells readers and tools what kind of file it is. 30 of the 47 prompt files on main (counted by name on 2026-12-27) had a second double underscore, such as agent\_eval\_run\_\_judge\_\_prompt.md, although judge is no subtype. They have been renamed since | path\_rules finds it in new files, and gives the right name if only one can be right. Then changed\_files\_check renames the file. If several names could be right, it only tells the agent that made the file | Wrong: sort\_lines\_\_judge\_\_prompt.md. Right: sort\_lines\_judge\_\_prompt.md |

The rule has one name, in the table, in the message and in the code. So whoever changes one of the three finds the other two.

## Gotchas

- The reasons for a rule stood only in the message to the agent that broke it, so nobody who changed the rule saw them. Put the reason in the design first, and take the message from there.
- Text was moved from an `__AA` as it was. There it answered "what do I do?", and here it has to answer "why is it so, and what depends on it?". Rewrite it.
- One rule stood on five pages, in slightly different words, and nobody could tell which was the source. State each rule once. If agents follow it when they use or run the system, state it on their page, with a few words of reason where these help them to follow it, and give the full reason in the design. If it is about how the system works inside, state it in the design.
