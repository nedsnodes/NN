Index: [NN Home](./README.md) (this doc exports to docs/code-review\_\_hld.md) · Owner: code-review-manager · Status: #live · #edit · #last-edit: 2026-12-10 · #last-fast-review: pending · #last-full-review: pending Builds: NN's code review system (the review tool, whose approval as nn-review1 is the one that counts; risk tiers; a second model family on gate files; guard-rule triage) Runbooks: NN Code Review\_\_runbook · Next design (a three-family panel, decided 2026-12-10, being built): NN Code Review and Release\_\_hld (Drive only) Related: [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · NN Working with Other Agents\_\_hld · [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md) · NN Root Cause · [NN Tool Writing\_\_runbook](./tool-writing__runbook.md) · [NN Glossary](./glossary.md)

---

## 1. Purpose

NN separates authoring from reviewing so bugs, security flaws, privacy leaks, and missing error-path tests are caught before code lands on main. Reviewers stay read-only and never edit the branch; the PR author applies fixes in new commits on top of the frozen head (never force-pushing) so every review round remains auditable.

Review must stay proportional to risk. NN expects thousands of PRs (perhaps 20,000 over 1,000 days), and the predecessor project stalled when deep, repeated cross-checking made the review queue grow faster than it drained. So every PR gets one cheap review by the review tool, whose approval is the one that counts, and only PRs that can break the merge gate or leak secrets also get a reviewer from another model family.

## 2. First Review and Review Tiers

