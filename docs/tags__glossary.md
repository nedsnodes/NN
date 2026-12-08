# NN Tags (Glossary)

**Index:** [NN Home](./README.md) *(this doc exports to* *`docs/tags__glossary.md`**)* · **Owner:** `documentation-expert` · Status: #placeholder · #suggest · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending **Related:** [NN Naming Rules](./naming-rules.md) · [NN Glossary](./glossary.md) · [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) · [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md)

---

## Tag & State Syntax Rules (NN 2.0)

- **Tags use lowercase** **`#kebab-case`** (e.g., `#root-cause`, `#last-fast-review`) with **no closing** **`#`** (unlike v1 `#tag#`). Never place a `#tag` at column 0 of a line in Markdown (collides with `#`  headings).
- **Output states use** **`$snake_case`** (different from kebab-case `#tags` so states map cleanly to Python identifiers): prose `$pass`, `$fail`, `$needs_human`, `$no_answer`, `$timed_out`.
- **JSON serialization boundary:**
  - Strip `#` from tags in JSON keys and values (e.g., `#root-cause` → `"root-cause"`).
  - Strip `$` from node output states in JSON keys and values (e.g., prose `$needs_human` → JSON `"output_state": "needs_human"`).
- **Value-carrying tags:** Write `<#tag>: <value>` in prose (e.g., `#last-fast-review: 2026-12-04`, `#last-fast-review: pending`, `#revisit-after: 2026-12-15`, `#reason: waiting on ruleset`) and "\<tag\>": "\<value\>" in JSON.
- Definitions live in [NN Glossary](./glossary.md); the tables below list each tag's syntax, placement, and pointer to its definition.

## 1. Core NN 2.0 Tags (Active)

| **Tag** | **Placement & Definition** |
| --- | --- |
| **#aspirational** | **Doc header status tag (or inline on an unbuilt section of a #live doc). Definition: aspirational (#aspirational) in** [**NN Glossary**](./glossary.md)**.** |
| **#blocked-by** | **Value-carrying tag on a step or task: #blocked-by: \<NN-citation\>. Definition: blocked-by (#blocked-by) in** [**NN Glossary**](./glossary.md)**.** |
| **#blocking** | **Value-carrying tag on a step or task: #blocking: \<NN-citations\>. Definition: blocking (#blocking) in** [**NN Glossary**](./glossary.md)**.** |
| **#edit** | **Doc header edit-permission tag (separate from Status). Definition: edit (#edit) in** [**NN Glossary**](./glossary.md)**.** |
| `#live` | Doc header status tag (doc status only, never a table row status). Definition: live (#live) in [NN Glossary](./glossary.md). |
| `#last-fast-review` | Doc header review-date tag: #last-fast-review: YYYY-MM-DD or pending. Definition: last-fast-review (#last-fast-review) in [NN Glossary](./glossary.md). |
| `#last-full-review` | Doc header review-date tag: #last-full-review: YYYY-MM-DD or pending. Definition: last-full-review (#last-full-review) in [NN Glossary](./glossary.md). |
| `#hack` | Marks an intentional best-effort component isolated in a `*__hack.py` file and held to the 4 strict limits in [NN Glossary](./glossary.md) |
| `#last-edit` | Doc header date tag: #last-edit: YYYY-MM-DD. Definition: last-edit (#last-edit) in [NN Glossary](./glossary.md). |
| `#notes` | Doc header status tag (step before #placeholder). Definition: notes (#notes) in [NN Glossary](./glossary.md). |
| `#open-question` | Inline tag placed before an undecided point in prose. Definition: open-question (#open-question) in [NN Glossary](./glossary.md). |
| `#placeholder` | `Doc header status tag (review dates stay pending until promoted). Definition: placeholder (#placeholder) in` [`NN Glossary`](./glossary.md)`.` |
| `#revisit-after` | Value-carrying tag on a temporary rule or deferral: #revisit-after: \<date or milestone\>. Definition: revisit-after (#revisit-after) in [NN Glossary](./glossary.md). |
| `#suggest` | Doc header edit-permission tag (default when omitted). Definition: suggest (#suggest) in [NN Glossary](./glossary.md). |

## 2. Legacy v1 Tag that might be useful to NN, but NN only uses #hashtag not #hashtag#

| **Legacy v1 Group (Count)** | **Exact v1 Tags (69 Total)** | **NN 2.0 Verdict & Replacement** |
| --- | --- | --- |
| **Cold-read & PR review finding fields (9)** | `#cold_read_fast_read_sonnet_backup_ran#`, `#cold_read_target_changed_during_run#`, `#defect_already_on_main#`, `#defect_evidence#`, `#edit#`, `#false_report_of_success_on_failure#`, `#frozen_copy_changed_during_run#`, `#kept_text#`, `#pull_request_triggers_the_defect#` | **Replace with JSON fields:** Structured fields in code-review / cold-read node output schemas (not prose hashtags). |
| **Deferred / PR metadata — optional candidates (10)** | `#no_defect_fixed#`, `#not_in_this_run#`, `#rejected#`, `#replaces#`, `#revisit_before#`, `#root_cause_not_fixed#`, `#ruling_given#` | **Hold / Adopt only when needed:** Not active yet; adopt individual lowercase `#kebab-case` tags (e.g., `#root-cause-not-fixed`, `#revisit-before`) only when a real NN workflow or PR template requires them. |
| **Test & canary verdicts (6)** | `#canary_fail#`, `#canary_no_answer#`, `#canary_pass#`, `#nc_test_suite_could_not_run#`, `#nc_test_suite_fail#`, `#nc_test_suite_pass#` | **Replace with** **`$snake_case`** **output states:** Typed `output_state` values (`$pass`, `$fail`, `$no_answer` in prose; `"pass"`, `"fail"`, `"no_answer"` in JSON) plus standard exit codes. |
| **guard & merge-lane hooks (5)** | `#follow_up_request#`, `#held_on_ruling#`, `#pre_approved_change#` | **Drop:** Tied to retired v1 `emergency-stop`, `.walk-approved`, and `merge-lane-2` machinery; superseded by GitHub PR checks/labels and `code-merge-expert`. |

## 3. Review & Fix Tags

Tags reviewers and PR descriptions use to say what kind of fix a change is. How these kinds of fix differ, and how to find a root cause: [NN Root Cause](./root-cause.md).

| Tag | Placement & Definition |
| --- | --- |
| #follow-up | Review tag in a PR description or review (paired with a GHI or PR link). Definition: follow-up (#follow-up) in [NN Glossary](./glossary.md). |
| #hack | Review tag on a design section or code (paired with a \*\_\_hack.py file; not a defect fix). Definition: hack (#hack, \_\_hack) in [NN Glossary](./glossary.md). |
| #paranoia | Review tag used to decline a suggested guard, check, retry, or fallback (not placed on code). Definition: paranoia (#paranoia) in [NN Glossary](./glossary.md). |
| #point-fix | Fix-kind tag in a PR description or review. Definition: point-fix (#point-fix) in [NN Glossary](./glossary.md). |
| #root-cause | Fix-kind tag in a PR description or review (default for defect fixes). Definition: root cause (#root-cause) in [NN Glossary](./glossary.md). |
| #root-cause-not-fixed | Fix-kind tag for a PR description line (paired with #follow-up). Definition: root-cause-not-fixed (#root-cause-not-fixed) in [NN Glossary](./glossary.md). |
| #workaround | Fix-kind tag in a PR description or review (temporary; paired with a GHI). Definition: workaround (#workaround) in [NN Glossary](./glossary.md). |
