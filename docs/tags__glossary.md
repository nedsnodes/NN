**Index:** [NN Home](./README.md) *(this doc exports to `docs/tags__glossary.md`)* · **Owner:** `documentation-manager` · Status: #placeholder · #suggest · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending **Related:** [NN Naming Rules](./naming-rules.md) · [NN Glossary](./glossary.md) · [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) · [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md)

---

## Tag & State Syntax Rules (NN 2.0)

- **Tags use lowercase `#kebab-case`** (e.g., `#root-cause`, `#last-fast-review`) with **no closing `#`** (unlike v1 `#tag#`). Never place a `#tag` at column 0 of a line in Markdown (collides with `#`  headings).
- **Output states use `$snake_case`** (different from kebab-case `#tags` so states map cleanly to Python identifiers): prose `$pass`, `$fail`, `$needs_human`, `$no_answer`, `$timed_out`.
- **JSON serialization boundary:**
  - Strip `#` from tags in JSON keys and values (e.g., `#root-cause` → `"root-cause"`).
  - Strip `$` from node output states in JSON keys and values (e.g., prose `$needs_human` → JSON `"output_state": "needs_human"`).
- A tag that takes a value is written \<#tag\>: \<value\> in prose (e.g., `#last-fast-review: 2026-12-04`, `#last-fast-review: pending`, `#revisit-after: 2026-12-15`, `#reason: waiting on ruleset`) and "\<tag\>": "\<value\>" in JSON.
- Tags are defined here, not in [NN Glossary](./glossary.md), which defines NN's other terms. The tables below give each tag's syntax, placement and definition.

## 1. Core NN 2.0 Tags (Active)

