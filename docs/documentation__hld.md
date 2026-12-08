Index: [NN Home](./README.md) (this doc exports to docs/documentation\_\_hld.md) · Owner: documentation-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Related: [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Glossary\_\_hld](./glossary__hld.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Tags\_\_glossary](./tags__glossary.md) · [NN Citations](./citations.md)

---

## 1. Purpose

This is the high-level design (HLD) of NN's documentation system: where docs live, how they link into one graph, what every page's header says, how statuses and reviews are tracked, and how docs reach Git. Rules for the act of editing a page live in [NN Google Docs\_\_runbook](./google-docs__runbook.md); rules for glossaries live in [NN Glossary\_\_hld](./glossary__hld.md).

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Drive-only working docs | Temporary docs for Ned and the agents (task queues, scratchpads, briefs, ruling sheets), indexed on NN Working Docs and never exported or linked from publishable docs |
| Git export | docs/\*.md in nedsnodes/NN: a periodic snapshot of the publishable docs, with Google Docs links rewritten to relative .md paths |
| [NN Home](./README.md) | The root of the doc graph and the index of top-level publishable docs |
| nn-gdocs | The CLI and MCP tool agents use to read, edit, suggest, comment on, and export Google Docs |
| Publishable docs | NN Google Docs in the shared NN Drive folder. During NN 2.0 design, Drive is the live source of truth |

## 3. The Doc Graph

- Every publishable doc fits into one graph that ultimately connects to [NN Home](./README.md).
- Every page except [NN Home](./README.md) has exactly one parent page, linked in its header (Index:). Top-level docs have [NN Home](./README.md) as their parent; a subsystem doc's parent is its system's page.
- NN Home lists every top-level doc, the docs a newcomer needs first (Start Here) at the top, then the rest grouped by topic. On every page, links to docs higher in the graph come first: the parent before siblings, and siblings before lower-level docs.
- Lower-level docs link to their parent and cross-link to related docs (Related:). Keep tight sibling pairs linked both ways.
- A page that builds other pages (for example a runbook or HLD that defines a kind of page) links to the pages it builds, and they link back.

## 4. Page Titles and File Names

- The Drive file name is the page title. Do not repeat it as a heading at the top of the page.
- Keep the file name current: when a page's scope changes, rename the file and update the link text that points to it.
- The Git export file name is listed only in the page's own header, not on [NN Home](./README.md).
- Proposed export naming rule: the title without its "NN " prefix, in lowercase kebab-case, plus .md (for example [NN Root Cause](./root-cause.md) exports to docs/root-cause.md).
- Title casing & doc types: Use Title Case with an NN prefix (except exact lowercase handles like nn-leader or non-NN shared docs), object-first so a system's pages sort together. Every NN page is one of five types. A type with a subtype ends its title with a double underscore and lowercase subtype (\_\_hld, \_\_runbook, \_\_glossary, \_\_instructions — never \_HLD, \_\_HLD, space HLD, or (Glossary); see [NN Naming Rules](./naming-rules.md) and [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md)):
- \- \_\_hld (design): what one system or living doc is and why it is built that way; one per system; its header says Builds: and names what it governs, and it lists that system's runbooks. Example: NN Glossary\_\_hld.
- \- \_\_runbook (procedure): the numbered steps for one repeated task (open a PR, file a GHI, review code, write a tool), read by whoever does the task, every time. The HLD is the what; the runbook is the how, when and why of one task, with who does it (any agent unless assigned) and its owner. It names its system's HLD as its parent and leaves out history. When its steps become mechanical they move into a tool or skill, and the runbook shrinks to the command that runs it (NN Enforcement Ladder). Example: NN Code Review\_\_runbook. How to write one: [NN Runbook Writing\_\_runbook](./runbook-writing__runbook.md).
- \- \_\_glossary: term definitions, the main NN Glossary or a companion such as NN Tags\_\_glossary.
- \- List (no subtype): a living list kept current, such as NN User Tasks or NN Tools List; its HLD says how it is kept.
- \- Working doc (no subtype, Drive-only): a scratchpad or an agent-state doc, listed on NN Working Docs.
- The export file name keeps the subtype: NN Code Review\_\_runbook exports to docs/code-review\_\_runbook.md.

## 5. Page Header

Every page starts with a header block (its frontmatter), ended by a Google Docs horizontal line (Insert › Horizontal line). Everything above the line is metadata about the page, and everything below it is the page's content. A doc created from Markdown gets the line automatically from a --- line, and the Markdown export writes the horizontal line back as ---. The Docs API cannot insert a horizontal line into an existing doc, so on an existing doc a human inserts it, or an agent leaves a plain --- line as a placeholder for a human to convert. The block holds two short paragraphs:

1. Index: \<parent page link\> (this doc exports to docs/\<file\>.md; omitted on Drive-only docs) · Owner: \<named agent\> · Status: \<status\> · #last-edit: YYYY-MM-DD · #last-fast-review: YYYY-MM-DD or pending · #last-full-review: YYYY-MM-DD or pending
2. Related: \<links to sibling docs\>

The owner is a named agent from [NN Agents Roster](./named-agents-roster.md). Most early system-wide pages are owned by the documentation agent.

Other metadata lines (for example a Predecessor reference or Builds: line) also go above the --- line. A Drive-only working doc omits the export path. Target behavior (#aspirational): the Git export turns the block above --- into YAML frontmatter, so tools can read a page's parent, owner, status and review dates without parsing prose.

## 6. Document Statuses

Every page's header carries exactly one status: #placeholder (not yet edited by the user; all new docs start here), #aspirational (target design, not yet built) or #live (reflects how the system runs today). The definitions live in [NN Tags\_\_glossary](./tags__glossary.md). Only the user promotes a page out of #placeholder. Any document may refer to #aspirational or #live components; mark them when it does. #live replaces the older #active.

## 7. Reviews and How They Are Tracked

- Every doc carries #last-edit, #last-fast-review and #last-full-review dates in its header. Those three stamps are the tracking record: a review whose date is earlier than #last-edit is stale.
- Docs marked #placeholder do not need review until promoted (pending is expected).
- How to run fast and full cold-reads, and what each requires before its date is stamped, is defined in [NN Prose Review\_\_runbook](./prose-review__runbook.md).
- Target tool (#aspirational): a CPC tool that scans every doc's header and lists docs whose reviews are stale or missing, so reviews can be queued without anyone keeping a separate list.

## 8. Where Doc-System Rules Live

| **Topic** | **Canonical page** |
| --- | --- |
| Citing docs, files, PRs and other evidence | [NN Citations](./citations.md) |
| Editing a page (who may edit what, links, suggestions, privacy) | [NN Google Docs\_\_runbook](./google-docs__runbook.md) |
| Glossaries | [NN Glossary\_\_hld](./glossary__hld.md) |
| Prose vs code tracks | [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) |
| Reviewing prose | [NN Prose Review\_\_runbook](./prose-review__runbook.md) |
| The doc system as a whole | This page |

## 9. Gotchas Sections

When a page has traps a reader would otherwise fall into, end it with a Gotchas section. Leave it out when there are none.

## Gotchas

- Never link a Drive-only working doc from a publishable doc: exporting the link publishes a private Drive ID.
- The Google Docs API can suggest new table rows and tables (writeMode SUGGEST), but the nn-gdocs MCP tools cannot yet. Until they can, a new table row on a human-edited page needs a small script or an anchored comment naming the row.
