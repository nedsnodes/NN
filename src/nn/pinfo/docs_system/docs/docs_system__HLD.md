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

The Google Docs are the source, and their copies in Git are a snapshot that nobody edits. Today the agent docs\_manager starts each export. It is to become automatic. Still open, and deferred until the whole plan is written: what triggers an export, and how the Google Docs and the Markdown files are kept in sync.

## 5. Why the Header Is Short, and Owners and Dates Are in Drive

A doc's header shows only what the `user` needs to see. The owner, the last full review, the `user`'s approval and the agents that hear about the `user`'s edits are needed only by agents and programs, so they are in Google Drive's file properties.

- Drive and not a database of our own: the values stay with the doc when it is renamed or moved, one call lists all docs with their values, and there is no server to run, back up and reach from both machines. A database would be better only for a full history, long values or searches across many fields: a property holds at most 124 bytes, a doc has at most 30 of them, and Drive keeps no history of them.
- An approval and a review are stored with a fingerprint, a short code worked out from the text below the header, which shows whether that text has changed since. It never withdraws an approval: whether a page is approved is decided by the tag in its header.
