Parent: [docs\_system\_\_AA](../docs_system__AA.md) · Exports To: src/nn/pinfo/docs\_system/docs/AA\_writing\_\_runbook.md · Owner: pinfo\_manager · Status: #raw · #edit · #last\_fast\_review: 2026-12-27T10:41Z

Read to use: [pinfo\_\_runbook](../../docs/pinfo__runbook.md) · [HLD\_writing\_\_runbook](./HLD_writing__runbook.md) · [runbook\_writing\_\_runbook](./runbook_writing__runbook.md)

---

How to write a system's page for its users (`__AA`): the steps

When to read this: before you write an `__AA`, add to one, or split one that also says how the system works inside.

Who does it: the manager of the system, or an agent that the manager asks, but never the system's coder, test\_manager or test\_coder, who may only comment on the page.

Done when: the page passes the test with a mini-agent and has been cold-read, and whatever you took out and is still useful stands on the page where it belongs.

An `__AA` is read by someone who has a job to do with the system: use it, not change it. Aim for less than 500 words, because agents open these pages often and pay for every word.

## Steps

1. Name the reader and the question. Write one sentence for yourself: "WHO comes here because they want to DO WHAT." If you need several, list the jobs, most frequent first. Apart from a few sentences on what the system is for and its limits, the page answers those and nothing else. If you aren't sure that the reader is a user, ask yourself "use or change what?": a guide for writing tools looks like a page for changing NN, but a tool writer uses it. Adding something of your own to a system, such as a job or a set of rules, is using it too.
2. Look for a better way than a page. For each job, see whether code can do it, a message can say it at the right moment, or the command's --help can say it ([pinfo\_\_runbook](../../docs/pinfo__runbook.md), "Get Agents to Follow a Rule"). What one of these says already, the page doesn't repeat: it only names the command. An agent that only gets a message from the system needs nothing on the page, if the message says what to do. If code or a message could do it but doesn't yet, propose that to the owner of the code, and write it on the page until it is built. A system without a manager gets no page, only a few lines on the `__AA` of the system above it. A single tool gets one line on the `__AA` of its system. To make a new page, create the Google Doc as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says, give it the header that [docs\_system\_\_AA](../docs_system__AA.md), section 5, describes, link to it from its parent page, and ask docs\_manager to add it to the export to Git.
3. Write the title in normal words, then what the system is for, what it doesn't do, and its limits, in a few sentences.
4. Write each job: when it comes up, the command or the link to its steps, and what to do when it fails. [pinfo\_\_runbook](../../docs/pinfo__runbook.md), "What Is on a Subsystem's Page", gives the order of the sections.
5. Give a reason only where a reader would do the job wrongly without it, in a few words.
6. Take out what is for another reader. If the page it belongs on is `#suggest`, suggest it there, and cut it here only once the suggestion is accepted. Make the page if it is missing. Where it goes:
   - How the system works inside, and why: its design, which is the `__HLD` ([HLD\_writing\_\_runbook](./HLD_writing__runbook.md)). How to change the system, and who has to agree, goes there too.
   - Steps for running the system, such as handling its alerts, restoring a backup or approving a job: a `__runbook` for its manager. If other agents already read the system's runbook, don't add these steps there, but make a page of their own, SUBSYSTEM\_manager\_\_runbook.
   - What the code promises: the `__contract`. If the reader needs to know one of its promises, such as a limit, say it on the `__AA` too, in a few words.
   - History, such as who decided what, or how it worked before: delete it. Keep what tells the reader how far to trust a step, such as that a restore has never been tested, or that two names in use mean the same thing.
   - Before you cut a rule that another manager's page, prompt or code relies on, tell that manager, and wait until the other place is changed. Then correct the links and section numbers that pointed to the text you moved.
   - The text links only to other pages for users. Links to designs stand only in the header, after "Read to change:": the system's own design, and every other design that has this page as its parent. After "Read to use:" stand only the pages for users that this reader needs next. Leave out a line that would have no links.
7. Test it.
   - If your page has rules and examples, put the examples through the rules. If the rules give another answer than the page, one of them is wrong.
   - Give a mini-agent (the call-agent skill says how) only the page, the messages and --help texts that the page relies on, and three or four real jobs from the last week, and ask what it would do. If there were fewer than three, add likely ones. Where it goes wrong, fix the page and test it again with a new mini-agent. The page passes when the mini-agent would do every job right.
   - Then cold-read the page (the cold-read skill).

## Example

Mixed: "changed\_files\_check runs after each Edit call and compares the path with path\_rules, because agents forget what they read on a page. It replaced a weekly sweep. If it moved your file wrongly, tell the manager of the rules, who looks at the false alarms once a month."

- For the user, on the `__AA`: "If changed\_files\_check moved your file wrongly, tell the manager of the rules."
- For the design: when it runs, what it compares, and why.
- For the manager, in the runbook: once a month, look at the false alarms.
- Deleted: that it replaced a weekly sweep.

## Gotchas

- On one `__AA`, more than half of the words were steps for the system's manager, and every other reader had to skip them.
- In the first split, two sections moved to a runbook that agents opened eight times as often as the `__AA`. That would have cost more reading than the shorter `__AA` saved. Before you add text to a page, ask who else opens it.
- Moving text took less work than finding the one right place for a rule that stood on several pages. Search for the rule in the other pages first.
- When you rewrite, don't lose anything useful. If a sentence fits none of the places in the list above, ask the system's manager before you delete it. If that is you, keep it on the page until you know where it belongs.
