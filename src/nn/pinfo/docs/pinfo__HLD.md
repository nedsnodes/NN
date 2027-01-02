Owner: pinfo_manager

Parent: [pinfo\_\_AA](../pinfo__AA.md)

Read to change: pinfo\_\_contract (Drive only) · session\_end\_page\_corrections\_\_HLD (Drive only) · [code\_to\_design\_\_AA](../../code_to_design/code_to_design__AA.md) · [design\_to\_main\_\_AA](../../design_to_main/design_to_main__AA.md) · [benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md) · [NN\_glossary](../glossaries/docs/NN_glossary.md)

## Summary

`Pinfo` is the prose half of the prose and code harness that’s `NN`. Code and prose are complements. Code is fast and precise, but inflexible and fragile. Prose that powers AIs is very flexible and robust, but not fast or precise. `NN` tries to harness the strength of both to power a novel code and prose harness.

1. We use our `design_to_main` workflow to turn our design into code.
2. Once the code is reviewed and merged, we use our `code_to_design` to turn our code back into the updated design in `Pinfo`. `#aspirational`: for now, code\_to\_design\_manager writes such a design by hand when asked.

This is to enable prose and code to stay in sync, otherwise one is drifting or wrong, and to test all changes, and measure their performance or token impact, both on code and the agents who read the prose that writes the code. `Pinfo` is written for agents first, because nearly all of its readers are agents. To use the `Pinfo system`, read [pinfo\_\_AA](../pinfo__AA.md).

## How prose is written, reviewed and tested

- A prose writer writes the prose, based on its source material like the dialog with the user, research, docs and Pinfo, both general guidance about how to write as clearly as possible, and instructions specific to their task or what type of document they are writing, including that the best prose is crisp and to the point, to use pseudo code or state machines to clarify and formalize designs, and to disambiguate words, phrases, sentences and paragraphs. They ask the user for clarifications or corrections when necessary.
- A prose reviewer reviews prose without access to the source materials besides the glossary, unless the review needs them, such as whether a doc matches the code.
- Where we can we also test the prose by using AB tests, and measuring its impact.
- The prose writer reads the reviews and tests, and then writes a new pass, addressing as many issues as possible. They are told not to patch, but to rewrite and restructure to get the best, clear, crisp and direct prose.
- A judge reads the reviews, the test results and the new pass, and determines if another pass is necessary, adding whatever pointers it thinks are appropriate. `#aspirational`
- If the judge is satisfied, the prose is ready for now. If not, we do a second round of review, testing and rewriting, but not a third. What the judge still finds missing then goes to the `user`. `#aspirational`
- For documents with repeated use, as time permits, a more intense process follows later, of up to 3 rounds, with more reviewers and tests. `#aspirational`

Today the review is the cold read: the writer starts it, scheduled jobs read changed docs that no cold read has covered, and the writer, or for a scheduled read the page's owner, decides which findings to act on ([prose\_review\_\_AA](../prose_review/prose_review__AA.md)).

