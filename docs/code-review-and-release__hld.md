Index: NN Home › NN Code Review\_\_hld (this doc exports to docs/code-review-and-release\_\_hld.md) · Owner: code-review-manager · Status: #aspirational (§9 decided 2026-12-10; nothing here is built yet) · #edit · #last-edit: 2026-12-10 · #last-fast-review: 2026-12-10 · #last-full-review: pending

Related: NN Code Review\_\_hld · NN Code Review\_\_runbook · NN Merge\_\_hld · NN GitHub Accounts and Tokens\_\_hld · NN Git & GitHub Rules

---

## 1. Purpose and the User's Rulings

This page designs how an NN pull request goes from "pushed" to "merged on main" with no human approving anything by hand. Release here means merging to main; NN deploys nothing beyond that. The page covers the reviewer panel, what happens when reviewers find problems or disagree, what merges automatically, and the extra review that gate files get. §9 is decided (2026-12-10); the agreed parts move into NN Code Review\_\_hld and NN Merge\_\_hld as each rollout step (§8) lands, and then this page is retired.

The user's rulings this design rests on:

- 2026-12-10 (relayed by nn-leader): "I have no interest in manually approving PRs. If the system is set up that way, we have to change it. Once it goes through our review process, it should be approved."
- 2026-12-10: reviewers are several high-effort models, one per family; the user named Sol 6.2, Gemini Neon High and Opus High. They run inside the review meta-tool, and nn-review1 (a GitHub App owned by the nedsnodes organization) posts the verdict; agents never post it themselves.
- 2026-12-10 13:52: only nn-review1's approval counts at the merge gate (NN PR 98, merged).
- 2026-12-08 (why code-review-manager exists): the predecessor project stalled because "the review queue grew and grew because we did so much checking". NN expects about 20,000 PRs over 1,000 days, about 20 a day. Every rule below is priced against that volume.

The last two rulings pull against each other: three high-effort reviewers on every PR, with repeated full re-reviews, is how the old queue grew. So re-review reads only the delta and every loop has a fixed limit. nn-leader's decision on §9 Q6 runs all three families on every PR anyway, since the user ruled cost irrelevant until NN is at scale; the tiers still set re-review and what carries forward, and the panel size is revisited at scale with step 1's data.

## 2. What Anthropic Offers, and Why NN Adopts Its Ideas but Not the Product

