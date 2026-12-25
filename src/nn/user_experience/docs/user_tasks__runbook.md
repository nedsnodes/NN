Parent: [user\_experience\_\_AA](../user_experience__AA.md) · Exports To: src/nn/user\_experience/docs/user\_tasks\_\_runbook.md · Owner: nn-leader · Status: #raw · #edit · #last\_edit: 2026-12-25T06:49Z · #last\_fast\_review: pending · #last\_full\_review: pending

Related: user\_tasks\_\_list (Drive only) · [runbook\_writing\_\_runbook](../../PIA/prose_info/docs/runbook_writing__runbook.md) · [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

---

user\_tasks\_\_list is a short list of what needs the user, most important first. Discussion belongs in the doc each item is about, not here, so an item is only a brief summary and a link. This runbook says how agents keep the list short enough to read in about a minute.

When to run this: an agent has something only the user can do or decide; the user answers an item; or nn-leader reaches a refresh point (the end of a round of work, before a compaction, or at half its context window, as in [agent\_reincarnation\_\_runbook](../../agent_systems/named_agents/docs/agent_reincarnation__runbook.md)).

Who does it: nn-leader owns user\_tasks\_\_list and is the only agent that edits it, so edits never collide. Other agents send items to nn-leader with SendMessage, already in the item format below (agy posts them on the scratchpad); nn-leader confirms each one. If nn-leader is offline (reincarnating, for example) and the item blocks work now, the sending agent tells the user directly in its own chat and messages nn-leader, which adds it when it is back. Owner: nn-leader.

Done when: every open item is on the list once, most important first, in the item format; each question's detail is in a comment in the doc it links; and nothing finished remains.

## 1. Layout

Why: the user wants to see what matters most without reading anything else.

1\. Header: user\_tasks\_\_list lives in Drive only and is never exported to Git. The user and nn-leader both edit it directly.

2\. Top of the doc, one line: when it was refreshed (from the system clock), how to answer, and a link to this runbook.

3\. Two Heading 2 sections: "Needs You" for items that block work, then "When Convenient". Within each, put what blocks the most work first.

4\. No list of docs to review, no digest of what agents did, and no finished items. Results belong in the doc, PR or task they are about.

5\. When an item is finished, delete it. If its result isn't recorded anywhere yet, record it first in the doc it is about.

## 2. Item Format

Why: dialog belongs in the right doc, where its context is.

1\. Each item is one bullet that starts with its kind: "Task:" (something only the user can do: their hands, credentials or accounts) or "Question:" (a decision only the user can make, including a yes to something that needs the user's approval). Start with "Optional:" if nothing depends on it.

2\. One or two short sentences: what is asked, and what we recommend. Then a link to the doc where it is discussed.

3\. Put the detail in a comment on the passage it concerns in that doc: what it is, why it matters, what was checked, the risk, the lasting cost in dollars per day, the recommendation, and the source and date. If a doc already discusses the question, link to that section instead.

4\. If no doc fits, the item holds the whole task, still as briefly as possible. Give a command whole, ready to copy, and link any doc to edit or trash.

5\. Name every doc and PR by its title, as a link, never by a bare number. Add "By: DATE" only for a real deadline.

6\. The user answers in the linked doc, in chat, or by typing under the item.

## 3. Formatting

Why: a plain list is the fastest to scan.

1\. Real bullets with half-line spacing, which nn-gdocs makes from lines that start with "- ".

2\. No bold, italics, colour or tables.

3\. Headings keep their defaults.

4\. edit-append and edit-insert don't make headings, so set a new section's heading style with a GoogleDocsClient.batch\_update script (updateParagraphStyle).

## 4. Answers

1\. The user answers by replying to the comment in the linked doc, in chat, or by typing under the item. Never act on half a sentence. A comment or reply is settled at once, because the user submits it. Text typed into a doc is settled once the user has typed an answer further down, or once they confirm it: after ten quiet minutes, nn-leader comments "Is this the last one; are you done?" (the user's rule, 2026-12-08; the human-edits-watch command with --settle-seconds 600 applies it). For a Task, "done" means they did it; nn-leader checks where it can before deleting the item.

2\. There is no "all yes" line (the user removed it, 2026-12-10). Every irreversible or security item needs its own answer.

3\. When the user answers: write the resulting rule cleanly in the doc it belongs to, act on it, tell the agents it affects, reply on the comment ("Done: …") without resolving it, and delete the item from the list.

## 5. Steps

1\. Before adding an item, apply the test: only their hands or credentials can do it, it needs the user's approval, or it is a decision that only the user can make. First check whether you already may. These need the user's approval: unrestorable deletes, secrets, tokens or scopes, and admin changes outside a reviewed PR (rulesets, App permissions, keys). No agent force-pushes or rewrites a pushed commit, on any branch (git\_and\_github\_rules, section 1). A merge-gate change isn't one: it needs a second model family's approval, not the user's (merge\_\_HLD), except that a change to AGENTS.md also needs the user's yes (merge\_\_HLD §2.3). No spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference"). Everything else: do it, without asking. The user, 2026-12-08: "I would get rid of the wait for Neds, except for those places." Then check it's ready now: research done, not waiting on something else, and not already listed.

2\. Post the detail as a comment in the doc it is about, then add the item to the list in the position its importance earns.

3\. Tell the user in nn-leader's chat, in one line, which items are new, until the watcher on their edits is running; after that the doc alone is enough.

4\. Refresh at each refresh point: delete finished items, check that each question is still open in its doc, re-order, and update the refresh line from the system clock.

## 6. Gotchas

Never full-replace user\_tasks\_\_list once it exists: a full replace orphans comments and overwrites anything the user typed, and nn-gdocs' sole-editor check can't be trusted to stop it, because Drive merges revisions and hides recent edits by others (on 2026-12-08 this lost a batch of their answers). Make targeted edits (edit-replace, edit-insert) with the revision ID from your last read, and if the revision changed, re-read before editing.

Look for the user's replies in the linked docs too. The watcher on user\_tasks\_\_list doesn't see them.

An item that needs a long explanation isn't ready for the user. Do the research first and put it in the doc, then ask the short question.

The user's answers are chat-like and can be personal: when one becomes a rule in a doc exported to Git, write the rule, not their words.

## 7. Changing This Runbook

Changes are reviewed by every active agent from at least two model families, plus a Fable reviewer, keeping an odd number of reviewers. Each lists questions, concerns and suggestions; nn-leader tallies them and applies every point a majority agrees on, even when nn-leader voted against it; the rest go to the user as Questions in user\_tasks\_\_list.
