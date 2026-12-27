Parent: [code\_to\_design\_\_AA](../code_to_design__AA.md) · Exports To: src/nn/code\_to\_design/docs/code\_to\_design\_\_HLD.md · Owner: code\_to\_design\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T21:18Z · #last\_fast\_review: 2026-12-27T21:18Z · #last\_full\_review: 2026-12-27T21:18Z

Read to use: [code\_to\_design\_\_AA](../code_to_design__AA.md)

Read to change: [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md) · doc\_writing\_\_HLD (Drive only)

---

# How code\_to\_design writes a design from code: the design

For whoever builds, changes or tests `code_to_design`. If you only want a design of some code, [code\_to\_design\_\_AA](../code_to_design__AA.md) is enough. No tool exists yet: all of this page is planned. We have tried it once by hand, on one small program of `NN`, on 2026-12-27.

## The Job

`code_to_design` writes an up-to-date design from code that exists. A design is a set of docs about a project, organized and written by the rules of `pinfo_system`. It must be:

- **Complete:** agents who see only the design, and never the old code, can build the project again.
- **Much shorter than the code:** a design that copies the code into prose is a failure.

It has two uses: before a new feature is added to existing code, and before a rewrite of a whole project. Nothing starts it yet: an agent has to remember it.

## What the Design Says

- What the project does, including every public interface.
- What its parts are, and what each part promises the others.
- Why it is built that way. The code decides what the program does, but it can't say why. The reasons come from the project's old design, its other records and, when they can be asked, its people.
- Proposed changes, such as a fix for a bug or for a weak design. For each: what the code does now, what it should do instead, and why. All other behavior stays, so the design describes any behavior that someone outside the code could notice and depend on. Being complete about these counts more than being short.
- A glossary for the project, so that each word in the design has one meaning.

### Where Each Statement Comes From

Every statement in the design has a source label: seen in the code (one passage shows it), worked out from the code (it follows from several passages), found in the project's records, told to us by a person, guessed, unknown, or proposed by us as a change. A statement with several sources gets a label for each. A label of the first four kinds names its source: the lines, the record or the person. A comment in the code counts as a record, because it can be wrong about what the code does.

When the records don't give a reason, code\_to\_design\_manager asks the project's people, meaning those who wrote it or decided on it, if we can reach them. If they are outside `NN`, the user must approve the message first. Until someone answers, the reason is labeled guessed, or unknown if nothing supports a guess, and the work goes on.

### Whether Each Behavior Was Meant

Each behavior that the code has today also has an intent mark. The source label says how we know the behavior, and the intent mark says whether anyone decided it:

| **Intent mark** | **When** |
| --- | --- |
| meant | A record or a person says that it was decided, and none says the opposite |
| accident | A record or a person says that nobody decided it, and none says that it was decided |
| not known | Anything else |

code\_to\_design\_manager asks the project's people about a behavior marked not known only if it would be changed, by a proposed change or by the new feature. Until they answer, the behavior stays. An accident stays too, unless a change to it is approved, because someone may depend on it.

### Where the Sources Disagree

The design has a note at each such place, saying what each source says.

- **If the project has an old design,** the writer takes reasons from it, but what the program does from the code, because an old design is usually out of date. The comparison with the old design then settles each difference.
- **For any other disagreement,** the writer decides whether the code is probably wrong. If it is, the writer proposes a change.

The agents who build from the design do what the code does, except where the design proposes a change and that change has been approved.

## How a Design Is Made

1. **Map the project.** See "The Map" below.
2. **Only if the project is too big for one agent to read: report on each part.** A `mini_agent` reads one part at a time, with all the pieces that the map lists for it. It says what the part does, what it promises to its users and to other parts, and which other parts it uses, but not how it works inside. It passes on any reason that a comment in the code gives. Its report names the lines that show each statement.
3. **Search the project's records for intent: its old design, its other docs,** its commit history, its issues and pull requests with their discussions, and the comments in its code.
4. **Write the design.** The writer is a fresh agent. It gets the code, or the reports if the project is too big, and also the results of step 3 and the prose that the project gives to agents. Then, if there is an old design, another agent compares the two: see "Compare with the Old Design" below.
5. **Review the new design.** The prose\_reviewers that [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md) describes each check the design for one kind of problem. Two of them compare it with the project:
  - From the design to the code: it checks every statement labeled as seen in the code or worked out from it.
  - From the code to the design: it finds what the design leaves out. It reads all the pieces of each part, and not the report on them, lists the behavior that someone could depend on, and checks that the design describes it. It keeps a list of its own of the pieces that it has read, so that a piece that the writer skipped isn't skipped again.

code\_to\_design\_manager fixes what they find, or declines it with a reason.

Steps 1 to 5 all use one fixed commit, so that the reports agree and the line numbers stay right. If the project has no commits, we first commit a copy of it to a private repo of our own. The agents who build from the design don't get the reports.

## Compare with the Old Design

An old design drifts from its code, but it may hold what the new one lost, such as a reason. So nobody throws it away before this step.

An agent that wrote neither design gets both, and the code. Someone who wrote one of them would defend it. The agent lists the differences in meaning, and the places where one design is much easier to understand, but not other differences in wording or order. It gives each one a verdict:

