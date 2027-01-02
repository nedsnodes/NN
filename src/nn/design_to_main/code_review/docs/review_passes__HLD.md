Owner: code_review_system_manager

Parent: [code\_review\_\_HLD](./code_review__HLD.md)

To use or change review\_passes, read: [code\_review\_\_AA](../code_review__AA.md) · [code\_review\_\_runbook](./code_review__runbook.md)

To change how review\_passes itself works (its rules, code or tests), also read: [code\_review\_\_HLD](./code_review__HLD.md) · code\_review\_\_contract (Drive only) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md)

---

# What the reviewers look for, and which findings are posted

For whoever changes the reviewers' prompts, rules, models or check of evidence, or reviews or tests such a change. All of it is built, except what is marked `#aspirational`. Where code\_review\_\_contract (Drive only), sections 2 and 6, says more exactly what happens in a case, it holds. A name with a date, such as real-case-2026-12-27, is a folder in \~/.local/state/nn-agents/code-review on ned-box. PR means pull request.

## Its job

It turns a PR's diff into findings that are worth a fix, and a verdict. It doesn't decide who reviews or when: that is [pull\_request\_needed\_reviews\_\_HLD](./pull_request_needed_reviews__HLD.md).

**Entrance:** choose\_review\_focus picks the prompts (read\_agent\_texts\_beside\_code decides on Claude's second review), and drop\_findings\_without\_evidence checks the last pass's findings. The tools of all three reviewers use both, and so does pull\_request\_review\_replay.

## How a review goes

1. **The first pass reports everything that it suspects.** It gets none of our rules. For code it isn't asked for evidence either: when it was, it brought only a third of the suspicions (real-case-2026-12-27). For agent texts it quotes the words that mislead.
2. **The second pass checks each suspicion** with the rules, and drops the wrong and the trivial ones. For code, Claude's also looks for what isn't a bug, such as broken rules, missing tests and over-engineering. For prose, Claude's second pass itself looks at most for private data and, with agent texts, an out-of-date Git & GitHub doc. codex's and agy's look for nothing new, and rate what isn't a bug as minor, because Claude's review decides on that. In a batch of the short way ([code\_review\_\_HLD](./code_review__HLD.md), "The short way"), which Claude doesn't read, they give it its full severity. Private data and an out-of-date Git & GitHub doc stay blocking for all three.
3. **Code checks the evidence** and sets the verdict (the table of rules below).

If the first pass finds nothing, codex and agy have no second. Claude has one all the same, except where it looks only for private data, or at agent texts beside code. codex's short repeat reviews ([code\_review\_\_HLD](./code_review__HLD.md), "codex and agy") have only one pass, with the rules.

Claude's second pass is told to leave out names that break the naming rules: in 399 reviews, they had brought only 4 findings that were repaired (nn-leader, 2026-12-31). The brief (pull\_request\_mini\_agent\_review\_\_prompt.md, slot kinds\_of\_broken\_rules) still lists names, so codex and agy may report a bad one, as minor.

## The focus: what a reviewer looks for

It depends on the files that the PR changes (review\_focus\_\_common), and the logs name it.

| **The PR changes** | **Focus** | **What they look for** |
| --- | --- | --- |
| Code, or code and prose without agent texts | code | Bugs, and what stands under "How a review goes" |
| Code and agent texts: prompts, skills, instructions or the reviewers' own rules | code, and for Claude also text\_beside\_code | Claude makes a second review at the same time, only of what agents will do wrong with those texts. It isn't repeated while the changes to them are the same as when it found nothing blocking or important |
| Only prose, with at least one agent text | agent\_text, for the whole PR | What agents will do wrong with the new text, private data, an out-of-date Git & GitHub doc, and a text that loosens what needs the `user`'s yes, a check before a merge or the handling of secrets and private data. Such a loosening is at least important, unless the description quotes the agreement to it, with its source: nn-leader's for a check before a merge, the `user`'s own words for the other two. The second pass keeps every mistake that agents really will make |
| Only plain pages: docs that aren't agent texts | private\_data for Claude and agy, code for codex | Private data. codex also reports an out-of-date Git & GitHub doc, as blocking, and other misleading text, as minor (step 3 of [code\_review\_\_runbook](./code_review__runbook.md), one of the rules), because it is fixed in the Google Doc, and the next export brings the fix to Git |

If codex doesn't review a PR of plain pages, as is usual until 2027-01-06, while its use is limited ([pull\_request\_needed\_reviews\_\_HLD](./pull_request_needed_reviews__HLD.md)), nobody looks there for misleading text, or for an out-of-date Git & GitHub doc that the description doesn't name.

Why agent texts have prompts of their own:

- With the prompts for code, Claude and codex found 7 things in 17 reviews of such PRs, because the second pass dropped nearly all suspicions. One `general_prompt` brought 149 findings on 17 PRs, over half of them true and worth a fix, for less money (prose-reviews-2026-12-30).
- Of 13 faults in such texts that later misled agents, 8 had come in together with code. On 10 past PRs of that kind, the second review found serious faults in 4, and the live reviews had found 1 of those (mixed-text-pass-2026-12-31).

Why plain pages get so little: before, all three reviewers looked for everything there. Claude's reviews cost $3 each and found 2 important faults in 20. Each of the two leaks of private data was missed or underrated by one reviewer, so all three went on looking for those (prose-reviews-2026-12-30). codex goes on with the text, because 61% of the comments on it were fixed (docs-export-rule-2026-12-26).

## Where the words come from

- **The prompts** are the files \*\_\_prompt.md beside the review tool. codex and agy get the same ones, except for three in pull\_request\_review/: their own check\_role prompt, a short brief for agy in place of the opening prompt, and codex's pull\_request\_review\_short\_repeat\_\_prompt (Drive only).
- **Shared prompts:** agent\_text and text\_beside\_code have the same rules and the same check prompt, and private\_data has that check prompt too. So a change for one changes the others.
- **The {slots} in the prompts** hold what differs between projects. They are filled from review\_brief\_parts\_\_messages.md, or, section by section, from the file that review\_brief\_parts in the project's project\_settings.json names: for `NN`, NN\_review\_brief\_parts\_\_messages.md, which also has the words for the short way and its batches. So what a reviewer is told may stand in any of the three. These words aren't among the rules, because the first pass gets no rules, and codex and agy look for nothing new in their second.
- **The rules,** for the second pass only, are the files that review\_rules in project\_settings.json names. In a trial of one week, from 2026-12-28 to 2027-01-04 (nn-leader's yes of 2026-12-28; task review-context-pack-split), Claude's second pass on a PR with an even number gets only two: [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) and tool\_rules\_4\_to\_6\_\_prompt.md (SMALL\_PACK\_FILES in review\_job\_\_common). The code has no end date, so code\_review\_system\_manager takes the trial out on 2027-01-04, and every second pass gets all the rules again, unless nn-leader has agreed to more. A change to any of these files changes reviews, so don't write in the runbook, which is one of them, how well a reviewer does.
- **Each prompt file has a master,** the Google Doc with the same title. Change both alike. If only the file changed, the docs export to Git asks which text is right. If the master changed, alone or differently, the export rewrites the file, once a cold read has covered the master's text. If the master goes back to an earlier text of the file, the export takes that for a change made only in Git, and rewrites the file only with --master\_is\_right.

## Rules

| **Rule** | **What it says** | **Why, with the case** | **What the code does** | **Example** |
| --- | --- | --- | --- | --- |
| real\_case | A finding about a failure quotes the real case that triggers it: an input, a file or a command that exists. Where the review looks at agent texts, it quotes the words that mislead. A finding about a broken rule quotes the rule. Otherwise it isn't posted, not even as minor, and not even if data could be lost or a secret leak. Private data in the PR itself needs no quote | Forbidding speculation in the prompt didn't stop it: `NN` PR 769 was asked for changes round after round over made-up password cases | drop\_findings\_without\_evidence looks for the quote in the named file of the head, in the description and in the rules, for the kinds failure and broken\_rule. The kinds missing\_test, over\_engineering, committed\_private\_data and git\_doc need none. A missing test of an error path is of the kind failure, so it needs a quote. An answer with any other kind is unusable, and the review has failed | Dropped: "if a `user` ever pastes a password". Kept: a finding that quotes the timer which gives the faulty code its input |
| verdict\_from\_findings | A review requests changes only if a blocking or important finding is left, whatever the reviewer said | Otherwise a reviewer whose findings were all dropped would still request changes. The test manager found that in codex's and agy's tools before `NN` PR 814 was merged | The same function sets the verdict | Only minor findings: approve |
| message\_text\_is\_minor | That no test checks a part of a message on which its reader must act is always minor. A missing test of other wording isn't reported, because [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) asks for none | Such findings alone asked for changes on 6 of 14 replayed commits of `NN` PRs 763 and 769 | No code checks this, only the prompt says it | "The test doesn't assert the second line of the error": minor |
| only\_tests\_worth\_writing | A reviewer asks for a missing test only if [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) does, also where another page asks for more. It still reports a defect in the code, whether or not a test for it is wanted | Of 124 missing-test findings that authors fixed from 2026-12-11 to 12-27, 63 were about tests that these rules leave out. In 33 of the 455 rounds in that time, nothing else was wrong | No code checks this, only the prompt says it. Every second pass gets the page | Not reported: no test that a refusal exits 2 and not 1. Important, in Claude's review: no test that a new folder of the `merge gate` is protected |
| git\_doc\_named | A PR that changes how `NN` uses Git or GitHub, so that a passage in one of eight docs no longer holds in every case, names that doc in its description, in the line "Pages: ..." or an older line about Git & GitHub docs. The docs: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md), [merge\_\_HLD](../../merge/docs/merge__HLD.md), [code\_review\_\_HLD](./code_review__HLD.md), [pull\_request\_needed\_reviews\_\_HLD](./pull_request_needed_reviews__HLD.md), this page, [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md), [github\_accounts\_and\_tokens\_\_runbook](../../../identity_and_security/docs/github_accounts_and_tokens__runbook.md) and [identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md). Named means that the description says that the author corrects the doc or already has: one that it names only to say that it needs no change doesn't count. A doc that isn't named is a blocking finding. A named one that still has the old text is none, because the author corrects it just before the merge. Nor is an out-of-date doc reported if the PR updates the merge skill or the git-and-github skill | Agents work from these docs, so an outdated one misleads them. The two skills are such texts themselves: codex blocked `NN` PR 1009 twice over a waiting time that the docs leave to the skill | The prompt says it. Code only looks for the line: without it, task\_to\_pull\_request opens no PR except a draft, and run\_reviews starts no first review. Whether it names the right docs is for the reviewers | Blocking: a new step in the merge tool, and no doc named. Not reported: a shorter waiting time in the git-and-github skill |

## What a change must pass

- **Read first** README.md in \~/.local/state/nn-agents/code-review on ned-box: what was tested and dropped, the scripts, and the traps.
- **Who must agree before the merge:** nn-leader, if reviews would check less. The `user`, if secrets or private data would be treated more loosely, or agents could do without the `user`'s yes what needed it before. In both cases the PR's description quotes the words of agreement and names their source. Every other change merges like any PR.
- **Test a change of model, effort or account, or of a prompt or its slots that changes what is found or reported,** on past PRs with known bugs that nobody used to write or choose the change. It must find at least as many of them as the reviewer did before. If the test can't settle that, nn-leader may agree to a trial with an end date, a quick way back and a comparison of both versions. The change stays only if that comparison meets the same bar.
- **A difference that two identical reviews also show is no result.** Two such reviews each find many faults that the other misses, so 15 faults against 10 is hardly more than chance. [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md), section 2, rule 8, says how to tell (computed in chance-2027-01-01). Use more PRs, or call the result open.
- **A better result on the PRs that a prompt was chosen on proves nothing.** Two wordings of the second pass did better there, and no better on unseen PRs (check-pass-2026-12-30).
- **The same model can review much less deeply on another account.** That was seen with Sonnet 5.5. Opus 5.6 did well on the weakest account (2026-12-22).
- **When a new version of a model comes out,** compare the first-pass prompts again before you switch. compare.sh in default-pass-wording-2026-12-30 does that in about 15 minutes, on PRs that everybody has seen, so confirm a winner on unseen ones.

In Claude's log ([code\_review\_\_HLD](./code_review__HLD.md), section 4), the field named rejected says why its second pass turned down each suspicion about code. Start there when you tune that pass.

The tools for such tests, none of which posts anything:

| **Tool** | **What it tests** |
| --- | --- |
| sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review\_replay NUMBER --head SHA --effort high | The Claude reviewer with main's code and the gate's own sign-in. It differs from a live review: always the full rules, no text\_beside\_code, and today's description, which may name later fixes. Without --effort, it runs at claude's own default, not at ours |
| pull\_request\_review\_replay | Other prompts or rules for the Claude reviewer, before they are merged. --text\_beside\_code tests its second review. It leaves out the words for the short way |
| second.sh in real-case-2026-12-27 (RESULT.md there says how) | codex and agy. It must first be adapted: it still passes nn\_dir, which review\_pull\_request no longer takes |

Study other companies' published review prompts, but never copy their text into `NN`'s repo, which is public. A collection is in builtin-review-catalog-2026-12-13 (CATALOG.md). What the installed version sends can differ, as with Claude Code's /code-review, so run the tool once on a throwaway repo and take the prompt from its transcript.

## Decisions on the passes

- **Two passes, also in repeat reviews,** except codex's short ones. On 31 PRs that no earlier test had used, Claude's two posted 15 of 32 serious faults. One pass posted 10 and cost half as much. Of the 17 that codex and agy hadn't named, it was 8 against 3 (one-pass-2026-12-31).
- **One first pass, not three alike.** On 10 PRs, two runs each, three at once reported 10 of 60 findings that had first come up in later rounds, for $5.57 a review, and one alone 9 for $2.42 (three-first-passes-2026-12-25).
- **No pass with a `general_prompt` beside the first one for code.** On 28 PRs it named 6 serious faults beside the 34 of our `specific_prompt`, but the second pass posted only 1 of the 6 as serious, for $1.16 more a review (free-look-beside-2026-12-30).
- **No other angle either.** What helps is a second look, not another prompt. On three large PRs with 113 known faults, our prompt named 21 and 19 in two runs, and 27 in both together. The best of ten other angles named 18 and 13 in two runs. Each of these together with one run of ours named 28 and 27. Asking the first pass for everything it suspects named more, but after the second pass no more were posted (default-pass-wording-2026-12-30).
- **Our own first-pass prompt, not the makers'.** On the same three PRs, ours named 63 faults on Astra and 46 on Sol, and OpenAI's 35 and 24. Google's named 11 on Neon. Claude Code's /code-review named 29, with twice as many findings as our Claude pass. The list of faults favors OpenAI's models, because codex alone had named 74 of the 113, but no prompt over another on the same model (default-pass-wording-2026-12-30).
- **Not Claude Code's /code-review as first pass.** On six commits it brought 6 real serious faults to our 4, for $4.29 a review instead of $2.88, and codex had found both extra ones. Nor five extra questions in our first pass: the finished review had the same faults (2026-12-28). Our second pass dropped most of the gain in both, so test them again if that pass changes.
- **Nor /code-review in place of our whole review.** With our rules it posted 20 of 32 serious faults to our 15, but codex or agy had found the 5 extra ones too, and it asked for changes in 19 of 31 reviews to our 13 (one-pass-2026-12-31). 20 against 15 is within chance, so which of them finds more is open. Try it again after a new model.
- **No shallow pass that marks places for a deep one, and no repeated wide and deep passes.** Seven other prompts, these included, weren't clearly better than today's: the best found 15 of 66 known serious bugs, today's 13 (2026-12-30).
- **No new wording of the second pass without a new reason.** It loses many real faults: of 40 serious ones that the two first passes had named, it posted 13 as serious and 11 as minor, and dropped 16, mostly because it found no case of them in the repository. A wording that keeps a finding unless it is shown to be wrong posted 24 of the 40, but on 28 unseen PRs 9 of 20, the same as today's, with twice the needless serious findings (check-pass-2026-12-30).
- **No second look at minor and dropped findings, and no arbitrator who decides before the merge what must be mended.** The second look brought back 5 of 27 lost faults. The arbitrator, who sees neither the ratings nor the author's answers, said "mend now" for only 4 of 15 bugs that later came up in real use, though for none of 38 harmless findings. A fresh agent in the role of the subsystem's manager did no better: 3 of the 15 and none of the 38 (check-pass-2026-12-30). `#aspirational`: when a file's code is made simpler, the arbitrator sorts the findings on it that were never mended, because it calls 13 of the 15 worth mending now or later, and only 21 of the 38.
- **Better prompts can't bring everything.** Of 60 faults that got past the reviews, 26 stood in the repo unnoticed, 15 depended on how an outside program behaves, and 14 had been named but called minor or declined (2026-12-29).

## Decisions on what is reported

- **Minor findings never block.** Otherwise every small remark would cost a round.
- **In code, a reviewer doesn't rate a fault by how often it happens,** with one exception: a rare failure that an agent sees at once and easily fixes is minor at most. Told to rate by frequency, codex gave 33 blocking findings instead of 63, and two judges found that 12 of 22 problems that no longer blocked should have (codex-severity-2026-12-23; its problems.json can test other changes to the second pass). "Sees at once" is needed: without it, Claude called an outdated handoff note that agents took for current minor in 4 of 4 runs, with it in none (rare-failure-minor-2026-12-30). With agent texts it does weigh how often a mistake will happen and what each one costs. real\_case is something else: it asks for a quoted case, not for a frequency.
- **No failing test as proof of a finding.** One could be made for 13 of 15 real findings, and also for 14 of 15 speculative ones (2026-12-28).
- **Some kinds of findings are rarely real,** and the demand for a real case and the guard rule (slot guard\_rule) hold them back. On seven PRs, the stricter of two judges called none of 8 races real, none of 19 guards against what agents are trained never to do, and none of 5 on extra access for our own agents only. But of 16 on access that untrusted input can reach, 6 were real, all serious (UNWANTED-KINDS.md in builtin-review-ab-2026-12-13).
- **Judge a rule for reviewers by how many of its findings are turned down,** not by how seldom it is cited: authors may simply follow it.
- **codex doesn't look for private data alone on plain pages.** That was tried and dropped, because of the 61% above.
- **No trying out of every agent text on fresh agents.** It found one more fault that had really misled agents, but at $1.40 a PR. So it is only for a text that has already misled somebody ([prose\_review\_\_AA](../../../pinfo/prose_review/prose_review__AA.md)). A check by code whether paths and modules exist found next to nothing in 425 changes (prose-reviews-2026-12-30).
