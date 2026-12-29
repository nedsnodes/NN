Owner: nn-leader

Parent: [user\_experience\_\_AA](../user_experience__AA.md)

Read to use: user\_tasks\_\_list (Drive only) · [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

---

One page, user\_tasks\_\_list (Drive only), holds everything that needs the user: questions, reviews, concerns, and jobs that only the user can do, most important first. This runbook says how agents keep the page easy to understand and up to date.

When to run this: an agent has something only the user can do or decide; the user answers an item; or nn-leader reaches a refresh point (the end of a round of work, before a compaction, or when a hook says that its context is past its limit).

Who does it: any agent adds its own items, without asking nn-leader first (section 5, steps 1 and 2). nn-leader owns the page: it orders the items, watches for answers, passes them on and removes what is finished. It takes an unfinished item off only if the item fails the test in section 5, step 1, or no longer matters, and then tells the agent why. Two programs also write there, and change none of its items' text: nn-gdocs rename gives a link that shows a doc's old title the new one, and the header check (doc\_header\_sweep), which runs every hour and about 2 minutes after an edit, corrects the header.

Done when: every open item is on the page once, in the format below, and nothing finished remains there.

## 1. Layout

Why: the user wants to see what matters most without reading anything else.

1\. The page lives in Drive only and is never exported to Git. The user and agents edit it directly.

2\. Top of the doc, one short paragraph: when it was refreshed (from the system clock), what the page is, how to answer, that what the `user` types stays until an agent has replied, and a link to this runbook.

3\. Two Heading 2 sections: "Needs You" for items that block work, then "When Convenient". Within each, put what blocks the most work first, whether it is a question, a review or a job.

4\. No digest of what agents did, and no finished items. Results belong in the doc, PR or task they are about.

5\. When an item is finished, delete all of it, from its heading to the line above the next heading, and tell the `user` in chat (section 4, point 4). Then read the page: no stars, empty heading or row of blank lines may be left. If its result isn't recorded anywhere yet, record it first in the doc it is about. If the `user` answered in a doc made only for these questions, save a copy with the answers where the agent that uses them keeps its data, check that it holds every answer, and move the doc to the Drive trash, as [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 4, says. The `user` has agreed to this for all such docs.

## 2. Item Format

Why: the user reads each item without any background, so it must make sense to a cold reader; short is a bonus.

1\. Every item has the same format. Its Heading 3 says what the user has to do, such as "Decide who reads a design" or "Rename two GitHub Apps".

2\. Cold-read each new or reworded item before the user sees it: one fast cold read with --zero\_context, as the cold-read skill says, after a batch of changes, and none when an item is only removed. Below the heading, in plain words for someone who knows nothing about it: what it is, why it needs the user, and what to do or decide. Say what each NN name or term means, or leave it out. Leave out what the user doesn't need, but never what they need to understand it.

3\. If the user has to decide something, also say what each choice does, any lasting cost (in money, only if it is over $200), and our recommendation. Several questions about one thing go in one item, numbered, each with its own "Answer:" line right below it (point 6). If a question is about another doc, ask it here and link to that doc; put no "Answer:" line there, so that there is one place to type an answer. The user may still answer with a comment in the doc. For a review, link the doc to be reviewed, and say what that doc is for and what has changed or needs a yes. Put a concern as the question it raises.

4\. For a job, give the steps, or a link to the doc that has them. If no doc fits, the item holds the whole task. Give a command whole, ready to copy, and link any doc to edit or trash.

5\. Name every doc and PR by its title, as a link, never by a bare number. Add "By: DATE" only for a real deadline.

6\. Every item ends with a line that holds only "Answer:", also a review and a job, because the `user` comments on those too and needs to see where to type. In an item with numbered questions, the line below the last question is that line. Write the label exactly so, without stars, because human-edits-watch looks for it.

## 3. Formatting

Why: a plain list is the fastest to scan.

1\. Real bullets with half-line spacing, which nn-gdocs makes from lines that start with "- ".

2\. No bold, italics, colour or tables. Never type \*\* around a word: nn-gdocs writes the stars into the page as they are, and the `user` sees them.

3\. Headings keep their defaults.

4\. edit-append and edit-insert don't make headings, so set a new section's heading style with a GoogleDocsClient.batch\_update script (updateParagraphStyle).

## 4. Answers

1\. The user answers by typing after "Answer:", by replying to a comment in a linked doc, or in chat. Never act on half a sentence. A comment or reply is settled at once, because the user submits it. Text typed into a doc is settled in one of two ways. Either the user has typed an answer to a later question on the same page, and nothing on the page has changed for four minutes, so that they aren't still changing an earlier answer. Or they confirm it: after ten quiet minutes, nn-leader comments "Is this the last one; are you done?", or asks in chat. If they don't reply, the answer stays open on the page, and nobody acts on it. For a job, "done" means they did it; nn-leader checks where it can. If it is done, nn-leader tells the agents that were waiting for it and deletes the job. If it isn't, the job stays on the list and nn-leader tells the user what is still missing.

2\. There is no "all yes" line, and nn-leader doesn't offer one in chat either. Every irreversible or security item needs its own answer.

3\. When the `user` answers with a question, a comment, or only in part, reply on the page (point 4) and keep the item there. When they decide, act on it or send it to the agents who will. If the answer makes a rule, also write the rule in the doc it belongs to. If they answered in a comment, reply there ("Done: …") without resolving it. Until the work is done, a row in agent\_tasks\_\_list (Drive only) says who is doing it. Send each agent the user's exact words and what they were answering. Then take the whole item off the page, without waiting for the work, and tell the `user` (point 4). Before you take a typed answer off, read the page in your session: that puts the answer in your session's record, which is copied to ned-box within about a minute, so an agent that must check the words can still find them there. Tell the agent to look there.

4\. Nothing that the `user` typed disappears without a trace. While its item stays on the page, never delete or change the `user`'s words. Whoever acts on them, nn-leader or another agent, writes a short reply on the line right below them, which starts with the agent's name and the date, such as "nn-leader, December 29, 2026: ", and puts a new line "Answer:" below the reply. A reply only in chat isn't enough. The `user`'s words and the reply may go in two cases: the whole item goes, or the `user` has shown that they saw the reply, by answering it or by saying so in chat. When a whole item goes in which the `user` typed something, nn-leader tells the `user` in chat, in one line, which item it was and what was done with their answer.

## 5. Steps

1\. Before adding an item, apply the test: only the user's hands or credentials can do it, it needs the user's approval, or it is a decision, review or answer that only the user can give. First check whether you may already do it without the user. AGENTS says what always needs the user's yes. Every pull request into main needs approval from Claude and from a second company's model, codex or agy, and none needs the user's ([merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md)). No spend stop until NN is at full scale. Junk needs no question: when its owner says that nobody needs it and nothing unsaved is lost, delete it, in the Trash where there is one. Anything else that doesn't meet the test: do it, without asking. Then check it's ready now: research done, not waiting on something else, and not already listed.

2\. Add the item to user\_tasks\_\_list (Drive only) in the position its importance earns. Read the page, then add the item with one insert\_after change (nn-gdocs doc\_change\_list\_apply), never by rewriting the page: under "Needs You" if it blocks work, otherwise under "When Convenient". Say in it which agent asks, and which work is blocked, if any. Cold-read the item before you add it (section 2), and do other work until the user answers. nn-leader sees the change, sets the heading's style and moves the item if needed, and passes the answer on to you.

3\. nn-leader tells the user in chat, in one line, which items are new.

4\. Refresh at each refresh point: delete finished items, take off any item that no longer matters, check that each question from another doc is still open there, re-order, and update the refresh line from the system clock.

## 6. Gotchas

Never full-replace the page: a full replace orphans comments and overwrites anything the user typed, and nn-gdocs' sole-editor check can't be trusted to stop it, because Drive merges revisions and hides recent edits by others. Make targeted edits (edit-replace, edit-insert) with the revision ID from your last read, and if the revision changed, re-read before editing.

nn-leader runs one human-edits-watch for the page, with --settle-seconds 240, and starts it again after every event and at the start of every session. Its report says that something changed, not that the user is done: read the page and apply section 4, point 1, before acting on an answer. It doesn't see the linked docs, so each time it fires, and at each refresh point, read those too. A comment there counts as an answer.

If you can't explain an item so that someone new to it understands it, it isn't ready for the user. Do the research first.

The user's answers are chat-like and can be personal: when one becomes a rule in a doc exported to Git, write the rule. Quote them only where the exact words matter and hold nothing personal.

## 7. Changing This Runbook

nn-leader changes this runbook. An agent that has never seen it then checks that the new text is clear.
