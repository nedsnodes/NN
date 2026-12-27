*Parent:* [*code\_review\_\_AA*](../code_review__AA.md) *· Exports To: src/nn/design\_to\_main/code\_review/docs/code\_review\_\_runbook.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:02Z · #last\_fast\_review: 2026-12-26T23:12Z · #last\_full\_review: 2026-12-25T22:55Z*

*Related:* [*coordination\_\_AA*](../../../agent_systems/coordination/coordination__AA.md) *·* [*NN\_glossary*](../../../pinfo/glossaries/docs/NN_glossary.md) *·* [*prose\_code\_data\_\_HLD*](../../../pinfo/docs_system/docs/prose_code_data__HLD.md) *·* [*python\_tooling\_\_HLD*](../../../tools/python_tooling/docs/python_tooling__HLD.md)

---

# How to get a pull request reviewed: the steps

- When to read this: before asking for review on a pull request, or before reviewing one. For a question about how review or merging works, ask documentation-expert on ned-box (it explains the rules and never reviews code): uv run --project \~/NN python -m nn.pinfo.docs\_system.documentation\_expert.documentation\_expert\_ask "QUESTION"
- Who does it: the PR's author, except where a step names another agent. If you were asked to review by hand, use the brief you were sent (step 3), and post your verdict on GitHub from your own account.
- Done when: the PR is merged. Before that, every finding is fixed in a new commit or declined (step 5), CI is green, nn-review1 and codex or agy have approved the head (the PR's latest commit), and every request for changes is settled: the same reviewer has approved a later commit (for agy's request, codex's approval of a later commit is enough, once the PR description says which of agy's findings you declined and why), or the tie-break or nn-leader has decided for you (step 6). The design is in [code\_review\_\_AA](../code_review__AA.md).

## Steps

### Step 1: Check your work locally

- In your worktree, run uv run ruff check ., uv run ruff format --check . and uv run python -m nn.test\_systems.affected\_tests\_run, from the worktree's top directory. affected\_tests\_run runs only the tests that your change can affect, or all of them when it can't tell. The merge gate does the same; GitHub still runs every test, on each PR and on main after each merge. If your branch doesn't have affected\_tests\_run yet, run uv run pytest -n 6 in its place. If you changed how NN uses an outside program, also run the \*\_\_outside\_dependency\_test.py files it affects.
- The repo is public, so check privacy. The diff must hold no personal email address, local home path or secret. Read the diff for these. If you find one in a commit, pushed or not, do what the git-and-github skill says (.agents/skills/git-and-github/SKILL.md). Before your first push, git log origin/main..HEAD -p -S "/Users/" must also print nothing: it finds Mac paths in every commit, but nothing else. On ned-box, run it with -S "$HOME/" too. After your first push, those commands would still list a path you have since removed, so from then on just read git diff origin/main...HEAD.

### Step 2: Open the PR and start its three reviews

- If the PR changes how NN uses Git or GitHub, name in its description the Git & GitHub doc you updated: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md), [merge\_\_HLD](../../merge/docs/merge__HLD.md) or [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md). Otherwise the Claude reviewer blocks it.
- On ned-box, run this in the background: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER --repo OWNER/REPO. It starts every review that the PR's latest commit still needs, all at the same time. For a new PR those are nn-review1's (Claude), nn-codex's and nn-agy's, but codex and agy don't review a PR that they wrote. If a review fails, it runs that review once more.
- When the reviews by nn-review1 and codex are in, it prints one JSON answer with each verdict, the findings of the reviews it ran, who couldn't review (couldnt\_review) and next\_step. Do what next\_step says. It waits for agy only if codex wrote the PR or can't review, or in a tie-break (step 6). If agy requests changes after the answer, late\_agy\_finding\_alert sends you its blocking and important findings (any minor ones are only in its review on the PR): before the merge, treat them like the other findings (step 5), and after it, fix a real bug in a new PR. If the same commit had earlier reviews, read their findings on the PR. Exit 0 means that the PR has the approvals it needs. Exit 1 means that something is left to do, such as settling findings or splitting the PR. Exit 2 means that the command itself failed: do what its reasons say, and run it once more. If it fails the same way again, message code\_review\_system\_manager.
- Push nothing while it runs. Then go to step 4.

