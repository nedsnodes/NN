Index: [NN Home](./README.md) (this doc exports to docs/documentation\_\_hld.md) · Owner: documentation-manager · Status: #live · #edit · #last-edit: 2026-12-10 · #last-fast-review: pending · #last-full-review: pending

Related: [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Glossary\_\_hld](./glossary__hld.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Tags\_\_glossary](./tags__glossary.md) · [NN Citations](./citations.md)

---

## 1. Purpose

This is the high-level design (HLD) of NN's documentation system: where docs live, how they link into one graph, what every page's header says, how statuses and reviews are tracked, and how docs reach Git. Rules for the act of editing a page live in [NN Google Docs\_\_runbook](./google-docs__runbook.md); rules for glossaries live in [NN Glossary\_\_hld](./glossary__hld.md).

Planning happens in these docs, not in chat (user, 2026-12-07: "The way we do planning is by updating these plan/design/spec documents"). Agents put proposals and recommendations into the doc they affect. When an agent processes one of the user's comments, it replies on the thread starting with one status word: Done, Suggested, Question, or Deferred plus the reason. It never resolves their threads; they do.

The NN docs are the master design of the whole project, so they must always be current. When something changes, update every doc it affects in the same pass. Delete obsolete material instead of leaving it marked as old. Aspirational content is welcome, but a reader must always be able to tell it apart from what is live (section 6 says how). Everything live describes NN as it actually is today. That makes it a claim someone can test, and it should be tested; a test that fails means the doc or the system is wrong, and one of them gets fixed.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Drive-only working docs | Temporary docs for the user and the agents (task queues, scratchpads, briefs, ruling sheets), indexed on NN Working Docs and never exported or linked from publishable docs |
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
- Target tree (#aspirational; the user's ruling, 2026-12-10). The doc graph becomes a tree of systems. A project overview sits at the top (NN Home becomes it or links to it), and its children are the system overviews. The top of each system is an overview (subtype \_\_overview), with up to three kinds of child: \_\_hld (how it works and why), \_\_runbook (the exact steps to do one task) and \_\_best-practices (how to use it well: judgment and pitfalls). A child exists only when it has content; a placeholder is allowed but not required. An overview runs up to about 2,000 words. A section stays under about 300 words: past that, its page keeps a short summary and links to a child page, at every level. Each system has one owner, a named agent, and by default each named agent owns one system; areas share a system only when tightly coupled, and a loosely coupled part becomes its own system or subsystem, with the same shape, recursively. Every doc has one parent, from the project overview down; cross-links (Related:) sit on top of the tree but don't replace it. The migration plan waits on the user's approval; once it lands, this rule moves to NN Documentation\_\_overview and this section links to it.

## 4. Page Titles and File Names

- The Drive file name is the page title. Do not repeat it as a heading at the top of the page.
- Keep the file name current: when a page's scope changes, rename the file and update the link text that points to it.
- The Git export file name is listed only in the page's own header, not on [NN Home](./README.md).
- Export naming rule: the title without its "NN " prefix, in lowercase kebab-case, plus .md (for example [NN Root Cause](./root-cause.md) exports to docs/root-cause.md).
- Title casing & doc types: Use Title Case with an NN prefix (except exact lowercase handles like nn-leader or non-NN shared docs), object-first so a system's pages sort together. Every NN page is one of five types. A type with a subtype ends its title with a double underscore and lowercase subtype (\_\_hld, \_\_runbook, \_\_glossary, \_\_instructions — never \_HLD, \_\_HLD, space HLD, or (Glossary); see [NN Naming Rules](./naming-rules.md) and [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md)):
- \_\_hld (design): what one system or living doc is and why it is built that way; one per system; its header says Builds: and names what it governs, and it lists that system's runbooks. Example: NN Glossary\_\_hld.
- \_\_runbook (procedure): the numbered steps for one repeated task (open a PR, file a GHI, review code, write a tool), read by whoever does the task, every time. The HLD is the what; the runbook is the how, when and why of one task, with who does it (any agent unless assigned) and its owner. It names its system's HLD as its parent and leaves out history. When its steps become mechanical they move into a tool or skill, and the runbook shrinks to the command that runs it. Example: NN Code Review\_\_runbook. How to write one: [NN Runbook Writing\_\_runbook](./runbook-writing__runbook.md).
- \_\_glossary: term definitions, the main NN Glossary or a companion such as NN Tags\_\_glossary.
- List (no subtype): a living list kept current, such as NN User Tasks or NN Tools List; its HLD says how it is kept.
- Working doc (no subtype, Drive-only): a scratchpad or an agent-state doc, listed on NN Working Docs.
- The export file name keeps the subtype: NN Code Review\_\_runbook exports to docs/code-review\_\_runbook.md.
- Pending suggestions on Git export: docs/\*.md exports use nn-gdocs export --pending-suggestions apply (Docs API PREVIEW\_SUGGESTIONS\_ACCEPTED) and record every doc's applied\_suggestion\_ids in a committed manifest (docs/export-manifest.json), updated by the export tool (nn.gdocs.docs\_export) and diffed against the previous manifest at each export so any rejected suggestion is caught, reported, and reverted on purpose. AGENTS.md (loaded by every agent) stays accepted-only (--pending-suggestions exclude).

## 5. Page Header

Every page starts with a header block (its frontmatter), ended by a Google Docs horizontal line (Insert › Horizontal line). Everything above the line is metadata about the page, and everything below it is the page's content. A doc created from Markdown gets the line automatically from a --- line, and the Markdown export writes the horizontal line back as ---. The Docs API cannot insert a horizontal line into an existing doc, so on an existing doc a human inserts it, or an agent leaves a plain --- line as a placeholder for a human to convert. The block holds two short paragraphs:

1. Index: \<parent page link\> (this doc exports to docs/\<file\>.md; omitted on Drive-only docs) · Owner: \<named agent\> · Status: \<status\> · #edit or #suggest (default #edit) · #last-edit: YYYY-MM-DD · #last-fast-review: YYYY-MM-DD or pending · #last-full-review: YYYY-MM-DD or pending
2. Related: \<links to sibling docs\>

The owner is a named agent from [NN Agents Roster](./named-agents-roster.md). Most early system-wide pages are owned by the documentation agent.

Other metadata lines (for example a Predecessor reference or Builds: line) also go above the --- line. A Drive-only working doc omits the export path. Target behavior (#aspirational): the Git export turns the block above --- into YAML frontmatter, so tools can read a page's parent, owner, status and review dates without parsing prose.

## 6. Document Statuses

Every page's header carries exactly one status, which says how ready the page is. From most to least ready: #live when most of what it describes works on main today; #aspirational when some of it works on main but much of it doesn't yet; #notes when it holds real material worth keeping that isn't ready to build from (about as developed as a useful GitHub issue); #placeholder when it says what the page should become but isn't that yet. A status records only readiness: who may edit a page is set by its #edit or #suggest tag, never by its status (#placeholder used to also mean the user hadn't edited the page; it no longer does). The author sets the status from the page's content when creating the page, never by copying another page's header. The definitions live in [NN Tags\_\_glossary](./tags__glossary.md). Users or agents can promote #notes to #aspirational as they see fit (user's rule in NN Tags\_\_glossary). Mark the exceptions, not the rule: in a #live doc, tag each part that isn't on main yet with its own status (#aspirational, #notes or #placeholder); in an #aspirational doc, tag each part that already runs #live. Every untagged part then matches the doc's status. #live replaces the older #active.

## 7. Reviews and How They Are Tracked

- Every doc carries #last-edit, #last-fast-review and #last-full-review dates in its header. Those three stamps are the tracking record: a review whose date is earlier than #last-edit is stale.
- Docs marked #notes or #placeholder do not need review until promoted (pending is expected).
- How to run fast and full cold-reads, and what each requires before its date is stamped, is defined in [NN Prose Review\_\_runbook](./prose-review__runbook.md).
- Target tool (#aspirational): a meta-tool that scans every doc's header and lists docs whose reviews are stale or missing, so reviews can be queued without anyone keeping a separate list.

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

When a page has traps a reader would otherwise fall into, end it with a Gotchas section. Leave it out when there are none. What to write down: anything a naive agent (a capable model with no NN context) would not find obvious or easy, such as a finding from an experiment, a tool or API limit someone hit, or a rule that looks arbitrary without its reason. Don't write down what such an agent already knows. Put each finding on the page a reader would open when they need it, not in a log.

## 10. Exporting Instruction Files: The Extra Scrub

Some exported Markdown files are functional: agents load them and follow them as instructions. These include AGENTS.md, CLAUDE.md, SKILL.md files and \_\_prompt.md files. They are on the code track (see NN Prose Code Data\_\_hld), so on top of the usual link rewrite and privacy grep, their export adds a scrub:

Drop the header block and the Related line. In their place, put one line naming the source doc by title. Keep a SKILL.md file's YAML front matter (name and description), which skill discovery needs.

Drop every #aspirational part. An agent reading an instruction file follows everything in it as if it were real.

Drop text whose only reader is a human designer: history, open questions and long rationale. Keep a rule's reason only when it changes how an agent applies the rule.

Replace Google Docs links with links to the exported docs/\*.md files, and never link a Drive-only working doc.

Check the result against the file's size budget (AGENTS.md and CLAUDE.md are loaded on every turn; agy also caps AGENTS.md and GEMINI.md at 24 KB each; see NN Agent Instructions › Keep AGENTS.md Lean). Then run a fast cold read with the file loaded as instructions.

The scrubbed file lands through a PR and is reviewed like code. docs\_export (uv run python -m nn.gdocs.docs\_export) exports AGENTS.md with accepted text only and checks the result with --verify-gate; an agent does the rest of the scrub by hand, and the PR description says so.

## Gotchas

- Never link a Drive-only working doc from a publishable doc: exporting the link publishes a private Drive ID.
- The Google Docs API can suggest new table rows and tables (writeMode SUGGEST), but the nn-gdocs MCP tools cannot yet. Until they can, a new table row on a #suggest page needs a small script or an anchored comment naming the row.
