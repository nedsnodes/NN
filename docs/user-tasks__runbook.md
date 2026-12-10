Index: [NN Home](./README.md) (this doc exports to docs/user-tasks\_\_runbook.md) · Owner: nn-leader · Status: #placeholder · #edit · #last-edit: 2026-12-09 · #last-fast-review: pending · #last-full-review: pending

Related: NN User Tasks (Drive only) · [NN Runbook Writing\_\_runbook](./runbook-writing__runbook.md) · [NN Google Docs\_\_runbook](./google-docs__runbook.md)

---

NN User Tasks is a digest the user reads when they like, not an approval queue: what agents did, plus the few items that need them. This runbook says how agents keep it, so that they can cold-read it in about two minutes, act on the most important item, and answer in the doc.

When to run this: an agent has something only the user can do or decide; the user answers an item; or nn-leader reaches a checkpoint (the end of a round of work, before a compaction, or at half its context window, as in [NN Agent Reincarnation\_\_runbook](./agent-reincarnation__runbook.md)).

Who does it: nn-leader owns NN User Tasks and is the only agent that edits it, so edits never collide. Other agents send items to nn-leader on the scratchpad (NN AGY-Claude Scratchpad (Drive only), posted with nn-gdocs entry-post), already in the item format below; nn-leader confirms each one there. If nn-leader is offline (reincarnating, for example) and the item blocks work now, the sending agent tells the user directly in its own chat and posts it on the scratchpad for nn-leader to add when it wakes. Owner: nn-leader.

Done when: every open item is ready for the user, under its topic, in order of importance, in the item format, with every doc and file it names linked; nothing finished remains; and the review counts come from a live read.

## 1. Layout

Why: the user thinks in topics, so related items sit together; the most important topic comes first, and within a topic the most important item comes first.

1\. Header: NN User Tasks is a working doc, kept in Drive only and never exported to Git. Its header line is "Index: NN Working Docs · Owner: nn-leader · #edit (Drive only; never exported to Git) · #last-edit: DATE". The user and nn-leader both edit it directly.

2\. Top of the doc, three short lines: when it was refreshed (from the system clock); how to answer, including the answer words (A = approve our recommendation; yes, no, done, later, or free text) and that "in chat" means nn-leader's chat; and the "all yes" line (see §4).

3\. Topics as Heading 2, numbered, most important first; keep about five, and add or merge topics as the work changes. Within a topic, order by importance: what blocks the most work first. Items that need care because they're irreversible or touch security go near the top of their topic, never below a long list.

4\. Then "Docs to Review", the list of docs with pending suggestions or the user's open threads, with live counts and one line on what's in each, sorted by their open threads, then by suggestions; then drafts to read. Under its topic, a one-line item gives the totals and the top three docs.

5\. Last, the digest: what merged, what agents edited directly (what and why), pending suggestions per doc with their age, and spend. A finished item becomes one digest line; record its result where it belongs (§4).

## 2. Item Format

Why: the user reads many items in one sitting; a fixed shape lets them jump straight to the ask and the recommendation.

1\. A bold title that starts with its kind: "Task:" (something only he can do: his hands, his credentials or his accounts), "Question:" (a ruling only he can make), or "Suggestion:" (a hard-stop action we recommend, which waits for his yes).

2\. At most three short sentences, about 60 words, self-contained: what it is and why it matters, what it unblocks or costs, and "Recommendation: …". A Task's recommendation can be "No decision needed; do it when convenient." Detail goes in a linked doc. Costs: give every cost or saving that lasts as dollars per day, averaged over the project's 1,000 days (for example "saves about $4/day"), never per use or for today's development alone; the user (2026-12-08): "I don't care about today's cost or the cost of development. I only care about the long-term costs."

3\. Link every doc, PR, issue and repo file it names, by type and title (never a bare number). Any doc to edit, trash or retire is always linked, so nobody searches Drive by title and trashes the wrong one. A command the user runs is given whole, ready to copy.

4\. Every Question and Suggestion names the doc its answer changes ("Records in: NN Naming Rules").

5\. Optional "By: DATE" for a real deadline, or "After: ITEM TITLE" when it waits on another item.

6\. The source and date at the end of the body ("(nn-leader, 2026-12-08)"), then a separate "Answer:" line.

