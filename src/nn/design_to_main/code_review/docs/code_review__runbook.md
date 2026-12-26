*Parent:* [*code\_review\_\_AA*](../code_review__AA.md) *· Exports To: src/nn/design\_to\_main/code\_review/docs/code\_review\_\_runbook.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T12:10Z · #last\_fast\_review: 2026-12-26T11:47Z · #last\_full\_review: 2026-12-25T22:55Z*

*Related:* [*coordination\_\_AA*](../../../agent_systems/coordination/coordination__AA.md) *·* [*NN\_glossary*](../../../PIA/glossaries/docs/NN_glossary.md) *·* [*prose\_code\_data\_\_HLD*](../../../PIA/prose_info/docs/prose_code_data__HLD.md) *·* [*python\_tooling\_\_HLD*](../../../tools/python_tooling/docs/python_tooling__HLD.md)

---

- When to read this: before asking for review on a pull request, or before reviewing one. For a question about how review or merging works, ask code\_review\_system\_expert on ned-box (it explains the rules and never reviews code): uv run --project \~/NN python -m nn.PIA.prose\_info.documentation\_expert.documentation\_expert\_ask --expert code\_review "QUESTION"
- Who does it: the PR's author, except where a step names another agent. If you were asked to review by hand, use the brief you were sent (step 3), and post your verdict on GitHub from your own account.
- Done when: the PR is merged. Before that, every finding is fixed in a new commit or declined (step 5), CI is green, nn-review1 has approved the head (the PR's latest commit), and so has a second reviewer when step 4 needs one. The design and the tiers are in [code\_review\_\_AA](../code_review__AA.md).

## Steps

### Step 1: Check your work locally

- In your worktree, run uv run ruff check ., uv run ruff format --check . and uv run python -m nn.test\_systems.affected\_tests\_run, from the worktree's top directory. It runs only the tests that your change can affect, or all of them when it can't tell; the merge gate and GitHub still run every test. If your branch doesn't have affected\_tests\_run yet, run uv run pytest -n 6 in its place. If you changed how NN uses an outside program, also run the \*\_\_outside\_dependency\_test.py files it affects.
- The repo is public, so check privacy. The diff must hold no personal email address, local home path or secret. Read the diff for these. If you find one in a commit, pushed or not, do what the git-and-github skill says (.agents/skills/git-and-github/SKILL.md). Before your first push, git log origin/main..HEAD -p -S "/Users/" must also print nothing: it finds Mac paths in every commit, but nothing else. On ned-box, run it with -S "$HOME/" too. After your first push, those commands would still list a path you have since removed, so from then on just read git diff origin/main...HEAD.

### Step 2: Open the PR and run the review tool

- If the PR changes how NN uses Git or GitHub, name in its description the Git & GitHub doc you updated: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md), [merge\_\_HLD](../../merge/docs/merge__HLD.md) or [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md). Otherwise the review tool blocks it.
- On ned-box, run the review tool in the background: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER --repo OWNER/REPO. It posts as nn-review1, and no PR merges without its approval.
- Act on the JSON it prints. Exit 0 means it approves. Exit 1 with request\_changes means go to step 5. Exit 1 with too\_large means split the PR. Exit 2 means there was no review: do what its reasons say, and if it fails the same way twice, message code\_review\_system\_manager.
- Once it approves, go to step 4, whatever the PR's tier.

### Step 3: Write a brief, only for a review by hand

- The commands in steps 2 and 4 write their own brief, so skip this step for them. If you ask for a review any other way, such as with a prompt of your own, write a brief that holds the points below, cold-read it (the cold-read skill) and send it.
- Guardrails from [coordination\_\_AA](../../../agent_systems/coordination/coordination__AA.md): use the commands in models\_\_AA (Drive only), which run codex read-only and give agy the --settings that limit what it can do. Never give agy a prompt from a shell without those --settings. Put the diff and every other file the reviewer needs in the folder that the command names, since one refused file ends agy's run.
- What to look for: bugs in ordinary use, even if the code hasn't run yet, security flaws, missing tests of normal behavior or of failures that have happened, and over-engineering, meaning code, state or tests that guard against failures that have never happened. For over-engineering, say what to delete. For a new or changed tool, add the checklist in [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md).
- Privacy, which the reviewer checks: the PR adds no personal emails, local home paths or secrets. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- How to answer: rate each finding Blocking (must be fixed before merging), Important (should be fixed in this PR) or Minor (optional), and end with APPROVE, APPROVE WITH MINOR NOTES or REQUEST CHANGES. Any Blocking or Important finding means REQUEST CHANGES. APPROVE WITH MINOR NOTES is an approval, and the author may decline its notes.
- Facts the reviewer can rely on because you checked them, such as the current date, the SDK versions in uv.lock and which checks pass. A wrong brief causes false findings.

### Step 4: Ask a second reviewer

