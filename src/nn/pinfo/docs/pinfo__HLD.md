Parent: [pinfo\_\_AA](../pinfo__AA.md) · Exports To: src/nn/pinfo/docs/pinfo\_\_HLD.md · Owner: pinfo\_manager · Status: `#raw` · `#edit` · `#last_edit`: 2026-12-27T21:48Z · #last\_fast\_review: 2026-12-27T20:58Z · `#last_full_review`: 2026-12-26T04:39Z · `#last_user_approval`: pending

Related: [code\_to\_design\_\_AA](../../code_to_design/code_to_design__AA.md) · [design\_to\_main\_\_AA](../../design_to_main/design_to_main__AA.md) · [benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md) · [NN\_glossary](../glossaries/docs/NN_glossary.md)

## Summary

This page lists the pieces that a complete `Pinfo system` needs: which ones `NN` has, which are missing, and in what order to build them. Most are missing. It is a first outline, for the user and the agents to improve. Each piece gets its own design before anyone builds it.

The goal isn't perfect prose. It is prose that keeps getting better, in a way that makes the next improvement easier. For that we need to measure, and to measure often we need a loop that runs by itself. So the center of this page is a closed loop: write a finished project's design with the `Pinfo system`, rebuild the project from that design alone, score the result, change one thing in the `Pinfo system`, and go around again.

## The Closed Loop

Prose says what code is for, and what counts as right. Code shows whether the prose is still true. If either fails, the other soon follows, so the loop tests the prose by building code from it:

1. **Read.** `code_to_design` reads a finished project's code and history and writes its design, in our words and our structure.
2. Review. prose\_reviewers check the design, one kind of problem at a time, and the agent that wrote it fixes what they find.
3. **Rebuild.** Fresh agents, who see only the design, build the project again from nothing, in a repo of its own, through `design_to_main`. They leave out any change to the project that the design proposes, because the original tests would count it as a mistake.
4. **Score.** Two scores decide. First, how many of the original project's own tests the new code passes. Second, how much the design helps fresh agents to change the rebuilt code, such as adding a feature. Some get the code and the design, and others get only the code. All make the same changes, which must pass tests that were written beforehand and that the agents never see. The score is how many more changes pass with the design than without it. The first score shows whether the design says what the code did. The second shows whether it says enough about why. We also record cost and time, but they don't decide whether a change is kept.
5. **Change one thing.** If several of the rebuilds fail in the same place, the design probably left something out or said it badly. If only one does, that agent probably made a mistake. Improve one piece of the `Pinfo system`, such as a prose\_reviewer, a glossary entry or a page's structure, and run the loop again. Keep the improvement only if one score gets better and the other doesn't get worse. A score is better or worse only if it moves by more than it does between runs of the same version.

No step has to wait for a person, so the loop can run as often as we can afford. It tries each change in a copy of our docs. If a change to a `#suggest` doc is worth keeping, it then becomes a suggestion to the user. Any other change worth keeping goes to the owner of the doc or program. Inside the loop, when only a person could answer a question, the agent guesses, records the guess, and goes on. The Approved stage below is skipped. Because the loop runs by itself, we can test most other pieces on this page by running it with and without them.

To trust the scores:

- **Compare with a rebuild that doesn't use the** `Pinfo system`<strong>:</strong> the same model, project, budget and length limit, but the design is what that model writes when simply asked for a design doc. Without that, a good score may only show that the model is good. Then run ours again with as much effort as it can use. Extra effort is welcome, because a project is written once and used for years. The first comparison shows what the `Pinfo system` adds, and the second shows how far it can go.
- Run each version of the `Pinfo system` several times, because agents give different results each time. Write the project's design more than once, and rebuild from each design more than once.
- **Keep some projects aside** that we never tune on. Otherwise we may only get better at our own examples.
- **Choose projects with good tests that the model is unlikely to know.** It could rebuild a famous one from memory. The tests should use only the project's public interfaces, and the agent that writes the design is told to describe all of those.
- **Limit the design's length. Otherwise the best score goes to a design that simply copies the code into prose.**
- **Keep the tests away from the agents that write the design, and both the tests and the code away from the agents that rebuild it.** The tests also cover only part of what matters, so from time to time a person reads some of the results.

Start with projects small enough to finish quickly, because a fast loop teaches us more than a big one.

