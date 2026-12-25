Parent: [user\_experience\_\_AA](../user_experience__AA.md) · Exports To: src/nn/user\_experience/docs/user\_tasks\_\_runbook.md · Owner: nn-leader · Status: #raw · #edit · #last\_edit: 2026-12-25T07:04Z · #last\_fast\_review: pending · #last\_full\_review: pending

Related: user\_tasks\_\_list (Drive only) · [runbook\_writing\_\_runbook](../../PIA/prose_info/docs/runbook_writing__runbook.md) · [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

---

Two pages hold what needs the user. user\_tasks\_\_list holds jobs that only the user can do, most important first. user\_questions\_\_list holds yes-or-no questions and decisions, each explained well enough to answer there. This runbook says how agents keep both short and clear.

When to run this: an agent has something only the user can do or decide; the user answers an item; or nn-leader reaches a refresh point (the end of a round of work, before a compaction, or at half its context window, as in [agent\_reincarnation\_\_runbook](../../agent_systems/named_agents/docs/agent_reincarnation__runbook.md)).

Who does it: nn-leader owns both pages and is the only agent that edits them, so edits never collide. Other agents send items to nn-leader with SendMessage, already in the item format below (agy posts them on the scratchpad); nn-leader confirms each one. If nn-leader is offline (reincarnating, for example) and the item blocks work now, the sending agent tells the user directly in its own chat and messages nn-leader, which adds it when it is back. Owner: nn-leader.

Done when: every open job and question is on its page once, in the format below, and nothing finished remains on either page.

## 1. Layout

Why: the user wants to see what matters most without reading anything else.

1\. Header: both pages live in Drive only and are never exported to Git. The user and nn-leader both edit them directly. Points 2 to 5 are about user\_tasks\_\_list; section 2 has the format of a question.

2\. Top of the doc, one line: when it was refreshed (from the system clock), a link to user\_questions\_\_list, and a link to this runbook.

3\. Two Heading 2 sections: "Needs You" for items that block work, then "When Convenient". Within each, put what blocks the most work first.

4\. No list of docs to review, no digest of what agents did, and no finished items. Results belong in the doc, PR or task they are about.

5\. When an item is finished, delete it. If its result isn't recorded anywhere yet, record it first in the doc it is about.

## 2. Item Format

Why: the user can act on a job from one line, but can't answer a question without knowing what it means for them (the user, 2026-12-24: "most of the questions lack context").

1\. A job goes on user\_tasks\_\_list: something that takes the user's hands, credentials or accounts. Give it a short heading or bold first words, and say "Optional" if nothing depends on it.

2\. Say in one or two short sentences what to do and why, then give the steps, or a link to the doc that has them.

3\. A question goes on user\_questions\_\_list: a decision only the user can make, including a yes to something that needs the user's approval. Its heading is a letter and the question itself. Letters are never reused or changed: after Z come AA, AB and so on, and nn-leader's handoff doc records the last one used. Below it, in plain words for someone who doesn't know our terms: what it is, why it needs the user, what a yes does, what a no does (or what each choice does), any lasting cost, our recommendation and which agent gets the answer. It ends with "Answer:". A question that needs a whole page gets its own doc, and user\_questions\_\_list links to it. If a question is already asked in another doc, only link to it.

4\. If no doc fits, the item holds the whole task, still as briefly as possible. Give a command whole, ready to copy, and link any doc to edit or trash.

5\. Name every doc and PR by its title, as a link, never by a bare number. Add "By: DATE" only for a real deadline.

6\. The user answers by typing after "Answer:", in the linked doc, or in chat.

## 3. Formatting

Why: a plain list is the fastest to scan.

1\. Real bullets with half-line spacing, which nn-gdocs makes from lines that start with "- ".

2\. No italics, colour or tables. Use bold only for a job's first words and for the labels in a question.

3\. Headings keep their defaults.

4\. edit-append and edit-insert don't make headings, so set a new section's heading style with a GoogleDocsClient.batch\_update script (updateParagraphStyle).

## 4. Answers

1\. The user answers by typing after "Answer:", by replying to a comment in a linked doc, or in chat. Never act on half a sentence. A comment or reply is settled at once, because the user submits it. Text typed into a doc is settled once the user has typed an answer to a later question on the same page, or once they confirm it: after ten quiet minutes, nn-leader comments "Is this the last one; are you done?" (the user's rule, 2026-12-08; the human-edits-watch command with --settle-seconds 600 applies it). For a job, "done" means they did it; nn-leader checks where it can before deleting the item.

2\. There is no "all yes" line (the user removed it, 2026-12-10), and nn-leader doesn't offer one in chat either. Every irreversible or security item needs its own answer.

3\. When the user answers with a question, or only in part, reply below it and keep the question on the page. When they decide: if the answer makes a rule, write it cleanly in the doc it belongs to, act on it, tell the agents it affects, reply on the comment ("Done: …") without resolving it, and take the question or job off its page (the user, 2026-12-24: "once you clear my answers please remove the completed parts"). Send each agent the user's exact words and what they were answering.

## 5. Steps

1\. Before adding an item, apply the test: only their hands or credentials can do it, it needs the user's approval, or it is a decision that only the user can make. First check whether you already may. These need the user's approval: unrestorable deletes, secrets, tokens or scopes, and admin changes outside a reviewed PR (rulesets, App permissions, keys). No agent force-pushes or rewrites a pushed commit, on any branch (git\_and\_github\_rules, section 1). A merge-gate change isn't one: it needs a second model family's approval, not the user's (merge\_\_HLD), except that a change to AGENTS.md also needs the user's yes (merge\_\_HLD §2.3). No spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference"). Everything else: do it, without asking. The user, 2026-12-08: "I would get rid of the wait for Neds, except for those places." Then check it's ready now: research done, not waiting on something else, and not already listed.

2\. Add a job to user\_tasks\_\_list in the position its importance earns, or a question to user\_questions\_\_list. Don't edit a page while the user is typing on it.

3\. Tell the user in nn-leader's chat, in one line, which items are new, until the watcher on their edits is running; after that the doc alone is enough.

4\. Refresh at each refresh point: delete finished items, take off any question or job that no longer matters, check that each linked question is still open in its doc, re-order, and update the refresh line from the system clock.

## 6. Gotchas

Never full-replace either page once it exists: a full replace orphans comments and overwrites anything the user typed, and nn-gdocs' sole-editor check can't be trusted to stop it, because Drive merges revisions and hides recent edits by others (on 2026-12-08 this lost a batch of their answers). Make targeted edits (edit-replace, edit-insert) with the revision ID from your last read, and if the revision changed, re-read before editing.

nn-leader runs one human-edits-watch for each of the two pages. Neither sees replies in the linked docs, so look there too.

If you can't explain a question in a few short lines, it isn't ready for the user. Do the research first.

The user's answers are chat-like and can be personal: when one becomes a rule in a doc exported to Git, write the rule, not their words.

## 7. Changing This Runbook

Changes are reviewed by every active agent from at least two model families, plus a Fable reviewer, keeping an odd number of reviewers. Each lists questions, concerns and suggestions; nn-leader tallies them and applies every point a majority agrees on, even when nn-leader voted against it; the rest go to the user as questions on user\_questions\_\_list.
