Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [docs\_system\_\_AA](../docs_system__AA.md)

To change how docs\_system itself works (its rules, code or tests), also read: docs\_system\_\_contract (Drive only)

---

`NN`'s docs system: why it is built this way

For whoever changes how `NN` keeps its docs. The rules themselves are in [docs\_system\_\_AA](../docs_system__AA.md).

## 1. What We Aim For

The docs are meant to be a complete information architecture that agents can use easily and mostly maintain themselves. It is built more like code than other information architectures, and somewhat recursive: an overview may contain sections that link to overviews of their own or, for a narrow subject, to one doc of another kind.

## 1a. The Parts, and What Starts Each

All belong to docs\_manager. docs\_system\_\_contract (Drive only) says what each promises.

- pages\_folder\_update runs all the time on ned-box. It copies pages from Google Docs to files, and tells owners what the `user` typed (4a, 4c).
- page\_change is run by an agent that changes a page whose home is a file (4b).
- google\_docs\_from\_files\_update brings the Google Docs of those pages, and of the pages whose home is the page server, up to date with the files. page\_change starts it, and so do moved\_pages\_update, page\_home\_move and a timer (4b).
- moved\_pages\_update runs all the time on ned-box. It copies each change of a page whose home is the page server into the page's file, which is only a copy then: its first line has the command that changes the page on the server, and page\_change refuses the page. Only docs\_manager runs page\_home\_move, which moves a page from its file to the page server, or back to its file.
- docs\_export copies pages from Google Docs to Git. Only docs\_manager starts it (4).
- plain\_text\_masters\_export copies prompts and skills from their Google Docs to Git. An agent starts it.
- doc\_header\_sweep checks headers, and writes owners to Drive (5). Timers start it.
- comment\_thread\_sweep and dead\_thread\_sweep close and delete finished comment threads. Timers start them.
- citation\_check is run by an agent that wants to know whether a source has a quote.

## 2. Why Prose, Code and Data Go Different Ways

Each kind of text has its own risk, its own place, and its own way of being checked. So the three don't share one heavy process of pull request, tests and merge: a doc can change in minutes, while a program or a prompt, which runs or is obeyed as it stands, is reviewed and tested first, even if its text is written in a Google Doc. Section 11 of [docs\_system\_\_AA](../docs_system__AA.md) says what each kind needs.

## 3. Why Our Docs Are Google Docs, Not Markdown Files in Drive

Since October 2026, Google Docs can also open and edit a .md file that lies in Drive. We keep our docs as Google Docs, for two reasons:

- Agents can't edit such a file together with the `user`. Google's Docs API refuses every change to it, so an agent can't make a suggestion or change one sentence; it can only upload the whole file again. In our test on 2026-12-13, an upload from an old copy silently erased another writer's line. A comment made through Drive's API isn't tied to its words the way a comment in a Google Doc is.
- Google Docs has formatting that Markdown lacks, such as colors, spacing and well laid out tables, which the `user` wants for docs.

Such a file could suit plain text that one program writes and people only read. Only the API was tested, not what the Docs screen offers or saves.

## 4. Open Question: When to Export (`#open-question`)

Most pages have their Google Doc as their home, the others a file (section 4b) or the page server, which keeps every change with its number and its author. The copies in Git are a snapshot that nobody edits. Today the agent docs\_manager starts each export, for all pages from their Google Docs. Agents read \~/NN-pages (section 4a). Two kinds of reader still use the copies in Git: the reviewers that the `merge gate` starts, and named\_agent\_start, which takes each named agent's start pages from origin/main (agent\_start\_docs\_\_HLD (Drive only)). So docs\_manager exports at least once a day until both read the current pages. After that, a page needs a copy in Git only if people on GitHub, code or tests read it. Still open: how the reviewers get the current pages, which pages need a copy after that, and what triggers their export.

## 4a. Why Agents Read Pages from Files (pages\_folder\_update)

pages\_folder\_update copies every page whose home is its Google Doc, except test plans and risky cases (below), to \~/NN-pages on ned-box, where the other pages have their home (section 4b), so that agents can read and search all of them there. AGENTS sends all agents there. The reviewers that the `merge gate` starts can't see the folder, so they read the copies in Git.

