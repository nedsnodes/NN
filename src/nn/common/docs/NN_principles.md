Owner: pinfo_manager

Parent: [NN\_\_AA](../../../../NN__AA.md) · #live · #suggest

Related: [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md), which defines the terms used here · [naming\_\_AA](../../pinfo/naming__AA.md)

---

## What NN is for

`NN`'s goal is to be the first harness for both code and prose. It is for developing and improving software projects, and `NN` itself is one of them.

Software is now written by agents, and agents work in natural language. People tell them in prose what to build, and agents tell each other. So prose must become as reliable and repeatable as code. Many of the same methods work for both: clear names, one meaning for each term, small parts, reviews and tests.

Most harnesses care only for the code. Once it is written, the design is usually dropped or goes out of date, and prose that no longer matches the code is worse than none. People and agents stop understanding each other, and the project hits a dead end.

`NN` closes this loop: what `Pinfo` says about a system is true, tests and reviews show that it is, and both are kept that way as they change. It works in two directions:

- Design to code (`design_to_main`): build the code from the design.
- Code to design (`code_to_design`): write an up-to-date design from the code. `#aspirational`

When you change one, check whether the other must change too.

## 1. Be impossible to misunderstand

Being possible to understand isn't enough. Write for a reader who doesn't have your context: a person, another agent, or you yourself later.

- Use the terms in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) exactly. They are to our prose what keywords are to a programming language: one word, one meaning.
- Say when a rule holds and what it is for. "Always" and "never" are seldom true, so use them only when they are.
- When a rule treats several agents, cases or states differently, say for each one what it may and may not do, up to about eight. For more, link to the full list. Don't leave any for the reader to work out. Pseudocode or a `state_machine` is often the clearest form.

## 2. Fix the root cause of real problems, and ignore speculative ones

Don't be paranoid. A project that trusts itself less and less, and checks itself more and more, stops doing its work.

For each problem you meet or think of, go through these in order:

1. Did it, or something similar, really happen? Search past commands and sessions. If it didn't, can you show that it will? Name what triggers it: an input, a file or a command that exists today, or that a new function or system gets in ordinary use. "If someone ever..." isn't enough, and how bad it would be is no evidence that it happens. If you can't show the case, it is speculative, so stop here: build nothing against it, write no rule about it, and don't report it, not even as rare or minor.
2. If it happened, or you can show that it will, fix what lets it happen, however deep that is: the system, tool, code, prose or instruction. [root\_cause](./root_cause.md) says how. If you can't fix it, tell whoever can: the agent that owns it, or the `user`, for example when codex runs out of credits. If nobody can, as when GitHub is down, tell the `user`, and do other work until it is over.
3. If it can still happen, section 7 says whether to add a guard, and which.

A plain bug isn't speculative: report or fix code that would do the wrong thing in ordinary use, even if it hasn't run yet. This section is about guards and rules, not about how careful you are with your own actions: what waits for the user is in [AGENTS](../../../../AGENTS.md).

## 3. Speak up

When code, a doc, an agent or the user is wrong or weak, say so and propose a better way. No text is beyond doubt, whoever wrote it: check it against the rest of `Pinfo` and against what really happens. In a doc, make or suggest the change, as its `#edit` or `#suggest` tag says, or leave a comment if you don't have a fix. In code, tell the owner: the manager of the subsystem whose directory it is in.

## 4. Give each step to whoever does it best

- Code does what is mechanical. It is about 100 times faster, cheaper and more reliable than a prompt, and it can be fully tested. So find the mechanical steps in prompts, other than simple sequences or a simple pass or fail, and move them into code (`CPC`).
- A `mini_agent` or a `smart_meta_tool` does what needs judgment. It has only the context that its job needs, so it stays focused.
- An agent with a full context does what needs the whole picture.
- The `user` sets the direction and decides what only a person can.

Organize repeated processes into a `state_machine`.

## 5. Keep everything small and simple, and prune it

Code, tests and prose should be as easy as possible to reuse, change, test and maintain. Split them into parts, and keep the syntax simple. In code, use full typing and precise inputs and outputs.

Remove what isn't needed, prose first. Needless code adds some maintenance. Needless prose does more harm: it draws every reader's attention away from what matters.

Clean up right away, as part of the work that made the mess. Add a scheduled cleanup job only as a backstop.

## 6. Keep what will be needed, once, where it belongs

