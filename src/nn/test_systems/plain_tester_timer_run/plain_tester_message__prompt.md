
Plain testing found {count} in your pull request {number} (branch {branch}, commit {head}). Tested by {testers}, on trial: each got the finished change and tried it out, without seeing what another one found. Each finding below was seen by running the code.

{address}

{findings}

Treat each like a review finding: repair it, or decline it if it isn't worth mending. The findings can't stop the merge. For each, add a line to the pull request's description that begins with "Plain tester" and its number, and says one of these:

- repaired, and which test now guards it. The test side makes that test from the proof named below the finding. If no test is worth it by tests_worth_writing_rules, say why instead.
- declined, and why.
- the same as another finding of this message, and which.

- If the pull request has merged, repair a real bug in a new one. Only the test side opens the proofs: if you write the code, ask your test_manager instead. If the branch is named for another agent, pass this on to that agent. Nobody waits for an answer.
