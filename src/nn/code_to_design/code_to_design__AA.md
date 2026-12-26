Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/code\_to\_design/code\_to\_design\_\_AA.md · Owner: code\_to\_design\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T04:37Z · #last\_fast\_review: 2026-12-26T04:37Z · #last\_full\_review: 2026-12-26T04:37Z

---

Reads an existing project, ours or someone else's, and writes a design for it. The project is then rewritten from that design, through [design\_to\_main](../design_to_main/design_to_main__AA.md). Nothing is built yet: this page says what we plan to build.

## What It Produces

The output is a set of docs about the project, organized and written by the rules of `NN_PIA`. They must be complete enough that agents who see only the design, and never the old code, can build the project again. They must also be much shorter than the code: a design that copies the code into prose is a failure. The design says:

- What the project does, including every public interface.
- What it is made of, and how the parts work together.
- Why it is built that way. The code can't say this, so it comes from the project's records and, when they can be asked, its people.
- What the rewrite should change, such as a bug or a weak design, with what the code does now and the reason to change it. The rewrite keeps all other behavior, so the design must describe any behavior that someone could depend on.

To test how well `code_to_design` works, we will run the closed loop in [PIA\_\_HLD](../PIA/docs/PIA__HLD.md): fresh agents rebuild a project from its design alone, and the result is scored, partly by the project's own tests. So in the loop, the agents that write the design don't see those tests. Every agent that reads the project for them, or checks their design against it, works from a copy with the tests taken out: the test files, and any tests inside other files. That copy is committed once, and their reports point to lines in that commit. The search of the project's records skips changes to tests, and drops any passage that quotes a test or says what one expects. Also in the loop, the rebuild makes none of the changes that the design proposes. The project's tests expect the old behavior, so a rebuild that made the changes would lose points for following the design.

`#deferred` until we have run that loop once by hand: which doc subtypes the design uses, how long it may be, where it is kept, who approves the changes it proposes, and when it is good enough to rewrite from.

To produce the design, we need to build:

- A list of the project's parts, made first, that puts every file the project needs to build or run in a part, including its configuration and data formats. Each part is marked when it has been read, so that no part is skipped.
- A `mini_agent` that reads one part at a time and says what it does and which other parts it uses. Its report points to the lines that show it, in one fixed commit, the same one for the whole project, so that the reports agree and the line numbers stay right. If the project has no commits, we first commit a copy of it to a private repo of our own. The reports are for the agents that write and check the design, not for the agents that rebuild the project.
- A search for intent in the project's records: its commit history, its issues and pull requests with their discussions, its docs, and the comments in its code. If the project's original design still exists, compare it with the code. Each difference may be a mistake in the code, a design that was never updated, or a decision nobody wrote down.
- A step that writes the design from those reports and the results of that search.
- A label on every statement in the design that says where it comes from: seen in the code, worked out from the code, found in the project's records, told to us by a person, guessed, unknown, or proposed by us as a change. A statement with several sources gets a label for each. A comment in the code counts as a record, because it can be wrong about what the code does. When the records don't give a reason, code\_to\_design\_manager asks the project's people if we can reach them. If they are outside NN, the user must approve the message first. Until someone answers, the reason is labeled a guess, or unknown if nothing supports a guess, and the work goes on.
- A note in the design wherever its sources disagree, saying what each one says. For each one, the agent that writes the design decides whether the code is probably wrong. If it is, the agent proposes a change. The rewrite does what the code does, unless the design lists that behavior as something to change.
- A glossary for the project, so that each word in its design has one meaning.
- The judges that [PIA\_\_HLD](../PIA/docs/PIA__HLD.md) describes, each checking the design for one kind of problem. One of them goes from the design to the code: it checks every statement labeled as seen in the code or worked out from it. Another goes from the code to the design, to catch what the design leaves out: it reads each part's code, not the report on it, lists the behavior that someone could depend on, and checks that the design describes it. code\_to\_design\_manager fixes what any judge finds, or declines it with a reason.
