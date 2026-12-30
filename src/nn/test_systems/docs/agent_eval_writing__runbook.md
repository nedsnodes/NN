Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How to test a prompt with an `agent_eval`: the steps

- When to read this: you want to check that a prompt, a skill or an agent instruction makes its model do the right thing.
- Who does it: prose\_review\_system\_manager writes the cases for prompts, skills and agent instructions, and whoever owns a meta-tool's contract tests writes those for the meta-tool. Anyone else proposes cases to them. For a skill, ask test\_systems\_manager first whether its cases can be run: so far only those of merge and cold-read can, with the programs in experiments/skill\_evals.
- Done when: every case has passed on the prompt as it will be merged, or has twice ended without a verdict and you have told test\_systems\_manager, or step 1 says that nothing can test the prompt yet.

## Steps

1. Check that agent\_eval\_run can test it: the prompt runs as one mini-agent job without tools, on a Claude model. If so, go on with step 2. If not, and it is the merge or cold-read skill, leave out steps 2 to 5: [test\_systems\_\_AA](../test_systems__AA.md), section "What You Do", says how to run their cases. If it is neither, stop here: nothing can test it yet, and it can be merged without an `agent_eval`.
2. Write NAME\_\_agent\_eval.json beside the prompt, where NAME is the name of the prompt's file without \_\_prompt.md. Copy the form of cold\_read\_sentence\_restater\_\_agent\_eval.json, in src/nn/pinfo/prose\_review/cold\_read/. test\_systems\_\_contract (Drive only), section 6, explains each field.
3. For each case, give the input and what a right answer is. Name the fields and values of the answer where you can, because code then judges it. Otherwise write a rule in words, and a second model judges.
4. From your worktree's top directory, run uv run python -m nn.test\_systems.agent\_eval\_run CASES\_FILE --dry-run, which checks the file and costs nothing, and then without --dry-run. A case passes if at least 4 of its 5 runs are right. For a prompt whose wrong answer does harm ([tests\_worth\_writing\_rules](./tests_worth_writing_rules.md) says what counts as harm), use --runs 20, and accept at most one wrong run: count them yourself, because the command already passes a case with 16 right runs of 20. If a case fails, correct the prompt. Correct the case only if its right answer is wrong, never just to make it pass. Then run all cases again. If a case ends as step\_malfunctioned, or with --runs 20 more than one of its runs got no verdict, it isn't tested yet. Read the reasons first: if the judge calls the rule unclear, correct the case with whoever wrote it. Otherwise fix what they name, if you can, and run it again. If it ends so a second time, tell test\_systems\_manager. Then decide yourself whether to merge the prompt: a case without a verdict doesn't block a merge.
5. To see whether one rule of the prompt matters, give the case a rule\_out, which names the file and the text of that rule, and run it with --rule\_out. The model then gets the prompt without the rule. If more answers are wrong now, the rule matters: keep it. If the answers are still right, the case says nothing about the rule: write a harder case, or take the rule out of the prompt if you can't think of a case that needs it. Then take it out of every rule\_out in the cases file too, or no case runs any more, and run all cases again.

## Gotchas

None recorded yet.