`Pinfo` is `NN`'s prose: docs, prompts and instructions, not code. This section says what goes in it.

- Something belongs in `Pinfo` only if it will be needed in the future to use, run or change the system. Use temp for what is needed only until a task is finished, and keep no one-offs after that.
- Each thing has one place that holds its canonical text. Elsewhere, link to it. Repeat it only where a reader needs it for the task in hand, and say where the canonical text is. If no spot in any doc fits, ask pinfo\_manager. Don't repeat what code or its data already says. [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) says where temp folders, logs and test results go.
- Don't turn a discussion into a rule. What the `user` or an agent says is about the problem in front of them, and often holds only there. Unlike a function, a quote doesn't work when it is moved somewhere else. So there are no `user` rulings, and an approval covers only what it was given for. If something should last, work out what is true in general, and write that, with when it holds.
- Look forward, not back. Leave out how something came to be and who decided it. If a test or some research taught us something, write only what we learned. Give a reason only if a reader would apply the rule wrongly without it.
- If `Pinfo` is wrong, suggest a better text, whoever wrote the old one.

## 7. Let agents act, and put right what breaks a rule

Almost everything inside `NN` can be undone, so let agents act. What leaves `NN`, such as a push to a public GitHub repo or a message to someone outside, can't be undone, and neither can deleting something for good. That difference decides which guard to use.

If the mistake can be undone, use `undo_and_fix`: code notices what breaks a rule and undoes it. Code also makes the fix, if only one is right. Otherwise it tells the agent what to do. This is `NN`'s first choice, for three reasons:

- It catches every way of breaking a rule, also those that nobody predicted. A `block_and_retry`, which stops a mistake before it happens, catches only the ways that someone thought of. Add one only where it is easy to build.
- It teaches at the right moment. An agent that is told that its file was moved, where to, and by which rule, takes notice. A page that it read an hour ago is easily passed over.
- It lets NN have many rules while agents have little to read.

AI agents tend to overlook `undo_and_fix`, because their training favors preventing a mistake over correcting it. If you build a block without it, write one sentence in the design on why `undo_and_fix` won't do.

If the mistake can't be undone, a costlier block can be worth it. Most of what leaves `NN` is fine. But if a secret key or private data got out, or you can show that it will, add a check that stops it, or that removes the private part. If one has already got out, tell the `user` and identity\_and\_security\_manager at once.

If it takes judgment to see that a rule was broken, let a `mini_agent` on a fast, cheap model look for it. Where that isn't reliable enough, leave it to a reviewer, or change the rule so that code can see it.

Before you enforce a rule or a promise, check that it is right: is there an ordinary case in which breaking it would be better? Enforcing a bad rule does more harm than having none. [rule\_enforcement\_\_best\_practices](../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md) explains the methods in full, and what to do when an undo fails.

## 8. Work together in Google Docs

Google Docs is where people and agents work together on prose. Use comments to comment and suggestions to suggest. Don't put a suggestion in a comment.

## 9. Find out, don't guess

- Look first in the logs we already have. They answer most questions about how agents work: NN's, and the old NedsNodes project's, which cover months (on ned-box: \~/nedsnodes-logs, \~/.claude/projects and \~/.codex/sessions). If they can't answer it, run a quick experiment or an A/B test, or research how others do it.
- Learn from real use. People do things with a program that no agent thinks of, so collect real files, real tasks and real complaints early.
- To find problems, take the union. Have important work checked by models of different companies, because each overlooks different things. A problem that only one of them reports counts as much as one that all report.
- To decide, use one arbitrator, on the model that judges best. It checks each reported problem at its source and settles it, without knowing which model reported it or how many did. Don't decide by majority vote.

## 10. Do the most valuable work first

`NN_value` is the time and tokens a change saves, minus what it costs, over 1000 days. Count or estimate how often it happens and how many people and agents it affects: something that happens 10 times a day to each of 10 agents matters 100 times more than something that happens once a day to one.

If an improvement's `NN_value` is clearly above 0, build it now, not when its absence becomes a problem. Everything gets harder to build as NN grows, and what you build now helps from the first day. When several are waiting, [agent\_tasks\_\_runbook](../../agent_systems/agent_tasks/docs/agent_tasks__runbook.md) says which comes first. Wait only for something specific, such as a test that will show whether it works, or an unfinished change to the same code. This is about making NN faster, cheaper or better. For a guard against a failure, follow section 2.