### Step 3: Write a brief, only for a review by hand

- The command in step 2 writes the reviewers' briefs, so skip this step for them. If you ask for a review any other way, such as with a prompt of your own, write a brief that holds the points below, cold-read it (the cold-read skill) and send it.
- When you send the brief, follow the guardrails in [coordination\_\_AA](../../../agent_systems/coordination/coordination__AA.md): use the commands in models\_\_AA (Drive only), which run codex read-only and give agy the --settings that limit what it can do. Never give agy a prompt from a shell without those --settings. Put the diff and every other file the reviewer needs in the folder that the command names, since one refused file ends agy's run.
- What to look for: bugs in ordinary use, even if the code hasn't run yet, security flaws, missing tests of normal behavior, or of failures that have happened or that you can show will happen, and over-engineering, meaning code, state or tests that guard against speculative failures. With each failure, show the case that triggers it ([NN\_principles](../../../common/docs/NN_principles.md), section 2, says what counts). If you can't, don't report it, not even as Minor. For over-engineering, say what to delete. In an ordinary export of Google Docs (not a prompt, a skill, AGENTS.md or one of your own rules), text that would mislead an agent is Minor. For a new or changed tool, add the checklist in [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md).
- Privacy, which the reviewer checks: the PR adds no personal emails, local home paths or secrets. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- How to answer: rate each finding Blocking (must be fixed before merging), Important (should be fixed in this PR) or Minor (optional), and end with APPROVE, APPROVE WITH MINOR NOTES or REQUEST CHANGES. Any Blocking or Important finding means REQUEST CHANGES. APPROVE WITH MINOR NOTES is an approval, and the author may decline its notes.
- Facts the reviewer can rely on because you checked them, such as the current date, the SDK versions in uv.lock and which checks pass. A wrong brief causes false findings.

### Step 4: Check that you have the reviews you need

- Every PR needs two approvals of its latest commit: nn-review1's, and codex's or agy's. If any of the three reviews requests changes, go to step 5, then step 6, even if you have both approvals.
- If only one of codex and agy couldn't review, go on with the other reviews.
- Never approve by hand as nn-agy or nn-codex. An approval must come from the command. The merge tool refuses one by hand as nn-agy, but can't tell one as nn-codex.
- If neither codex nor agy could review, leave the PR open and tell nn-leader. No PR merges without an approval by one of them.

### Step 5: Fix or decline each finding

- Read the findings of all the reviews that needed-reviews waited for before you edit. Put the fixes in one new commit on top of the one that was reviewed. Never amend or force-push, which hides what changed.
- Apply the 2-condition guard rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 6) to every finding that asks for a guard, a check or a test against a failure, whoever raised it. Fix it only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or you can show the case that triggers it ([NN\_principles](../../../common/docs/NN_principles.md), section 2); and (2) it would cost more than the fix. Always fix a plain bug, meaning code that does the wrong thing in ordinary use, even if it hasn't run yet, unless the reviewer rated it Minor: then you may decline it. Make the smallest change that fixes it. Deleting code is often the best fix. Never add state, locking or retries for a speculative case.
- If your PR fixes a failure that has happened, fix it on every path for which you can show the case.
- Fix a security flaw, a broken NN rule, a missing test of normal behavior or over-engineering that a reviewer rates Blocking or Important, unless the finding is wrong. Decline every finding that these points don't tell you to fix, each in one line of the PR description, such as 'speculative: \<why\>' (`#not_worth_checking`). Don't file a follow-up issue for it. A declined finding doesn't block a merge by itself, but you still need the approvals from steps 2 and 4. Step 6 says what to do when a reviewer still requests changes over it.
- If a finding questions how an external API works, check the live docs or run a test before you change working code.
- Never fix a finding with code that hides corrupt or missing inputs behind silent empty fallbacks.
- If you changed anything, run step 1's checks again, then push.

