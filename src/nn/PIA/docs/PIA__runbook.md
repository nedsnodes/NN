Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · Exports To: src/nn/PIA/docs/PIA\_\_runbook.md · Owner: pia\_manager · `Status: #live` · `#edit` · `#last_edit`: 2026-12-27T00:38Z · `#last_fast_review`: 2026-12-26T15:53Z · `#last_full_review`: 2026-12-24T23:24Z · `#last_user_approval`: 2026-12-25T00:10Z

`PIA` runbook: what a subsystem's page contains, how to find something, and where to put it

Terms are defined in [NN\_glossary](../glossaries/docs/NN_glossary.md).

## What Is on a Subsystem's Page

Every subsystem listed on [NN\_\_AA](../../../../NN__AA.md) has a page named SUBSYSTEM\_\_AA, where SUBSYSTEM is its name. Its sections come in this order, so that a reader always knows where to look. Leave out any that would be empty.

| **Section** | **What a reader finds there** | **Its own doc, if it outgrows the page** |
| --- | --- | --- |
| Summary | What the subsystem is for, and what it doesn't do | None: shorten it instead |
| Design | How it works, and why it was built that way | SUBSYSTEM\_\_HLD |
| Runbook | How to do each job, step by step | SUBSYSTEM\_\_runbook |
| Agents | Which agents work in it or test it, and what each does | SUBSYSTEM\_agents\_\_list |
| Tools | Its tools, meta-tools and skills, and when to use each | SUBSYSTEM\_tools\_\_list |
| Best practices | What works well, and what to avoid | SUBSYSTEM\_\_best\_practices |
| Guards | What automatically stops a mistake (`PBR`) or undoes it (`NUR`) | One doc for each guard, named GUARD\_\_PBR or GUARD\_\_NUR |
| Subsystems | The smaller subsystems inside this one: a sentence for each, and a link if it has a page | None |
| Deferred | What we chose to leave for later, and why | SUBSYSTEM\_\_deferred |
| Notes | Raw notes that haven't been processed yet. Agents love to make notes, and this keeps them out of the other sections. Don't rely on them | None: process them instead |

When a page passes about 4,000 words, move the longest section that the table gives a doc for. Leave a link and a short summary in its place. Repeat until the page is under 4,000 words, or nothing more can be moved.

A small subsystem needs no page, only its row in the Subsystems section. When a row isn't enough, give it a directory and an `__AA` page of its own.

The first line of every doc links to its parent, the doc above it, and the parent links back to it. Instructions and prompts need no link back. Docs in the Drive folder temp/ hold only work in progress: they need no link back either, and only the handoffs, in temp/handoffs/, need a parent. Only the home page, [NN\_\_AA](../../../../NN__AA.md), has no parent.

## Find Something

Agents ask documentation\_expert first, because it answers questions from all the docs. If the docs don't settle your question, its manager messages you the answer. The command is ask\_docs "QUESTION", and the ask-docs skill explains it. If the command itself fails, look for yourself. How to look for yourself:

1. Start at [NN\_\_AA](../../../../NN__AA.md), the home page. It lists the subsystems and the agent that manages each.
2. Open the page of the subsystem your question is about, and go to the section that would hold the answer.
3. If your question is about a smaller subsystem inside it, find it in the Subsystems section. If it has a page, go there and repeat. If it has none, look in the other sections of the page you're on.

Some things have a place outside the subsystems, such as NN's principles and the list of work for agents. The table under "Put Something in Its Place" has them.

If something isn't where you expected it, tell the manager of the subsystem where you looked, so that it can be moved or linked from there.

## Put Something in Its Place