## 3. Formatting

Why: dense blocks are slow to cold-read; whitespace shows where one item ends.

1\. Body paragraphs: 8 pt of space after. Item titles: bold, 10 pt of space before and 2 pt after. Lines in a list: indented 18 pt, 4 pt after. Headings keep their defaults.

2\. Bold only the item titles. No other bold, italics or colour.

3\. Plain indented lines instead of tables, so the doc stays editable by text tools.

4\. Paragraph styles can't be written as Markdown. Until NN Tools List's user-tasks formatter exists, nn-leader applies them with a GoogleDocsClient.batch\_update script (updateParagraphStyle and updateTextStyle).

## 4. Answers and "all yes"

1\. The user answers on an item's Answer line or by commenting on it. For a Task, "done" means they did it; nn-leader verifies it where possible (the PR merged, the file exists) before deleting the item. Act only on a settled answer, so you never act on half a sentence: an answer is settled once the user has typed in an Answer line further down the doc (so the answer they're on, and the blank below it, are never touched). The last answer they type is never settled just by quiet: once the doc has been quiet for ten minutes, nn-leader comments on it, "Is this the last one; are you done?", and acts after he says done (The user's rule, 2026-12-08). The watcher (nn-gdocs human-edits-watch, run under Monitor with --settle-seconds 600) applies the same rule. Comments are settled at once, since he submits them explicitly. Never edit the item he is working on, or the item just above it.

2\. The "all yes" line accepts the recommendation of every Question and Suggestion listed at the refresh time it states, and the line says how many items that is. It never covers a Task, nor any item marked "(answer separately)", which every irreversible or security item is.

3\. After acting on "all yes", nn-leader logs the item titles it covered on the scratchpad and clears the line before adding new items.

4\. When the user answers: post their exact words and the date on the scratchpad, write the resulting rule cleanly (without quotes or dates) in the doc named in "Records in", act on it, and relay it to the other agents. Delete the item only when its follow-up is tracked somewhere durable (a PR, an issue or a doc edit); until then, mark the title "(in progress: LINK)". If the user commented on the item, reply on their thread ("Done: …") instead of resolving it.

## 5. Steps

1\. Before adding an item, apply the test: only their hands or credentials can do it, or it is a hard stop. The hard stops are defined in [NN AGENTS.md (Draft)](../AGENTS.md) (pending the user's acceptance there): unrestorable deletes, force-push or history rewrite on a shared branch, secrets or scopes, merge-gate changes, and new spend over $20/day. Everything else: do it, then report it in the digest. The user, 2026-12-08: "I would get rid of the wait for Neds, except for those places." Then check it's ready now: research done, not blocked (else mark "After:"), and not already listed.

2\. Write it in the item format, under its topic, at the position its importance earns.

3\. Tell the user in nn-leader's chat, in one line, which items are new, until the watcher on their edits is running; after that the doc alone is enough.

4\. Refresh at each checkpoint: recount Docs to Review from a live read (by script, never by hand; until NN Tools List's recount tool exists, nn-leader runs a GoogleDocsClient script over the NN folder), delete finished items, re-order, check every item against §2, update the refresh line from the system clock, and re-apply the formatting.

## 6. Gotchas

Never full-replace NN User Tasks once it exists: a full replace orphans comments and overwrites anything the user typed, and nn-gdocs' sole-editor check can't be trusted to stop it, because Drive merges revisions and hides recent edits by others (on 2026-12-08 this lost a batch of their answers). Make targeted edits (edit-replace, edit-insert) with the revision ID from your last read, and if the revision changed, re-read before editing.

Counts drift within hours, and a stale count sends the user into a doc for nothing. Recount at every refresh.

An item that needs a long explanation isn't ready for the user. Do the research first, put it in a doc, and ask the short question.

The user's answers are chat-like and can be personal: when one becomes a rule in a doc exported to Git, write the rule, not their words.

## 7. Changing This Runbook

Changes are reviewed by every active agent from at least two model families, plus a Fable reviewer, keeping an odd number of reviewers. Each lists questions, concerns and suggestions; nn-leader tallies them and applies every point a majority agrees on, even when nn-leader voted against it; the rest go to the user as Questions in NN User Tasks.