| **Tag** | **Placement & Definition** |
| --- | --- |
| **#aspirational** | **Doc header status tag (or inline on an unbuilt section of a #live doc). The doc or section is a real NN 2.0 design for something not yet built or enforced. Agents treat it as the goal and check what exists today before relying on any part of it. Only the user promotes a page to #aspirational.** |
| **#blocked-by** | **Tag on a step or task: #blocked-by: \<NN-citation\>. Names what must happen before this step or task can go ahead, as an NN-citation a reader can open in one step. Pair it with a #blocking on the blocker, each naming the other, and remove both when the blocker is done; a sync checker keeps them matched.** |
| **#blocking** | **Tag on a step or task: #blocking: \<NN-citations\>. The reverse of #blocked-by: names, as NN-citations, the steps or tasks waiting on this one. Kept cross-linked with their #blocked-by tags, and removed with them when this one is done.** |
| **#edit** | **Doc header edit-mode tag (default when omitted; status tags don't change it). The default edit mode, also on a page with no tag: agents make direct, targeted edits. Status tags (#notes, #placeholder, #aspirational, #live) say how mature a doc is, not who may change it. Only the user changes a page to #suggest. See NN Google Docs\_\_runbook §1.** |
| `#live` | Doc header status tag (doc status only, never a table row status). The doc describes the system as it runs today, so readers can rely on it as current fact. Only the user promotes a page to #live. |
| `#last-fast-review` | Doc header review-date tag: #last-fast-review: YYYY-MM-DD or pending. When the doc last had a fast cold-read: one model's review, the default for everyday #live and #aspirational docs. The reviewer sets it after applying the review's fixes; a #notes or #placeholder doc stays pending until promoted. A date before #last-edit means the review is stale. See NN Prose Review\_\_runbook. |
| `#last-full-review` | Doc header review-date tag: #last-full-review: YYYY-MM-DD or pending. When the doc last had a full cold-read, by 2 or more independent model families, for core or multi-doc specs. Set and read like #last-fast-review. See NN Prose Review\_\_runbook. |
| `#last-edit` | Doc header date tag: #last-edit: YYYY-MM-DD. The day the doc's content last changed. Every doc carries it. A #last-fast-review or #last-full-review dated before it is stale. |
| `#notes` | Doc header status tag (step before #placeholder). Raw, unsorted material (quotes, ideas, findings) collected for a future page; the step before #placeholder. Readers skip it. The same material can instead sit under a Notes heading at the end of any page, which readers also skip. |
| `#open-question` | Inline tag placed before an undecided point in prose. Marks a design decision that isn't settled, so nobody reads it as decided: write #open-question just before the point and say what is open. It stays in its own doc; one that needs the user is also copied into NN User Tasks. |
| `#placeholder` | `Doc header status tag (review dates stay pending until promoted). A rough draft nobody relies on: agents don't follow its rules, and nothing in it counts as #live or #aspirational. It follows #notes once the page has a draft body whose first line says what it covers and what it doesn't. The user promotes it.` |
| `#revisit-after` | Tag on a temporary rule or deferral: #revisit-after: \<date or milestone\>. Marks an item to look at again once a date passes or a condition is met. Any agent that sees it, or a maintenance job, checks it: if not met yet, add #last-checked: \<date\>; if met, replace the tag with #ready-to-go. |
| `#suggest` | Doc header edit-mode tag (Suggested Edits only). Agents change the page only through Suggested Edits and comments. A suggestion becomes part of the doc the moment the user accepts it; there is no other approval step. Only the user sets a page to #suggest. See NN Google Docs\_\_runbook §1. |

## 2. Legacy v1 Tag that might be useful to NN, but NN only uses #hashtag not #hashtag#

| **Legacy v1 Group (Count)** | **Exact v1 Tags (69 Total)** | **NN 2.0 Verdict & Replacement** |
| --- | --- | --- |
| **Cold-read & PR review finding fields (9)** | `#cold_read_fast_read_sonnet_backup_ran#`, `#cold_read_target_changed_during_run#`, `#defect_already_on_main#`, `#defect_evidence#`, `#edit#`, `#false_report_of_success_on_failure#`, `#frozen_copy_changed_during_run#`, `#kept_text#`, `#pull_request_triggers_the_defect#` | **Replace with JSON fields:** Structured fields in code-review / cold-read node output schemas (not prose hashtags). |
| **Deferred / PR metadata — optional candidates (10)** | `#no_defect_fixed#`, `#not_in_this_run#`, `#rejected#`, `#replaces#`, `#revisit_before#`, `#root_cause_not_fixed#`, `#ruling_given#` | **Hold / Adopt only when needed:** Not active yet; adopt individual lowercase `#kebab-case` tags (e.g., `#root-cause-not-fixed`, `#revisit-before`) only when a real NN workflow or PR template requires them. |
| **Test & canary verdicts (6)** | `#canary_fail#`, `#canary_no_answer#`, `#canary_pass#`, `#nc_test_suite_could_not_run#`, `#nc_test_suite_fail#`, `#nc_test_suite_pass#` | **Replace with `$snake_case` output states:** Typed `output_state` values (`$pass`, `$fail`, `$no_answer` in prose; `"pass"`, `"fail"`, `"no_answer"` in JSON) plus standard exit codes. |
| **guard & merge-lane hooks (5)** | `#follow_up_request#`, `#held_on_ruling#`, `#pre_approved_change#` | **Drop:** Tied to retired v1 `emergency-stop`, `.walk-approved`, and `merge-lane-2` machinery; superseded by `GitHub PR checks/labels and merge-manager`. |

## 3. Review & Fix Tags

Tags reviewers and PR descriptions use to say what kind of fix a change is. How these kinds of fix differ, and how to find a root cause: [NN Root Cause](./root-cause.md).

| Tag | Placement & Definition |
| --- | --- |
| #follow-up | Review tag in a PR description or review (paired with a GHI or PR link). Records non-blocking work deferred from the change, so it isn't lost: link the GitHub Issue (GHI) or PR that will do it. Every #root-cause-not-fixed line carries one, linking the work that will fix the root cause. |
| #hack | Review tag on a design section or code (paired with a \*\_\_hack.py file; not a defect fix). A commercially reasonable shortcut that states in its header what it does, what it misses and how it fails; is not NN-costly, or saves more than it costs; and fails loudly. Reviewers don't replace it with a costlier alternative. |
| #paranoia | Review tag used to decline a suggested guard, check, retry, or fallback (not placed on code). Declines a suggested check, guard, validation, retry or fallback that fails the 2-condition guard rule: mark the suggestion #paranoia and don't add the guard. |
| #point-fix | Fix-kind tag in a PR description or review. The change fixes only the case in front of you, not its cause (unlike #workaround, the case is fixed). Only to stop an active outage, or to repair what a #root-cause fix left broken, such as bad data. Name the root cause, or say none was found. See NN Root Cause. |
| #root-cause | Fix-kind tag in a PR description or review (default for defect fixes). The default for every defect fix: a #root-cause line names the root cause the change removes. See root cause in NN Glossary, and NN Root Cause. |
| #root-cause-not-fixed | Fix-kind tag for a PR description line (paired with #follow-up). Makes it visible that a change leaves a root cause in place: the line names the cause (or says none was found) and why, with a #follow-up link to the GHI or PR that will fix it. |
| #workaround | Fix-kind tag in a PR description or review (temporary; paired with a GHI). The change only avoids triggering a defect (a skip, retry or other path) and fixes neither the cause nor the case (unlike #point-fix). Temporary only: pair it with a GitHub Issue (GHI) for the root-cause fix. See NN Root Cause. |
