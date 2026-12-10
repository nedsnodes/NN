**Index:** [NN Home](./README.md) *(this doc exports to `docs/tags__glossary.md`)* · **Owner:** `documentation-manager` · Status: #live · #suggest · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending **Related:** [NN Naming Rules](./naming-rules.md) · [NN Glossary](./glossary.md) · [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) · [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md)

---

Tags help agents or tools run, or find things that need attention. Their use cases are broad and flexible. anywhere helpful, in comments in code or in documents.

## Tag & State Syntax Rules

- **Tags use lowercase `#kebab-case`** (e.g., `#root-cause`, `#last-fast-review`) with **no closing `#`** (unlike v1 `#tag#`). Never place a `#tag` at column 0 of a line in Markdown (collides with `#`  headings).
- **Output states use `$snake_case`** (different from kebab-case `#tags` so states map cleanly to Python identifiers): prose `$pass`, `$fail`, `$needs_human`, `$no_answer`, `$timed_out`.
- **JSON serialization boundary:**
  - Strip `#` from tags in JSON keys and values (e.g., `#root-cause` → `"root-cause"`).
  - Strip `$` from node output states in JSON keys and values (e.g., prose `$needs_human` → JSON `"output_state": "needs_human"`).
- A tag that takes a value is written \<#tag\>: \<value\> in prose (e.g., `#last-fast-review: 2026-12-04`, `#last-fast-review: pending`, `#revisit-after: 2026-12-15`, `#reason: waiting on ruleset`) and "\<tag\>": "\<value\>" in JSON.
- Tags are defined here, not in [N](./glossary.md). The tables below give each tag's syntax, placement and definition.

## 1. Core NN 2.0 Tags (Active)

| **Tag** | **Placement & Definition** |
| --- | --- |
| **#aspirational** | A doc or item that is partly working: some of what it describes runs on main, but much of it doesn't yet. Second of the four readiness statuses (#live, #aspirational, #notes, #placeholder, from most to least ready). In an #aspirational doc, tag each part that already runs #live. |
| **#blocked-by \<what\>** | Indicates a step or task that is blocked, and what item or items is blocking it. Where possible use #blocked-by: \<NN-citation\>. Where possible each blocking item that the block-by refers to has a #blocking link back that names what item(s) it is blocking.  That is blocked-by and blocking should cross link. |
| **#blocking \<what\>** | Indicates a step or task that is blocking another item, and which item or items it is blocking. Where possible use #blocking: \<NN-citation\>. Where possible each blocked item that the blocking refers to has a #blocked-by link back that names what item(s) it is blocked-by.  That is blocked-by and blocking should cross link. |
| **#edit** | GDocs headers are marked either #edit or #suggest. When a gdoc is reviewed by an agent, if the document is marked #suggest, the agent can use GDocs suggestions to indicate what changes they would make, or add comments. If the document is marked #edit or unmarked, the agents can make edits to the document, or suggest changes, or add comments as they think is best. |
| `#live` | A doc or item that is working: most of what it describes runs on main today. The most ready of the four readiness statuses. In a #live doc, tag each part that isn't on main yet with its own status (#aspirational, #notes or #placeholder). |
| `#last-fast-review <date>` | GDocs headers list the date of their last fast review \<YYYY-MM-DD\> or “pending” The reviewer sets the date after its review is completed. |
| `#last-full-review <date>` | GDocs headers list the date of their last full review \<YYYY-MM-DD\> or “pending” The reviewer sets the date after its review is completed. |
| `#last-user-edit <date>` | GDocs headers list the date of their last user edit \<YYYY-MM-DD\> or “pending” |
| `#notes` | A doc or item that holds real material worth keeping but isn't ready to build from yet: about as developed as a useful GitHub issue, more than a placeholder but not worked out. Third of the four readiness statuses. Users or agents can promote #notes to #aspirational as they see fit. |
| `#open-question <question>` | Tag placed before an undecided item. write #open-question just before the item. |
| `#placeholder` | A doc or item that says what it should become but isn't that yet. The least ready of the four readiness statuses. A status records only readiness; who may edit a doc is set by its #edit or #suggest tag, not by its status. |
| `#revisit-after <what>` | Tag on a temporary rule or deferral: #revisit-after: \<date or milestone\>. Marks an item to look at again once a date passes or a condition is met. Any agent that sees it, or a maintenance job, checks it: if not met yet, add #last-checked: \<date\>; if met, replace the tag with #ready-to-go. |
| `#suggest` | GDocs headers are marked either #edit or #suggest. When a gdoc is reviewed by an agent, if the document is marked #suggest, the agent can use GDocs suggestions to indicate what changes they would make, or add comments. If the document is marked #edit or unmarked, the agents can make edits to the document, or suggest changes, or add comments as they think is best. . |

