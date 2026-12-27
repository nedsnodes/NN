Parent: [test\_systems\_\_AA](../test_systems__AA.md) · Exports To: src/nn/test\_systems/docs/agent\_eval\_writing\_\_runbook.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T16:01Z · #last\_fast\_review: 2026-12-27T12:02Z · #last\_full\_review: pending

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How to test a prompt with an `agent_eval`: the steps

- When to read this: you want to check that a prompt makes its model do the right thing.
- Who does it: prose\_review\_system\_manager writes the cases for prompts, skills and agent instructions, and whoever owns a meta-tool's contract tests writes those for the meta-tool. Anyone else proposes cases to them. For a skill, ask test\_systems\_manager first whether its cases can be run: so far only those of merge and cold-read can.
- Done when: every case has passed on the prompt as it will be merged.

## Steps

1. Check that agent\_eval\_run can test it: the prompt runs as one mini-agent job without tools, on a Claude model. For any other prompt, stop here: nothing can test it yet, and it can be merged without an `agent_eval`.
2. Write NAME\_\_agent\_eval.json beside the prompt. Copy the form of cold\_read\_fast\_clarify\_\_agent\_eval.json, in src/nn/pinfo/prose\_review/cold\_read/. test\_systems\_\_contract (Drive only), section 6, explains each field.
3. For each case, give the input and what a right answer is. Name the fields and values of the answer where you can, because code then judges it. Otherwise write a rule in words, and a second model judges.
4. From your worktree's top directory, run uv run python -m nn.test\_systems.agent\_eval\_run CASES\_FILE --dry-run, which checks the file and costs nothing, and then without --dry-run. A case passes if at least 4 of its 5 runs are right. For a prompt that must nearly always be right, use --runs 20, and accept at most one wrong run: count them yourself, because the command already passes a case with 16 right runs of 20. If a case fails, correct the prompt. Correct the case only if its right answer is wrong, never just to make it pass. Then run all cases again. If a case ends as no\_answer, too many of its runs got no verdict. Read the reasons first: if the judge calls the rule unclear, correct the case with its owner. Otherwise run it again.
5. To see whether one rule of the prompt matters, give the case a rule\_out, which names the file and the text of that rule, and run it with --rule\_out. The model then gets the prompt without the rule. If the answers are still right, the case says nothing about the rule: write a harder case, or take the rule out of the prompt if you can't think of a case that needs it. Then take it out of every rule\_out in the cases file too, or no case runs any more.

## Gotchas

None recorded yet.
