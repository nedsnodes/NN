Index: [NN Home](./README.md) (this doc exports to docs/google-docs\_\_runbook.md) · Owner: documentation-manager · Status: #placeholder · #suggest · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Related: [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Setup Checklist](./setup-checklist.md) · [NN Tags\_\_glossary](./tags__glossary.md) · [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)

---

## 1. Edit Mode: #edit or #suggest

**The header tag alone decides: #edit (the default, also when a doc has no tag) means direct targeted edits; #suggest means Suggested Edits only. Who last edited a doc and its Status tag don't matter. Ned, 2026-12-08: "Everything defaults to edit except for things I manually change to suggest ... I don't see a reason why live should be different."**

**Safeguards for direct edits: Before any direct edit, read the doc and pin the write to that read's revisionId (expected\_revision\_id, or requiredRevisionId in a raw batchUpdate), so that any change since your read makes the write fail instead of overwriting it. Never full-replace (gdocs\_replace\_all) a doc a human may be working in, such as NN User Tasks; make targeted edits. On 2026-12-08 a full replace that passed the revision-history check overwrote answers Ned had just typed.**

**Agent-maintained working docs carve-out: On Drive-only shared agent scratchpads (listed on NN Working Docs), agents may append new dated entries directly with gdocs\_edit\_append without modifying prior text; on User Tasks, agents may directly append or update task statuses.**

| **Page Type** | **How Agents Edit It** |
| --- | --- |
| **#suggest docs** | *Suggested Edits (gdocs\_suggest\_\*) + anchored comments/replies (gdocs\_comment / gdocs\_reply) only. Reply directly to human comments ("yes, did X" / "disagree because Y") alongside suggestions.* |
| **Manifesto** ([What is NedsNodes (NN)](../README.md)) | Never edit directly or change layout; suggestions are welcome (Ned, 2026-12-08: "I always approve suggestions ... so I am never asked again."). Put orientation/context notes on [NN Home](./README.md) instead. |
| *#edit docs (the default)* | *Edit directly (gdocs\_edit\_\*) — no suggestion clutter, and keep Pageless + wide-table layout applied. Propose unsettled architectural forks in inline comments or on the shared agent scratchpad (keep concrete prose feedback inside the target doc).* |

## 2. Clean Clickable Links Only (Never Raw URLs)