- Why: agents need to search all pages at once, and the copies in Git are as old as the last export.
- Why one flat folder: a link \[\[TITLE\]\] then leads straight to TITLE.md, and moving a doc in Drive breaks nothing.
- Why a folder of its own and not main: each agent works in its own, often old copy of main, and a change on main needs a pull request. Why ordinary .md files and no kind of our own: hooks can step in when an agent reads or changes one, in Claude Code and Antigravity (tried 2026-12-30; Codex untried).
- Why \[\[TITLE\]\] and few backslashes, and not the Markdown of the export: a search for a name must find it, and agents know this form from nn-gdocs.
- Why test plans and risky cases have a folder of their own, \~/NN-closed-pages, beside \~/NN-pages and not in it: a search in a shared folder would show them to agents who may not read them ([test\_systems\_\_runbook](../../../test_systems/docs/test_systems__runbook.md) says who). No block is built, because from 2026-12-28 to 30 it happened only once that a coder opened such a page.
- Why the first line says that the file is a copy: every AI sees it, while hooks differ between AIs. An agent that edits a copy anyway finds it undone, and Git keeps the edit.
- Why it compares the whole folder every hour: what the change feed or a failed run missed doesn't stay missed.

## 4b. Which Pages Move Their Home to Files, and How

The home of a page is where agents change it. Agents never change a copy. Most pages still have their Google Doc as their home. Pages that the \`user\` doesn't use move to files in \~/NN-pages, or \~/NN-closed-pages for test plans, one group after another; pages\_with\_file\_as\_home.json lists those that have moved. The measurements are of 2026-12-29 and 30.

- Why move: the \`user\` opens hardly any of the pages, and wants the others in Markdown if that makes them much cheaper to edit. A read costs about the same tokens either way. The savings are in the work around the pages: 202 of 984 commits in ten days were to the Google Docs tools. Drive also keeps only a few versions a day and shows all Claude agents as one account, while a file can have one commit for each change, with the agent's name.
- Why not every page: in a Google Doc the \`user\` can type, comment and decide on suggestions. So a page keeps it as its home if it is tagged `#suggest`, if the \`user\` has typed, commented or decided in it since 2026-12-27, or if it is the \`user\`'s own text: about 15 pages. The others move, also if the \`user\` used them before that. Agents hardly use comments and suggestions among themselves.
- Why one command, page\_change, makes every change to a file that is a page's home, and any other edit is undone: it takes a lock, refuses text that isn't there exactly once, and commits under the agent's name. So no page is lost, and each change can be undone and shows who made it.
- Why contracts and test plans go first: the \`user\` has never touched one, and they are over half of all text. The first quarter of them, chosen by lot, moves before the rest. Test plans keep a folder of their own (section 4a).
- Why the Google Doc of such a page is kept up to date by a program (google\_docs\_from\_files\_update), and not made only when somebody wants a link: cold reads, docs\_export, the comment sweeps and old links go on using the docs. page\_change runs it right after its commit and waits up to 60 seconds for it, because a cold read started right after a change would otherwise read the old text. If the update fails, the change to the file stands, and page\_change warns that the doc may be behind. The program compares the doc's export with the file, because the file was once such an export, so both have one form (on 2026-12-30, all 25 contracts and test plans without an open suggestion were the same, line for line). It first compared the file with a draft of the doc (the editable copy that nn-gdocs doc\_draft\_save makes), which has another form of links, marks and list items: each review found one more difference that needed a rule of its own. The draft is now only used for writing, line by line.
- Why google\_docs\_from\_files\_update never overwrites a text that it didn't write: until there is a merge, only the page's owner can tell what the `user` meant. The owner gets the difference, carries it into the file, and then runs the program with --replace\_typed\_text, so that the doc gets the file's text.
- Why an agent that gives the \`user\` a link to a page whose home is a file links to a Google Doc of it: the \`user\` reads and edits there, also on the phone. Each page has one such doc for good, so that old links keep working. It isn't a .md file in Drive, for the reasons in section 3.
- \`#aspirational\`: Why an edit of the \`user\` there is merged against the last common version: whoever compares only the two texts can't tell a line that one side added from a line that the other side deleted. The merge waits until the \`user\` has been quiet for a few minutes. A mini-agent helps only where both sides changed the same place. Code then checks that what the \`user\` added is in the file and that what they deleted hasn't come back; if not, the page's owner decides.
- \`#aspirational\`: Why agents go on changing the file directly while the \`user\` edits the doc: both sides will rarely change a page at once. Each case in which both changed the same place is logged. After the first two cases, or after one that went wrong, docs\_manager looks whether agents' changes should be suggestions after all.

## 4c. Why Owners Hear What the User Typed (pages\_folder\_update)

When the \`user\` types in a Google Doc, the page's owner gets the changed passages, before and after, and makes the changes that follow from it: in that page with suggestions, and in other pages directly or with suggestions, as their `#edit` or `#suggest` tag says.

