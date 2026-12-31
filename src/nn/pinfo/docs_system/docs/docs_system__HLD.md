Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [docs\_system\_\_AA](../docs_system__AA.md)

To change how docs\_system itself works (its rules, code or tests), also read: docs\_system\_\_contract (Drive only) · [documentation\_expert\_\_HLD](../documentation_expert/docs/documentation_expert__HLD.md)

---

`NN`'s docs system: why it is built this way

For whoever changes how `NN` keeps its docs. The rules themselves are in [docs\_system\_\_AA](../docs_system__AA.md).

## 1. What We Aim For

The docs are meant to be a complete information architecture that agents can use easily and mostly maintain themselves. It is more like code than a traditional one, and somewhat recursive: an overview may contain sections that link to overviews of their own or, for a narrow subject, to one doc of another kind.

## 2. Why Prose, Code and Data Go Different Ways

Each kind of text has its own risk, its own place, and its own way of being checked. So the three don't share one heavy process of pull request, tests and merge: a doc can change in minutes, while a program or a prompt, which runs or is obeyed as it stands, is reviewed and tested first, even if its master is a Google Doc. Section 11 of [docs\_system\_\_AA](../docs_system__AA.md) says what each kind needs.

## 3. Why Our Docs Are Google Docs, Not Markdown Files in Drive

Since October 2026, Google Docs can also open and edit a .md file that lies in Drive. We keep our docs as Google Docs, for two reasons:

- Agents can't edit such a file together with the `user`. Google's Docs API refuses every change to it, so an agent can't make a suggestion or change one sentence; it can only upload the whole file again. In our test on 2026-12-13, an upload from an old copy silently erased another writer's line. A comment made through Drive's API isn't tied to its words the way a comment in a Google Doc is.
- Google Docs has formatting that Markdown lacks, such as colors, spacing and well laid out tables, which the `user` wants for docs.

Such a file could suit plain text that one program writes and people only read. Only the API was tested, not what the Docs screen offers or saves.

## 4. Open Question: When to Export (`#open-question`)

The Google Docs are the source, and their copies in Git are a snapshot that nobody edits. Today the agent docs\_manager starts each export. It is to become automatic. Until agents read \~/NN-pages (section 4a), there is an export at least once a day, because no agent should work from an old copy. After that, only what people on GitHub, code or tests read needs a copy in Git. Still open: which pages those are, and what triggers their export.

## 4a. Why Agents Read Pages from Files (pages\_folder\_update)

A program copies every page to \~/NN-pages on ned-box, and agents read and search it there.

- Why: agents need to search all pages at once, and the copies in Git are as old as the last export.
- Why one flat folder: a link \[\[TITLE\]\] then leads straight to TITLE.md, and moving a doc in Drive breaks nothing.
- Why \[\[TITLE\]\] and few backslashes, and not the Markdown of the export: a search for a name must find it, and agents know this form from nn-gdocs.
- Why test plans and risky cases have a folder of their own: a search in a shared folder would show them to agents who may not read them. No block is built: on 2026-12-28 to 30, a coder opened one once.
- Why the first line says that the file is a copy: every AI sees it, while hooks differ between AIs. An agent that edits a file anyway finds it undone, and Git keeps the edit.
- Why it compares the whole folder every hour: what the change feed or a failed run missed doesn't stay missed.

## 4b. Which Pages Move Their Home to Files, and How (\`#aspirational\`)

The home of a page is where agents change it. Agents never change a copy; what the \`user\` changes in one is merged into the home. Today each page's home is its Google Doc. Pages that the \`user\` doesn't use are to move to files in \~/NN-pages, one group after another. The measurements are of 2026-12-29 and 30.

- Why move: the \`user\` leans to Markdown "if 98% of the files I never look at, and it's significantly cheaper to edit them" (in chat with nn-leader, 2026-12-30). A read costs about the same tokens either way. The savings are in the work around the pages: 202 of 984 commits in ten days were to the Google Docs tools. Drive also keeps only a few versions a day and shows all Claude agents as one account, while a file can have one commit for each change, with the agent's name.
- Why not every page: in a Google Doc the \`user\` can type, comment and decide on suggestions. So a page keeps it as its home if it is tagged `#suggest`, if the \`user\` has typed, commented or decided in it since 2026-12-27, or if it is the \`user\`'s own text: about 15 pages. The others move, also if the \`user\` used them before that. Agents hardly use comments and suggestions among themselves.
- Why one command makes every change to a file: it takes a lock, refuses text that isn't there exactly once, and commits under the agent's name. So no page is lost, and each change can be undone and shows who made it.
- Why contracts and test plans go first: the \`user\` has never touched one, and they are over half of all text. They start with a quarter, by lot. Test plans keep a folder of their own (section 4a).
- Why an agent that gives the \`user\` a link to a page whose home is a file links to a Google Doc of it: the \`user\` reads and edits there, also on the phone. Each page has one such doc for good, so that old links keep working. It isn't a .md file in Drive, for the reasons in section 3.
- Why an edit of the \`user\` there is merged against the last common version: whoever compares only the two texts can't tell a line that one side added from a line that the other side deleted. The merge waits until the \`user\` has been quiet for a few minutes. A mini-agent helps only where both sides changed the same place. Code then checks that what the \`user\` added is in the file and that what they deleted hasn't come back; if not, the page's owner decides.
- Why agents' changes don't become suggestions meanwhile: both sides will rarely change a page at once. Each time both changed the same place is logged. After the first two, or one that went wrong, docs\_manager looks whether agents' changes should be suggestions after all.

## 4c. Why Owners Hear What the User Typed (pages\_folder\_update)

When the \`user\` types in a Google Doc, the page's owner gets the changed passages, before and after, and carries the change on, mostly with suggestions. \`#aspirational\`

- Why suggestions and not questions: "it's easier to see me in suggestion form than it is in comment form" (the \`user\` in chat with nn-leader, 2026-12-30).
- Why pages\_folder\_update does it: it reads each changed page anyway, so nothing else has to watch the pages.
- Why it waits until the \`user\` has been quiet for about two minutes: one message then holds everything, and no suggestion lands in a paragraph that is still being typed.
- Why each write by nn-gdocs leaves a mark on ned-box: Google names only the last editor of a version, and reports a change made through its API only after about three minutes. The mark says at once that an agent wrote.
- Why the owner sometimes gets a warning that some words may be an agent's: if both wrote between two reads, nothing shows whose words are whose. Rules that guessed it from times failed in one rare order of events after another. So the program sends the whole difference and says so: a warning too many costs less than a lost edit of the \`user\`.
- For a page whose home is a file, the message goes out after the merge, so that the owner finds the words of the \`user\` in the file. The owner answers in the Google Doc, and changes the page itself in the file.

## 5. Why the Header Is Short, and Owners and Dates Are in Drive

A doc's header shows only what the `user` needs to see. The owner, the last full review, the `user`'s approval and the agents that hear about the `user`'s edits are needed only by agents and programs, so they are in Google Drive's file properties.

- Drive and not a database of our own: the values stay with the doc when it is renamed or moved, one call lists all docs with their values, and there is no server to run, back up and reach from both machines. A database would be better only for a full history, long values or searches across many fields: a property holds at most 124 bytes, a doc has at most 30 of them, and Drive keeps no history of them.
- An approval and a review are stored with a fingerprint, a short code worked out from the text below the header, which shows whether that text has changed since. Where only the time was recorded, as for an approval from before, there is no fingerprint, so nobody can tell. A review's fingerprint includes the pending suggestions, an approval's doesn't. A fingerprint never withdraws an approval: whether a page is approved is decided by the tag in its header.