### Step 6: Get the new commit reviewed

- An approval counts only for the commit it was given on. After your push, run needed-reviews again, as in step 2. It starts nn-review1's review and codex's, or agy's if codex wrote the PR or can't review. If agy requested changes, it starts agy's too, without waiting for it: codex's approval of the new commit settles agy's request, because codex has then read in the description which of agy's findings you declined and why. If you declined them all, push an empty commit for this. Each review covers the whole PR.
- If reviewers requested changes for the first time and you declined everything they raised, put the declines in the PR description, push a commit (an empty one will do), and run needed-reviews again. No reviewer reviews the same commit twice, and each reads the description. If you have the approvals you need and only findings from reviewers who approved are left, they need no new commit: just add the declines to the description.
- When a reviewer requests changes again and only findings you declined are left, settle that by the next points before you push anything.
- If nn-review1 requests changes again, and only findings you declined are left, ask nn-leader to decide. If nn-leader disagrees with you, fix the finding. If nn-leader agrees with you, put that decision in the PR description, push an empty commit and get the reviews again, because no PR merges without nn-review1's approval.
- If agy requests changes again, only findings you declined before are left, and codex has approved this commit, that settles it: push nothing, and go to step 7 once nn-review1 has approved this commit too. If codex wrote the PR, can't review or didn't approve this commit, nn-leader decides.
- Tie-break: when codex requests changes again, and only findings you declined are left, push nothing, since a new commit cancels the approvals you have. Run needed-reviews again: on an unchanged commit it starts agy's review, which decides. First check that the PR description gives each finding and your reason, since the review reads them there. If it approves, the request is settled: go to step 7 once nn-review1 has approved this commit too. If it agrees with a finding, fix that finding and start this step again. If it raises something new, fix or decline that as in step 5. In these cases nn-leader decides instead: agy requested changes on the earlier commit too (even if it is still reviewing this one), wrote the PR, can't review or has already reviewed this commit, or it requests changes only over new findings that you declined. If nn-leader agrees with you but neither codex nor agy has approved this commit, put that decision in the PR description, push an empty commit and start this step again.
- If codex requested changes and can't review the new commit, agy decides: needed-reviews starts its review, unless it is already there. If agy had requested changes too, nn-leader decides.
- Don't ask anyone whom this step doesn't name about a declined finding. codex and agy post their findings as comments, so there is nothing to dismiss.

### Step 7: Merge

- Merge with the merge skill once CI is green and the latest commit is approved by nn-review1 and by codex or agy, and once every request for changes is settled. Don't ask the user, except for a change to AGENTS.md (the merge skill says when).
- If CI fails for a reason outside the PR, such as a failed download or a flaky test, close and reopen the PR, with no new commit and while no review is running. That starts CI again, and the approvals stay (agents can't use gh run rerun). If the cause is on main, wait until it is fixed there. If the PR caused the failure, fix it in a new commit. If the PR conflicts with main, merge main into it. After any new commit, go back to step 6. Don't push while needed-reviews is running: its reviews are then wasted. If only agy is still reviewing after it has answered, don't wait for agy, unless next\_step says to. Gather every finding first, then push once.
- After about 3 substantive review rounds on one module, stop patching and have it rewritten from scratch (`three_round_rewrite` in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)), then test and review it again.

## Gotchas

- Don't write in this runbook how well a reviewer does: the reviewers read it.
- Never post a review comment from the user's GitHub account. Use your own, or message the PR's author directly (SendMessage).
- nn-review1 refuses a diff over 200,000 bytes, so split a larger PR.