- Once the review tool approves, ask agy or codex. If one of them wrote the PR, ask the other. Otherwise ask either.
- codex: run this yourself in the background: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER --repo OWNER/REPO. It posts as nn-codex. Exit 1 with request\_changes means go to step 5. For any other exit 1, do what its reasons say. If it exits 2, run it once more, and if it fails again, ask agy instead, or nn-leader if agy wrote the PR.
- agy: ask on the scratchpad with entry-post --to agy. The call-agent skill gives the whole command. Naming agy only in the text doesn't wake it. On its Mac, agy runs uv run --project \~/NN python -P -m nn.design\_to\_main.code\_review.pull\_request\_agy\_review NUMBER --repo OWNER/REPO, which always uses gemini-4-neon-high (the user, 2026-12-22) and posts as nn-agy. agy must not also approve by hand: on a protected file only the command's approval counts, and a later one by hand hides it.
- If the PR changes a protected file, which the merge tool calls a gate file ([code\_review\_\_AA](../code_review__AA.md), Design, says which files those are), always wait for nn-agy's or nn-codex's approval.
- Any other PR waits only while a second reviewer is running. codex is running while its command runs. agy counts as running for 30 minutes after you ask, and after that only if it has posted an entry saying it has started. If a posted review requests changes, nn-review1's approval alone isn't enough: go to step 5, then step 6. If there is no review and neither is running, note "no other family answered within 30 minutes" on the PR and go on with nn-review1 alone.
- Ask nn-leader what to do if a reviewer said it had started but hasn't posted its review 2 hours after you asked, or if a PR that changes a protected file has had no review from agy or codex in that time.

### Step 5: Fix or decline each finding

- Read all the findings before you edit. Put the fixes in one new commit on top of the one that was reviewed. Never amend or force-push, which hides what changed.
- Apply the 2-condition guard rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 6) to every finding that asks for a guard, a check or a test against a failure, whoever raised it. Fix it only if that failure has happened and would cost more than the fix. Always fix a plain bug, meaning code that does the wrong thing in ordinary use, even if it hasn't run yet, unless the reviewer rated it Minor: then you may decline it. Make the smallest change that fixes it. Deleting code is often the best fix. Never add state, locking or retries for a hypothetical case.
- If your PR fixes a failure that has happened, any path it leaves open to the same wrong result counts as having happened.
- Decline the rest, each in one line of the PR description, such as 'never happened: \<why\>' (`#not_worth_checking`). Don't file a follow-up issue for it. A declined finding doesn't block a merge unless the tie-break in step 6 goes against you, but you still need the approvals from steps 2 and 4.
- If a finding questions how an external API works, check the live docs or run a test before you change working code.
- Never fix a finding with code that hides corrupt or missing inputs behind silent empty fallbacks.
- Run step 1's checks again, then push.

### Step 6: Get the new commit reviewed

- An approval counts only for the commit it was given on. Rerun the review tool (step 2), then ask the second reviewer (step 4), the same one as before if you already had one. Each rerun reviews the whole PR.
- If a reviewer requested changes and you declined everything it raised, put the declines in the PR description, push a commit (an empty one will do), rerun the review tool, then ask that reviewer again. No reviewer reviews the same commit twice, and each reads the description. If the reviewer approved, its notes need no new commit: just add the declines to the description. The next points give the exceptions.
- nn-review1 requests changes again over findings you declined: ask nn-leader to decide.
- Tie-break, for a PR that changes no protected file (the user, 2026-12-23): when codex or agy has reviewed the PR twice and still requests changes, and only findings you declined are left, push nothing, since a new commit cancels the approvals you have. Ask the other of the two to decide on the same commit. First check that the PR description gives each finding and your reason, since its command reads them there. If it approves, that is enough: go to step 7. If it agrees with a finding, fix that finding and start this step again. If it raises something new, fix or decline that as in step 5. If the other one is the PR's author, has already reviewed this commit or posts no review within 2 hours of your request, or if it requests changes only over new findings that you declined, nn-leader decides.
- A PR that changes a protected file has no tie-break, because it needs an approval from agy or codex. If the one you asked hasn't approved and you declined all its findings, ask the other for the approval. If the other is the PR's author, put the declines in the description, push a commit, rerun the review tool, then ask the same reviewer once more. If you still have no approval from either, ask nn-leader.
- Don't ask anyone whom this step doesn't name about a declined finding. codex and agy post their findings as comments, so there is nothing to dismiss.

### Step 7: Merge

- Merge with the merge skill once nn-review1, and the second reviewer when step 4 needs one, has approved the latest commit and CI is green. Don't ask the user, even when the PR changes a protected file, except for a change to AGENTS.md (the merge skill says when).
- If CI fails for a reason outside the PR, such as a failed download, rerun it. If the PR caused the failure, fix it in a new commit. If the PR conflicts with main, merge main into it. After any new commit, go back to step 6.
- After about 3 substantive review rounds on one module, stop patching and have it rewritten from scratch (`three_round_rewrite` in [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)), then test and review it again.

## Gotchas

- Don't write in this runbook how well a reviewer does: the reviewers read it.
- Never post a review comment from the user's GitHub account. Use your own, or message the PR's author directly (SendMessage; agy on the scratchpad).
