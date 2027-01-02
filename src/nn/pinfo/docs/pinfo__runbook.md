Owner: pinfo_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md) `· #live`

Pinfo system runbook: what a subsystem's page contains, how to find something, and where to put it

## What Is on a Subsystem's Page

A subsystem has two main docs, one for each thing that a reader may be about to do:

- SUBSYSTEM\_\_AA, where SUBSYSTEM is its name: read it to use the subsystem. Every subsystem in the list "Subsystems and their managers" on [agents\_roster](../../agent_systems/named_agents/agents_roster.md) has one.
- SUBSYSTEM\_\_HLD: read it to change the subsystem, or to review or test its code. Every subsystem has a design. A small one's may be a section in the `__HLD` of the subsystem above it, until it passes about 500 words.

The table under "Which Kind of Page Is for Whom" below has the other kinds. The `__AA` links to the `__HLD` only in its header, in the line for those who change the subsystem ([docs\_system\_\_AA](../docs_system/docs_system__AA.md), section 5). Many `__AA` pages still hold both. When you change text on such a page that belongs in the `__HLD`, move that text to the design, as [HLD\_writing\_\_runbook](../docs_system/docs/HLD_writing__runbook.md) says.

The sections come in this order, so that a reader always knows where to look: Summary to Child Pages in the `__AA`, and Design to Notes in the `__HLD`. Leave out any that would be empty.

| **Section** | **What a reader finds there** | **Its own doc, if the section is split off** |
| --- | --- | --- |
| Summary | What the subsystem is for, what it doesn't do, and its limits | None: shorten it instead |
| Runbook | How to do each job in using it, step by step. The manager's various jobs in running it stand in SUBSYSTEM\_manager\_\_runbook instead | SUBSYSTEM\_\_runbook |
| Tools | Its tools, meta-tools and skills, and when to use each | SUBSYSTEM\_tools\_\_list |
| Best practices | What works well in using it, and what to avoid | SUBSYSTEM\_\_best\_practices |
| Child Pages | The pages under this one, in the form that [docs\_system\_\_AA](../docs_system/docs_system__AA.md), section 3, gives, and the smaller subsystems that have no page: a few words for each | None |
| Design | How the subsystem works, and why it was built that way. Steps for changing it go here too | PART\_\_HLD, for one part of the subsystem |
| Agents | Which agents work in it or test it, and what each does | SUBSYSTEM\_agents\_\_list |
| Guards | What automatically stops a mistake (`block_and_retry`) or undoes it (`undo_and_fix`) | TOOL\_\_HLD, for the tool that does it |
| Deferred | What we chose to leave for later, and why | SUBSYSTEM\_\_deferred |
| Notes | Raw notes that haven't been processed yet. Don't rely on them | None: process them instead |

When a doc for agents passes 4,000 words, move the long sections that most of its readers don't need to docs of their own. If most readers need every section, let the doc grow. Don't cut facts that some job needs only to get below the number: in a test in December 2026, agents then missed 8% of the points that their jobs needed, against 1% to 3% when the doc grew or had child docs. Cut repetition, and what nobody needs any more. A small design above 500 words moves to a doc of its own, as said above. The doc that a section moves to is the child, named as the table says. The doc that the section comes from is the parent.

In the parent, leave one paragraph in place of the section: a short summary that holds only the rules that nobody may miss, says who should open the child and when, and links to it. Then have the instructions of the agents that need the child name it, with only the sections that each needs: agents seldom open a doc that is only linked, and told to read both docs in full, they read more than before the split. Before you split, do what saves as much without a second doc: give the page subheadings, and name in each agent's instructions the sections that it needs.

Whoever changes the summary or the child reads the other one too, and corrects at once whichever is out of date. If they disagree and you can't tell which is out of date, go by the child.

A small subsystem that isn't in the list "Subsystems and their managers" on [agents\_roster](../../agent_systems/named_agents/agents_roster.md) needs no `__AA`, only a bullet in the section Child Pages of the subsystem around it. When a bullet isn't enough, give it a directory and an `__AA` page of its own.

The first line of every doc links to its parent, the doc above it, and the parent links back to it. The `__AA` page of a top-level subsystem has [NN\_\_AA](../../../../NN__AA.md) as its parent, and the link back to it stands in that page's section Child Pages. Add a new top-level subsystem there, and in the list "Subsystems and their managers" on [agents\_roster](../../agent_systems/named_agents/agents_roster.md). Instructions and prompts need no link back. Nor do a subsystem's SUBSYSTEM\_\_test\_plan and SUBSYSTEM\_risky\_cases\_\_list, which its test\_manager's instructions name instead. Docs in the Drive folder temp/ hold only work in progress: they need no parent and no link back. Outside temp/, only the home page, [NN\_\_AA](../../../../NN__AA.md), has no parent.