- old\_better: the old design is better, such as a reason that the new one lost. Take it over.
- new\_better: the old design is out of date, or harder to understand. Keep the new one.
- neither\_good: each of the two is wrong or can be read in two ways. Write that place again.
- code\_wrong\_or\_unbuilt: the code has a bug, or the thing isn't built yet. The design says which. A fix for a bug becomes a proposed change, an unbuilt thing is listed as not built, and either is a task for the design's owner.
- cannot\_tell: nobody can see what was meant. Ask the design's owner, who asks the user if needed. The owner is the one that the old design names, or else code\_to\_design\_manager.

There is one round: the writer of the new design corrects it by the verdicts. After that, the design's owner decides whatever is still open. More rounds would make the process too heavy.

The verdicts also score the writing. If old\_better keeps coming for the same kind of thing, fix the prompt that writes designs from code, and not only this design.

The agent that then builds from the design may refuse it. It first checks whether the design is good enough to work from. If not, it tells the design's owner what is missing, and doesn't start until that is corrected.

## The Map

The map comes first, because a project's pieces are often not where you would look. A piece is a file, or a text inside a file: code, a setting, a timer or hook, a data format, a doc, or prose that the project gives to AI agents, such as a prompt, a skill, an error message or a --help text.

The map divides the project into parts, each small enough for one agent to read, and every piece belongs to one part. It has one row for each piece, but a doc has one row for each of its sections instead. A row says:

- where the piece is, what kind it is, and which part it belongs to
- how it was found
- for prose given to agents: which agents get it and when, and both places if it is written in one and exported to another
- whether the piece has been read for the design. The agent that reads it in step 2, 3 or 4 marks the row, and code\_to\_design\_manager checks before the review that no row is unmarked

code\_to\_design\_manager makes the map by hand until a project is too big for that. It follows folders, imports, settings and file names. Most files that contain the name of the project or of one of its parts only mention it, so it looks at each and leaves out those that do. The map includes every file that the project needs to build or run, and a list of what nobody could place. code\_to\_design\_manager reads this list before the design is written, and gives each item a part or leaves it out.

If the project is part of `NN`, tell directory\_structure\_manager about each piece that can't be found from the project's own folder by following imports, settings and names, so that it is moved, tagged or linked.

Nobody keeps the map up to date after the design is written.

## How We Test code\_to\_design

We test with the closed loop of [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md): fresh agents rebuild a project from its design alone, and the result is scored, partly by the project's own tests. A test run differs from normal use in three ways:

- **The design must not come from the tests.** Every agent that reads the project for the design, or checks the design against it, works from a commit with all tests taken out: the test files, and any tests inside other files. The search of the records skips changes to tests. Every source, such as a record, the project's prose or a person's answer, loses any passage that quotes a test or says what one expects.
- **code\_to\_design\_manager may have read the tests,** to choose the project. Then it writes no part of the design and fixes nothing in it: the agent that wrote the design gets the reviewers' findings, and fixes or declines them.
- **The rebuild makes none of the proposed changes.** The project's tests expect the old behavior, so a rebuild that made them would lose points for following the design.

The first run, by hand, on 2026-12-27, was on bare\_citation\_rewrite, a small and easy program. Three rebuilds from the same design passed 345, 350 and 350 of its 352 tests.

## Decisions

- **The writer sees the code, unless the project is too big for one agent to read.** Hiding it, so that the writer isn't led by accidents in the code, didn't help. In a trial on 2026-12-26, agents wrote four designs of the cold read's code (its results are on ned-box, in cold\_read\_writer\_trial\_2026-12-26 in code\_to\_design\_manager's state folder). The two designs from reports together called 8 accidents meant, and the two from the code together 6. The designs from reports also cost $1.59 each, the others $0.59.
- **Reasons come from the records,** because the code can't show them. The writer must keep them: in the first run of the closed loop, it had a reason in the records and left it out. So the agents that later changed the program got one of three changes wrong with the design, just as agents without the design did. That change was an option for citations without links, and the lost reason was that such a citation must name the repo if it is another one.
- Source labels and intent marks answer two questions: how do we know it, and did anyone decide it? A review picks the statements to check against the code by their labels. The marks keep an accident from being told as meant, which happened in all four designs of that trial. We haven't tested whether a design needs either of them: the rebuilds in the first run didn't use the marks.

## Not Decided Yet

- What starts `code_to_design` before a new feature.
- Who approves the changes that a design proposes. Until that is decided, nobody builds them.
- When a design is good enough to build from, whether it is reviewed again after the fixes, and what happens if the code changes in the meantime.
- Who checks the reasons and the other statements from records against their source.
- Which doc subtypes the design uses, how long it may be, and where it is kept.
- How a design written for one new feature differs from one for a rewrite.
- When a project is too big for one agent to read, or to map by hand, and the code and the `mini_agent` that would then make the map.
- Whether the design has a table of the project's rules. use\_and\_change\_pages\_\_HLD (Drive only) proposes that each rule has one name, used in the design, in the code and in the message that agents get, so that a test can compare the three. An old project has no such table, so `code_to_design` would write its first one. This waits for the user's decision on that page.