1. Look for it first, as described in "Find Something". If it is already written down, change that text, or suggest the change if the doc is `#suggest`. Repeat it elsewhere only where that helps, and cite the canonical place.
2. If it is in the table below, put it where the table says.
3. Otherwise, find the subsystem it is about. [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) explains how to choose when it is about several.
4. In that subsystem, put it in the section of the subsystem's page that fits, or in that section's own doc if it has moved to one. Some things are always files of their own, such as a skill, a contract or a test plan. [NN\_glossary](../glossaries/docs/NN_glossary.md) lists the kinds of file, and [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says where they go.

| **What you have** | **Where it goes** |
| --- | --- |
| What NN values and how it decides | [NN\_principles](../../common/docs/NN_principles.md) |
| What every named agent needs to know for all its work | [AGENTS](../../../../AGENTS.md) |
| The meaning of a word | [NN\_glossary](../glossaries/docs/NN_glossary.md). A project that NN builds may need a glossary of its own |
| A decision the user made | We don't store decisions, because each one depends on its context, time and situation. Change the text it affects, so that it says how things work now, and leave out the story behind it. If the user tells you something that contradicts a doc, follow the user. Unless it is a one-time exception, change the doc too, in the way that its `#edit` or `#suggest` tag allows |
| Something the user needs to answer or do (a `user_task`) | A comment in the doc it is about, on the text it concerns. It also needs an item on user\_tasks\_\_list (Drive only): add it yourself, as [user\_tasks\_list\_updating\_\_runbook](../../user_experience/docs/user_tasks_list_updating__runbook.md) says. If no doc fits, put the question or job itself in the item |
| Work for a named agent to do later (an `agent_task`) | agent\_tasks\_\_list (Drive only) |
| A job to make repeatable, when you don't know whether it should be a tool, skill, runbook or something else | [technique\_choice\_\_runbook](../../tools/docs/technique_choice__runbook.md) helps you choose |
| What a named agent must remember between sessions | What it is in the middle of, and the next step: its `session_handoff_note`, the last message it writes in a session. Its other open jobs: agent\_tasks\_\_list (Drive only). nn-leader keeps a handoff doc instead, nn-leader\_\_handoff (Drive only) |
| A rewrite of a page that the user must approve first | A second doc next to that page, with the same name plus `__candidate`. Once approved, its text replaces the page's |
| Raw notes | The Notes section of the subsystem's page. They are worthless within weeks, so whoever wrote them processes them before their session ends: move each useful point to its place, worded for someone who wasn't there, and delete the rest |
| A fact about something that others own and can change, such as an API, a tool, a model, a price or a limit | The page it is about, followed by when it was checked and on which version: (checked DATE, VERSION), or (checked DATE) if it has no version. Don't guess a missing date or version: whoever next checks the fact adds it. If one of our outside\_dependency\_tests checks the fact every day, name that test instead |
| Settings files, keys and other secrets | Never copied into a doc. The subsystem's page says only where they are and who looks after them. The "Outside the repo" section of [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says which folders they go in |
| A list that changes every day, such as user\_tasks\_\_list (Drive only) | A doc in the folder of the subsystem it belongs to. Whoever keeps the list removes finished items. On agent\_tasks\_\_list (Drive only), take a task out of the other tasks' `#blocked_by` before you remove it |
| What some research found | Only a rule, a setting or a fact that we go by from now on, written as such on the page it is about. Delete the rest |
| What a test found | Only a rule, a setting or a fact that we go by from now on, written as such on the page it is about. The rest stays in the logs |
| Logs, raw test results and session records | Outside the repo and Drive, kept for good. [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) says where |
| A doc we no longer use, but may want to look up | The archived/ directory at the top of the NN folder in Google Drive, under the same path the doc had: a doc from PIA/docs/ goes in archived/PIA/docs/ |
| A doc nobody needs any more | The Drive trash, once anything still useful in it is in its place. This is `PAC`, so don't ask first |

If you still can't tell, ask documentation\_expert.

To edit, suggest or comment in a Google Doc, follow [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md). Once you have handled a doc's comments and suggestions, delete the dead threads: in your worktree, run uv run python -m nn.PIA.prose\_info.dead\_thread\_sweep --account ACCOUNT --doc DOC\_ID to see which would go, and again with --apply to delete them. A daily job catches those that agents started with the claude account and nobody deleted.