- Why suggestions and not questions: the \`user\` finds it easier to judge a change that is shown as a suggestion than one that is described in a comment.
- Why pages\_folder\_update does it: it reads each changed page anyway, so nothing else has to watch the pages.
- Why it waits until the \`user\` has been quiet for about two minutes: one message then holds everything, and no suggestion lands in a paragraph that is still being typed.
- Why each write by nn-gdocs is recorded on ned-box: Google names only the last editor of a version, and reports a change made through its API only after about three minutes. The record says at once that an agent wrote.
- Why the owner sometimes gets a warning that some words may be an agent's: if both wrote between two reads, nothing shows whose words are whose. Rules that guessed it from times failed in one rare order of events after another. So the program sends the whole difference and says so: a warning too many costs less than a lost edit of the \`user\`. An agent's write alone sends nothing, because otherwise each owner that answers with a suggestion would get its own words back two minutes later. The message has a command that shows the page's versions one by one, because agents' words can fill most of it.
- Why a second message asks for a review of the whole page, after more than 100 words and 10 quiet minutes: on 2026-12-30 an owner waited because the text looked unfinished, so the `user` had to ask for the review. Now a program decides when a text counts as finished, not the owner. Only the `user`'s own versions count, because an owner's suggestions would otherwise bring a review of its own words.
- For a page whose home is a file, google\_docs\_from\_files\_update sends the message, after 10 quiet minutes, and the owner carries the words into the file (section 4b). Once there is a merge, the message goes out after it, so that the owner finds the words in the file. The owner answers the `user` with a comment in the Google Doc, and changes the page itself only in the file, without suggestions in the doc.

## 5. Why the Header Is Short, and Owners and Dates Are in Drive

A doc's header shows only what the `user` needs to see. The owner, the last full review, the `user`'s approval and the agents that hear about the `user`'s edits are needed only by agents and programs, so they are in Google Drive's file properties.

- Drive and not a database of our own: the values stay with the doc when it is renamed or moved, one call lists all docs with their values, and there is no server to run, back up and reach from both machines. A database would be better only for a full history, long values or searches across many fields: a property holds at most 124 bytes, a doc has at most 30 of them, and Drive keeps no history of them.
- The line for whoever uses a system says "To use or change SYSTEM, read:", and not "If you only use SYSTEM", because "only" makes agents that change the system skip its pages on use. With "only", 11 of 20 fresh agents that had to change a system opened such a page; with "use or change", all 20 did (2026-12-28).
- There is one tree of pages, and not a branch for users and one for authors: the same agent often uses one system and changes another within the hour. As labels on links, "users" and "authors" misled too: 10 of 20 fresh agents that only used a system opened its design pages, because whoever writes a page takes itself for an author. With "use" and "change", none did (2026-12-28; the agents only said what they would open).
- An approval and a review are stored with a fingerprint, a short code worked out from the text below the header, which shows whether that text has changed since. Where only the time was recorded, as for approvals given before there were fingerprints, there is none, so nobody can tell. A review's fingerprint includes the pending suggestions, an approval's doesn't. A fingerprint never withdraws an approval: whether a page is approved is decided by the tag in its header.

## 6. Why an HLD Has the Sections That It Has

The sections that [HLD\_writing\_\_runbook](./HLD_writing__runbook.md) lists are taken from what good technical designs of other projects share: a short top page with the parts and a link to each, one normal operation followed through them, and ways not taken beside what they concern. No study that we found has tested such a list, or the length at which a page should be split.

- In a trial of ours (2027-01-01), agents that reviewed a system from its page alone answered 96% of eight questions right with a page in this form, and 74% with the old one. Most of that difference came from outdated facts on the old page, and from proposals written there as facts. Agents that prepared a change did equally well with both.
- Not taken: full templates, such as arc42's twelve sections. Sections get filled only because they are listed: one project that uses arc42 calls its own list of risks "a bit artificial".

## 7. Not Built Yet

- An export that starts by itself, and current pages for the reviewers that the `merge gate` starts (4).
- The merge of what the `user` types in the Google Doc of a page whose home is a file (4b). Until then, the page's owner carries it over by hand.
