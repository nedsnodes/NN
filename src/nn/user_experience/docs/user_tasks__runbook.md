Parent: [user\_experience\_\_AA](../user_experience__AA.md) · Exports To: src/nn/user\_experience/docs/user\_tasks\_\_runbook.md · Owner: nn-leader · Status: #raw · #edit · #last\_edit: 2026-12-26T20:51Z · #last\_fast\_review: 2026-12-26T10:38Z · #last\_full\_review: 2026-12-25T23:51Z

Related: user\_tasks\_\_list (Drive only) (Drive only) · [runbook\_writing\_\_runbook](../../PIA/prose_info/docs/runbook_writing__runbook.md) · [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

---

One page, user\_tasks\_\_list (Drive only), holds everything that needs the user: questions, reviews, concerns, and jobs that only the user can do, most important first. This runbook says how agents keep the page easy to understand and up to date.

When to run this: an agent has something only the user can do or decide; the user answers an item; or nn-leader reaches a refresh point (the end of a round of work, before a compaction, or at half its context window, as in [agent\_reincarnation\_\_runbook](../../agent_systems/named_agents/docs/agent_reincarnation__runbook.md)).

Who does it: any agent adds its own items, without asking nn-leader first (section 5, steps 1 and 2). nn-leader owns the page: it orders the items, watches for answers, passes them on and removes what is finished. It takes an item off only if the item fails the test in section 5, step 1, and then tells the agent why. Two programs also write there, and change none of its items' text: nn-gdocs rename gives a link that shows a doc's old title the new one, and the header check (doc\_header\_sweep), which runs every hour and about 2 minutes after an edit, corrects the header.

Done when: every open item is on the page once, in the format below, and nothing finished remains there.

## 1. Layout

Why: the user wants to see what matters most without reading anything else.

1\. The page lives in Drive only and is never exported to Git. The user and agents edit it directly.

2\. Top of the doc, one short paragraph: when it was refreshed (from the system clock), what the page is, how to answer, and a link to this runbook.

3\. Two Heading 2 sections: "Needs You" for items that block work, then "When Convenient". Within each, put what blocks the most work first, whether it is a question, a review or a job.

4\. No digest of what agents did, and no finished items. Results belong in the doc, PR or task they are about.

5\. When an item is finished, delete it. If its result isn't recorded anywhere yet, record it first in the doc it is about.

## 2. Item Format

Why: the user reads each item without any background, so it must make sense to a cold reader; short is a bonus.

1\. Every item has the same format. Its Heading 3 says what the user has to do, such as "Decide who reads a design" or "Rename two GitHub Apps".

2\. Cold-read each new or reworded item before the user sees it: one fast cold read with --zero-context after a batch of changes, and none when an item is only removed. Below the heading, in plain words for someone who knows nothing about it: what it is, why it needs the user, and what to do or decide. Say what each NN name or term means, or leave it out. Leave out what the user doesn't need, but never what they need to understand it.

3\. If the user has to decide something, also say what each choice does, any lasting cost, and our recommendation, and end with "Answer:". Several questions about one thing go in one item, numbered, each with its own "Answer:" line right below it. Always write the label exactly so, because human-edits-watch looks for it. If a question is asked in another doc, explain it here too and link to that doc; the user may answer in either place. For a review, link the doc to be reviewed, and say what that doc is for and what has changed or needs a yes. Put a concern as the question it raises.

4\. For a job, give the steps, or a link to the doc that has them. If no doc fits, the item holds the whole task. Give a command whole, ready to copy, and link any doc to edit or trash.

5\. Name every doc and PR by its title, as a link, never by a bare number. Add "By: DATE" only for a real deadline.

6\. The user answers by typing after "Answer:", in the linked doc, or in chat.

## 3. Formatting

Why: a plain list is the fastest to scan.

1\. Real bullets with half-line spacing, which nn-gdocs makes from lines that start with "- ".

2\. No italics, colour or tables. Use bold only for labels such as "Recommendation:" and "Answer:".

3\. Headings keep their defaults.

4\. edit-append and edit-insert don't make headings, so set a new section's heading style with a GoogleDocsClient.batch\_update script (updateParagraphStyle).

## 4. Answers

1\. The user answers by typing after "Answer:", by replying to a comment in a linked doc, or in chat. Never act on half a sentence. A comment or reply is settled at once, because the user submits it. Text typed into a doc is settled in one of two ways. Either the user has typed an answer to a later question on the same page, and nothing on the page has changed for four minutes, so that they aren't still changing an earlier answer. Or they confirm it: after ten quiet minutes, nn-leader comments "Is this the last one; are you done?", or asks in chat. If they don't reply, the answer stays open on the page, and nobody acts on it. For a job, "done" means they did it; nn-leader checks where it can. If it is done, nn-leader tells the agents that were waiting for it and deletes the job. If it isn't, the job stays on the list and nn-leader tells the user what is still missing.

2\. There is no "all yes" line, and nn-leader doesn't offer one in chat either. Every irreversible or security item needs its own answer.

3\. When the user answers with a question, or only in part, reply below it and keep the question on the page. When they decide, act on it or send it to the agents who will. If the answer makes a rule, also write the rule in the doc it belongs to. If they answered in a comment, reply there ("Done: …") without resolving it. Until the work is done, nn-leader's handoff doc says who is doing it. Then take the item off the page. Send each agent the user's exact words and what they were answering. Before you take a typed answer off, read the page in your session: that puts the answer in your session's record, which is copied to ned-box within about a minute, so an agent that must check the words can still find them there. Tell the agent to look there.

## 5. Steps

1\. Before adding an item, apply the test: only the user's hands or credentials can do it, it needs the user's approval, or it is a decision, review or answer that only the user can give. First check whether you already may. These need the user's approval: unrestorable deletes, secrets, tokens or scopes, and admin changes outside a reviewed PR (rulesets, App permissions, keys). No agent force-pushes or rewrites a pushed commit, on any branch ([git\_and\_github\_rules](../../design_to_main/git_and_github/git_and_github_rules.md), section 1). A pull request that changes a protected file needs a second model family's approval, not the user's ([merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md)), with one exception that also needs the user's yes: a change to AGENTS.md ([merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md) §2.3). A change to the merge gate's own code doesn't need the user's yes once the pull request has passed review; a GitHub ruleset is an admin change and still does. No spend stop until NN is at full scale. Anything that doesn't meet the test: do it, without asking. Then check it's ready now: research done, not waiting on something else, and not already listed.

2\. Add the item to user\_tasks\_\_list (Drive only) in the position its importance earns. Read the page, then add the item with one insert\_after change (nn-gdocs doc\_change\_list\_apply), never by rewriting the page: under "Needs You" if it blocks work, otherwise under "When Convenient". Say in it which agent asks, and which work is blocked, if any. Cold-read it first (section 2), and do other work until the user answers. nn-leader sees the change, sets the heading's style and moves the item if needed, and passes the answer on to you.

3\. Tell the user in nn-leader's chat, in one line, which items are new.

4\. Refresh at each refresh point: delete finished items, take off any item that no longer matters, check that each question from another doc is still open there, re-order, and update the refresh line from the system clock.

## 6. Gotchas

Never full-replace the page: a full replace orphans comments and overwrites anything the user typed, and nn-gdocs' sole-editor check can't be trusted to stop it, because Drive merges revisions and hides recent edits by others. Make targeted edits (edit-replace, edit-insert) with the revision ID from your last read, and if the revision changed, re-read before editing.

nn-leader runs one human-edits-watch for the page, with --settle-seconds 240, and starts it again after every event and at the start of every session. Its report says that something changed, not that the user is done: read the page and apply section 4, point 1, before acting on an answer. It doesn't see the linked docs, so each time it fires, and at each refresh point, read those too. An answer counts there whether it is typed or a comment.

If you can't explain an item so that someone new to it understands it, it isn't ready for the user. Do the research first.

The user's answers are chat-like and can be personal: when one becomes a rule in a doc exported to Git, write the rule. Quote them only where the exact words matter and hold nothing personal.

## 7. Changing This Runbook

Changes are reviewed by every active agent from at least two model families, plus a Fable reviewer, keeping an odd number of reviewers. Each lists questions, concerns and suggestions; nn-leader tallies them and applies every point a majority agrees on, even when nn-leader voted against it; the rest go to the user as questions on user\_tasks\_\_list (Drive only).