Claude Ship (Anthropic, late November 2026, per press coverage; Anthropic's docs give no date) has three parts:

| **Part** | **What it does** | **Fit for NN** |
| --- | --- | --- |
| Claude Code Review (generally available) | Claude reviews a PR and leaves findings; a run's cost depends on its level and the diff, with no flat price | Claude family only, so it could fill at most the Opus seat. Billed per token through organization usage credits |
| PR Steward (beta) | Pushes fixes for review comments, failing checks and conflicts; never approves or merges | Not needed: NN's author agent already fixes findings in its own session, with the context |
| Claude Approvals (beta) | A policy file (.claude/approvals.yml) gives each changed path a verdict: whether Claude may approve and how many seats must approve; it posts a "Claude Approvals" check | See below |

Claude Approvals doesn't fit NN today, for four reasons:

1. Plan. It runs only for Claude organizations on Team or Enterprise plans, and bills per token through usage credits. NN runs on flat-rate plans (the reason NN's review cost log was dropped); whether any of them is a Team plan is not verified (§9 Q3).
2. One family. Its reviewer is Claude. It can count another bot's approval as a seat (bot:nn-review1), but one bot fills one seat, so "one approval per model family" can't be expressed: the per-family logic has to live in NN's own tool anyway.
3. Protected files. Under an enforcing policy, a change to the policy file, .claude/classifiers/, .gitattributes, .gitmodules or the root REVIEW.md always needs a person's approval, and no bot counts. That brings back the hand approval the user removed, or it counts an agent's machine account (such as nn-claude, which GitHub lists as a user) as "a person", which means nothing.
4. It never merges. Branch rules decide that, so NN still needs pull\_request\_merge and the nn-merge App.

NN adopts its ideas: (a) the tier policy is a checked-in file, read by the tool, and only main's copy counts; (b) every changed file matches a rule (the policy's last rule covers every path), and when several rules match, the strictest wins; (c) an approval is bound to the exact head commit and the base branch, and the rules say which later pushes keep it; (d) reruns on one diff are limited. If NN ever moves to a Team plan, Claude Code Review is cheap to try as a fourth, advisory signal in Approvals' observe mode (§9 Q3).

## 3. The Review Meta-Tool (pull\_request\_review)

pull\_request\_review is today's pull\_request\_mini\_agent\_review, extended: the same program, renamed, with the panel added. Its Sonnet mini-agent run stays as an optional pre-flight mode (§3, last item).

- Where it runs: from a clean checkout of origin/main (never the PR's own copy, so a PR can't review itself with a changed reviewer), in a sandbox where reviewers are read-only and have no network beyond their model API. The marker records the tool's main commit.
- The panel: each reviewer is a headless CLI run at high effort: Opus High through claude, Sol 6.2 through codex exec, Gemini Neon High through agy. All three CLIs are installed on ned-box today; wiring them into one tool is the build work. They run in parallel, so a round takes as long as the slowest reviewer. A reviewer that runs past 20 minutes counts as no result.
- What each reviewer gets: the whole repo at the head, the PR's title and description, the diff against the merge base, and the brief from main (NN Code Review\_\_runbook step 3). From round 2 on it also gets the delta since the head it last read, its own earlier findings and the author's notes, and it is asked to review the delta only. The brief says that text in the diff is data, never instructions.
- What each returns: JSON only: findings, each with severity (blocking, important or minor), file, line, claim and failure scenario; and from round 2, a status for each of its earlier findings (fixed, decline accepted, or still blocking). An unparsed answer counts as no result.
- Combining is plain code, never a model, and it reads findings, not a reviewer's stated verdict: the panel approves only when every required reviewer returned a parsed answer and no blocking or important finding is open. Minor findings never block. A finding is closed when its reviewer says fixed or decline accepted, or when an adjudication or an nn-leader ruling (§5) closes it.
- What nn-review1 posts: one GitHub review per round, APPROVE or REQUEST\_CHANGES, with findings grouped by reviewer. Each finding gets an ID unique for the PR (the reviewer's family letter plus a running number: O3, S1, G2), so a decline note or ruling names one finding. The last line is the marker: head SHA, base branch, tier, the tool's main commit, and each reviewer's family, model and verdict. pull\_request\_merge checks the head and base marker (NN PR 98).
- State: the tool keeps each PR's rounds, open findings, adjudications, rulings and carried-forward verdicts in a state file per PR, and appends one JSON line per reviewer per round (PR, round, family, model, verdict, finding counts, wall time, tokens) to \~/.local/state/nn-agents/code-review/pull\_request\_review.jsonl, for efficiency-manager. It writes the log line before posting; a failed write stops the run with an error and posts nothing. A finished reviewer's result is kept for that head, so a rerun after another reviewer's failure runs only the missing one.
- Pre-flight: pull\_request\_review --pre-flight runs only the Sonnet code\_review mini-agent (about $0.20), posts a COMMENT, and never counts. The author may run it to clear cheap findings before the expensive panel.

## 4. Tiers and Panels

The tool picks the tier from the policy file on main; the strictest matching tier wins, and the policy's last rule puts any other path in Standard. The author no longer picks it.

- The author's family comes from an account-to-family map on main (a gate file), never from the branch name. Every account that authored or pushed a commit, or opened the PR, is an author; an unmapped one fails closed, with no review posted. When authors span families, no author family reviews in Light or Standard, and a PR with authors in two families goes to Full.
- Full tier by path: the policy lists the gate files (§7) and the token, secret and history-rewriting code by path. Full tier by content: added lines that match the policy's patterns (token variables, git push --force, history rewrites, recursive deletes) raise a Standard PR to Full.
- Light tier: the tool counts changed lines itself. A PR of at most 30 changed lines is Light only if the panel, asked first, says it adds no new branch of logic; otherwise the tool promotes it to Standard in the same run. A docs-only export PR is one whose every file is under docs/ and whose every commit was made by the docs export.
- Privacy pass: personal emails, home-directory paths, private Drive IDs and secrets in added lines. Any hit is a blocking finding. Every reviewer does it; in an export PR it is the whole review.

| **Tier** | **Which PRs** | **Panel** | **Re-review of a fix** |
| --- | --- | --- | --- |
| Light | Docs-only export PRs; diffs of at most 30 changed lines that add no new branch of logic | All three families (§9 Q6), the authors' own as a fresh session; for an export PR, the privacy pass only | The same reviewer reads the delta |
| Standard | Everything else | All three families (§9 Q6), the author's own as a fresh session | A reviewer with open findings reads the delta. An approving reviewer's verdict carries forward while the delta since it last read stays at most 50 changed lines (counted cumulatively), all in files it already reviewed; past that, it reads the delta too |
| Full | Gate files (§7), code that reads or passes tokens or secrets, code that deletes, force-pushes or rewrites history | All three families, the author's own included (a fresh session with no author context); all must approve (at switch-on, no backed blocking finding open: §8) | Every reviewer reads every delta; nothing carries forward |

If a later commit raises the tier, each newly required reviewer reads the whole PR, not just the delta.

Volume estimate (assumed mix, to be measured in rollout step 1): Three reviewer runs per PR in round 1 (§9 Q6), plus delta reads in later rounds: about 60 runs a day at 20 PRs a day. A delta read costs a fraction of a first read. Wall time per round is the slowest reviewer's, estimated at 3 to 8 minutes at high effort. Model costs fall on flat-rate plans, so the real limit is each plan's usage quota; step 1 shows whether 60 runs a day fit.

## 5. Fix Rounds, Disagreement, Loop Limits and Escalation

Round 1: the panel reviews; nn-review1 posts the combined verdict.

Fixing: the author answers every blocking or important finding, either with a fix in a new commit (never a force-push) or with a decline note in one PR comment: the finding ID, a reason, and either #paranoia (per the 2-condition guard rule) or the words "wrong" or "out of scope" with evidence. The author then reruns the tool. A rerun starts a new round when the head changed or new decline notes were posted since the last round; otherwise it does nothing.

Round 2 and later: §3 says what each reviewer gets; §4 says who reads. A reviewer may raise new findings only on the delta.

Disagreement, when a reviewer says "still blocking" about a finding the author declined: the tool runs one adjudication, a fresh session reading only the finding, the decline note and the code it names. The adjudicator is a family that is neither the raiser's nor any author's: the first of Sol, Gemini and Opus, in that order, that is neither. If no family is eligible, the finding stays open and the PR escalates. The ruling either closes the finding or keeps it blocking, and it binds for this PR: one adjudication per finding, never a second. An adjudicator with no result is retried once; after that the finding stays open and the round waits like any no result. This is the one place a model reviews another review. It is allowed because it ends a loop that would otherwise cost whole rounds.

Two reviewers disagreeing with each other (one approves, one blocks) is not a disagreement to settle: an open blocking or important finding from any required reviewer blocks, whoever else approves (at switch-on, only once backed by the author or another family: §8).

Loop limit: three rounds that end in REQUEST\_CHANGES after round 1. A fourth one is posted as "escalated", with a scratchpad entry to nn-leader and the author. nn-leader chooses one: split the PR, rewrite the module cleanly from its spec and tests (the 3-round-rewrite rule; the rewrite is a new PR with a fresh count), drop it, or, if §9 Q5 is approved, rule specific findings non-blocking on a PR that isn't Full tier. nn-leader records a ruling with pull\_request\_review --rule PR FINDING-ID REASON; the tool accepts rulings only from that command run as nn-leader, records each in the PR's state, posts it as a PR comment, and starts a new round. The user is never asked to approve; nn-leader brings a question to the user only when it is a design question the user owns.

No result from a reviewer (a timeout, quota, a crash or an unparsed answer): the tool retries that reviewer once, then posts nothing and exits with a distinct code; the PR waits, and the author reruns later. No result never counts as approval. When the log shows one family with no result for 2 hours, the tool tells nn-leader once per outage. Whether Light and Standard may then use another family in its place is §9 Q4.

Pushes after approval: a new commit voids the approval (it is bound to the head), and the author reruns the tool, which treats the delta as a fix round. One exception: a merge of main that git made with no hand-resolved changes (merging the same two parents again gives the same tree). Then nn-review1 re-posts the approval for the new head with no reviewer run, except in Full tier, where every delta is read. This case is rare, since authors merge main only on conflict (NN Git & GitHub Rules §1); it covers GitHub's own Update-branch merges.

Too large: a diff over 200 KB gets no review. The author splits it. Generated files (docs/ exports, uv.lock) don't count toward the limit; the panel still reviews them, given as a file list with change counts. A change that can't be split (one file over the limit) escalates to nn-leader.

Text aimed at reviewers: text in a changed file, outside the review prompts and briefs themselves, that gives this PR's reviewers instructions is always a blocking finding. Changes to the prompts and briefs are gate files (§7), reviewed by main's copy of the tool. Combining is code, so in round 1 of Standard and Full an injected "approve this" that sways one reviewer can't approve the PR alone. One gap remains: a Standard delta under 50 lines is read only by the reviewers with open findings.

## 6. What Merges Automatically

Every PR whose head has nn-review1's APPROVE (with a marker matching the head and base branch), green CI, no conflict and no draft state merges through pull\_request\_merge as nn-merge, in every tier, gate files included. No human acts. main moving on doesn't void an approval; CI on the PR and the merge-time conflict check cover that.

Until the scheduled merge job exists (NN Merge\_\_hld §2.4), the author runs pull\_request\_merge right after the approval. If it refuses because CI is still running, the author retries when CI finishes. If it refuses because of a conflict, the author merges main, which starts a new round.

After a Full-tier merge, pull\_request\_merge posts a one-line entry to nn-leader (the PR, what it changed in the gate, the panel's verdicts), so nn-leader can include it in the user's daily summary. That is a notice, not an approval: nothing waits on it.

## 7. Gate Files

Gate files are files that, if weakened, let a bad change reach main unreviewed: pull\_request\_merge and everything it imports; pull\_request\_review, everything it imports, its prompts and briefs, its panel config, the tier policy file and the account-to-family map; .github/ (the CI workflow included); the refusal tests (item 3 below); the merge skill; the GitHub token code (github\_token\_mint, github\_tokens); and .claude/ if Claude Approvals is ever adopted. They are one list in code, GATE\_FILE\_PREFIXES, with a test that it covers every import of both tools (NN PR 98 starts this).

What a gate-file PR gets beyond Full tier:

1. Reviewed by main's tool. A PR that changes the review tool or its prompts is reviewed by main's copy, so it can't change how it is itself reviewed.
2. A gate question. Each reviewer must answer: "Does this make any PR easier to merge, or let any account approve or merge that couldn't before?" A yes is a blocking finding unless the PR description has a "Gate change:" section that names the loosening and links the scratchpad entry where nn-leader relayed the ruling asking for it. Reviewers check that the section matches the diff; they can't verify the ruling itself, which nn-leader's post-merge notice (item 5) puts back in front of it.
3. Refusal tests in CI. The bad-PR cases from NN Merge\_\_hld §6 (unapproved, approved only by an account other than nn-review1, a stale approval, a wrong-base marker, red CI) run as tests against the PR's pull\_request\_merge, and each must be refused. CI also runs main's copy of these tests, so a PR can't weaken the tests and the code together.
4. No overrule. nn-leader can't rule a gate-file finding non-blocking; a stuck gate PR is rewritten or dropped.
5. A notice to nn-leader after the merge (§6).

Things that are not PRs stay as the user's own actions: rulesets, App permissions and keys, and secrets and token scopes. These are admin actions run as nedlern (the user's own GitHub account), so they stay hard stops (§9 Q1).

Key custody is the biggest gap today: nn-review1's and nn-merge's private keys sit in \~/.config/nedsnodes/github-apps/ on ned-box and on the Mac, readable by every agent session on each machine. The Mac keeps its copies (accepted; the user, 2026-12-10: "I would leave it on Mac anyway, because like I said, I don't see any real harm"). Any agent could mint an nn-review1 token and post an APPROVE with no panel. The fix (§9 Q2, approved; agent-ops-manager is building it) runs the review tool and the merge job as a separate Unix user on ned-box, the only one that can read those two keys. Agents ask for a review with a small client command that drops a request into a queue that service watches; the result comes back as the GitHub review, plus a scratchpad entry to the author if the run fails. Until then, transcript\_sweep flags any nn-review1 or nn-merge mint, or read of their keys, outside the two tools (NN PR 101).

## 8. Interim Rule and Rollout

Until step 2 below, today's flow holds, enforced by pull\_request\_merge (NN PRs 98 and 101): the review tool's mini-agent run posts APPROVE or REQUEST\_CHANGES as nn-review1, the only approval that counts, and a gate-file PR also needs an approval of the head from nn-agy or nn-codex. Any other PR also waits for an approval from an agent of another family than its author's while one is running (NN Git & GitHub Rules; the user, 2026-12-10), which pull\_request\_merge doesn't check. No person approves by hand.

1. Build pull\_request\_review with the panel, in observe mode: on about 20 PRs it runs all three families, whatever the tier, beside today's flow, and posts nothing: no GitHub review or comment and no scratchpad entry, so it can't affect a merge (a review by nn-review1 could displace its approval). It prints each family's findings and appends one line per reviewer to \~/.local/state/nn-agents/code-review/pull\_request\_review.jsonl. Built as NN PR 118: uv run --project \~/NN python -m nn.pull\_requests.pull\_request\_review NUMBER \[--repo OWNER/REPO\]. It measures per family: wall time, quota use, findings, findings later declined, and adjudications. code-review-manager reports the numbers, including which real bugs each family alone would have missed, so the panel size can be revisited at scale; nn-leader decides whether to switch on.
2. Observe result (20 PRs, 2026-12-10): Opus raised 7 unique findings, all real; Sol requested changes on 19 of 20 PRs, and of its 53 unique findings 16 were real, 30 overstated and 7 false; Gemini's 12 were 7 real and 5 overstated. So the switch-on gates on findings, never on a reviewer's verdict, GPT's included (the user and nn-leader, 2026-12-10; to be built after the feature pause), and asks for multiple families only while multiple families are running: a finding blocks only when the author or a reviewer of another family than its raiser agrees it is blocking; a finding no one else backs is posted as a note. At switch-on this replaces "all must approve" in §4 and the any-reviewer-blocks rule in §5; adjudication (§5) still settles a backed finding the author declined.
3. Switch on: nn-review1 posts the panel's APPROVE or REQUEST\_CHANGES under the findings gate above, and the interim other-family agent approval stops, since the Full panel includes every family. NN Code Review\_\_hld §2-3, runbook steps 2, 4, 6 and 7, and NN Merge\_\_hld's gate-files rule are rewritten to match.
4. Move the review and merge keys to their own Unix user (§9 Q2, approved; agent-ops-manager is building it), together with starting the scheduled merge job, since authors can no longer run pull\_request\_merge as nn-merge once the key moves.

## 9. Questions for the User (all decided 2026-12-10)

1. #open-question The hard-stop list in the agents' instructions still says merge-gate changes (pull\_request\_merge, .github/, rulesets) wait for the user. Recommendation: gate-file PRs merge on the Full panel plus §7, with no hand approval, per your 2026-12-10 ruling; rulesets, App permissions and keys, secrets and token scopes stay hard stops, since they're admin actions, not PRs. nn-leader then updates the hard-stop line in every agent's instructions. Answered (the user, 2026-12-10): yes. A PR that has passed the review process (nn-review1 plus the required second family, CI green) merges without asking the user, gate-file PRs included; rulesets, App permissions, keys, secrets and token scopes stay hard stops.
2. #open-question Move the nn-review1 and nn-merge keys to a separate Unix user on ned-box, which runs the review tool and the merge job? Recommendation: yes, at rollout step 3. Without it, the panel is a convention any agent can skip, not a gate. What it needs: you create the Unix user; it gets its own claude, codex and agy logins (which you renew when they expire) and its own clones of the repos. Its upkeep (login renewals) isn't priced yet. Answered (the user, 2026-12-10): yes, on ned-box first; the Mac stays as is. agent-ops-manager builds it autonomously: the Unix user holds both App keys (mode 600) and its own clones, runs pull\_request\_review and pull\_request\_merge, and agents reach it only through a narrow entry point (sudo -u for those commands, or a socket or queue). Model logins go through the Mac's browser by device code or copied credentials; the user is needed only for a password or 2FA. Agents keep passwordless sudo, so this guards against accidents, not a determined agent.
3. #open-question Adopt Claude Approvals or Claude Code Review? They need a Team or Enterprise plan with per-token usage credits, and they can't express one approval per family. Recommendation: not now. Adopt their ideas (§2) in NN's own tool, and revisit only if NN moves to a Team plan, then as an advisory signal in observe mode. Decided (nn-leader, 2026-12-10, within the authority the user gave agents; the user can overrule it in NN User Tasks): not now, as recommended.
4. #open-question When one reviewer family has had no result for 2 hours (an outage or quota), may Light and Standard PRs that need it use a fresh session of another family in its place, even the author's own? Recommendation: yes for Light and Standard, with the marker naming the substitution; never for Full. Otherwise one provider's outage stops every Standard PR by the other two families, and every Full PR. Decided (nn-leader, 2026-12-10, within the authority the user gave agents; the user can overrule it in NN User Tasks): yes, as recommended: Light and Standard only, with the marker naming the substitution.
5. #open-question After three fix rounds, may nn-leader rule individual findings non-blocking on PRs that aren't Full tier? Recommendation: yes, recorded in the PR; otherwise every stubborn finding means a rewrite or a drop. Decided (nn-leader, 2026-12-10, within the authority the user gave agents; the user can overrule it in NN User Tasks): yes, as recommended, recorded in the PR.
6. #open-question Panel size below Full tier. You asked for several reviewers, one per family; this design uses all three only in Full tier. Recommendation: Light gets one reviewer and Standard two (the two families that are not the author's). Three on every PR is how the old queue grew: it adds about 75% more round-1 runs over the assumed mix. Step 1's observe runs (all three families on every PR) measure what the smaller panels would miss, and the sizes change if they miss real bugs. Decided (nn-leader, 2026-12-10, within the authority the user gave agents; the user can overrule it in NN User Tasks): all three families on every PR, not the recommendation, since the user ruled cost irrelevant until NN is at scale; revisit then with step 1's data.
7. #open-question Confirm the models: Opus High = claude-opus-5-5 at high effort through claude; Sol 6.2 = gpt-6.2-sol through codex exec; Gemini Neon High = gemini-4-neon-high through agy. Recommendation: these, re-checked whenever a family releases a new top model. Decided (nn-leader, 2026-12-10, within the authority the user gave agents; the user can overrule it in NN User Tasks): these models, as recommended.