### Which Kind of Page Is for Whom

Running a subsystem, such as handling its alerts or restoring a backup, counts as using it.

| **Kind of page** | **Read it to** | **Who reads it** |
| --- | --- | --- |
| SUBSYSTEM\_\_AA | use | Every agent that uses the subsystem |
| SUBSYSTEM\_\_runbook, or a runbook named after its task, such as [contract\_writing\_\_runbook](../../test_systems/docs/contract_writing__runbook.md) | use | Any agent that does the job. A runbook for one job is named after the job, whoever does it, and its first lines say who that is |
| SUBSYSTEM\_manager\_\_runbook | use | The subsystem's manager. It holds the manager's various jobs in running the subsystem, so other agents can skip it |
| \_\_best\_practices | use | Any agent that is about to do what the page is about, such as writing a check |
| \_\_list, except the one below | use | The agents that work from the list, such as [tools\_\_list](../../tools/tools__list.md) |
| Pages without a subtype, such as [NN\_glossary](../glossaries/docs/NN_glossary.md), [root\_cause](../../common/docs/root_cause.md) and [agents\_roster](../../agent_systems/named_agents/agents_roster.md) | use | Every agent, unless the first lines name a smaller group |
| \_\_HLD | change | Whoever changes the subsystem, or reviews or tests its code |
| SUBSYSTEM\_\_deferred | change | The same agents as for the `__HLD` |
| \_\_contract | change | The same agents as for the \_\_HLD |
| \_\_test\_plan | change | Whoever decides on the subsystem's tests or writes them. [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) says who may not read it |
| SUBSYSTEM\_risky\_cases\_\_list | change | Whoever changes the subsystem or decides on its tests. [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) says who reads it when |
| `__instructions`, `__messages`, `__path_scoped_rules`, `__prompt`, \_\_skills | neither | The agent or model that a program gives it to, and whoever changes it. Agents that look for a rule don't look it up there |

Whoever changes a subsystem, or reviews or tests its code, reads its pages for use too: its `__AA`, and the runbooks and lists on the part in question. If the change makes something on those pages untrue, they change with it.

## Get Agents to Follow a Rule

Before you write a rule on a page, go down this list and stop at the first way that is possible and worth its cost:

1\. Code does it for them, or stops or undoes the mistake.

2\. Code sends them a message at the moment when the rule matters.

3\. The command's --help says it.

4\. A page says it: the one that "Put Something in Its Place" below names.

If a mistake comes back after its page was corrected, another rewording seldom helps: take a way higher on this list, put it where the agent looks at that moment, or drop the rule.

When more than 10 words of a message that code sends to agents are new, changed or cut, give it the read that [prose\_review\_\_AA](../prose_review/prose_review__AA.md), step 2, asks for. For a smaller change, check that an agent who hasn't seen the code would know what to do next. Keep a message that is longer than a line or two in a file of its own, not inside the code. Test the messages that matter most, and any that an agent has misunderstood: give a fresh agent only the message and the situation, not the design, and see whether it does the right thing.

To build a check that stops or undoes a mistake, read [rule\_enforcement\_\_best\_practices](../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md).

## Find Something

Search \~/NN-pages for the words of your question first: grep -ril --include='\*.md' -e 'WORDS' \~/NN-pages. A long search can go to a subagent. If that doesn't answer it, go by the pages:

1. Start at "Subsystems and their managers" on [agents\_roster](../../agent_systems/named_agents/agents_roster.md).
2. Open the page of the subsystem your question is about, and go to the section that would hold the answer.
3. If your question is about a smaller subsystem inside it, go to its page from the section Child Pages and repeat. If it has none, look in the other sections of the page you're on.

Some things have a place outside the subsystems, such as NN's principles and the list of work for agents. The table under "Put Something in Its Place" has them.

If something isn't where you expected it, tell the manager of the subsystem where you expected it, so that it can be moved or linked from there.

## Put Something in Its Place