## 2. Legacy v1 Tag that might be useful to NN, but NN only uses #hashtag not #hashtag#

| **Legacy v1 Group (Count)** | **Exact v1 Tags (69 Total)** | **NN 2.0 Verdict & Replacement** |
| --- | --- | --- |
| **Cold-read & PR review finding fields (9)** | `#cold_read_fast_read_sonnet_backup_ran#`, `#cold_read_target_changed_during_run#`, `#defect_already_on_main#`, `#defect_evidence#`, `#edit#`, `#false_report_of_success_on_failure#`, `#frozen_copy_changed_during_run#`, `#kept_text#`, `#pull_request_triggers_the_defect#` | **Replace with JSON fields:** Structured fields in code-review / cold-read node output schemas (not prose hashtags). |
| **Deferred / PR metadata — optional candidates (10)** | `#no_defect_fixed#`, `#not_in_this_run#`, `#rejected#`, `#replaces#`, `#revisit_before#`, `#root_cause_not_fixed#`, `#ruling_given#` | **Hold / Adopt only when needed:** Not active yet; adopt individual lowercase `#kebab-case` tags (e.g., `#root-cause-not-fixed`, `#revisit-before`) only when a real NN workflow or PR template requires them. |
| **Test & canary verdicts (6)** | `#canary_fail#`, `#canary_no_answer#`, `#canary_pass#`, `#nc_test_suite_could_not_run#`, `#nc_test_suite_fail#`, `#nc_test_suite_pass#` | **Replace with `$snake_case` output states:** Typed `output_state` values (`$pass`, `$fail`, `$no_answer` in prose; `"pass"`, `"fail"`, `"no_answer"` in JSON) plus standard exit codes. |
| **guard & merge-lane hooks (5)** | `#follow_up_request#`, `#held_on_ruling#`, `#pre_approved_change#` | **Drop:** Tied to retired v1 `emergency-stop`, `.walk-approved`, and `merge-lane-2` machinery; superseded by `GitHub PR checks/labels and merge-manager`. |

## 3. Review & Fix Tags

| Tag | Placement & Definition |
| --- | --- |
| #follow-up \<when\> | Review tag in a PR … Tags items that should be followed up in documents, code, PRs, GHIs, wherever. If there is a clear rule when to follow up (typicall after one or more other items are on main or complete state that in the \<when\> field.  Every #root-cause-not-fixed line carries a #follow\_up, which might as as simple as “when cause determined” or whatever we can say that explains when follow up is possible. needed or useful. |
| #hack | Review tag on a design section or code (paired with a \*\_\_hack.py file; not a defect fix). A commercially reasonable shortcut that states in its header what it does, what it misses and how it fails; is not NN-costly, or saves more than it costs; and fails loudly. Reviewers don't replace it with a costlier alternative. |
| #paranoia | Review tag used to decline a suggested guard, check, retry, or fallback (not placed on code). Declines a suggested check, guard, validation, retry or fallback that fails the 2-condition guard rule: mark the suggestion #paranoia and don't add the guard. |
| #point-fix | Fix-kind tag in a PR description or review. The change fixes only the case in front of you, not its cause (unlike #workaround, the case is fixed). Only to stop an active outage, or to repair what a #root-cause fix left broken, such as bad data. Name the root cause, or say none was found. See NN Root Cause. |
| #root-cause | Fix-kind tag in a PR description or review (default for defect fixes). The default for every defect fix: a #root-cause line names the root cause the change removes. See root cause in NN Glossary, and NN Root Cause. |
| #root-cause-not-fixed | Fix-kind tag for a PR description line (paired with #follow-up). Makes it visible that a change leaves a root cause in place: the line names the cause (or says none was found) and why, with a #follow-up link to the GHI or PR that will fix it. |
| #workaround | Fix-kind tag in a PR description or review (temporary; paired with a GHI). The change only avoids triggering a defect (a skip, retry or other path) and fixes neither the cause nor the case (unlike #point-fix). Temporary only: pair it with a GitHub Issue (GHI) for the root-cause fix. See NN Root Cause. |
