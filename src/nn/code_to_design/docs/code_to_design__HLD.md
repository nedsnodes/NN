Owner: code_to_design_manager

Parent: [code\_to\_design\_\_AA](../code_to_design__AA.md)

To use or change code\_to\_design, read: [code\_to\_design\_\_AA](../code_to_design__AA.md)

To change how code\_to\_design itself works (its rules, code or tests), also read: [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md) · doc\_writing\_\_HLD (Drive only)

---

# How code\_to\_design writes a design from code: the design

For whoever builds, changes or tests `code_to_design`. If you only want a design of some code, [code\_to\_design\_\_AA](../code_to_design__AA.md) is enough. One tool exists: design\_code\_differences\_find, which compares an `NN` program with its contract and has a section of its own below. No tool writes a design yet. The way to write one is only planned, and tried by hand. The section on tests has the result for a small program of `NN`.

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
- A glossary for the project, so that each term in the design has one meaning.

### Where Each Statement Comes From

Every statement in the design has a source label: seen in the code (one passage shows it), worked out from the code (it follows from several passages), found in the project's records, told to us by a person, guessed, unknown, or proposed by us as a change. A statement with several sources gets a label for each. A label of the first four kinds names its source: the lines, the record or the person. A comment in the code counts as a record, because it can be wrong about what the code does.

When the records don't give a reason, code\_to\_design\_manager asks the project's people, meaning those who wrote it or decided on it, if we can reach them. If they are outside `NN`, the user must approve the message first. Until someone answers, the reason is labeled guessed, or unknown if nothing supports a guess, and the work goes on.

### Whether Each Behavior Was Meant

Each behavior of today's code that the design describes also has an intent mark. The source label says how we know the behavior, and the intent mark says whether anyone decided it:

| **Intent mark** | **When** |
| --- | --- |
| meant | A record or a person says that it was decided, and none says the opposite |
| accident | A record or a person says that nobody decided it, and none says that it was decided |
| not known | Anything else |

code\_to\_design\_manager asks the project's people about a behavior marked not known only if it would be changed, by a proposed change or by the new feature. Such a behavior stays unless a change to it is approved, and so does an accident, because someone may depend on it.

### Where the Sources Disagree

The design has a note at each such place, saying what each source says.

- **If the project has an old design,** the writer takes from it the reasons for what the code still does, but what the program does from the code, because an old design is usually out of date. The comparison with the old design then gives each difference a verdict.
- For any other disagreement about what the program does, the writer decides whether the code is probably wrong. If it is, the writer proposes a change.

The agents who build from the design do what the code does, except where the design proposes a change and that change has been approved.

## How a Design Is Made

1. **Map the project.** See "The Map" below.
2. **Only if the project is too big for one agent to read: report on each part.** A fresh `mini_agent` reads each part, with all the pieces that the map lists for it. It says what the part does, what it promises to its users and to other parts, and which other parts it uses, but not how it works inside, except where that decides something that a `user` could notice. It passes on any reason that a comment in the code gives. Its report names the lines that show each statement.
3. **Search the project's records for intent: its old design, its other docs,** its commit history, its issues and pull requests with their discussions, and the comments in its code.
4. **Write the design.** The writer is a fresh agent. It gets the map and the code, or the map and the reports if the project is too big, and also the results of step 3, any answers from the project's people, and the prose that the project gives to agents. Then, if there is an old design, another agent compares the two: see "Compare with the Old Design" below.
5. **Review the new design.** The prose\_reviewers that [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md) describes each check the design for one kind of problem. Two of them compare it with the project:
  - From the design to the code: it checks every statement labeled as seen in the code or worked out from it.
  - From the code to the design: it finds what the design leaves out. It reads all the pieces of each part, and not the report on them, lists the behavior that someone could depend on, and checks that the design describes it. It keeps a list of its own of the pieces that it has read, so that a piece that the writer skipped isn't skipped again.

If agents will build from the design alone, code\_to\_design\_manager also runs three checks for missing rules, by hand: `NN` has no code for them yet. Someone who builds without the code has to guess whatever the design states only in part, so each check counts such a rule as missing too:

- Three separate calls to a model each compare the code with the design, and list where they disagree.
- Two separate calls go through the code function by function. For each thing that a `user` could notice, such as a limit, what happens exactly at the limit or with too few inputs, or the order of steps, they look up what the design says.
- A small script, written for the project, lists the numbers and the exported names in the code that appear nowhere in the design. Most of them don't matter, so code\_to\_design\_manager reads the list.

code\_to\_design\_manager fixes what the reviewers and checks find, or declines it with a reason, and then runs the three checks, if it used them, once more. It handles those findings too, and stops.

Steps 1 to 5 all read the code at one fixed commit, so that the reports agree and the line numbers stay right. If the project has no commits, we first commit a copy of it to a private repo of our own. The agents who build from the design don't get the reports.

## Compare with the Old Design

An old design drifts from its code, but it may hold what the new one lost, such as a reason. So nobody throws it away before this step.

An agent that wrote neither design gets both, and the code. Someone who wrote one of them would defend it. The agent lists the differences in meaning, and the places where one design is much easier to understand, but not other differences in wording or order. It gives each one a verdict:

- old\_better: the old design is better, such as a reason that the new one lost. Take it over.
- new\_better: the old design is out of date, or harder to understand. Keep the new one.
- neither\_good: each of the two is wrong or can be read in two ways. Write that place again.
- code\_wrong\_or\_unbuilt: the code has a bug, or the thing isn't built yet. The design says which. A fix for a bug becomes a proposed change, an unbuilt thing is listed as not built, and either is a task for the design's owner.
- cannot\_tell: nobody can see what was meant. Ask the design's owner, who asks the user if needed. The owner is the one that the old design names, or else code\_to\_design\_manager.

A verdict that rests on a guess must not correct the design. So when the two designs, or a design and the code, say different things about what the program does or why, the agent gives old\_better, new\_better or code\_wrong\_or\_unbuilt only if a record or a person shows which is right, or if one of them would give a result that nobody can want, such as lost data. It isn't enough that one side says something explicitly, or that a comment says the same as the code beside it, because both can be out of date. If nothing shows it, the verdict is cannot\_tell. A verdict about which design is easier to understand needs no such proof. We tested a comparing agent, without this rule, on five programs and their designs with 50 planted mistakes, three times each. Over the three runs together, it found 94% of the mistakes. In 69 of its finds, the texts didn't show whether the code or the design was wrong. It said so in only 11 of them, guessed in the others and was wrong in 13. So trust its list of differences more than its verdicts.

There is one round: the writer of the new design corrects it by the verdicts. After that, the design's owner decides whatever is still open. More rounds would make the process too heavy.

The verdicts also score the writing. If old\_better keeps coming for the same kind of thing, fix the prompt that writes designs from code, and not only this design.

The agent that then builds from the design may refuse it. It first checks whether the design is good enough to work from. If not, it tells the design's owner what is missing, and doesn't start until that is corrected.

## design\_code\_differences\_find: Compare a Program with Its Contract

This tool is built. It is for programs of `NN` that have a contract, and it doesn't write a design. [code\_to\_design\_\_AA](../code_to_design__AA.md) says how to use it, and code\_to\_design\_\_contract (Drive only) what it promises. Why it works as it does:

- It never says which side is right, because the comparing agent guesses when it can't know (see "Compare with the Old Design"). The program's manager decides.
- One call gets the code and the contract together and makes one list. Two calls, which first described the code and then compared the descriptions, cost twice as much and found no more.
- The model must give a case in which each difference matters. That keeps out mere details.
- Code checks that each quote stands in the texts, drops a finding whose quote doesn't, and adds the place.
- The model is Opus 5.6. In our test, Sonnet 5.6 found as much for about a quarter less money, but gave seven times as many false or trivial reports on programs without planted mistakes.
- One run doesn't find everything: a second round on 33 programs found 20 differences that the first round had missed.
- How fast code and contracts drift apart, measured once: within 31 hours, in which main got 164 commits, 74 of 80 programs changed in their code or contract. We compared 62 of these again, for $16. 5 had a difference that arose within these 31 hours and that nobody was already working on, and 3 more had one whose code change was already planned. Another 14 differences were older and had been missed before, so they don't count here. The 5 programs had 6 such differences. For 3 of these 6 differences, the case had really come up, with no known harm, and in all 3 the contract was corrected, not the code. The 12 that we left out include some that had changed most. No timer runs the tool so far.