1. Look for it first, as described in "Find Something". If it is already written down, change that text in its canonical place, and the copies that disagree with it, or suggest the change if the doc is `#suggest` and the change isn't `PAC`. On AGENTS, suggest `PAC` too. A change that needs the `user`'s yes before it takes effect, and new words for their biography, go into a separate draft instead (the table below). Repeat it elsewhere only when necessary, and cite the canonical place. Then you are done.
2. If it is in the table below, put it where the table says.
3. Otherwise, find the subsystem it is about. [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) explains how to choose when it is about several.
4. In that subsystem, put it in the section of the subsystem's page that fits, or in that section's own doc if it has moved to one. Some things are always files of their own, such as a skill, a contract or a test plan. [NN\_glossary](../glossaries/docs/NN_glossary.md) lists the kinds of file, and [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says where they go.

| **What you have** | **Where it goes** |
| --- | --- |
| What NN values and how it decides | [NN\_\_AA](../../../../NN__AA.md), if an agent would do something wrong without it, although its job never sends it to another page that holds it. Otherwise that other page. If only the rule passes this test, its explanation goes on the other page |
| What every named agent needs to know for all its work | [AGENTS](../../../../AGENTS.md) |
| The meaning of a word | [NN\_glossary](../glossaries/docs/NN_glossary.md), or the glossary of the one subsystem that mainly uses it. [glossaries\_\_AA](../glossaries/glossaries__AA.md) says which. A project that `NN` builds may need a glossary of its own |
| A decision the user made | We don't store decisions, because each one depends on its context, time and situation. Change the text it affects, so that it says how things work now, and leave out the story behind it. If the user tells you something that contradicts a doc, follow the user in the work in front of you. Later work follows the doc. So, unless it is a one-time exception, change the doc too, in the way that its `#edit` or `#suggest` tag allows |
| Something that needs the `user` (a `user_task`) | A comment in the doc it is about, on the text it concerns. It also needs an item on user\_tasks\_\_list (Drive only): add it yourself, as [user\_tasks\_list\_updating\_\_runbook](../../user_experience/docs/user_tasks_list_updating__runbook.md) says. If no doc fits, put the question or job itself in the item |
| Work for an agent (an `agent_task`) | agent\_tasks\_\_list (Drive only) |
| A job to make repeatable, when you don't know whether it should be a tool, skill, runbook or something else | [technique\_choice\_\_runbook](../../tools/docs/technique_choice__runbook.md) helps you choose |
| What a named agent must remember between sessions | Its `session_handoff_note`, written when it parks or hands off, has what it is in the middle of. Its other open jobs: agent\_tasks\_\_list (Drive only) |
| A change to a page that the `user` reads | On a `#suggest` page, except for `PAC`: suggestions in the page itself, each small and about one thing, not a second doc. Other pages are edited directly. Two exceptions get a separate draft until the `user` says yes: a change that needs the `user`'s yes before it takes effect, and any change to the words of the `user`'s biography on their own website ([marketing\_\_AA](../../marketing/marketing__AA.md) says how). If text moves between two pages, a comment on each side names the other. The `user` turns down suggestions mostly because they are wordy, so cut each to what its reader needs, and let it replace words rather than add some. Agents follow suggestions at once ([docs\_system\_\_AA](../docs_system/docs_system__AA.md), section 4) |
| Raw notes | The Notes section of the subsystem's `__HLD`. They lose their worth within weeks, so whoever wrote them processes them before their session ends: move each useful point to its place, worded for someone who wasn't there, and delete the rest |
| A fact about something that others own and can change, such as an API, a tool, a model, a price or a limit | The page it is about, followed by when it was checked and on which version: (checked DATE, VERSION), or (checked DATE) if it has no version. Don't guess a missing date or version: whoever next checks the fact adds it. If one of our outside\_dependency\_tests checks the fact every day, name that test instead |
| Settings files, keys and other secrets | Never copied into a doc. The subsystem's page says only where they are and who looks after them. If readers need the value of a setting that is no secret, such as a time limit, it may stand on the page that it is about, with the name of the file that holds it. The "Outside the repo" section of [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says which folders they go in |
| A list that changes every day, such as user\_tasks\_\_list (Drive only) | A doc in the folder of the subsystem it belongs to. Whoever keeps the list removes finished items. On agent\_tasks\_\_list (Drive only), leave a finished task's ID in the other tasks' `#blocked_by`: a program tells their owners |
| What some research found | Only a rule, a setting or a fact that we go by from now on, written as such on the page it is about. Raw results are logs: see below. Delete the rest |
| What a test found | Only a rule, a setting or a fact that we go by from now on, written as such on the page it is about. The rest stays in the logs |
| Logs, raw test results and session records | Outside the repo and Drive, kept for good. [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says where |
| A doc nobody needs any more | The Drive trash, once anything still useful in it is in its place, unless it may be the `user`'s own or is tagged `#archived`. This is `PAC`, so don't ask first. [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 4, says how |

If you still can't tell, ask pinfo\_manager.

To edit, suggest or comment in a Google Doc, follow [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md). Once you have handled a doc's comments and suggestions, delete the threads that are settled: in your worktree, run uv run python -m nn.pinfo.docs\_system.dead\_thread\_sweep --account ACCOUNT --doc DOC\_ID to see which would go, and again with --apply to delete them. A daily job catches those that agents started with the claude, codex and agy accounts and nobody deleted.