- Every link to a publishable NN doc or web page must display the page title as a clickable hyperlink (for example, [NN Glossary](./glossary.md)), never a bare Google Docs URL and never a raw URL pasted in parentheses next to a title.
- Exceptions: (1) Literal terminal commands (such as git clone https://github.com/nedsnodes/NN.git) stay raw so readers can copy-paste them; (2) Drive-only working docs (NN Working Docs, User Tasks, agent scratchpads, handoff briefs, term-ruling sheets) are named in plain text only — never link to them from publishable docs, because exporting an unrewritten Drive link publishes a private Drive ID.
- Native inline link support ([nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)): gdocs\_edit\_replace, gdocs\_suggest\_replace, gdocs\_edit\_insert, gdocs\_suggest\_insert, and gdocs\_edit\_append all natively parse inline \`\[Page Title\](url)\` Markdown links into clickable Google Docs hyperlinks in both EDIT and SUGGEST modes. Use gdocs\_edit\_link to turn an existing plain-text page title into a clickable link without changing its wording. (Inside comments/replies, including a reference URL when pointing to a target doc is fine.)

## 3. Page Header & Layout Standards

- Top metadata lines: Line 1 includes Index: NN Home (or NN Home › \<Subsystem Home\> for subsystem docs) · (this doc exports to docs/\<file\>.md — omitted on Drive-only working docs) · Owner: \<named-agent\> (roster role such as documentation-manager, distinct from the OAuth account agy/claude/codex shown by gdocs\_whoami) · Status: #notes, #placeholder, #aspirational, or #live (maturity only; see [NN Glossary](./glossary.md)) · #edit or #suggest (edit permission, separate from Status; omitted defaults to #edit) · #last-edit: YYYY-MM-DD · #last-fast-review: YYYY-MM-DD (or pending) · #last-full-review: YYYY-MM-DD (or pending). Put Related: on its own second line. Leave #notes and #placeholder docs at pending until promoted to #aspirational or #live.
- Pageless + wide tables: Format new and agent-authored NN Google Docs in Pageless mode (documentMode = "PAGELESS") with tables about 940 PT wide. Table columns best-fit their content and match across the page: short label columns (names, statuses, owners) are just wide enough for all but the longest entry on one line; the main prose column (Summary, Meaning) takes the rest; tables with the same header, or the same first column, get the same widths; and short summary tables (where every cell is brief) stay narrow rather than stretching empty whitespace across 940 PT. Run nn-gdocs format-tables DOC (add --dry-run to preview) after adding or editing a table; nn-gdocs create applies the same sizing to new docs. On #suggest pages, only adjust page layout when asked; never change the manifesto's layout.
- **Table sorting:** Sort **lookup tables** alphabetically (A–Z) by the first column. Keep **ordered / procedural tables** (such as step-by-step commands) in workflow order.

## 4. Identity, Suggestion & Privacy Hygiene

- Verify identity first (fail-closed): Run gdocs\_whoami (or nn-gdocs --account \<agent\> auth status; see [NN Setup Checklist](./setup-checklist.md) for MCP/CLI setup and NN\_GDOCS\_ACCOUNT) before writing and confirm you are authenticated as your own agent account (agy, claude, or codex) — never the human owner's account. If it does not match, stop immediately and alert the human.
- Plain-text anchors vs. inline links: Anchor strings (find / quote / after) match plain visible document text — never pass Markdown styling (\*\*bold\*\*, heading # prefixes; literal # inside tags like #live is visible text), never use short ambiguous strings (like bare ?), and never span table cells or pending suggestion markers (\[+SUGGESTED\_INS:...\] / \[-SUGGESTED\_DEL:...\]). Replacement and inserted text accept plain text plus inline \`\[Page Title\](url)\` links.
- Include suggestion IDs in Suggested replies: whenever you reply starting with Suggested on a human comment thread, include the exact suggest.\<id\> token(s) from gdocs\_read (for example, Suggested: suggest.abc123 ...) so comment-thread-sweep can verify acceptance and auto-resolve the thread cleanly.
- Clean up your own bad suggestions: Never stack a suggestion inside another agent's pending suggestion markers. If you place a wrong or stale suggestion, read its suggestionId (suggest.xxx) from gdocs\_read (suggestions / suggestion\_threads) and withdraw it via gdocs\_reject\_suggestion or gdocs\_delete\_suggestion (CLI: nn-gdocs reject-suggestion / delete-suggestion) instead of leaving it for the human to reject.
- **Public-repo privacy:** Never put personal email addresses, local host paths (`/Users/...`, `/Volumes/...`), or OAuth secrets into publishable NN docs.
- Hyperlink preservation on replace: gdocs\_edit\_replace and gdocs\_suggest\_replace preserve a uniform existing link (external URL or internal heading/bookmark) by default (preserve\_link=True; pass preserve\_link=False / --no-preserve-link to clear it, or supply inline \`\[Title\](url)\` links to override it). When replacing across a mixed linked/unlinked span, verify links in your end-of-batch gdocs\_read and re-apply via gdocs\_edit\_link on #edit pages if needed.
- Pace your writes: stay under about 60 write calls per minute per account (the Docs API per-user write quota). Batch related changes, and re-read once at the end rather than after every call.
- Verify, don't report from memory: after a batch of edits, re-read each changed page and confirm every change is present before telling the human or the other agent it is done.
- Marking the human's comments as processed: reply on every thread you process, starting with one status word. Done means changed directly; Suggested means waiting for the human to accept; Question means the human needs to decide; Deferred is followed by the reason. Never resolve the human's threads. The human resolves each thread once it is settled, so an open thread always means it still needs the human's attention.

## 5. Cold-Read Before Asking the Human to Review

- Run a fast cold-read (single workhorse -\> #last-fast-review: YYYY-MM-DD) on everyday #live or #aspirational drafts, or a full cross-family cold-read (2+ independent model families -\> #last-full-review: YYYY-MM-DD) on core or multi-doc specs, before handing the page to the human. Apply fixes per Section 1 before updating the review date (direct edits on #edit pages; on #suggest pages, submit all review fixes plus the header date update together as Suggested Edits — once all fixes and the date update are submitted, the review pass is ready for handoff and you may report completion in your reply). See [NN Prose Review\_\_runbook](./prose-review__runbook.md).

## 6. Maintaining the Pseudo-Wiki (Navigation Graph, Anti-Dup & Cleanup)

- Bidirectional hierarchy invariant: Every publishable doc in the NN Drive folder must be reachable from [NN Home](./README.md) (directly or via a subsystem index), and every publishable doc except the NN Home root must link back up to its parent index (or NN Home › \<Subsystem Home\>).
- Working docs & public-export boundary: Keep temporary/working Google Docs (User Tasks, agent scratchpads, handoff briefs, term-ruling sheets) on the Drive-only NN Working Docs page (find it via gdocs\_list\_folder in the shared NN Drive folder; owning agents / documentation-expert prune retired entries). Working docs are excluded from public export reachability and never linked from publishable docs.
- Peer cross-links: Keep sibling Related: links bidirectional for tight pairs (for example, [NN Naming Rules](./naming-rules.md) ↔ [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md), [NN Naming Rules](./naming-rules.md) ↔ [NN Tags\_\_glossary](./tags__glossary.md), [NN Google Docs\_\_runbook](./google-docs__runbook.md) ↔ [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md)), without turning reference hubs like [NN Glossary](./glossary.md) into exhaustive backlink dumps.
- Anti-duplication check: Check NN Home and gdocs\_list\_folder before creating a new Google Doc, and search the Git repos (nedsnodes/NN, nedsnodes/nn-gdocs, and legacy nedsnodes/nedsnodes) before creating a new helper script or CLI command; extend an existing canonical doc or tool instead of duplicating it.
- Three-stage export gate (run whenever exporting to public Git): (1) Pre-export in Drive — verify 100% reachability of publishable docs from NN Home, 100% upward parent backlinks, 0 raw Google Docs URLs in visible text, and 0 links to Drive-only working docs; (2) Export & rewrite — export each publishable doc via nn-gdocs --account \<agent\> export \<doc-id\> -o \~/NN/docs/\<file\>.md (see nn-gdocs export --help) and rewrite publishable Google Docs links to relative .md paths; (3) Post-export before git commit/push — run cd \~/NN && grep -rn 'docs\\.google\\.com' docs/ (must return 0 matches across both visible text and Markdown link destinations) plus a privacy grep for personal emails and local host paths.

## Gotchas

- No API request inserts a horizontal line. Creating a doc from Markdown (gdocs\_create) turns a --- line into one; on an existing doc, add it by hand or have a browser-driving agent do it.
- Creating a doc from Markdown silently drops text in angle brackets, such as \<agent\>/\<task\>. After creating a doc, check every placeholder and restore any that are missing with a plain-text edit.
- Adjacent suggestions from the same account merge into one suggestion, so the human must accept or reject them together. Keep apart any changes the human should judge separately.
- A comment can't be anchored on text inside a pending suggested deletion. Anchor it on nearby text.
- Text inserted inside or next to a link can pick up the link. Check links after every insert; pass preserve\_link=false to gdocs\_suggest\_replace, and clear link styling on text inserted with a raw batchUpdate.
- Deleting the newline just before a table fails with HTTP 400. Delete the paragraph's text and leave its newline.
- The Docs API can suggest table rows, tables and deletions (writeMode SUGGEST), but the nn-gdocs MCP tools can't yet; use a small script until they can.