## The Map

The map comes first, because a project's pieces are often not where you would look. A piece is a file, or a text inside a file: code, a setting, a timer or hook, a data format, a doc, or prose that the project gives to AI agents, such as a prompt, a skill, an error message or a --help text.

The map divides the project into parts, each small enough for one agent to read, and every piece belongs to one part. It has one row for each piece, but a doc has one row for each of its sections instead. A row says:

- where the piece is, what kind it is, and which part it belongs to
- how it was found
- for prose given to agents: which agents get it and when, and both places if it is written in one and exported to another
- whether the piece has been read for the design. The agent that reads it in step 2, 3 or 4 marks the row, and code\_to\_design\_manager checks before the review that no row is unmarked

code\_to\_design\_manager makes the map by hand until a project is too big for that. It follows folders, imports, settings and file names. Most files that contain the name of the project or of one of its parts only mention it, so it looks at each and leaves out those that only mention it. The map includes every file that the project needs to build or run, and a list of what nobody could place. code\_to\_design\_manager reads this list before the design is written, and gives each item a part, or leaves it out if the project doesn't need it to build or run and it explains nothing about the project.

If the project is part of `NN`, tell directory\_structure\_manager about each piece that can't be found from the project's own folder by following imports, settings and names, so that it is moved, tagged or linked.

Nobody keeps the map up to date after the design is written.

## How We Test code\_to\_design

We test with the closed loop of [pinfo\_\_HLD](../../pinfo/docs/pinfo__HLD.md): fresh agents rebuild a project from its design alone, and the result is scored, partly by the project's own tests. A test run differs from normal use in three ways:

- **The design must not come from the tests.** Every agent that reads the project for the design, or checks the design against it, works from a commit with all tests taken out: the test files, and any tests inside other files. The search of the records skips changes to tests. Every source, such as a record, the project's prose or a person's answer, loses any passage that quotes a test or says what one expects.
- **code\_to\_design\_manager may have read the tests,** to choose the project. Then it writes no part of the design and fixes nothing in it: the agent that wrote the design gets all findings of the reviewers and the checks, and fixes or declines them.
- **The rebuild makes none of the proposed changes.** The project's tests expect the old behavior, so a rebuild that made them would lose points for following the design.

The first run, by hand, on 2026-12-27, was on bare\_citation\_rewrite, a small and easy program (in Git at commit a8f1f71f). Three rebuilds from the same design passed 345, 350 and 350 of its 352 tests.

Score a design only on tests that nobody used to write or correct it. In a trial with two programs, designs corrected from the failures of some tests did better on those tests, but worse on the tests held back. The designs corrected from the code itself passed every test held back, in all six rebuilds. That was to be expected, because the code passes these tests too. So such a score shows how completely a design describes the code, but not whether the comparison with the old design chose the right side. To test that, plant known mistakes in the code and in the old design, and count how many the comparison finds, how many it puts on the right side, and how often it says cannot\_tell where nothing shows the side.

### When the Project's Own Tests Are Too Weak

A project's tests can pass although a whole step of the program is missing. To find out, switch off one step after another in a copy of the code and run the tests. If they still pass without a step whose effect a `user` could notice, a rebuild that passes them proves little. So compare outputs instead: run the old code and each rebuild on the same inputs, from the same starting state, and count the inputs on which both give the same output. Output means everything that a `user` or caller could notice, errors and changed files too, but not a part that changes from run to run, such as a time stamp: remove it before you compare.

