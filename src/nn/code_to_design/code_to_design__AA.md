Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/code\_to\_design/code\_to\_design\_\_AA.md · Owner: code\_to\_design\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T07:03Z · #last\_fast\_review: 2026-12-25T07:03Z · #last\_full\_review: pending

---

Reads an existing project, ours or someone else's, and writes a design for it. The project is then rewritten from that design, through [design\_to\_main](../design_to_main/design_to_main__AA.md). Nothing is built yet: this page says what we plan to build.

## What It Produces

The output is a set of docs about the project, organized and written by the rules of NN\_PIA. They must be complete enough that agents who see only the design, and never the old code, can build the project again. They must also be much shorter than the code: a design that copies the code into prose is a failure. The design says:

- What the project does, including every public interface.
- What it is made of, and how the parts work together.
- Why it is built that way. The code can't say this, so it comes from the project's records and, when they can be asked, its people.
- What the rewrite should change, such as a bug or a weak design, with the reason. The rewrite keeps all other behavior, so the design must describe any behavior that someone could depend on.

To test how well code\_to\_design works, we will run the closed loop in [PIA\_\_HLD](../PIA/docs/PIA__HLD.md): fresh agents rebuild a project from its design alone, and the result is scored, partly by the project's own tests. So in the loop, the agents that write the design don't see those tests.

#deferred until we have run that loop once by hand: which doc subtypes the design uses, how long it may be, where it is kept, who approves the changes it proposes, and when it is good enough to rewrite from.

To produce it, we need to build:

- A list of the project's parts, made first, that puts every file the project needs to build or run in a part, including its configuration and data formats. Each part is marked when it has been read, so that nothing is missed.
- A mini\_agent that reads one part at a time and says what it does and which other parts it uses. Its report points to the lines that show it, in one fixed commit, so that the line numbers stay right. The reports are for the agents that write and check the design, not for the agents that rebuild the project.
- A search for intent in the project's history, issues, comments and docs. If the project's original design still exists, compare it with the code. Each difference may be a mistake in the code, a design that was never updated, or a decision nobody wrote down.
- A step that writes the design from those reports and the results of that search.
- A label on every statement in the design: seen in the code, found in the project's records (its history, issues, comments and docs), told to us by a person, or guessed. When the records don't give a reason, we ask the project's people if we can. Until someone answers, the reason is labeled a guess and the work goes on.
- A note in the design wherever its sources disagree, saying what each one says. The rewrite does what the code does, unless the design lists that behavior as something to change.
- A glossary for the project, so that each word in its design has one meaning.
- The judges that PIA\_\_HLD describes, each checking the design for one kind of problem. One of them checks the design's statements against the code. code\_to\_design\_manager fixes what they find, or declines it with a reason.
