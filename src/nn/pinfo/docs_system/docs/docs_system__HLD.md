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