1. Make the inputs in two ways, because each finds faults that the other misses. First, write a list of a few hundred or more, so that each rule in the code applies to some of them and, unless it always applies, not to others. Include rare single values, such as a colour with a part missing, and real samples if there are any. Second, write a program that puts valid pieces of input together at random, and let it make thousands of inputs. Run the old code twice on every input, and leave out each input on which its two outputs still differ. In a trial with two rebuilds of a CSS program, 4000 random combinations showed a fault in one rebuild that its own list of 5701 inputs had missed. The other rebuild had been tested mainly with random inputs, and that list showed 226 inputs on which only this other rebuild was wrong.
2. Prove that the inputs are good enough before anyone rebuilds. In a copy of the old code, switch off one step or change one rule or number at a time. Each such change must alter the output of at least one input. If one doesn't, add inputs until it does, unless the code shows that no input can make a difference. For example, if a program that adds up invoices gives the same totals with its rounding switched off, no invoice in the set needs rounding yet.
3. Then freeze the inputs, and set the score that the design must reach.
4. Let other agents, on the same model, rebuild the same part without the design: some from the project's old docs, if it has any, and some from only the names and types of its functions. Compare the average scores. What the design's rebuilds score above those from the names is what the design adds to a model's guesses. What they score above those from the old docs is what it adds to these.
5. Before you believe a very low score, look at what differs. Let a program shorten each input on which the outputs differ, for as long as they still differ: many differences then often turn out to be one fault. In the CSS trial, 21 of 39 shortened inputs showed the same one. One harmless difference, such as a header line that the caller adds to each invoice and not the rebuilt part, can spoil nearly every output. Then also give the scores of all rebuilds without that difference, and say that you added these scores after you saw the first ones.

A full score shows only that, for the rebuilt parts and on these inputs, the design describes what the code does. It doesn't show that the code is right.

### Test Whether a Design Helps with a Change

Give some agents the code and the design, others the code and the old docs, and all of them the same change to make. Score each result with tests that the agents don't see: does the change work, and is all other behavior as before?

- Choose a change that goes wrong if you don't know a reason that the code doesn't show. If everything needed can be read in the code, both groups make nearly the same change, and the test says nothing about the design.
- The task says what must stay the same, and every tolerance that is itself a requirement, but not the tolerances that only the hidden tests use. Agents who knew those would write code to fit the tests.

## Decisions

- **The writer sees the code, unless the project is too big for one agent to read.** Hiding it, so that the writer isn't led by accidents in the code, didn't help. In a trial on 2026-12-26, agents wrote four designs of the code that runs our cold reads (its results are on ned-box, in cold\_read\_writer\_trial\_2026-12-26 in code\_to\_design\_manager's state folder). The two designs from reports together called 8 accidents meant, and the two from the code together 6. The designs from reports also cost $1.59 each, the others $0.59.
- Reasons come from the records and from people, because the code can't show them. The writer must keep them: in the first run of the closed loop, it had a reason in the records and left it out. So the agents that later changed the program got one of three changes wrong with the design, just as agents without the design did. That change was an option for citations without links, and the lost reason was that such a citation must name the repo if it is another one.
- Source labels and intent marks answer two questions: how do we know it, and did anyone decide it? A review picks the statements to check against the code by their labels. The marks are there to keep an accident from being told as meant, which happened in all four designs of that trial. We haven't tested whether a design needs either of them: the rebuilds in the first run didn't use the marks.

## Not Decided Yet

- What starts `code_to_design` before a new feature.
- Who approves the changes that a design proposes. Until that is decided, nobody builds them.
- When a design is good enough to build from, whether it is reviewed again after the fixes, and what happens if the code changes in the meantime.
- Who checks the reasons and the other statements from records against their source.
- Which doc subtypes the design uses, how long it may be, and where it is kept.
- How a design written for one new feature differs from one for a rewrite.
- How the reviewers and the comparing agent share the work when a project is too big for one agent to read. Also from what size on a project is too big to read or to map by hand, and the code and the `mini_agent` that would then make the map.
- Whether the design has a table of the project's rules. use\_and\_change\_pages\_\_HLD (Drive only) proposes that each rule has one name, used in the design, in the code and in the message that agents get, so that a test can compare the three. An old project has no such table, so `code_to_design` would write its first one. This waits for the user's decision on that page.
