Owner: code_review_system_manager

*Parent:* [*code\_review\_\_AA*](../code_review__AA.md)

*Read to use:* [*coordination\_\_AA*](../../../agent_systems/coordination/coordination__AA.md) *·* [*tool\_and\_meta\_tool\_writing\_\_AA*](../../../tools/tool_and_meta_tool_writing__AA.md) *·* [*NN\_principles*](../../../common/docs/NN_principles.md)

*Read to change:* [*code\_review\_\_HLD*](./code_review__HLD.md)

---

# How to get a pull request reviewed: the steps

- When to read this: before asking for review on a pull request (PR), or before reviewing one. For a question about how review or merging works, ask the documentation\_expert on ned-box (it never reviews code): uv run --project \~/NN python -m nn.pinfo.docs\_system.documentation\_expert.documentation\_expert\_ask "QUESTION"
- Who does it: the PR's author, except where a step names another agent. If you were asked to review by hand, use the brief you were sent (step 3), and post your verdict on GitHub from your own account.
- Done when: the PR is merged. Before that, every finding is fixed in a new commit or declined (step 5), or, if it came in a late request by agy, has a follow-up (step 6), CI is green, nn-review1 (Claude) and codex or agy have approved the head (the PR's latest commit), and every request for changes is settled (step 6).

## Steps

### Step 1: Check your work locally

- From your worktree's top directory, run uv run ruff check ., uv run ruff format --check . and uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=no -rN --disable-warnings, which runs the tests that your change can affect and shows no test code, because whoever writes the code may not see its tests. GitHub runs the same ones on the pull request. All tests run on main every few hours. If you changed how NN uses an outside program, also run the \_\_outside\_dependency\_test.py files it affects.
- The repo is public, so read the diff for personal email addresses, local home paths and secrets. If you find one in a commit, pushed or not, do what the git-and-github skill says (.agents/skills/git-and-github/SKILL.md). Before every push, after a git fetch origin, also read the commits that aren't on GitHub yet: git log HEAD --not --remotes=origin -p --remerge-diff. It leaves out what another agent has pushed, and shows what you typed to settle a merge conflict. A coder and a test\_coder put -- and the paths of their own files at its end, because they may not read each other's files. Run it again with -S "/Users/" after -p, which finds Mac paths but nothing else, and on ned-box with -S "$HOME/" too: neither may show a line that adds such a path.

### Step 2: Open the PR and start its reviews

- Push the branch and open the PR as step 3 of the git-and-github skill says. (A session without an agent name, in a folder for one task such as codex-fix, uses plain git and gh instead.) If the PR changes how `NN` uses Git or GitHub, name in its description the Git & GitHub doc you updated: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md), [merge\_\_HLD](../../merge/docs/merge__HLD.md), [code\_review\_\_HLD](./code_review__HLD.md) or [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md). If the change makes none of them wrong, write this line instead, with your reason in place of WHY: No Git & GitHub doc changes: WHY. If the description has neither, needed-reviews starts no first review of a PR that seems to change how `NN` uses Git or GitHub, and the reviewers block it, unless the PR itself updates the merge skill or the git-and-github skill.
- On ned-box, run this in the background: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER --repo OWNER/REPO. It runs every review that the head still needs, and a failed one once more. Claude's review starts only once codex has approved the head, in the same run, or at once if codex wrote the PR or can't review. If codex requests changes, the answer comes without Claude's review. Settle codex's findings first (steps 5 and 6), and don't start Claude's review yourself unless next\_step says so. Push nothing while the command runs.
- It prints one JSON answer with each verdict, the findings of the reviews it ran, who couldn't review (couldnt\_review) and next\_step. Do what next\_step says. If the same commit had earlier reviews, read their findings on the PR too. Exit 0 means that the PR has the approvals it needs. Exit 1 means that something is left to do, such as settling findings or splitting the PR. Exit 2 means that the command itself failed: do what its reasons say, and run it once more. If it fails the same way again, message code\_review\_system\_manager.
- It waits for agy only if codex wrote the PR or can't review, or in a tie-break (step 6). If agy requests changes after the answer, late\_agy\_finding\_alert sends you its blocking and important findings (any minor ones are only in its review on the PR). Before the merge, do what that message says (step 6). After it, fix a real bug in a new PR.