First review: every PR's first review is the code\_review mini-agent, run by its author with pull\_request\_mini\_agent\_review (git -C \~/NN pull --ff-only, then, from your worktree, uv run --project \~/NN python -P -m nn.pull\_requests.pull\_request\_mini\_agent\_review NUMBER --gdocs-account ACCOUNT; it refuses to run if \~/NN differs from main or Python loaded a module from the worktree). It reads the whole repo at the PR's head, with the base branch's recipe as its standing context, and posts APPROVE or REQUEST\_CHANGES as the GitHub App nn-review1, for about $0.20 and 20 seconds a run. Its approval of the head commit is the only approval pull\_request\_merge counts (the user, 2026-12-10). When it requests changes and someone other than the author ran it, the tool tells the branch's owner agent on the scratchpad (an author running it from the PR's own branch already has the exit code, so it gets no entry); the author fixes in a new commit and runs it again (a rerun on an already-reviewed head does nothing). A diff over 200 KB gets no review, so it can't merge: split it.

Tiers: the author picks the tier from the changed files; the first that matches wins.

Full tier: the PR touches the merge gate or secrets: .github/, rulesets, src/nn/pull\_requests/pull\_request\_merge/, code that reads or passes tokens, or code that deletes, force-pushes or rewrites history. Reviewers: the review tool, then an agent of another model family than Claude (agy as nn-agy, or Codex as nn-codex; Codex when agy is the author), which reviews the PR itself and posts its own APPROVE of the head. pull\_request\_merge requires that approval for gate files (GATE\_FILE\_PREFIXES). No person approves: a gate-file PR that has passed review merges without asking the user (2026-12-10).

Light tier: a docs-only export PR (every file under docs/, written by a docs export, so its content was already reviewed in Drive), or a diff of at most 30 changed lines that adds no new branch of logic (a typo, a config value, a one-line fix with its test). Reviewer: the review tool alone. For an export PR, privacy is what matters: no personal emails, local paths, private Drive IDs or secrets.

Standard tier: everything else. Reviewer: the review tool alone, until the three-family panel (NN Code Review and Release\_\_hld (Drive only)) switches on. An author may still ask another family's agent for a pass on a risky change, but that approval doesn't count toward the merge.

In short:

| **Stage** | **When Used** | **Reviewers** | **Goal** |
| --- | --- | --- | --- |
| Stage 1 — First Review | Every PR, by its author | code\_review mini-agent (claude-sonnet-5-5) via pull\_request\_mini\_agent\_review; posts APPROVE or REQUEST\_CHANGES as nn-review1, the approval that counts | Clear obvious bugs, test gaps and privacy issues cheaply |
| Stage 2 — Second-Family Review | Full tier only (required for gate files), once Stage 1 approves | An agent of another family than Claude: agy (nn-agy) or Codex (nn-codex) | Catch what one model family misses; approve on GitHub |

## 3. Core Design Rules

- **One reviewer, the review tool, is the default. A second-family reviewer is for the Full tier only, because each extra reviewer adds a round of findings to triage on every PR at projected volume.**
- **Re-review the fix, not the PR: a second round reads only the diff since the reviewed commit (git diff PREV\_SHA..HEAD) plus the author's fix and decline notes. Every new head needs the review tool's approval again, since only an approval of the head counts.**
- **Minor findings never block: a reviewer with only minor findings approves (APPROVE WITH MINOR NOTES), and the author fixes them in the same PR only if it is cheap.**
- Separation of duties: main's ruleset requires an approving review from an identity with write access, which nn-review1 has, and only pull\_request\_merge, as the App nn-merge, can update main. See [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md).
- Who approves: nn-review1, posted by the review tool, on every PR. An agent's approval counts only as a gate-file PR's second-family approval: nn-agy or nn-codex, after that agent's own pass over the PR, checking that each of the review tool's findings was fixed or declined with a reason and that the change does what its brief or design doc asks.
- **Guard-rule triage (`#paranoia`):** Every suggested check, guard, validation, retry, or fallback is judged by the 2-condition guard rule in [NN Glossary](./glossary.md). Fix every real bug; decline speculative guards with `#paranoia` naming the failing condition. Silence is never golden: never accept code that hides corrupt or missing inputs behind silent empty fallbacks.
- **Root-cause default:** Defect fixes remove the underlying cause (`#root-cause`) rather than patching symptoms; see [NN Root Cause](./root-cause.md) and [NN Tags\_\_glossary](./tags__glossary.md).
- **3-round clean rewrite:** After about 3 substantive review rounds on a module, commission a mini-agent to rewrite it cleanly from the settled spec and tests, then re-test and re-review (see 3-round-rewrite rule in [NN Glossary](./glossary.md)).
- Measuring: pull\_request\_mini\_agent\_review appends one JSON line per run (PR, commit, verdict, cost, time, tokens, finding counts) to \~/.local/state/nn-agents/code-review/pull\_request\_mini\_agent\_review.jsonl on the machine it ran on, for efficiency-manager. Cross-family review cost and per-PR turnaround are not logged yet.
- Review spend (measured 2026-12-08): the predecessor fleet spent $6.5 per merged PR on review plus rework (NN Token and Context Efficiency\_\_hld §9). Per merged PR, that was $2.81 for review seats' orchestration loops, $1.51 for forked fix-round and follow-up agents, $0.80 for first-pass review agents, $0.44 for re-review rounds, $0.31 for grading, triage and backlog batches, $0.26 for conflict replacements and merge-main runs, and $0.22 for cold-read and check agents. NN's design drops the loops, the grading and the forks: a review is one stateless tool run per head, and the author fixes findings in its own session. On the first 19 PRs reviewed with pull\_request\_mini\_agent\_review, NN's Claude-side review plus rework cost about $0.55 per PR: $0.23 for mini-agent runs (2.1 per PR) and $0.31 for the authors' fix rounds (a mean $0.39 a round, each 1 to 6 minutes). That is over 90% less, about $11/day at 20 PRs/day against $130/day the old way. agy's Stage 2 cost is not measured yet, because its logs on ned-box record no token counts.
- Keeping spend there: no long-lived loop that dispatches, waits for and merges reviews; no forked agent for a fix round; no review of a review (grading or triage passes); and the author merges origin/main into the PR only when it conflicts (NN Git & GitHub Rules §1), so a conflict never needs a replacement PR and an approval is never voided by a routine sync.
- Drip rounds stay: each mini-agent run reviews the whole PR afresh and catches a different sample of real problems, so a rerun after a fix often raises new findings on code an earlier run already read (4 of the 12 PRs that needed a fix round needed a second or third). An A/B on old first-round heads (2026-12-08) showed that this is run-to-run variance, not the brief: one rerun of the unchanged brief found in one pass all three findings that originally took three rounds, and a brief demanding an exhaustive list found no more. The later findings are real bugs and cost about $0.50 a round (mini-agent plus the author's fix), so mini-agent reruns keep reviewing the whole PR, and scoping them to the fix diff is not worth the bugs it would miss. This makes the mini-agent the one exception to "Re-review the fix, not the PR"; a second-family reviewer's second round still reads only the fix.
- Second-family approvers: pull\_request\_merge accepts a gate-file PR's second-family approval from nn-agy or nn-codex (GATE\_FILE\_OTHER\_FAMILY\_APPROVERS, 2026-12-10).
- Automation path (#aspirational): the second-family stage runs manually via [NN Code Review\_\_runbook](./code-review__runbook.md); once wrapper scripts move into nedsnodes/NN, the parallel fan-out, consolidation, and incremental re-verification steps become a reusable meta-tool node/skill.

## 4. Runbooks

| **Runbook** | **Task** |
| --- | --- |
| [NN Code Review\_\_runbook](./code-review__runbook.md) | Step-by-step procedure for pre-flighting, reviewing, triaging, and approving a PR |
