Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How to test a prompt with an `agent_eval`: the steps

- When to read this: you want to check that a prompt, a skill or an agent instruction makes its model do the right thing.
- Who does it: prose\_review\_system\_manager writes the cases for prompts, skills and agent instructions, and whoever owns a meta-tool's contract tests writes those for the meta-tool. Anyone else proposes cases to them. For a skill, ask test\_systems\_manager first whether its cases can be run: so far only those of merge and cold-read can, with the programs in experiments/skill\_evals. If a text really misled an agent and you have mended it, [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md), "Try Out a Mended Text", has a shorter way for any text, skills included, and you needn't ask first.
- Done when: every case has passed on the prompt as it will be merged, or you have decided to merge although a case still fails or has twice ended without a verdict (step 4 says when you may), or step 1 says that nothing can test the prompt yet.

## Steps

1. Check that agent\_eval\_run can test it: the prompt runs as one mini-agent job without tools, on a Claude model. If so, go on with step 2. If not, and it is the merge or cold-read skill, leave out steps 2 to 5: [test\_systems\_\_AA](../test_systems__AA.md), section "What You Do", says how to run their cases. If it is neither, stop here: nothing can test it yet, and it can be merged without an `agent_eval`.
2. Write NAME\_\_agent\_eval.json beside the prompt, where NAME is the name of the prompt's file without \_\_prompt.md or its other ending. Copy the form of cold\_read\_sentence\_restater\_\_agent\_eval.json, in src/nn/pinfo/prose\_review/cold\_read/. test\_systems\_\_contract (Drive only), section 6, explains each field.
3. For each case, give the input and what a right answer is. If the values of some fields decide whether an answer is right, name them, and code judges it. Otherwise write a rule in words, and a second model judges. A case has one or the other: if both a value and the words matter, put the value into the rule. If starting the agent costs more than what it then does, let one run check several things that don't influence each other, and report each one apart, so that a failure still says what broke. agent\_eval\_run counts a run as right only if all of it is right, so to count each thing apart, give each its own case or check it by a program of your own, as named\_agent\_lifecycle\_end\_to\_end\_test does with its steps.
4. From your worktree's top directory, run uv run python -m nn.test\_systems.agent\_eval\_run CASES\_FILE --dry-run, which checks the file and costs nothing. When it gives planned, run it without --dry-run. A case passes if at least 4 of its 5 runs are right. For a prompt whose wrong answer does harm ([tests\_worth\_writing\_rules](./tests_worth_writing_rules.md) says what counts as harm), use --runs 20, and a case passes only with at most one wrong run and at most one without a verdict: count them yourself, because the command already passes a case with 16 right runs of 20. More than one wrong run is a failed case, also if other runs got no verdict. If a case fails, correct the prompt, or, if the case's right answer is wrong, the case instead. Never change a case just to make it pass. Then run all cases again. Each time you change the prompt, run all cases again before you merge. A case that still fails doesn't block the merge, also with --runs 20: read its wrong answers, fix what your change broke, and decide yourself whether the prompt is good enough to merge. If a case ends as step\_malfunctioned, or with --runs 20 more than one of its runs got no verdict, it isn't tested yet, unless it has more than one wrong run with --runs 20: then it failed, as said above. Read the reasons first: if the judge calls the rule unclear, correct the case with whoever wrote it. Otherwise fix what they name if you can. Either way, run it again. Only if it ends so a second time, tell test\_systems\_manager, and then decide yourself whether to merge the prompt.
5. To see whether one rule of the prompt matters, give the case a rule\_out, which names the file and the text of that rule, and run it with --rule\_out. The model then gets the prompt without the rule. Only the cases with a rule\_out run. If far more answers are wrong than with the rule, the rule matters: keep it. If about as many are right, the case says nothing about the rule: write a harder case, or take the rule out of the prompt if you can't think of a case that needs it. If you take it out, delete each rule\_out that names it too, or the command gives error for the whole file, and run all cases again.

## Gotchas

None recorded yet.
