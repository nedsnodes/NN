Parent: [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · Exports To: src/nn/PIA/prose\_info/documentation\_\_AA.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T22:29Z · #last\_fast\_review: 2026-12-25T05:31Z · #last\_full\_review: pending

Related: [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [glossaries\_\_AA](../glossaries/glossaries__AA.md) · [prose\_review\_\_AA](../prose_review/prose_review__AA.md) · [prose\_code\_data\_\_HLD](./docs/prose_code_data__HLD.md) · [tags\_\_glossary](../naming/docs/tags__glossary.md) · [citations\_\_best\_practices](./docs/citations__best_practices.md) [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md)

---

NN's documentation subsystem: what it is, how it works and why

## 1. Summary

This page covers how docs link into one graph, what’s in their header or frontmatter, how they are reviewed, and how they are pushed to main. Rules for the act of editing a page live in [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md); rules for glossaries live in [glossaries\_\_AA](../glossaries/glossaries__AA.md).

When info changes, update its primary place and correct every other doc that the change makes wrong, as part of the same task. Edit the Google Docs, never the exported copies.

If no documents are an appropriate home for this info, agents create a new, correctly named document in its subsystem's folder. Most document subtypes have (or should have) clearly defined sections.

If there are multiple existing documents, carefully select the primary location of the new or changed info, and update that spot.

The other documents ideally do not need to duplicate this info as agents should be able to find info in the right place, and copies teach them to look elsewhere. This is why documents should cross reference, or cite each other as necessary.

When the right document exists, agents place new or changed information in the correct, best file and section. If new info replaces old info, revise the section to eliminate the old info.

When an agent processes a comment, it can reply either with a comment on the comment, or by adding suggestions to the line most relevant to the comment. It never resolves the comments of the user or another agent, or accepts their suggestions, and it rejects another agent's suggestion only if that agent agrees. It may resolve its own comments and withdraw its own suggestions. On a #suggest page, only the user accepts a suggestion.

Delete trashed or obsolete material instead of leaving it marked as old or trashed.

Aspirational content is welcome, but it should be marked #aspirational.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| temp-docs | Temporary docs including: logs, reviews, message queues, scratchpads, one-off briefs, … |
| Docs export | The .md files listed in docs\_export\_manifest.json in nedsnodes/NN, each in its subsystem's directory: a periodic snapshot of the publishable docs, with Google Docs links rewritten to relative .md paths |
| [NN\_\_AA](../../../../NN__AA.md) | The root of the doc graph and the index of top-level publishable docs |
| nn-gdocs | The CLI and MCP tool agents use to read, edit, suggest, comment on, and export Google Docs |
| published docs | Docs that have been exported to main, whatever their status. Except for marketing docs, most docs are published in MD format, not Google Doc format. |

## 3. The Doc Graph

- Every publishable doc fits into one graph that ultimately connects to [NN\_\_AA](../../../../NN__AA.md).
- Every page except [NN\_\_AA](../../../../NN__AA.md) has exactly one parent page, linked in its header (Parent:). Top-level docs have [NN\_\_AA](../../../../NN__AA.md) as their parent; any other doc's parent is its subsystem's page, and that page's parent is the page of the subsystem around it.
- NN\_\_AA lists the top-level subsystems, each with its agent, and the foundational documents. Other docs are linked from their subsystem's page. On every page, links to docs higher in the graph come first: the parent before siblings, and siblings before lower-level docs.
- Lower-level docs link to their parent and cross-link to related docs (Related:). Keep tight sibling pairs linked both ways.
- A page that builds other pages (for example a runbook or HLD that defines a kind of page) links to the pages it builds, and they link back.

## 4. Page Titles and File Names

- Do not repeat the Drive file name at the top of the page. The page's first line is a title in normal words (section 5).
- Keep the file name current: when a page's scope changes, rename the file and update the link text that points to it.
- The Git export file name is listed only in the page's own header, not on [NN\_\_AA](../../../../NN__AA.md).
- Export naming rule: the Drive file name plus .md. It follows the same rule as any file name: snake\_case, no spaces or hyphens (file\_subtypes\_\_glossary). (For example, [root\_cause](../../common/docs/root_cause.md) exports to root\_cause.md).
- Title casing & doc types: object-first so a subsystem's pages sort together.
- What is exported: any page, at any time and at any status. It doesn't have to be finished or approved first (the user, 2026-12-24: "Export is not restricted."). Only handoffs, scratchpads, agents' instructions, user\_tasks\_\_list, archived docs and pages with private content, such as models\_\_AA (private benchmark results), stay in Drive on purpose. The repo is public, but the export gate recognizes only local paths, email addresses, Drive addresses and a short list of forbidden texts. So whoever adds a page reads it first for anything else private. prose\_info\_manager runs the export and opens its PR; to have a page added, ask it. There is no fixed schedule: it exports when enough docs have changed, or when someone needs a change on main. A doc's owner doesn't open an export PR of its own, even for one doc, because every export updates the same manifest and rewrites the links between docs, so separate PRs would conflict. If main needs your doc soon, message prose\_info\_manager with the doc's name and the reason; it can export just that doc.
- Suggestions on Git export: the copy of a doc in Git includes its pending suggestions, as if the user had already accepted them. So agents reading Git may see wording the user hasn't approved. If the user rejects a suggestion, its text leaves Git at the next export. The export tool (nn.PIA.prose\_info.docs\_export) lists the suggestions it included in its manifest (src/nn/PIA/prose\_info/docs\_export/docs\_export\_manifest.json), and at each export reports which were added or removed since the last one. Files that agents load as instructions are the exception: AGENTS.md and the masters of agent instructions, prompts and skills are exported with accepted text only.

## 5. Page Header

Every page starts with a header block (its frontmatter), ended by a Google Docs horizontal line (Insert › Horizontal line). Everything above the line is metadata about the page, and everything below it is the page's content. A doc created from Markdown gets the line automatically from a --- line, and the Markdown export writes the horizontal line back as ---. The Docs API cannot insert a horizontal line into an existing doc, so on an existing doc a human inserts it, or an agent leaves a plain --- line as a placeholder for a human to convert. The block holds two short paragraphs:

1. Parent: \<parent page link\> · Exports To: src/nn/\<subsystem\>/\<file\>.md (left out on Drive-only docs) · Owner: \<named agent\> · Status: \<status\> · #edit or #suggest (default #edit) · #last\_edit: TIME · #last\_fast\_review: TIME or pending · #last\_full\_review: TIME or pending
2. Related: \<links to sibling docs\>. Every header has this line, even if it is blank, except in a \_\_handoff doc

The owner is a named agent from [agents\_roster](../../agent_systems/named_agents/agents_roster.md). The overall information architecture is owned by pia\_manager. The owner keeps the page correct, so tell the owner in the page's header when something in it is wrong. For a named agent's own instructions doc, that is nn-leader.

Other metadata lines (for example a Predecessor reference or Builds: line) also go above the --- line. A Drive-only working doc omits the export path. Target behavior (#aspirational): the Git export turns the block above --- into YAML frontmatter, so tools can read a page's parent, owner, status and review dates without parsing prose.

The first line of the page's content, below the header block, is a title in normal words that also says what kind of page it is. Agents tend to ignore a doc's file name, and the text of an exported page doesn't show it. Give the subject, then say in plain words what the page's subtype (the ending of its name, such as \_\_AA) means. Take the meaning from [NN\_glossary](../glossaries/docs/NN_glossary.md). Don't write the bare ending, or a sentence such as "This is X, the page that…". For example:

- An \_\_AA page: "Prose Information Architecture (PIA): what it is, what it's for and why"
- A \_\_runbook page: "How to park a named agent: the steps"

If the page needs a one-line summary before its Summary section, put it under the title. Give every new page a title line, and add one to an existing page the next time you edit that page. Keep the title line off the header line, where tools read #edit or #suggest. The masters of agent instructions, prompts and skills don't need a title line, because everything below their horizontal line becomes part of the file an agent loads. A \_\_handoff doc gets no title line, Related line or other metadata line above its status line: the tools that start and park agents read its Status and cursor from the first line of text after the Parent line.

## 6. Document Statuses. See [NN\_glossary](../glossaries/docs/NN_glossary.md)

Every page's header carries exactly one status, which says how ready the page is. From most to least ready:

- #live when the user approved it and most of what it describes works on main today;
- #aspirational when the user approved it but only some or none of it works on main yet;
- #raw, the default, when it holds real material that the user hasn't approved;
- #placeholder when it says what the page should become but isn't that yet.

Who may edit a page is set by its #edit or #suggest tag. Pages created by agents start as #edit, and the user may set any page to #suggest. On a #suggest page, agents still edit the header lines directly, but only the user changes the #edit or #suggest tag (the user, 2026-12-24).

Only the user's approval moves a page from #raw to #aspirational or #live. Mark the exceptions, not the rule: in a #live doc, tag each part that isn't on main yet with its own status (#aspirational, #raw or #placeholder); in an #aspirational doc, tag each part that already runs #live. Every untagged part then matches the doc's status.

## 7. Reviews and How They Are Tracked

- Every doc carries #last\_edit, #last\_fast\_review and #last\_full\_review in its header, spelled with underscores. A TIME is in UTC, to the minute, and written exactly like 2026-12-24T15:36Z. #last\_user\_approval and #last\_checked hold one too; #revisit\_after holds a plain date or an event.
- nn-gdocs updates #last\_edit when an agent changes the text below the header. It can't see the user's own edits, or suggestions the user accepts, so doc\_header\_sweep updates the time for those every hour. It uses the time Drive last saw any change to the doc. A comment or header edit after the text edit moves that time too, so #last\_edit can be up to an hour late. One exception: when the user approves a doc, or it is reviewed, and its text also changed since the last hourly run, the sweep can't tell which came first. It then sets #last\_edit no later than the approval or review, so that the doc doesn't look changed since. A real edit in that hour, after the approval, is therefore missed.
- A plain date, such as 2026-12-22, is from before 2026-12-24 and is a Pacific day. It stays until the next edit, review or approval replaces it. Never guess a time for it.
- Give every doc a fast cold read, even at #raw, as soon as you finish writing it or have changed more than 30 words of it, while you still have the context to fix what the reader didn't understand. Then stamp it. A #placeholder doc needs none, and neither does a kind of doc that NN\_glossary marks "Cold read: none". See [prose\_review\_\_AA](../prose_review/prose_review__AA.md).
- (#aspirational): a meta-tool that scans every doc's header and lists docs whose reviews are stale or missing, so reviews can be queued without anyone keeping a separate list.

## 8. Where Doc-Subsystem Rules Live

| **Topic** | **Canonical page** |
| --- | --- |
| Citing docs, files, PRs and other evidence | [citations\_\_best\_practices](./docs/citations__best_practices.md) |
| Editing a page (who may edit what, links, suggestions, privacy) | [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) |
| Glossaries | [glossaries\_\_AA](../glossaries/glossaries__AA.md) |
| Prose vs code tracks | [prose\_code\_data\_\_HLD](./docs/prose_code_data__HLD.md) |
| Reviewing prose | [prose\_review\_\_AA](../prose_review/prose_review__AA.md) |
| The doc subsystem as a whole | This page |

## 9. Gotchas Sections

When a page has traps a reader would otherwise fall into, end it with a Gotchas section. Leave it out when there are none. What to write down: anything a naive agent (a capable model with no NN context) would not find obvious or easy, such as a finding from an experiment, a tool or API limit someone hit, or a rule that looks arbitrary without its reason. Don't write down what such an agent already knows. Put each finding on the page a reader would open when they need it, not in a log.

## 10. Exporting Instruction Files: The Extra Scrub

Some exported Markdown files are functional: agents load them and follow them as instructions. These include AGENTS.md, CLAUDE.md, SKILL.md files and \_\_prompt.md files. They are on the code track (see prose\_code\_data\_\_HLD), so on top of the usual link rewrite and privacy grep, their export adds a scrub:

Drop the header block and the Related line. In their place, put one line naming the source doc by title. Keep a SKILL.md file's YAML front matter (name and description), which skill discovery needs.

Drop every #aspirational part. An agent reading an instruction file follows everything in it as if it were real.

Drop text whose only reader is a human designer: history, open questions and long rationale. Keep a rule's reason only when it changes how an agent applies the rule.

Replace Google Docs links with links to the exported .md files, and never link a Drive-only working doc.

Check the result against the file's size budget (AGENTS.md and CLAUDE.md are loaded on every turn; agy also caps AGENTS.md and GEMINI.md at 24 KB each; see agent\_instructions\_\_AA › Keep AGENTS.md Lean). Then run a fast cold read with the file loaded as instructions.

The scrubbed file lands through a PR and is reviewed like code. docs\_export (uv run python -m nn.PIA.prose\_info.docs\_export) skips AGENTS.md, so export that file by itself with nn-gdocs export DOC --pending-suggestions exclude -o FILE, which leaves out pending suggestions, then scrub FILE and copy it over AGENTS.md. Then run docs\_export with --verify-gate --check-drive-suggestions. It catches most pending suggestions that got in, but not short insertions or deletions, so also read the Google Doc's pending suggestions and check that none of them is in AGENTS.md. An agent does the rest of the scrub by hand, and the PR description says so.

## Gotchas

- The Google Docs API can suggest new table rows and tables (writeMode SUGGEST), but the nn-gdocs MCP tools cannot yet. Fixing this is a priority. Until they can, a new table row on a #suggest page needs a small script or an anchored comment naming the row.

\## Notes

- From the old home page, marked important by the user: The documentation system is intended to be a complete information architecture, designed to be agent friendly, and primarily agent maintained, more code like than a traditional IA. For instance the system should be somewhat recursive, if that overviews may contain sections, which may link to their own overviews, or if narrowly focused, a specific document subtype (other than overviews.
