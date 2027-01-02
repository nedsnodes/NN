Owner: tools_manager

Parent: [tools\_\_AA](../../tools__AA.md)

Read to use: [coordination\_\_AA](../../../agent_systems/coordination/coordination__AA.md) (how to message agents) · [prose\_review\_\_AA](../../../pinfo/prose_review/prose_review__AA.md) · [setup\_\_AA](../../../operations/setup/setup__AA.md) · [nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

Read to change: tools\_\_contract (Drive only) · [doc\_change\_watcher\_\_HLD](./doc_change_watcher__HLD.md)

---

How to work in NN's Google Docs: the steps and rules for agents

Use nn-gdocs for everything except what section 5 names. This page has only what it can't decide for you. nn-gdocs COMMAND --help gives each command's form. Agents that have the MCP server find the commands for reading and changing a page as tools, with gdocs\_ in front and \_ for -, but auth whoami is gdocs\_whoami, export is gdocs\_export\_md, and edit-replace-all is gdocs\_overwrite\_body\_below\_rule. Run any command that isn't among your MCP tools in the shell. gdocs\_read doesn't give how\_to\_change: there, the server's instructions say what each tag allows. Section 1, step 1, comes before your first change in a session, whichever section you use.

## 1. Change a page

When to read this: before you change a page.

Who does it: the agent that makes the change.

Done when: every change is applied or suggested, or you have reported why not, and the cold read that is due is done.

1. Before your first change in a session, run nn-gdocs --account NAME auth whoami. It must name your own agent account (claude, codex or agy), never the `user`'s. If it names another, change nothing and tell whoever gave you the task. Give every other command the same --account NAME too, unless NN\_GDOCS\_ACCOUNT is set to that name.
2. Read what you want to change with nn-gdocs read DOC, and follow how\_to\_change in the result: it says what the page's `#edit` or `#suggest` tag allows. The text has the page's pending suggestions in it, as if they were accepted, so follow it as it stands. The one exception is a doc that anyone with its link can open, because someone outside `NN` could have made the suggestion: there, read leaves pending suggestions out, and you don't follow them. If the result has pending\_suggestions\_note, the page has pending suggestions: before you change it, read it again with --pending\_suggestions mark, which shows them as \[+SUGGESTED\_INS:...\] and \[-SUGGESTED\_DEL:...\]. If the result has text\_from, the text comes from the page's file, which can hold changes that the `user` hasn't decided on, without marking them. Before you go by such a page on what needs the `user`'s yes, ask its owner for an `NN_citation` of that yes.
3. Send your changes to a page together, with nn-gdocs doc\_change\_list\_apply: one list for all that you change directly, and one for all that you suggest. On a `#suggest` page, the first is for the header and `PAC` (see below), with --mode edit, and nn-gdocs makes the second into suggestions by itself. On an `#edit` page, send the second with --mode suggest. In AGENTS, suggest every change, the header and `PAC` too, with --mode suggest, which doc\_draft\_apply takes as well. To rewrite a large part of a page, use doc\_draft\_save, edit the file, and run doc\_draft\_apply. Take the words to find from nn-gdocs read: the copies in \~/NN-pages show backticks around words that are only formatted as code in the page, and then nothing is found. Type no backticks in new text either, because they stay as typed. On any other `#suggest` page a draft too becomes suggestions, except in the header, so make `PAC` with a list, and before you run doc\_draft\_save: a line that the list changes after that is a conflict if the draft changes it too. If nn-gdocs refuses because the page's home is a file, use the page\_change command that it gives, but only for what you may change directly: page\_change can't suggest, so propose the rest in a comment on the Google Doc. If it refuses because the page is kept by another program than Google Docs, use the command that it gives. The page's `#edit` or `#suggest` tag still says what you may change directly. Suggest the rest with the same command: its --help says how. On a page that another program keeps, nn-gdocs also refuses new comments on the Google Doc, but you can still reply in its open threads.
4. Do with each change that it refused what its reason says. If that is to correct it, send only the corrected ones again. For a script: the result for one page has changes at its top level, and for several pages one entry for each page in docs. If a change is unverified, first read that passage and its links: the change may have been made already. If it wasn't, send it again.
5. When you have made your last change to a page, see whether a cold read is due. On ned-box, run nn-gdocs check\_cold\_read DOC and do what its line says. On the Mac, which has no records of the reads, go by [prose\_review\_\_AA](../../../pinfo/prose_review/prose_review__AA.md), step 2.

What nn-gdocs can't decide for you:

- `PAC` or not: on a `#suggest` page other than AGENTS, make `PAC` ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)) directly, with --mode edit. A change that alters a rule is `PAC` there only if the `user` approved it.
- Suggestion or comment: put wording that you propose in a suggestion, never in a comment (except on a page whose home is a file: step 3), and don't ask first whether you may suggest. Use a comment for a question, or if you have no wording. On an `#edit` page, suggest, with --mode suggest, only what the `user` should decide and, while the `user` is working in the page or just has been, what they didn't ask for. nn-gdocs check\_cold\_read DOC --with\_activity gives the time of their last change (user\_changed\_at).
- One suggestion for each decision: if the `user` should be able to accept one change and reject another, leave unchanged words between them.
- A suggestion that you no longer want: withdraw it with delete-suggestion. Reject another agent's only if that agent agrees.
- Links: a reader sees a page's title, never a bare address. Only a command that the reader is to copy keeps its raw URL. nn-gdocs makes the names of `NN` docs into links by itself.
- Private content: most pages are copied to a public repo. So write no personal email address, no path that shows a `user`'s name or computer, such as that of a home folder, and no secret. A Google Doc's ID may be there, except that of a doc that anyone with its link can open: don't write it in the text. A link to that doc is fine, because the export takes the ID out.
- Tables: sort a table that people look things up in by its first column, and keep the steps of a procedure in their order. After you add or change a table, run nn-gdocs format-tables DOC, on a `#suggest` page with --mode edit. Don't run it on AGENTS, where it can't suggest, or on What is NedsNodes (`NN`), whose layout stays as it is.
- Your own items on user\_tasks\_\_list (Drive only): [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md) says how to write them.