| **Level** | **What its prose\_reviewers ask** | **What NN has** | **What is missing** |
| --- | --- | --- | --- |
| Words | Does the doc use a glossary term wherever it should? Does it use each one correctly? Is a definition unclear, and so causing mistakes in many docs? Is there an idea many docs explain that has no term? | [NN\_glossary](../glossaries/docs/NN_glossary.md). misused\_terms\_checker and paraphrased\_terms\_checker ask the first two questions in half of the scheduled fast and full cold reads | Should we ask the reviewers to note any ambiguous words outside the glossary words? Or using non-glossary words when glossary words are clearer? |
| Names | Does the name explain itself? Does it mean only one thing? | [naming\_\_AA](../naming__AA.md) | A way to catch the names they miss: misleading ones that a reader guesses almost right |
| Sentences | Can a reader without the writer's context misread this? | The cold read | Pointed questions instead of the open "what is unclear?" |
| Sections | Do statements that depend on each other stand together? Does the main point come first and get the most room? | Guidance in [pinfo\_\_AA](../pinfo__AA.md) | A `prose_reviewer` that asks these questions |
| Whole doc | Can someone do the job from this doc and those that its header names? | Only for a text that misled somebody: when it is mended, it is tried out ([prose\_review\_\_AA](../prose_review/prose_review__AA.md)) | Nothing for now. Fresh agents that did ordinary jobs from a page met only 2 of 15 known faults, fewer than a cold read |
| Place | Is this where people will look for it? Is it written in full anywhere else? | Guidance in [pinfo\_\_AA](../pinfo__AA.md). Agents follow it when someone tells them to, but nothing reminds them automatically | A step that makes an agent ask "where does this go?" before it writes, and two prose\_reviewers, one for each question |
| Between docs | Do two docs disagree? Which one wins? | Cold reads, and whoever meets one | Nothing for now. A check that compared each change of the docs with all other pages was built, and deleted before it was ever switched on: the ordinary reviews had flagged about 75 possible mistakes without it. If contradictions do harm that cold reads miss, bring it back from `NN` PR 972 |
| Truth | Does the doc match the code and the world today? | Code review asks whether the docs were updated, and pull\_request\_pages\_find looks for sentences that a pull request's code makes wrong | A prose\_reviewer that checks what a doc says against the code and its other sources |
| Authority | Is this a decision, a suggestion or a passing remark? Who approved it, and which version? | `The #live and #aspirational tags; the date of the user's approval; citation_check, which looks up the user's words; and user_decision_ask, which finds what the user decided in earlier talks` | A record of who said it and how binding it is, and a check that an approval is real |
| Upkeep | Is this still needed? Has it gone stale? | After the `user` talks with an agent, user\_dialog\_idea\_check looks for ideas that no page holds. At the end of a named agent's long session, copies of it say which sentences on our pages are wrong, out of date or useless (session\_end\_page\_corrections\_\_HLD (Drive only)). A job that cuts the least useful lines of long pages is switched off until its cuts are shown to take out nothing that agents need ([least\_useful\_lines\_cut\_\_HLD](../prose_review/cold_read/docs/least_useful_lines_cut__HLD.md)). A daily check compares exported instructions with their Google Docs. After the hardest tasks of each day, an agent looks for what made them hard. A fix is judged by counting a week later how often the cause still comes up in 100 sessions or pull requests, not by doing the whole task again with and without it: in the first test (2026-12-31), no fix was both new and worth such a replay at about $20. A mended text still gets its short try-out, as in the row Whole doc | When something outside `NN` changes, such as a tool or a model, often no test shows it, but root-cause analysis of a problem may |

## What Every prose\_reviewer Needs

This section is a goal: the cold read, our main `prose_reviewer` today, doesn't have all of these yet. A scheduled `prose_reviewer` that lacks any of them will quietly stop mattering.

- **One question.** A prose\_reviewer with many questions misses more.
- **A trigger.** It starts without anyone having to remember: when the text changes in meaning, and when something the text depends on changes, such as the code it describes or a definition it uses. A change in a log or a task list, except user\_tasks\_\_list (Drive only), starts nothing.
- **An owner for its findings.** The agent that owns the doc fixes each finding, declines it with a reason, or asks the user. A declined finding is recorded, so that it isn't raised again until the passage that it is about, or something that the passage depends on, changes.
- **A score.** What it caught, what it got wrong, and what it missed that was found later. A prose\_reviewer that has caught nothing for a long time gets a test with planted mistakes. If it passes, writers may have stopped making that mistake, and it can run less often. If it fails, it is broken, so fix it.
- A stopping point. The goal is clarity, not polish, so stop when a fresh reader isn't confused. Asking "what is unclear?" hardly ever reaches that point, because a reader can nearly always find something. Ask pointed questions instead, and stop when the answers match the ones the writer wrote down beforehand. A prose\_reviewer that checks facts, such as a broken link or a conflict, stops when nothing is left to fix.

## One Stage at a Time

This section is a plan, and no code carries it out yet. Too many questions at once are bad for prose, and for whoever checks it. So a doc moves through stages. Each stage has one question and runs the prose\_reviewers named in brackets, and the doc moves on only when each of their findings is fixed or declined with a reason:

1. Words: are its terms and names fixed, and used correctly? (Words, Names)
2. Clear: does a fresh reader answer pointed questions the way the writer meant? (Sentences, Sections)
3. Parts for code: which parts of the doc should become code? (no prose\_reviewer yet, so an agent answers it by hand) This waits until the prose is clear, because nobody can turn unclear prose into good code.
4. Consistent: is it in the right place, and does it conflict with another doc, or with the code or the world it describes? (Place, Between docs, Truth)
5. Approved: has the user approved this version? (Authority)

Upkeep isn't a stage: its prose\_reviewers run for as long as the doc is in use. A fix for a finding repeats only the stage it was found in. Any other change of meaning sends the doc back to its first stage. If a doc goes back three times before it is approved, it gets a `three_round_rewrite`. The user makes the judgment in the last stage and an agent in the others, and code keeps track of which stage each doc is in.

