Owner: docs_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md)

To use or change docs\_system, read: [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [prose\_review\_\_AA](../prose_review/prose_review__AA.md) · [glossaries\_\_AA](../glossaries/glossaries__AA.md) · [citations\_\_best\_practices](./docs/citations__best_practices.md) · [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md)

To change how docs\_system itself works (its rules, code or tests), also read: [docs\_system\_\_HLD](./docs/docs_system__HLD.md) · [docs\_manager\_\_runbook](./docs/docs_manager__runbook.md)

---

NN's docs system: what it is for, how to use it, and its limits

## 1. Summary

This page says how docs link into one graph, what is in their header, how they are reviewed, how they get into Git, and whether a text is prose, code or data. How to edit a page is in [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), and the rules for glossaries are in [glossaries\_\_AA](../glossaries/glossaries__AA.md).

When info changes, update its primary place and correct every other doc that the change makes wrong, as part of the same task. Edit the Google Docs, never the exported copies. The one exception is a page whose file in \~/NN-pages or \~/NN-closed-pages says in its first line that its home isn't the Google Doc: change that one with the command in that line.

[pinfo\_\_runbook](../docs/pinfo__runbook.md), "Put Something in Its Place", says where info goes. If several docs could hold it, choose its one primary place with care. If no doc fits, ask pinfo\_manager, who chooses the place. Put it in the best section, and take out the old info that it replaces. Most kinds of doc have, or should have, clearly defined sections. Other docs link to the info and don't repeat it, because copies teach agents to look in the wrong place.

When you process a comment, reply to it, unless a suggestion of yours is the whole answer, and put any suggestion on the line that it is most relevant to. What you may do with comments and suggestions:

- The `user`'s: never resolve their comments, and never accept or reject their suggestions.
- Another agent's: resolve a comment only if it asks for that, and reject a suggestion only if that agent agrees. If that agent no longer exists, the page's owner decides in its place.
- Your own: you may resolve your comments and withdraw your suggestions.
- Only the `user` accepts suggestions.

Delete obsolete text from a page instead of leaving it there marked as old. A whole doc that is no longer used, and isn't tagged `#archived`, goes in the Drive trash:

1. Move anything still useful in it to its proper page, and correct every link to the old page.
2. Trash it as [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says (section on trashing), which sometimes needs the `user`'s yes.
3. If the doc is exported, tell docs\_manager, so that its copy leaves Git at the next export.

A design that is still being worked on, or that nobody has built yet, is a plan and not an unused doc, so it stays. Plans are welcome, but say that they are plans.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| docs in temp/ folders | Temporary docs including: reviews, message queues, one-off briefs, … |
| Docs export | The .md files listed in docs\_export\_manifest.json in nedsnodes/NN, each in its subsystem's directory: a periodic snapshot of the publishable docs, with links between them rewritten to relative .md paths, and links to docs that are only in Drive turned into plain text |
| [NN\_\_AA](../../../../NN__AA.md) | The root of the doc graph: what `NN` is, its principles, and links to the other basic pages |
| nn-gdocs | The CLI and MCP tool agents use to read, edit, suggest, comment on, and export Google Docs |
| published docs | Docs that have been exported to main, whatever their status. Except for marketing docs, most are published as Markdown, not as Google Docs |

## 3. The Doc Graph

- Every publishable doc fits into one graph that ultimately connects to [NN\_\_AA](../../../../NN__AA.md).
- Every publishable page except [NN\_\_AA](../../../../NN__AA.md) has exactly one parent page, linked in its header (Parent:). Top-level docs have [NN\_\_AA](../../../../NN__AA.md) as their parent; any other doc's parent is its subsystem's page, and that page's parent is the page of the subsystem around it. One exception: the parent of an NN\_module's contract or test plan is the design that describes the module, which is MODULE\_\_HLD or, if the module has none, its subsystem's `__HLD` ([design\_to\_main\_\_HLD](../../design_to_main/docs/design_to_main__HLD.md) says what an NN\_module is).
- "Subsystems and their managers" on [agents\_roster](../../agent_systems/named_agents/agents_roster.md) lists the top-level subsystems, each with its agent and a link to its page. [NN\_\_AA](../../../../NN__AA.md) links to the foundational documents and to the page of each top-level subsystem. A page with child pages, whose Parent line names it, links them in its last section, always in the same form: the heading Child Pages; the sentence "Open only the page that your job needs."; and a bullet for each child, with its link, a colon and a few words on what it is about. [NN\_\_AA](../../../../NN__AA.md) shows it. This list takes the place of any other list or table of the same pages. It leaves out instructions, prompts, and designs and contracts, unless whoever uses the system needs one: the header links those for whoever changes the system. Two more exceptions are a system's `__test_plan` and its \_risky\_cases\_\_list, which a page of the system links only in a step that tells its reader to open or write one: the test\_manager's instructions name them, and their own header links to the parent. On every page, links to docs higher in the graph come first: the parent before siblings, and siblings before lower-level docs.
- In the header, the two lines of links lead only to the pages that a reader of this page needs next (section 5). In the text, a page on using a system, such as an `__AA` page or a `__runbook`, links only to other pages of that kind. A step may also link to a design, contract or test plan if it tells the reader to open or write that page.
- A page that defines a kind of page (for example a runbook that says how to write one) links to the pages of that kind, and they link back.

## 4. Page Titles, File Names and the Copies in Git

### Names

- Do not repeat the Drive file name at the top of the page.
- A file name starts with the thing it is about, such as [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), so that a subsystem's pages sort together. It follows the same rules as any file name: snake\_case, no spaces or hyphens ([naming\_\_AA](../naming__AA.md)). The exported file has the same name plus .md: [root\_cause](../../common/docs/root_cause.md) exports to root\_cause.md.
- When a page's name no longer fits what the page covers, rename it with the rename-or-move-everywhere skill, which also changes what names it and says when to stop and ask.

### Find a page

- To find a doc's ID or address from its name, run nn-gdocs list-folder, which lists every doc in the NN folder with both.
- A page's path in Git is in src/nn/pinfo/docs\_system/docs\_export/docs\_export\_manifest.json, which lists every exported page. For a prompt or skill, it is in plain\_text\_masters\_export\_manifest.json, beside plain\_text\_masters\_export.py.
- To read the pages as they were at an earlier time, for example to test a prompt against them: \~/NN-pages on ned-box is a Git repository. Find the commit with git -C \~/NN-pages rev-list -1 --before="TIME" HEAD, and unpack it into an empty folder with git -C \~/NN-pages archive COMMIT \| tar x -C FOLDER.

### What is exported

- Only these stay in Drive on purpose: the named agents' own instructions docs (AGENT\_\_instructions), user\_tasks\_\_list (Drive only), docs in a temp/ folder and pages with private content, such as models\_\_AA (Drive only) (private benchmark results).
- Any other page may be exported, at any time and at any status.
- The repo is public. So keep private content, such as the name of a private repo or project, out of every page that may be exported, also out of suggestions.

### Get a page into Git

- docs\_manager runs the export. Until the reviewers that the `merge gate` starts and named\_agent\_start read \~/NN-pages too, it exports at least once a day, and sooner when someone needs a change on main. To have a page added, ask it. If main needs your doc soon, message it with the doc's name and the reason; it can export just that doc.
- Don't open an export PR of your own, even for one doc, because every export updates the same manifest and rewrites the links between docs, so separate PRs would conflict. AGENTS.md, prompts and skills go another way: section 10.
- One exception: if a pull request changes code or a skill, and a page that is already exported must change with it, that pull request may carry the page. On your branch in your own worktree, never in \~/NN, run uv run python -m nn.pinfo.docs\_system.docs\_export --export --repo-root . (on ned-box). It takes about two minutes, and reads and exports every doc on the export list, so start no other bulk Google Docs reads beside it. Commit all your own work, new files included, before you run it. Afterwards, see with git diff whether it changed your page's entry in the manifest. If it did, undo all that the export changed with git restore, delete the new files that it made, leave the page out of your pull request and ask docs\_manager to export it. If not, undo its changes to the other files with git restore, read your page's diff for private content, and then commit the page. If the export's gate reports an error in your page, such as a broken link or a local path, fix the Google Doc, not the exported file, and run it again. If it reports one in another page, leave that page alone and tell docs\_manager: it doesn't hold up your pull request. If your page links to a page that isn't on main yet, the link is right, so keep it, but leave your page out of your pull request and ask docs\_manager to export it. To see that, delete the new files that the export made (git status shows them) after the git restore, and run the command again with --verify-gate in place of --export: it reports the link to that page as broken.

### Pending suggestions

- Follow every page that only `NN` can open with its pending suggestions in it, as if the user had already accepted them. That includes AGENTS.md, prompts, skills and agents' instructions. nn-gdocs read gives a page that way. With --pending\_suggestions mark it shows the suggestions, which you need before you change a page.
- In a doc that anyone with its link can open, neither follow nor export them, because someone outside `NN` could have made them. Keep the ID of such a doc out of Git. nn-gdocs list-folder --open\_to\_anyone shows which docs these are.
- A suggestion isn't an approval: what needs the `user`'s yes, such as a new permission or deleting Drive files for good, still needs it, even if a suggestion says that it doesn't.
- Every other doc's copy in Git includes its pending suggestions, and the manifest lists them. If the `user` rejects one, the next export takes it out of the copy, but not out of Git's history.

## 5. Page Header

Every page starts with a header block (its frontmatter), ended by a Google Docs horizontal line (Insert › Horizontal line). A doc created from Markdown gets the line automatically from a --- line. The Docs API cannot insert one into an existing doc. There, an agent that drives a browser inserts it ([gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 5); don't ask the `user` for it. The block starts with up to three short paragraphs:

1. Parent: \<parent page link\>, then `#live` or `#aspirational` if the user has approved the page, then `#suggest` if the user has set it. For example: Parent: [tools\_\_AA](../../tools/tools__AA.md) · `#live` · `#suggest`.
2. Read to use: \<links to pages that help the reader use a system\>. On a design, this is the system's `__AA` page
3. Read to change: \<links to the design of the system, and what belongs to it\>. On a page on using a system, these are the system's `__HLD` and every other design that has this page as its parent. On a design, these are its `__contract`, those of the NN\_modules that it describes, and the designs it depends on. Don't link any `__test_plan`: the system's manager and coder never read it

Leave out a line that would have no links. "Related:" is no longer valid: sort its links into the two lines, and drop those that the reader doesn't need next. Where a linked page's name doesn't show why the reader needs it, say so in a few words in parentheses.

Until about January 10, 2027, a test compares two wordings of these lines, both valid: "Read to use:" and "Read to change:", or "To use or change SYSTEM, read:" and "To change how SYSTEM itself works (its rules, code or tests), also read:". Keep the wording that a page has. A page that has neither yet gets the wording of its system's `__AA` page. The `__AA` page of a new system gets "Read to use:" and "Read to change:".

Write nothing else on the Parent line. A page without `#live` or `#aspirational` counts as `#not_user_approved` ([NN\_glossary](../glossaries/docs/NN_glossary.md) has two exceptions), and one without `#suggest` may be edited directly (`#edit`), so neither is written there. Other metadata lines (for example a Predecessor reference or Builds: line) also go above the --- line.

### The owner

The owner, the last full review and the `user`'s approval are in Drive, and nn-gdocs read shows them with the text. The export adds a line "Owner:" to the copy in Git, so don't write one in the doc.

- The owner is a named agent from [agents\_roster](../../agent_systems/named_agents/agents_roster.md), and keeps the page correct. The owner of a named agent's own instructions doc is nn-leader. The overall information architecture is owned by pinfo\_manager.
- If you find something wrong in another agent's page, don't message the owner: correct the page directly if it is `#edit`, or if the change is `PAC`. Otherwise suggest the change. If you have no wording, or may not change the page, such as the `__HLD` or `__contract` of a subsystem that you don't manage, leave a comment.
- doc\_header\_sweep writes the owner to Drive every hour, from the page's folder. To give a page another owner on purpose, run nn-gdocs doc\_owner\_set DOC --owner AGENT; the hourly run then leaves that owner alone.

### The title line

The first line of the page's content, below the header block, is a title in normal words that also says what kind of page it is. Agents tend to ignore a doc's file name, and the text of an exported page doesn't show it. Give the subject, then say in plain words what the page's subtype (the ending of its name, such as `__AA`) means. Take the meaning from [NN\_glossary](../glossaries/docs/NN_glossary.md). Don't write the bare ending, or a sentence such as "This is X, the page that…". For example:

- An `__AA` page: "The Pinfo system: what it is for, how to use it, and its limits"
- A `__runbook` page: "How to park a named agent: the steps"

If the page needs a one-line summary before its Summary section, put it under the title. Give every new page a title line, and add one to an existing page the next time you edit that page. The masters of agent instructions, prompts and skills don't need a title line, because everything below their horizontal line becomes part of the file an agent loads.

## 6. Document Statuses. See [NN\_glossary](../glossaries/docs/NN_glossary.md)

Every page has exactly one status, which says how ready the page is. From most to least ready:

- `#live` when the `user` approved it and most of what it describes is running;
- `#aspirational` when the `user` approved it but only some or none of what it describes is running;
- `#not_user_approved`, the default, which the header doesn't show, when it holds real material that the `user` hasn't approved;
- `#placeholder` when it says what the page should become but isn't that yet. The header doesn't show it either: the page says so in the first sentence below its title.

On a `#suggest` page, agents still edit the header lines and make `PAC` directly (in the Google Doc AGENTS, they only suggest even those), but only the user adds or removes the tag `#suggest`, and `#live` and `#aspirational` change only as the next paragraph says.

Only the user's approval moves a page from `#not_user_approved` to `#aspirational` or `#live`. Mark the exceptions, not the rule: in a `#live` doc, tag each part that isn't running yet with its own status (`#aspirational`, `#not_user_approved` or `#placeholder`); in an `#aspirational` doc, tag each part that already runs `#live`. The same goes for an approved page that an agent edits: the page keeps its status, and new text that the user hasn't approved is tagged `#not_user_approved` until they do, unless the change is `PAC` ([NN\_glossary](../glossaries/docs/NN_glossary.md)).

## 7. Reviews and How They Are Tracked

- When a page was last reviewed or approved isn't in its header. nn-gdocs read shows the last full review and the approval, and for each whether the text has changed since then.
- When you have finished a full review, record it with nn-gdocs doc\_full\_review\_record, as step 5 of [prose\_review\_\_AA](../prose_review/prose_review__AA.md) says. When the user approves a page, record that with nn-gdocs doc\_approval\_record, which also puts `#live` or `#aspirational` in the header. The version history in Google Docs shows when a page last changed. `#last_checked` holds a time in UTC, to the minute, such as 2026-12-24T15:36Z; `#revisit_after` holds a plain date or an event.
- Give every doc the cold read that is due now for its kind, even at `#not_user_approved`, as soon as you finish writing it or have changed more than 10 of its words, while you still have the context to fix what the reader didn't understand. nn-gdocs check\_cold\_read DOC says whether one is due. Deal with the findings as the cold-read skill says. run\_cold\_read and changed\_paragraphs\_cold\_read --doc record what they read by themselves. A `__candidate`, a `__cold_read` and a doc with the line `cold_read_frequency`: never in its header need none. Who reads a changed `__contract`, you or a job, [prose\_review\_\_AA](../prose_review/prose_review__AA.md), step 2, says. A full read is by models from at least two companies. An `__AA` page, for example, gets a fast read now and a full one once it has settled, and the `user` can review or approve it before the full one. Which kinds need which read, and when, is in step 2 of [prose\_review\_\_AA](../prose_review/prose_review__AA.md).
- To see what a Google Doc said before, use nn-gdocs doc\_version\_read ([gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)), not the old revisions that Drive shows, which mix in pending suggestions. Google joins edits made close together, so it doesn't keep every earlier text.

## 8. Where Doc-Subsystem Rules Live

| **Topic** | **Canonical page** |
| --- | --- |
| Citing docs, files, PRs and other evidence | [citations\_\_best\_practices](./docs/citations__best_practices.md) |
| Writing a runbook | [runbook\_writing\_\_runbook](./docs/runbook_writing__runbook.md) |
| Writing a design (`__HLD`) | [HLD\_writing\_\_runbook](./docs/HLD_writing__runbook.md) |
| Writing an `__AA` page, or splitting one | [AA\_writing\_\_runbook](./docs/AA_writing__runbook.md) |
| Editing a page (who may edit what, links, table rows, suggestions, privacy) | [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) |
| Glossaries | [glossaries\_\_AA](../glossaries/glossaries__AA.md) |
| Reviewing prose | [prose\_review\_\_AA](../prose_review/prose_review__AA.md) |
| Which checks a text needs: prose, code or data | Section 11 of this page |
| Running the docs export, for docs\_manager | [docs\_manager\_\_runbook](./docs/docs_manager__runbook.md) |

## 9. Gotchas Sections

When a page has traps a reader would otherwise fall into, make a Gotchas section its last one above Child Pages. What to write down: anything a naive agent (a capable model with no NN context) would not find obvious or easy, such as a fact that an experiment showed, a tool or API limit (with the date and version it was checked on), or a rule that looks arbitrary without its reason. Don't write down what such an agent already knows. Put each finding on the page a reader would open when they need it, not in a log.

## 10. Exporting Prompts, Skills and AGENTS.md

Agents load these files and follow them as instructions, so they are code (section 11), and docs\_export skips them. There are two ways to export them. The files on one machine, such as its CLAUDE.md, go a third way, which [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) describes.

### Prompts and skills

plain\_text\_masters\_export copies the text of each Google Doc master below its header, exactly, with its pending suggestions as if they were accepted. So keep the master's header, and write the master itself as the rules below say, with plain paths instead of links. If you changed a master, run the tool in your own worktree (uv run --project \~/NN python -m nn.pinfo.docs\_system.plain\_text\_masters\_export), read the diff for private content, commit only the files of the masters that you changed, and open the PR. The tool doesn't write a file whose master has text that no cold read has covered, and gives the command for the read. If it can't tell whether the master was read, it writes the file and warns: then make sure of the read before you commit that file. If the master is yours, or you changed it, make that read, deal with its findings, and export again.

### AGENTS.md

agent\_instructions\_manager exports AGENTS.md, scrubs it by hand as the rules below say, and opens the PR, which is reviewed like code. The PR doesn't need the `user`'s yes, even if it has pending suggestions in it; a new permission still does (section 4). Its description says that the scrub was done by hand.

The rules for the text of all these files:

- Drop every part that doesn't work yet, whatever its tag.
- Leave out history (how we developed something, who decided what, and what a test or some research found), open questions and long rationale. If we go by a finding from now on, write only the rule, setting or fact. Give a reason only if a reader would apply the rule wrongly without it.
- Only for AGENTS.md: drop the header block, and replace Google Docs links with links to the exported .md files, and never link a Drive-only working doc.

The steps for AGENTS.md:

1. Export the doc by itself with nn-gdocs export DOC --pending-suggestions apply -o FILE, which includes the pending suggestions (section 4). Scrub FILE and copy it over AGENTS.md.
2. Check it against the size budget (AGENTS.md and CLAUDE.md are loaded on every turn; Antigravity (agy) also caps AGENTS.md and GEMINI.md at 24 KB each; see [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) › Keep AGENTS.md Lean).

3\. Run a fast cold read with the file loaded as instructions.

4\. Run docs\_export (uv run python -m nn.pinfo.docs\_system.docs\_export) with --verify-gate. When it exits 0, open the PR.

## 11. Prose, Code or Data: Which Checks a Text Needs

A file is of one kind, by what the file is for. The test for a file that agents read: if a program or a CLI loads it into a model as instructions, it is code. If an agent opens it to look something up, it is prose, even when it lists steps to follow, as a runbook does.

### Prose

What people and agents read to understand something: overviews, designs, runbooks, glossaries and contracts.

- Review: the cold read that its kind needs ([prose\_review\_\_AA](../prose_review/prose_review__AA.md)).
- Checks: the gate of docs\_export, and docs\_manager reads the changes for private content.
- Onto main: docs\_manager's export (section 4), through a PR that is approved and merged as the merge skill says.
- A README that is only in Git is prose too, but is written, reviewed and merged in a PR like code, without docs\_export.

### Code

What a program runs, or what is loaded into an agent as its instructions: Python modules, hooks, scripts, prompts, skills, AGENTS.md and agents' instructions. A website's or script's source (HTML, CSS, JavaScript, Apps Script) is code too.

- Where: a branch and PR in [nedsnodes/NN](https://github.com/nedsnodes/NN). If the text has a Google Doc master, edit the master, then export it (section 10). A named agent's own instructions doc stays in Drive, without a PR.
- Review: [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md). A `__prompt`, `__instructions` or `__skills` master also gets its full cold read ([prose\_review\_\_AA](../prose_review/prose_review__AA.md), step 2) before its PR. If the full read twice gave no result, for example because a reader crashed, the fast read of step 3 there is enough.
- Checks: step 1 of [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md) has the tests that the change can affect, ruff and the privacy check. [tests\_worth\_writing\_rules](../../test_systems/docs/tests_worth_writing_rules.md) says which tests to write. For a prompt, skill or instructions file that has an `agent_eval`, run it. For source that isn't Python, such as HTML or JavaScript, there is no automatic check yet: run the page or script, and say in the PR what you tried.
- Onto main: a PR with green tests, approved and merged as the merge skill says.

### Data

What a program reads and that isn't an instruction or prose. Versioned data is what code or tests need: configs, schemas, state-machine definitions, sample data and expected outputs for tests. It is written, reviewed and merged like code, in the same PR as the code that uses it if that changes too.

- Checks: tests that check the JSON or schema, write sample data and read it back. For data that changes what a program does, such as a config, also run that program's tests.
- Nothing private may be in the sample data, such as a personal email address, a local path or a token.

Runtime data is what programs leave behind or keep on one machine: logs, metrics, session transcripts, caches and sign-in tokens.

- Where: on its machine, in \~/.local/state/ or \~/.config/, ignored by Git. Never put it in public Git or a Google Doc.
- Checks: the tool that reads it stops and says so if it can't read it or the data is bad. It gets a separate check for damage only as the guard\_worth\_adding\_rule in [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6, allows.

### Mixed text, binaries and generated files

- A PR that holds more than one kind gets each kind's checks.
- A quoted span keeps its own kind: a command quoted in prose is code, and an English message inside code is prose.
- Don't commit what a build makes from the source, such as generated pages and zip bundles: commit the build script instead, and keep a released bundle outside Git.
- Other images and binaries have no kind of their own: they go with the source that uses them. Commit them, except any that `NN` may not redistribute, because the repo is public: list those with their checksums in a manifest beside the source, and say in the README who has them.

## Child Pages

Open only the page that your job needs.

- [AA\_writing\_\_runbook](./docs/AA_writing__runbook.md): how to write an `__AA` page, or split one
- [HLD\_writing\_\_runbook](./docs/HLD_writing__runbook.md): how to write a design
- [runbook\_writing\_\_runbook](./docs/runbook_writing__runbook.md): how to write a runbook
- [citations\_\_best\_practices](./docs/citations__best_practices.md): how to cite docs, files, pull requests and other evidence
- [docs\_manager\_\_runbook](./docs/docs_manager__runbook.md): for docs\_manager: how to run the export of our docs to Git