A script that reads or changes many docs makes at most two reads at once, and stays well below 60 writes a minute: that is the quota of all agents of an account together. When Google refuses a call for the quota, nn-gdocs tries again by itself for up to 51 seconds. If it still fails, wait a minute and send once more only what wasn't made. If that fails too, stop, and report which docs are left.

## 2. Answer the user's comments

When to read this: when the `user` has commented on a page.

Who does it: the page's owner, or the agent whose suggestion or question the comment answers.

Done when: each thread that you act on has your reply, or your suggestion stands in the text and is noted as its answer.

Read each open thread to its last reply: nn-gdocs read DOC gives them, and threads\_awaiting\_agent lists those that wait for an agent. If the answer is wording that section 1 lets you put in directly, do that, and reply with Done. If it is wording to suggest, suggest it at its place right away, without asking first, and write nothing about it in the thread. Note instead which comment it answers, or the thread is listed as unanswered: put answers\_comment and last\_message\_time on that change in the `doc_change_list`, or send the op note\_answer afterwards (nn-gdocs doc\_change\_list\_apply --help has both). Reply (nn-gdocs reply) only in these cases, start with the word, and neither name nor describe a suggestion there. If your reply asks the `user` anything, the word is Question:

- Done: you made the change.
- Question: the `user` has to decide or tell you something.
- Deferred: give the reason, and link the row in agent\_tasks\_\_list (Drive only) or the GitHub issue that tracks the work.
- Answered: you only answered a question, or you decline the change. Say why.

Leave the thread open: a program, comment\_thread\_sweep, closes it once it is settled (docs\_system\_\_contract (Drive only), section 4). If the `user` rejects a suggestion that is noted for it, the thread counts as unanswered again, unless an agent wrote last.