A close relative of this loop has been tried, and it is a warning. [One study](https://arxiv.org/abs/2609.31587) scored descriptions of code by whether code rebuilt from them passed the original tests, and improved them until they did. Those better descriptions didn't help agents fix real issues when the code was there to read. So passing the rebuild tests isn't enough to show that the `Pinfo system` helps. That is why we need the second score. The changes that the fresh agents are asked to make should depend on reasons that the code alone can't show. Before such a change is used in the score, check that an agent that doesn't know the reason gets it wrong.

## prose\_reviewers

A prose\_reviewer looks for one kind of problem. Code has many kinds of checker, such as compilers, tests and reviewers, and each catches what the others can't. Prose needs the same: one or more prose\_reviewers for each level in the table below. Where a check is mechanical, such as finding a broken link, the prose\_reviewer is code. Where it takes judgment, it is a `mini_agent` with one prompt. Each reader in a cold read is a prose\_reviewer of this kind. Reviewing docs is completely separate from reviewing code, because its tests and its judgment are very different.

| **Level** | **What its prose\_reviewers ask** | **What NN has** | **What is missing** |
| --- | --- | --- | --- |
| Words | Does the doc use a glossary term wherever it should? Does it use each one correctly? Is a definition unclear, and so causing mistakes in many docs? Is there an idea many docs explain that has no term? | [NN\_glossary](../glossaries/docs/NN_glossary.md). | Four prose\_reviewers, one for each question |
| Names | Does the name explain itself? Does it mean only one thing? | Cold reads, which flag names that break the rules on names. The old nedsnodes project (\~/Projects/nedsnodes on ned-box) has a check we can port (nn-systems/cold-read/cold-read-fast-read-new-words-fresh-reader-meaning-check.py): a fresh reader guesses what a word means from the word alone, and a second one says whether the guess matches the definition. The rules are in [naming\_\_AA](../naming__AA.md) | A way to catch the names they miss: misleading ones that a reader guesses almost right |
| Sentences | Can a reader without the writer's context misread this? | The cold read | Pointed questions instead of the open "what is unclear?", and something that runs it whenever a doc changes in meaning |
| Whole doc | Can someone do the job from this doc alone? | Nothing: the cold read asks what is unclear, but nobody tries the job | A trial in which a fresh agent does the job |
| Place | Is this where people will look for it? Is it written in full anywhere else? | Guidance in [pinfo\_\_AA](../pinfo__AA.md). Agents follow it when someone tells them to, but nothing reminds them automatically | A step that makes an agent ask "where does this go?" before it writes, and two prose\_reviewers, one for each question |
| Between docs | Do two docs disagree? Which one wins? | documentation\_expert records the conflicts it meets while answering questions | A prose\_reviewer that goes looking for them |
| Truth | Does the doc match the code and the world today? | Code review asks whether the docs were updated | A prose\_reviewer that checks what a doc says against the code and its other sources |
| Authority | Is this a decision, a suggestion or a passing remark? Who approved it, and which version? | The `#edit` and `#suggest` tags, and `#last_user_approval` | A record of who said it and how binding it is, and a check that an approval is real |
| Upkeep | Is this still needed? Has it gone stale? | Only a daily check that exported instructions match their Google Docs | prose\_reviewers for stale text and for text to cut. When something outside NN changes, such as a tool or a model, often no test shows it, but root-cause analysis of a problem may |

## What Every prose\_reviewer Needs

A prose\_reviewer that lacks any of these will quietly stop mattering.

- **One question.** A prose\_reviewer with many questions misses more.
- **A trigger.** It starts without anyone having to remember: when the text changes in meaning, and when something the text depends on changes, such as the code it describes or a definition it uses. Logs and other docs that change constantly are left out.
- **An owner for its findings.** The agent that owns the doc fixes each finding, declines it with a reason, or asks the user. A declined finding is recorded, so that it isn't raised again until the text, or something it depends on, changes.
- **A score.** What it caught, what it got wrong, and what it missed that was found later. A prose\_reviewer that has caught nothing for a long time gets a test with planted mistakes. If it passes, writers may have stopped making that mistake, and it can run less often. If it fails, it is broken.
- A stopping point. The goal is clarity, not polish, so stop when a fresh reader isn't confused. Asking "what is unclear?" never reaches that point, because a reader can always find something. Ask pointed questions instead, and stop when the answers match the ones the writer wrote down beforehand. A prose\_reviewer that checks facts, such as a broken link or a conflict, stops when nothing is left to fix.

## One Stage at a Time

This section is a plan, and no code carries it out yet. Too many questions at once are bad for prose, and for whoever checks it. So a doc moves through stages. Each stage has one question and runs the prose\_reviewers named in brackets, and the doc moves on only when that question is settled:

1. Words: are its terms and names fixed, and used correctly? (Words, Names)
2. Clear: does a fresh reader answer pointed questions the way the writer meant, and can a fresh agent do the job from it? (Sentences, Whole doc)
3. Code: which parts of the doc should become code? (no prose\_reviewer yet, so an agent answers it by hand) This waits until the prose is clear, because nobody can turn unclear prose into good code.
4. Consistent: is it in the right place, and does it conflict with another doc, or with the code or the world it describes? (Place, Between docs, Truth)
5. Approved: has the user approved this version? (Authority)

Upkeep isn't a stage: its prose\_reviewers run for as long as the doc is in use. A fix for a finding repeats only the stage it was found in. Any other change of meaning sends the doc back to its first stage. If a doc goes back three times before it is approved, it gets a `three_round_rewrite`. The user makes the judgment in the last stage and an agent in the others, and code keeps track of which stage each doc is in.

Tags choose the path. A `#stable` doc goes through every stage. An `#unstable` one stops after the second, a `#one_shot` one gets only the second, and a `#dynamic` one gets none. Tags also tell a reviewer what to keep in mind. A point nobody can settle yet is tagged `#deferred`, with what we are waiting for. That doesn't hold up the doc, and it doesn't mean the question is closed. It means that this is good enough until we know more. Anything that may go out of date says so, with the date someone last checked it. The date of the last edit isn't enough, because fixing a comma makes an old text look new.

## What the prose\_reviewers Rely On

| **Piece** | **Why it is needed** | **What NN has** |
| --- | --- | --- |
| Fixed words | Two docs can't be compared reliably until their words have fixed meanings | [NN\_glossary](../glossaries/docs/NN_glossary.md), which doesn't yet list the other words people use for each term |
| One `canonical_location` for each fact | A copy that isn't linked to its `canonical_location` drifts away from it | Guidance in [pinfo\_\_AA](../pinfo__AA.md). The hard part is making the right place obvious to the agent that is about to write |
| Delivery | A fact in its `canonical_location` is useless to an agent that never opens it. In our own sessions, agents opened only about 1 in 10 of the docs they were shown links to | Start-up prompts, skills and tool messages, each written by hand. Missing: text that is built from the `canonical_location` and put in front of the agent before it acts, for example by a `block_and_retry` guard |
| A list of what depends on what | Before changing a term or a doc, an agent needs to see what uses it | Nothing |
| Reviews and approvals tied to a version | A review of an older text doesn't cover what has changed since | Dates only |
| run\_prose\_reviewers | It starts the right prose\_reviewers, sends each finding to its owner and keeps the scores | A command for cold reads, started by hand |

## Order of Work

Steps 1 and 2 can start together.

1. **Try two word prose\_reviewers by hand on one doc,** and score what they find: does the doc use glossary terms where it should, and does it use them correctly?
2. Run the closed loop once, by hand, on one small part of `NN` that already has good tests. We know what we meant by our own code, so we can see where the design got it wrong. A small outside project comes next. Use a first, simple version of the `code_to_design` prompt. One run can't prove which pieces matter most, but it shows where to look first. The run on our own code was done on 2026-12-27, on bare\_citation\_rewrite; the outside project is still to come. The three rebuilds passed 345, 350 and 350 of 352 tests. Agents with the design got two of three changes right, and so did agents without it. Three changes are too few to show whether a design helps. The result is on ned-box, in \~/.local/state/nn-agents/code\_to\_design\_manager/closed\_loop\_run\_1/RESULT.md.
3. **Make the loop run by itself,** with the comparison rebuild and several runs of each.
4. Build run\_prose\_reviewers, and let it start the cold read and the two prose\_reviewers from step 1.
5. **Add one piece at a time,** starting with whatever the loop shows is failing. Our first guess is the prose\_reviewer for truth. Most other pieces in the tables above wait until the loop shows they matter. The loop can't show that for authority, upkeep, conflicts between docs or the list of what depends on what, because it skips approval, and each run writes one design for one project that then stays the same. So those don't wait for the loop: we build each one as soon as its `NN_value` is clearly above 0, and drop it otherwise.
6. Run the loop on a public benchmark, and publish what helped and what didn't.

## Notes

- run\_prose\_reviewers is a working name, and goes into [tools\_\_list](../../tools/tools__list.md) once the user approves this page.
- For the closed loop's own design to settle, from the full cold read of 2026-12-25: who writes the changes and hidden tests for the second score, and who checks that they depend on reasons the code can't show; what the second score is when a rebuild doesn't run; how many runs each version gets, and how the spread between them is measured; whether the comparison rebuild also leaves out prose\_reviewers and `design_to_main`, and how much effort is the limit; when the projects kept aside are run, and what happens if an improvement doesn't help there; how the scores of several projects count together; what happens when a step fails or never ends; and what a run may cost, and when we stop.
- Also not settled: which of two docs wins when they conflict and neither is the `canonical_location`.
- Changes this page still needs: a prose\_reviewer that compares a doc before and after a rewrite; exact parts of a design, such as types, interfaces and data formats, kept as code (ask the user whether such parts may be code from the start, although stage 3, Code, waits until the prose is clear); and perhaps changing an existing project as the main test, with the rebuild second.
- Others who test their docs on readers without context: Commonplace (github.com/zby/commonplace, about 40 judges of one question each), Google's Elephant-Goldfish, Anthropic's doc-coauthoring skill and Prisma's doc-review skill. We found nobody who has measured a whole system. Against us: Freehand (arxiv.org/abs/2612.02442) found that the newest models do better with less scaffolding.
- Our small tests: \~/.local/state/nn-docs-backup/ia\_research\_2026-12-23 on ned-box, in tests.md.
