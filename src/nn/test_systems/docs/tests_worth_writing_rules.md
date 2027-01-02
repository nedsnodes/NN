Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

---

Which tests of `NN`'s code are worth writing: the rules

For whoever plans, writes or reviews tests. Tests are there to speed `NN` up, and too many slow it down: each one costs agents' time to write, to review and to correct when the code changes.

- A promise gets tests of its own only if breaking it would do harm, which means one of these: lose work; send a message with wrong content or to the wrong agent; let something wrong be merged or published; show private data or a secret to someone who may not see it, or let someone do what they may not; give an agent a wrong result that makes it do wrong work or leave needed work undone, not just work in a worse order or more slowly; or stop other agents.
- The other promises get no tests of their own. Instead, each command gets one test that calls it in the usual way and checks that the result is right.
- Don't test the wording of a message. A part that its reader must act on, such as the command to run or the merge at fault, is a result and not wording: the first rule says whether to test it.
- New code, also a new command or a new promise in a program that has tests, or a program that has no tests at all yet: write the tests of the first two rules, with as few test functions as show each harm. A change of only comments, or of only wording that isn't promised, needs no tests, also in a program that has none.
- An existing promise changes in code that has tests: change the tests that it has. If they can't cover the change and the promise falls under the first rule, add one new test function for it, and no more.
- A bug is fixed in code that has tests: if the broken promise falls under the first rule, one test shows the bug. Otherwise nobody writes a test.
- Faults planted in the code on purpose show that no test notices when a promise of the first rule breaks: one test or one more case shows it.
- Code that has tests, in any other case: nobody writes a test.
- The test plan doesn't list the promises that get no tests of their own one by one: it says in one line for each kind why they get none.
- Nobody deletes a test because it seems needless. A test goes only with the promise or the code that it checks: leaving out a tenth of the tests at random let through 2 to 6% of the bugs that they catch (2026-12-30).
- A reviewer asks only for tests that these rules ask for. The author declines any other, and names this page. If the two disagree on whether something does harm, the merge skill says who decides, as for any declined finding.

Where another page asks for more tests than this one, this page holds.

A promise is what a subsystem's contract says. Where there is no contract, it is what a command's --help says, or a shared function's docstring.