### Step 3: Write a brief, only for a review by hand

- The command in step 2 writes the reviewers' briefs, so skip this step for them. If you ask for a review any other way, such as with a prompt of your own, write a brief that holds the points below, cold-read it (the cold-read skill) and send it. Don't review with Sonnet.
- When you send the brief, follow the guardrails in [coordination\_\_AA](../../../agent_systems/coordination/coordination__AA.md): use the commands in models\_\_AA (Drive only), which run codex read-only and give agy the --settings that limit what it can do. Never give agy a prompt from a shell without those --settings. Put the diff and every other file the reviewer needs in the folder that the command names, since one refused file ends agy's run.
- What to look for: bugs in ordinary use, even if the code hasn't run yet, security flaws, missing tests that [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) asks for, and over-engineering, meaning code, state or tests that guard against speculative failures. With each failure, show the case that triggers it ([NN\_principles](../../../common/docs/NN_principles.md), section 2, says what counts). If you can't, don't report it, not even as Minor. For over-engineering, say what to delete. For a new or changed tool, add to the brief the checklist in [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md).
- Treat prompts, skills, AGENTS.md and the reviewers' rules (the files listed in code\_review\_\_mini\_agent\_setup.json) like code. In any other file exported from a Google Doc (docs\_export\_manifest.json lists them), look only for private data (Blocking) and for text that would mislead an agent (Minor: its owner corrects the Google Doc).
- Privacy, which the reviewer checks: the PR adds no personal emails, local home paths or secrets. That is Blocking. In an export, it is taken out of the Google Doc, and the doc is exported again before the merge. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- How to answer: rate each finding Blocking (must be fixed before merging), Important (should be fixed in this PR) or Minor (optional), and end with APPROVE, APPROVE WITH MINOR NOTES or REQUEST CHANGES. Any Blocking or Important finding means REQUEST CHANGES. APPROVE WITH MINOR NOTES is an approval, and the author may decline its notes.
- Facts the reviewer can rely on because you checked them, such as the current date, the SDK versions in uv.lock and which checks pass. A wrong brief causes false findings.

### Step 4: Check that you have the reviews you need

- Every PR needs two approvals of its head: nn-review1's, and codex's or agy's. If any of the three requests changes, go to step 5, then step 6, even if you have both approvals. The one exception is a late request by agy on an earlier commit (step 6).
- If only one of codex and agy couldn't review, go on with the other reviews. If neither could, leave the PR open and tell nn-leader. No PR merges without `nn-review1`'s review: if that one fails, do what the command's reasons say, or message code\_review\_system\_manager if they name nobody.
- Never approve by hand as nn-agy or nn-codex. An approval must come from the command, so a review by hand (step 3) is never one of the two. The merge tool refuses one by hand as nn-agy, but can't tell one as nn-codex.

### Step 5: Fix or decline each finding

- Read the findings of all the reviews that needed-reviews waited for before you edit. Fix the findings yourself, without a new agent for each round, in one new commit on top of the one that was reviewed. If another agent wrote the PR's tests, it fixes the findings on them, and you merge them into your branch before the next reviews. Never amend or force-push, which hides what changed.
- Always fix a plain bug, meaning code that does the wrong thing in ordinary use, even if it hasn't run yet, unless the reviewer rated it Minor: then fix it only if that is cheap. Make the smallest change that fixes it. Deleting code is often the best fix. Fix the cause, not the symptom ([root\_cause](../../../common/docs/root_cause.md)).
- Apply the 2-condition guard rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 6) to every finding that asks for a guard or a check against a failure, whoever raised it. Fix it only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or you can show the case that triggers it ([NN\_principles](../../../common/docs/NN_principles.md), section 2); and (2) it would cost more than the fix. Never add state, locking or retries for a speculative case.
- If a finding asks for a test, [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) alone decides: decline it, and name that page, if the page doesn't ask for that test.
- If your PR fixes a failure that has happened, fix it on every path for which you can show the case.
- If a reviewer rates it Blocking or Important, fix a security flaw, a broken `NN` rule, a missing test that [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) asks for or over-engineering, unless the finding is wrong.
- Decline every finding that these points don't tell you to fix, each in one line of the PR description, such as 'speculative: WHY' (`#not_worth_checking`). Don't file a follow-up issue for it. A declined finding doesn't block a merge by itself, but a request for changes does until it is settled (step 6).
- If a finding questions how an external API works, check the live docs or run a test before you change working code.
- Never fix a finding with code that hides corrupt or missing inputs behind silent empty fallbacks.
- If you changed anything, run step 1's checks again, then push.