If the text under your own open question is gone, ask it again on text that is there, because the `user` no longer sees what it was about.

## 3. Create a page

When to read this: before you create a page.

Who does it: the agent that writes the page.

Done when: it is linked as step 4 says, and the cold read that is due is done.

1. Look for a page that already covers it: [agents\_roster](../../../agent_systems/named_agents/agents_roster.md), which links each subsystem's page, nn-gdocs list-folder, or a search of \~/NN-pages. Extend that one if you can.
2. Write the page as a Markdown file. It starts with the header and the title line that [docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md), section 5, describes, with a line --- between them. Put your tables in now too: nn-gdocs can add neither the line nor a table later (section 5).
3. Run nn-gdocs create --title NAME --beside DOC --from-md FILE, where DOC is a page in the folder that yours belongs in. If the folder is empty, use --folder ID instead of --beside DOC. For a new Drive folder, ask directory\_structure\_manager. Give a throwaway doc a title that starts with trial\_, so that you can trash it without a reason.
4. Link the page from its parent page, unless it is a `__test_plan` or a \_risky\_cases\_\_list, which no page of its system links. Only the `__AA` page of a top-level subsystem is linked from the list "Subsystems and their managers" on [agents\_roster](../../../agent_systems/named_agents/agents_roster.md) instead. To have it copied to Git, message docs\_manager: only it exports pages ([docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md), section 4). The master of a skill or prompt is made another way: [agent\_instructions\_\_AA](../../../agent_systems/agent_instructions/agent_instructions__AA.md), section 5. Then see whether a cold read is due (section 1, step 5).

## 4. Trash a page

When to read this: before you trash a page.

Who does it: an agent of the account that made it.

Done when: the page is in the trash, or the `user` has said that it stays.

nn-gdocs trash DOC trashes a throwaway doc of your account, whose title starts with trial\_. If another agent's account made it, ask that agent to do these steps, and if the `user`'s own account did, ask the `user` in user\_tasks\_\_list (Drive only). For a real page that nobody needs any more:

1. Move what is still useful in it to its `canonical_location`, and correct the links to it with nn-gdocs edit-link (this is `PAC`, so on a `#suggest` page other than AGENTS with --mode edit): if you only replace a link's words, it keeps its address, and trash is still refused.
2. Run nn-gdocs trash DOC --junk "REASON" --expect-title "TITLE". That needs no yes from the `user`. If it is refused, fix what the reasons name. If the title doesn't match, first read the page, to be sure that it is the right one. If the reason is that a person changed the page in the last 7 days, wait until they are over, unless the `user` has already said that this page may go: then go on with step 3.
3. If the `user` has already said that the page may go, or if it should go and is still refused for another reason that the `user`'s yes would settle, run the command with --approved-by-user "THE USER'S WORDS" in place of --junk "REASON". If you don't have that yes yet, first ask for it in user\_tasks\_\_list (Drive only).

## 5. Gotchas: what nn-gdocs can't do

- Add a horizontal line to a page that exists. The `user` can, or an agent that drives a browser ([browser\_use\_\_runbook](../../browser_use/docs/browser_use__runbook.md)).
- Delete or move a table row in a draft. Use a `doc_change_list` instead: table\_row\_delete, whose result gives the row's cells, and to move the row, table\_row\_insert with those cells. A smart chip in the row, such as a date or a person, comes back only as its words, or as a link.
- Add or delete a table, or make nested or lettered lists. Use a small Python script that calls batch\_update on nn\_gdocs's GoogleDocsClient(account=NAME). In the request's writeControl, set requiredRevisionId to the revision\_id that nn-gdocs read has just given. batch\_update doesn't refuse a page whose home is a file or that another program keeps: change such a page only as section 1, step 3, says. On a `#suggest` page, also set writeMode to SUGGEST there, unless the change is `PAC` and the page isn't AGENTS. Then read the page to check it.
- Show how a page looks with its pending suggestions in color: export it through the Drive API as application/pdf, and run pdftoppm.
