Parent: [tools\_\_AA](../../tools__AA.md) · Exports To: src/nn/tools/gdocs\_tools/docs/gdocs\_content\_bridge\_\_HLD.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:12Z · #last\_fast\_review: 2026-12-25T09:13Z · #last\_full\_review: pending

Related: [gdocs\_tools\_\_runbook](./gdocs_tools__runbook.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md)

---

Scope: a tool (or meta-tool node) that separates what a Google Doc says from how Google Docs stores and edits it, so agents read and write plain content and code does the Docs mechanics. Out of scope: Docs formatting beyond headings, lists, tables, links, bold and italics.

## 1. Why

The user, 2026-12-08: agents "only need to know the content, like if they were reading an MD file. They don't need to know the weird formatty stuff of GDocs." Reading and writing each have a thinking part and a mechanical part; today agents do both.

What the mechanical part cost us in one day: suggestion markers mixed into the text; anchors that must be unique and can't span a suggestion; one tool call per edit; adjacent suggestions merging into one; inserted text picking up a neighbor's link; no API for horizontal lines; comments that can't anchor inside a suggested deletion; and full reads over Claude Code's tool-result size cap (see gdocs\_tools\_\_runbook › Gotchas and efficiency\_\_AA §8.5).

## 2. Design

Read: the bridge exports the doc to a working copy for the agent: the content as Markdown, plus a short metadata block of open comments and suggestions, each with an id, the quoted text it's anchored to, its author and its words. The content is the base text, without pending suggestions; each pending suggestion is listed in the metadata block with its id and the text it changes, so anchoring stays clean. The bridge records the doc's revision id, so that it can tell whether the doc has changed since.

Write: the agent edits the working copy with ordinary file tools. To comment or reply, it adds an entry to a small actions file beside the working copy (comment on a quoted span, or reply to a thread id), so comment syntax never mixes with the doc's prose. The bridge then diffs the working copy against the base at word level inside each changed paragraph (so a one-word fix is a one-word suggestion and mid-paragraph links survive), maps each changed span back to its range in the doc, refuses with a clear error any change that overlaps a pending suggestion, and applies the rest the way the doc's edit permission allows: a direct edit (#edit) or a suggestion (#suggest). Each change is its own suggestion, so the human can judge it alone. If the doc changed since the base, the bridge merges three ways or stops and says what conflicts. For #edit working docs that are rewritten whole (such as an agent-state doc), it has a fast path that overwrites the whole body (--write-mode replace\_all, never chosen by itself). Pending suggestions in the old text are gone and its comments lose their place, so use it only on a doc that no one else edits or comments on. It is refused on a #suggest doc, and when the doc has changed since the read or Drive's history shows another editor.

Mechanical steps are code. A prompt runs only when code can't map a change (for example a moved paragraph or an edited table), and returns $needs\_human when it can't decide either.

Change lists instead of a working copy (2026-12-08). For most edits, agents now skip the working copy and send a change list to nn-gdocs change-list-apply (MCP gdocs\_change\_list\_apply). A change list is a JSON list of replace, insert\_after, append, comment and reply changes, each anchored on exact text and optionally naming its own doc. The tool reads each doc once, refuses the changes it can't place safely (a missing anchor, a repeated one, one on a pending suggestion, or one overlapping another change), and applies the rest in one batchUpdate pinned to the read's revision. It then re-reads to confirm, and returns each edited paragraph. The format and the tool's design are in meta\_tools\_\_HLD §7. It keeps three things from this design: the base revision pin, the refusal of edits on pending suggestions, and the mode taken from the doc's tag. It drops the Markdown working copy, the word diff and the three-way merge, which cost more than plain MCP calls in the A/B of section 4. The bridge stays for large prose rewrites, where writing a whole section beats listing its edits.

## 3. Format: Markdown for Content, JSON for Metadata

Measured 2026-12-08: the same doc as JSON blocks is 1.19–1.23 times the bytes of its Markdown (1.36–1.39 times when indented), before counting JSON's extra punctuation tokens, and models read and write prose more reliably as Markdown. So content stays Markdown; the metadata block (ids, anchors, counts) is JSON, where structure is the point.

## 4. How We'll Know It's Better

Run the A/B harness (efficiency\_\_AA) on real doc-editing tasks: today's MCP tools against the bridge, scored on correct edits, misplaced or failed edits, tokens spent, context filled and wall time.

First A/B results (2026-12-08, 12 runs on claude-sonnet; full breakdown in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §4.1): Direct nn-gdocs MCP beat the bridge overall (1.000 accuracy, $0.0753/run, 13.8s vs. Bridge 0.976, $0.2794/run, 46.1s). On prose-only multi-edit + comments (multi\_edit\_suggest), Bridge matched 1.000 accuracy and cut turns 70% (3.0 vs. 10.0) and cost 11% ($0.0944 vs. $0.1065) — short of the 25% bar on a 5-section doc. Root bottleneck found: gdocs\_bridge\_write returns needs\_human on appended Markdown headings (causing 15–18 turn / $0.65 retry loops on batch\_terminology\_edit). Next step before re-testing: add native appended-section/heading support to gdocs\_bridge\_write, then test larger prose batches (\>= 10 edits).

## 5. Open Questions

Still open (#open-question): whether a minimal-context agent should do the reading and writing for the working agent. For now it is a pure tool that the agent calls. Settled: working copies are files on disk in a git-ignored scratch directory outside any tracked worktree (DOC-SLUG.md, DOC-SLUG.meta.json, DOC-SLUG.actions.json). Each agent uses a directory of its own, since the names depend only on the doc. A tool result would pin the whole doc in context for the rest of the session, and a tracked path risks committing Drive IDs to the public repo.