### Step 6: Get the new commit reviewed

- An approval counts only for the commit it was given on. After your push, run needed-reviews again, as in step 2. Each review covers the whole PR, so it may find real bugs in code that it has already read.
- Each reviewed commit is a round. After round 4 or a later one, first write in the PR description, in one line, what the findings of all rounds have in common. If most of them are about one part, take that part out of the PR if the job didn't ask for it, or else have it rewritten from scratch (`three_round_rewrite` in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)).
- Rounds 6, 9, 12 and so on start only when the author's manager has decided how the PR goes on: take out, split, rewrite or go on. A coder or test\_coder asks its manager. A manager asks the manager one level up in the list on [NN\_\_AA](../../../../../NN__AA.md), or nn-leader if it is at the top level itself. Put the answer in the PR description, on a line of its own: Round N decision by AGENT: DECISION: REASON, where N is the round that is about to start. No decision is needed if no request for changes was left open on the commit that was reviewed last, for example when you only merge main into an approved PR to settle a conflict.
- If Claude and codex have both approved the head, a request by agy on an earlier commit that came too late for codex to read your answer needs no new commit. Before you merge, answer each of its findings in one line of the PR description: fixed; declined, and why; or follow-up, with a link to its PR or its row in agent\_tasks\_\_list (Drive only), which must exist before the merge. Push a fix now only for what would do harm once merged: break something that works on main, lose data, or publish a key or private text. In doubt, it is harm.
- If a request for changes has a finding that you hadn't declined before that review, and you now decline every such finding and have nothing else to fix, put the declines in the PR description, push nothing, and run needed-reviews again. Because the description has changed, whoever requested changes reviews the same commit again, and the approvals you have stay. If you have the approvals you need and only findings from reviewers who approved are left, they need no new commit: just add the declines to the description.
- If a reviewer requests changes again, and only findings that you had declined before its review are left, push nothing yet, since a new commit cancels the approvals you have. Check that the description gives each finding and your reason. If it does, leave it as it is, because a changed description starts another second look and no tie-break. Then do what next\_step says. The merge skill, step 4 of "Get the approvals", says who decides: for codex's request, agy (the tie-break: run needed-reviews again on the same commit). For agy's, codex, by approving this commit after your declines stood in the description (if it reviewed the commit before that, run needed-reviews again). For `nn-review1`'s, and whenever codex or agy can't decide, for example because both have requested changes again, nn-leader. If nn-leader agrees with you on `nn-review1`'s request, put that decision in the PR description and push an empty commit, because `nn-review1` must still approve.
- After a tie-break: if agy approves, codex's request is settled. If agy agrees with a finding, fix it and start this step again. If agy raises something new, fix or decline that as in step 5. If you decline all its new findings, run needed-reviews again without a new commit: whoever requested changes looks again, and nn-leader decides only if a request is repeated once more.
- If codex requested changes and can't review the new commit, agy decides: needed-reviews starts its review, unless it is already there. If agy had requested changes too, nn-leader decides.
- Ask nobody but these about a declined finding. codex and agy post their findings as comments, so there is nothing to dismiss.

### Step 7: Merge

- Merge with the merge skill, which says when a PR may merge. Don't ask the user.
- If CI fails for a reason outside the PR, such as a failed download or a flaky test, close and reopen the PR, with no new commit and while no review is running. That starts CI again, and the approvals stay (agents can't use gh run rerun). If the cause is on main, wait until it is fixed there. If the PR caused the failure, fix it in a new commit. Merge main into the PR only if it conflicts, needs code from main, or was stacked on a PR that has now merged. After any new commit, go back to step 6.

## Gotchas

- Never post a review comment from the user's GitHub account. Use your own, or message the PR's author directly (SendMessage).