The doc's kind decides which prose\_reviewers run in each stage, as [prose\_review\_\_AA](../prose_review/prose_review__AA.md) already says for cold reads, and a `cold_read_frequency` line in a doc's header exempts that one doc from cold reads. A point nobody can settle yet is tagged `#deferred`, with what we are waiting for. That holds up the doc only if its readers can't act without the answer, and it doesn't mean the question is closed. Anything that may go out of date says so, with the date someone last checked it. The date of the last edit isn't enough, because fixing a comma makes an old text look new.

## What the prose\_reviewers Rely On

| **Piece** | **Why it is needed** | **What NN has** |
| --- | --- | --- |
| Fixed words | Two docs can't be compared reliably until their words have fixed meanings | [NN\_glossary](../glossaries/docs/NN_glossary.md), which doesn't yet list the other words people use for each term |
| One `canonical_location` for each fact | A copy that isn't linked to its `canonical_location` drifts away from it. On 2026-12-28, a rule that stood on several pages, of which only one had been changed, was the usual cause of 45 gaps. The cheapest way that we tried to find the other copies failed | Guidance in [pinfo\_\_AA](../pinfo__AA.md). The hard part is making the right place obvious to the agent that is about to write |
| Delivery | A fact in its `canonical_location` is useless to an agent that never sees it. In our own sessions, agents opened only about 1 in 10 of the docs they were shown links to | Start-up prompts, skills and tool messages, each written by hand. Missing: text that is built from the `canonical_location` and put in front of the agent before it acts, for example by a `block_and_retry` guard |
| A list of what depends on what | Before changing a term or a doc, an agent needs to see what uses it | Nothing |
| Reviews and approvals tied to a version | A review of an older text doesn't cover what has changed since | For the last full review and for the `user`'s approval, each its own time and fingerprint, which shows whether the text has changed since ([docs\_system\_\_HLD](../docs_system/docs/docs_system__HLD.md), section 5) |
| run\_prose\_reviewers | It starts the right prose\_reviewers, sends each finding to its owner and keeps the scores | changed\_docs\_cold\_read, which reads changed docs by itself and sends the findings to each doc's owner, but keeps only simple counts of how many were taken |

## Order of Work

Steps 1 and 2 can start together.

1. **Try two word prose\_reviewers by hand on one doc,** and score what they find: does the doc use glossary terms where it should, and does it use them correctly? Done on 2026-12-30 on [maintenance\_\_AA](../../operations/maintenance/maintenance__AA.md): on a copy they found all 8 planted mistakes and nothing false; on the page as it is, only two missing terms, neither of which would have misled anybody. One page is too few to show whether either is worth running. Both, as misused\_terms\_checker and paraphrased\_terms\_checker, now join half of the scheduled fast and full cold reads, drawn by lot, and their findings are logged. [run\_cold\_read\_\_HLD](../prose_review/cold_read/docs/run_cold_read__HLD.md) says which share of findings taken decides whether each stays. For now nobody applies that rule (nn-leader's order of work, 2026-12-31), so do it before step 4.
2. Run the closed loop once, by hand, on one small part of `NN` that already has good tests. In the closed loop, `code_to_design` writes a project's design from its code, and fresh agents who see only that design, not the code or its tests, build the project again. Two scores show how good the design is: how many of the project's own tests the new code passes, and how many of the same changes to the project's code fresh agents get right with the design and without it. Two runs are done. On our own code (bare\_citation\_rewrite, 2026-12-27), three rebuilds passed 345, 350 and 350 of 352 tests; agents got two of three changes right both with and without the design, too few to show whether a design helps. On a small outside project (cronsim, 2026-12-30), three rebuilds from the design each passed 113 of 114 tests, and two from only its README and a list of names 96 and 98: the models seem to know such a library already, so part of the score isn't the design's work. A correction of the design also brought in a contradiction that the tests didn't show. Results: RESULT.md in closed\_loop\_run\_1 and closed\_loop\_run\_2, in \~/.local/state/nn-agents/code\_to\_design\_manager/ on ned-box.
3. Make the loop run by itself, several times for each version of the `Pinfo system`. Also rebuild, with the same budget, from a design that the same model writes without the `Pinfo system`: comparing the scores shows what the `Pinfo system` adds.
4. Build run\_prose\_reviewers, and let it start the cold read and whichever of the two prose\_reviewers from step 1 real use shows to be worth running.
5. **Add one piece at a time,** starting with whatever the loop shows is failing. Our first guess is the prose\_reviewer for truth. Most other pieces in the tables above wait until the loop shows they matter. The loop can't show that for authority, upkeep or the list of what depends on what, because no person approves anything in it, and each run writes one design for one project that then stays the same. So those don't wait for the loop: we build each one as soon as its `NN_value` is clearly more than it costs to build, and drop it once its `NN_value` is below zero.
6. Run the loop on a public benchmark, and publish what helped and what didn't.
