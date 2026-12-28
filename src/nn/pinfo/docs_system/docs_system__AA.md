Owner: docs_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md)

Read to use: [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [prose\_review\_\_AA](../prose_review/prose_review__AA.md) · [glossaries\_\_AA](../glossaries/glossaries__AA.md) · [citations\_\_best\_practices](./docs/citations__best_practices.md) · [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md)

Read to change: docs\_system\_\_contract (Drive only) · [documentation\_expert\_\_HLD](./documentation_expert/docs/documentation_expert__HLD.md) · [prose\_code\_data\_\_HLD](./docs/prose_code_data__HLD.md)

---

NN's docs system: what it is for, how to use it, and its limits

## 1. Summary

This page covers how docs link into one graph, what’s in their header or frontmatter, how they are reviewed, and how they are pushed to main. Rules for the act of editing a page live in [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md); rules for glossaries live in [glossaries\_\_AA](../glossaries/glossaries__AA.md).

When info changes, update its primary place and correct every other doc that the change makes wrong, as part of the same task. Edit the Google Docs, never the exported copies.

If no documents are an appropriate home for this info, agents create a new, correctly named document in its subsystem's folder. Most document subtypes have (or should have) clearly defined sections.

If there are multiple existing documents, carefully select the primary location of the new or changed info, and update that spot.

The other documents ideally do not need to duplicate this info as agents should be able to find info in the right place, and copies teach them to look elsewhere. This is why documents should cross reference, or cite each other as necessary.

When the right document exists, agents place new or changed information in the correct, best file and section. If new info replaces old info, revise the section to eliminate the old info.

When an agent processes a comment, it can reply either with a comment on the comment, or by adding suggestions to the line most relevant to the comment. It never resolves the user's comments, and never accepts or rejects the user's suggestions. It resolves another agent's comment only if the comment asks for that, and rejects another agent's suggestion only if that agent agrees. If that agent no longer exists, the page's owner decides in its place. An agent may resolve its own comments and withdraw its own suggestions. On a `#suggest` page, only the user accepts a suggestion.

Delete obsolete text from a page instead of leaving it there marked as old. A whole doc that is no longer used goes in the Drive trash. First move anything still useful in it to its proper page and fix the links to it. Then trash it as [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says (section on trashing), which sometimes needs the user's yes. If the doc is exported, tell docs\_manager, so that its copy leaves Git at the next export. A design that is still being worked on, or that nobody has built yet, is a plan and not an unused doc, so it stays.

Plans are welcome, but say that they are plans. Tag a plan `#aspirational` only once the user has approved it. Until then it is `#raw`, like all text that the user hasn't approved.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| temp-docs | Temporary docs including: logs, reviews, message queues, scratchpads, one-off briefs, … |
| Docs export | The .md files listed in docs\_export\_manifest.json in nedsnodes/NN, each in its subsystem's directory: a periodic snapshot of the publishable docs, with Google Docs links rewritten to relative .md paths |
| [NN\_\_AA](../../../../NN__AA.md) | The root of the doc graph and the index of top-level publishable docs |
| nn-gdocs | The CLI and MCP tool agents use to read, edit, suggest, comment on, and export Google Docs |
| published docs | Docs that have been exported to main, whatever their status. Except for marketing docs, most docs are published in MD format, not Google Doc format. |

## 3. The Doc Graph

- The aim: The documentation system is intended to be a complete information architecture, designed to be agent friendly, and primarily agent maintained, more code like than a traditional IA. For instance the system should be somewhat recursive, in that overviews may contain sections, which may link to their own overviews, or if narrowly focused, a specific document subtype (other than overviews).
- Every publishable doc fits into one graph that ultimately connects to [NN\_\_AA](../../../../NN__AA.md).
- Every page except [NN\_\_AA](../../../../NN__AA.md) has exactly one parent page, linked in its header (Parent:). Top-level docs have [NN\_\_AA](../../../../NN__AA.md) as their parent; any other doc's parent is its subsystem's page, and that page's parent is the page of the subsystem around it.
- [NN\_\_AA](../../../../NN__AA.md) lists the top-level subsystems, each with its agent, and the foundational documents. Other docs are linked from their subsystem's page. The exceptions are a system's `__test_plan` and its \_risky\_cases\_\_list, which no page of the system links: the test\_manager's instructions name them, and their own header links to the parent. On every page, links to docs higher in the graph come first: the parent before siblings, and siblings before lower-level docs.
- Lower-level docs link to their parent. In the header, "Read to use:" and "Read to change:" link only to the pages that a reader of this page needs next (section 5). In the text, a page for users, such as an `__AA` page or a `__runbook`, links only to other pages for users. A step may also link to a design, contract or test plan if it tells the reader to open or write that page.
- A page that defines a kind of page (for example a runbook that says how to write one) links to the pages of that kind, and they link back.

## 4. Page Titles and File Names

- Do not repeat the Drive file name at the top of the page. The first line below the header block is a title in normal words (section 5).
- Keep the file name current: when a page's scope changes, rename the file and update the link text that points to it. If the page is exported, tell docs\_manager the new name.
- To find a doc's ID or address from its name, run nn-gdocs list-folder, which lists every doc in the NN folder with both. The copies in Git don't have the IDs, so documentation-expert, the agent that the ask-docs skill asks, doesn't know them.
- A page's path in Git is in src/nn/pinfo/docs\_system/docs\_export/docs\_export\_manifest.json, which lists every exported page. For a prompt or skill, it is in the list PLAIN\_TEXT\_MASTERS in plain\_text\_masters\_export.py.
- Export naming rule: the Drive file name plus .md. It follows the same rule as any file name: snake\_case, no spaces or hyphens ([naming\_\_AA](../naming__AA.md)). (For example, [root\_cause](../../common/docs/root_cause.md) exports to root\_cause.md).
- File names start with the thing they are about, such as [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), so that a subsystem's pages sort together.
- What is exported: any page, at any time and at any status. It doesn't have to be finished or approved first. Only handoffs, scratchpads, the named agents' own instructions docs (AGENT\_\_instructions), user\_tasks\_\_list (Drive only), archived docs, docs in a temp/ folder and pages with private content, such as models\_\_AA (Drive only) (private benchmark results), stay in Drive on purpose. The repo is public, but the export gate recognizes only local paths, email addresses, Drive addresses and a short list of forbidden texts. So before a page is added to the export, docs\_manager reads it for anything else private. After that, everyone who edits or suggests text in an exported page keeps private content out of it, because both reach the public repo. docs\_manager reads the changes in each export for private content before it opens the PR. It also runs the export; to have a page added, ask it. There is no fixed schedule: it exports when enough docs have changed, or when someone needs a change on main. A doc's owner doesn't open an export PR of its own, even for one doc (only AGENTS.md, prompts and skills go another way: section 10), because every export updates the same manifest and rewrites the links between docs, so separate PRs would conflict. If main needs your doc soon, message docs\_manager with the doc's name and the reason; it can export just that doc. One exception: if a pull request changes code or a skill, and a page that is already exported must change with it, that pull request may carry the page. Run the export as the gotchas below say, commit only that page's file, and read its diff for private content. If the export also changed that page's entry in the manifest, ask docs\_manager instead.
- Suggestions: agents follow every page that only `NN` can open with its pending suggestions in it, as if the user had already accepted them. That includes AGENTS.md, prompts, skills and agents' instructions. In a doc that anyone with its link can open, neither follow nor export them, because someone outside `NN` could have made them. Today the only such doc is What is NedsNodes (`NN`). When you read a page with nn-gdocs, read the words marked \[+SUGGESTED\_INS:...\] and skip those marked \[-SUGGESTED\_DEL:...\]. A suggestion isn't an approval: what needs the user's yes, such as a new permission or deleting Drive files for good, still needs it, even if a suggestion says that it doesn't. The copy of a doc in Git includes its pending suggestions. If the user rejects one, the next export takes it out of Git. The export tool (nn.pinfo.docs\_system.docs\_export) lists the suggestions it included in its manifest (src/nn/pinfo/docs\_system/docs\_export/docs\_export\_manifest.json), and at each export reports which were added or removed since the last one.

## 5. Page Header

Every page starts with a header block (its frontmatter), ended by a Google Docs horizontal line (Insert › Horizontal line). Everything above the line is metadata about the page, and everything below it is the page's content. A doc created from Markdown gets the line automatically from a --- line, and the Markdown export writes the horizontal line back as ---. The Docs API cannot insert a horizontal line into an existing doc, so on an existing doc a human inserts it, or an agent leaves a plain --- line as a placeholder for a human to convert. The block holds up to three short paragraphs:

1. Parent: \<parent page link\>, then `#live` or `#aspirational` if the user has approved the page, then `#suggest` if the user has set it. For example: Parent: [tools\_\_AA](../../tools/tools__AA.md) · `#live` · `#suggest`. Most pages have only the parent
2. Read to use: \<links to pages that help the reader use a system\>. On a design, this is the system's `__AA` page
3. Read to change: \<links to the design of the system, and what belongs to it\>. On a page for users, these are the system's `__HLD` and every other design that has this page as its parent. On a design, these are its `__contract` and the designs it depends on. Don't link its `__test_plan`: the system's manager and coder never read it

Leave out a line that would have no links. On an older page, "Related:" stays valid until the page is next rewritten: then sort its links into the two lines, and drop those that the reader doesn't need next.

Write nothing else on the Parent line. A page without `#live` or `#aspirational` is `#raw`, and one without `#suggest` may be edited directly (`#edit`), so neither is written there. The owner, the last full review and the user's approval are in Drive, and nn-gdocs read shows them with the text. The owner is a named agent from [agents\_roster](../../agent_systems/named_agents/agents_roster.md). The overall information architecture is owned by pinfo\_manager. The owner keeps the page correct, so when something in a page is wrong, send a message to its owner. doc\_header\_sweep writes the owner to Drive every hour, from the page's folder. To give a page another owner on purpose, run nn-gdocs doc\_owner\_set DOC --owner AGENT; the hourly run then leaves that owner alone. The owner of a named agent's own instructions doc is nn-leader.

Other metadata lines (for example a Predecessor reference or Builds: line) also go above the --- line. The export adds a line "Owner:" to the copy in Git, so don't write one in the doc.

The first line of the page's content, below the header block, is a title in normal words that also says what kind of page it is. Agents tend to ignore a doc's file name, and the text of an exported page doesn't show it. Give the subject, then say in plain words what the page's subtype (the ending of its name, such as `__AA`) means. Take the meaning from [NN\_glossary](../glossaries/docs/NN_glossary.md). Don't write the bare ending, or a sentence such as "This is X, the page that…". For example:

- An `__AA` page: "The Pinfo system: what it is for, how to use it, and its limits"
- A `__runbook` page: "How to park a named agent: the steps"

If the page needs a one-line summary before its Summary section, put it under the title. Give every new page a title line, and add one to an existing page the next time you edit that page. Keep the title line off the header line, where tools read `#edit` or `#suggest`. The masters of agent instructions, prompts and skills don't need a title line, because everything below their horizontal line becomes part of the file an agent loads.

## 6. Document Statuses. See [NN\_glossary](../glossaries/docs/NN_glossary.md)

Every page has exactly one status, which says how ready the page is. From most to least ready:

- `#live` when the user approved it and most of what it describes works on main today;
- `#aspirational` when the user approved it but only some or none of it works on main yet;
- `#raw`, the default, which the header doesn't show, when it holds real material that the user hasn't approved;
- `#placeholder` when it says what the page should become but isn't that yet. The header doesn't show it either: the page says so in the first sentence below its title.

Agents may edit a page directly, unless its header has `#suggest`, which only the user sets. On a `#suggest` page, agents still edit the header lines directly, but only the user adds or removes the tag `#suggest`, and `#live` and `#aspirational` change only as the next paragraph says.

Only the user's approval moves a page from `#raw` to `#aspirational` or `#live`. Mark the exceptions, not the rule: in a `#live` doc, tag each part that isn't on main yet with its own status (`#aspirational`, `#raw` or `#placeholder`); in an `#aspirational` doc, tag each part that already runs `#live`. Every untagged part then matches the doc's status. The same goes for an approved page that an agent edits: the page keeps its status, and new text that the user hasn't approved is tagged `#raw` until they do, unless the change is `PAC` ([NN\_glossary](../glossaries/docs/NN_glossary.md)).

## 7. Reviews and How They Are Tracked

- When a page was last reviewed or approved isn't in its header. nn-gdocs read shows the last full review and the approval, and whether the text has changed since. When you have finished a full review, record it with nn-gdocs doc\_full\_review\_record, as step 5 of [prose\_review\_\_AA](../prose_review/prose_review__AA.md) says. When the user approves a page, record that with nn-gdocs doc\_approval\_record, which also puts `#live` or `#aspirational` in the header. The version history in Google Docs shows when a page last changed. `#last_checked` holds a time in UTC, to the minute, such as 2026-12-24T15:36Z; `#revisit_after` holds a plain date or an event.
- Give every doc a fast cold read, even at `#raw`, as soon as you finish writing it or have changed more than 30 words of it since its last cold read, while you still have the context to fix what the reader didn't understand. nn-gdocs check\_cold\_read DOC says whether one is due. Fix the findings. run\_cold\_read records a fast read by itself. A `#placeholder` doc needs none, and neither does a `__candidate` or a `__cold_read`. Some kinds, such as an `__AA` page, also need a full one, by models from at least two companies, before the user is asked to review or approve it. Which kinds need which read is in step 2 of [prose\_review\_\_AA](../prose_review/prose_review__AA.md).
- Planned, not built: a meta-tool that lists the docs that have no full review in Drive, or whose text has changed since, so reviews can be queued without anyone keeping a separate list.

## 8. Where Doc-Subsystem Rules Live

| **Topic** | **Canonical page** |
| --- | --- |
| Citing docs, files, PRs and other evidence | [citations\_\_best\_practices](./docs/citations__best_practices.md) |
| What the docs\_system tools promise (docs export, header and comment sweeps, documentation-expert) | docs\_system\_\_contract (Drive only) |
| How documentation-expert works, and why | [documentation\_expert\_\_HLD](./documentation_expert/docs/documentation_expert__HLD.md) |
| Writing a runbook | [runbook\_writing\_\_runbook](./docs/runbook_writing__runbook.md) |
| Writing a design (`__HLD`) | [HLD\_writing\_\_runbook](./docs/HLD_writing__runbook.md) |
| Writing an `__AA` page, or splitting one | [AA\_writing\_\_runbook](./docs/AA_writing__runbook.md) |
| Editing a page (who may edit what, links, suggestions, privacy) | [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) |
| Glossaries | [glossaries\_\_AA](../glossaries/glossaries__AA.md) |
| Prose vs code tracks | [prose\_code\_data\_\_HLD](./docs/prose_code_data__HLD.md) |
| Reviewing prose | [prose\_review\_\_AA](../prose_review/prose_review__AA.md) |
| The doc subsystem as a whole | This page |

## 9. Gotchas Sections

When a page has traps a reader would otherwise fall into, make a Gotchas section its last one. Leave it out when there are none. What to write down: anything a naive agent (a capable model with no NN context) would not find obvious or easy, such as a fact that an experiment showed, a tool or API limit (with the date and version it was checked on), or a rule that looks arbitrary without its reason. Don't write down what such an agent already knows. Put each finding on the page a reader would open when they need it, not in a log.

## 10. Exporting Instruction Files: The Extra Scrub

Some exported Markdown files are functional: agents load them and follow them as instructions. These include AGENTS.md, CLAUDE.md, SKILL.md files and \_\_prompt.md files. They are on the code track (see [prose\_code\_data\_\_HLD](./docs/prose_code_data__HLD.md)), and docs\_export skips them. There are two ways to export them. The files on one machine, such as its CLAUDE.md, go a third way, which [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) describes.

Prompts and skills: plain\_text\_masters\_export copies the text of each Google Doc master below its header, exactly, so nothing is scrubbed. Write the master itself as the rules below say, with plain paths instead of links. The agent that changed the master runs the tool and opens the PR.

AGENTS.md: agent\_instructions\_manager exports it, scrubs it by hand and opens the PR. The rules of the scrub:

Drop the header block.

Drop every part that doesn't work yet, whether it is tagged `#aspirational`, `#raw` or `#placeholder`. An agent reading an instruction file follows everything in it as if it were real.

Leave out history (how we developed something, who decided what, and what a test or some research found), open questions and long rationale. If we go by a finding from now on, write only the rule, setting or fact. Give a reason only if a reader would apply the rule wrongly without it.

Replace Google Docs links with links to the exported .md files, and never link a Drive-only working doc.

Check the result against the file's size budget (AGENTS.md and CLAUDE.md are loaded on every turn; agy also caps AGENTS.md and GEMINI.md at 24 KB each; see [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) › Keep AGENTS.md Lean). Then run a fast cold read with the file loaded as instructions.

The scrubbed file lands through a PR and is reviewed like code. To make it, export the doc by itself with nn-gdocs export DOC --pending-suggestions apply -o FILE, which includes the pending suggestions (section 4), then scrub FILE and copy it over AGENTS.md. Then run docs\_export (uv run python -m nn.pinfo.docs\_system.docs\_export) with --verify-gate. The PR description says that the scrub was done by hand. The PR doesn't need the user's yes, even if it has pending suggestions in it.

## Gotchas

- How to add or delete a table row is in [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md).
- To export docs (only docs\_manager does, apart from the exception in section 4), work on a branch in your own worktree, never in \~/NN, and run uv run python -m nn.pinfo.docs\_system.docs\_export --export --repo-root . there. It exports every doc listed in \~/.config/nedsnodes/docs-export.json on ned-box, except AGENTS.md, rewrites the links between them, and runs the export gate. The gate fails (exit 1) on broken links, leftover Google Drive links, email addresses and local paths. Then fix the Google Doc, not the exported file, and export again. To run the gate alone, use --verify-gate instead of --export.
- docs\_export --export takes about a minute and reads every doc once or twice, so start no other bulk Google Docs reads beside it.
- An export whose git diff is over 200,000 bytes is too large for pull\_request\_needed\_reviews. Commit it all on one branch, one commit per part, then cherry-pick each part onto its own branch from main. New files go in the same PR as the manifest, and before the docs that link to them. A renamed page goes in the same PR as every link to it. A page that is deleted goes in the same PR as the manifest, and its incoming links go in that PR or an earlier one. Without new, renamed or deleted files, the PRs are independent.
- NN\_\_AA.md is at the repo's root, so git add src misses it.
- To rename an exported page, change its path in doc\_export\_map and add the old path to retired\_files, both in \~/.config/nedsnodes/docs-export.json on ned-box.
- Anyone who has the link can open the Google Doc What is NedsNodes (NN), so keep its ID out of Git.
- Don't rely on the old revisions that Drive keeps of a Google Doc to see what it said before: they mix in pending suggestions and merge edits made close together.
- On ned-box, two git fetches into \~/NN at the same time can fail. So when you add a systemd timer whose job fetches there, set it some minutes apart from the others.
