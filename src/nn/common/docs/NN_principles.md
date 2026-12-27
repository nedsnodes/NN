Parent: [NN\_\_AA](../../../../NN__AA.md) · Exports To: src/nn/common/docs/NN\_principles.md · Owner: pinfo\_manager · Status: #live · #suggest · #last\_edit: 2026-12-27T21:49Z · #last\_fast\_review: 2026-12-26T23:00Z · #last\_full\_review: pending · #last\_user\_approval: 2026-12-23T00:33Z

Related: [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md), which defines the terms used here · [naming\_\_AA](../../pinfo/naming__AA.md)

---

## What NN is for

`NN`'s goal is to be the first harness for both code and prose, with an emphasis on improving itself.

Software is now written by agents, and agents work in natural language. People tell them in prose what to build, and agents tell each other. So prose has to improve along with the code, and each makes the other better.

Most harnesses throw the prose away: once the code is written, the design is dropped or goes out of date. Prose that no longer matches the code is worse than none. People and agents stop understanding each other, and the project hits a dead end.

So `NN` is to keep design and code in step, in both directions:

- Design to code (`design_to_main`): build the code from the design.
- Code to design (`code_to_design`): write an up-to-date design from the code. This is to stop the drift, and to let us go on improving the design with all our tools for prose. `#aspirational`

When you change one, check whether the other must change too.

`NN` is itself code and prose, so it can improve itself in the same way, over the next 1000 days and about 100,000 pull requests.

## 1. Be impossible to misunderstand

Being possible to understand isn't enough. Your context is temporary: people, other agents and you yourself will read what you write later, without it.

## 2. Fix the [root\_cause](./root_cause.md) of real problems, and ignore purely speculative ones

Don't be paranoid. This is one principle, in three parts that need each other:

- Safe inside: what an agent does inside NN can almost always be undone, so let agents act, and put right what breaks a rule, as section 7 says.
- Careful outside: what leaves NN, such as a push to a public GitHub repo or a message to someone outside, can't be undone. Most of it is fine. But if a key or private data got out, or you can show that it will, add a check that stops it before it leaves, or that removes or blurs the private part. If one has already got out, tell the user and identity\_and\_security\_manager at once.
- Fix problems at the root: find the cause of what really went wrong, however deep. If you can't fix the cause, tell whoever can: the agent that owns it, or the user, for example when codex runs out of credits. If neither can, as when GitHub is down, tell the user, and do other work until it is over.

For each problem you meet or think of, go through these in order:

- Did it, or something similar, really happen? Search past commands and sessions. If it didn't, can you show that it will? Name what triggers it: an input, a file or a command that exists today, or that a new function or system gets in ordinary use. "If someone ever..." isn't enough, and how bad it would be is no evidence that it happens. If you can't show the case, it is speculative, so stop here: build nothing against it, write no rule about it, and don't report it, not even as rare or minor.
- If it did happen, or you can show that it will, fix the system, tool, code, prose or instruction that lets it happen, as [root\_cause](./root_cause.md) says.
- If it can still happen, follow section 7. A block that just blocks common known cases using a standard command line parser is an easy win. `undo_and_fix` can't undo what has left NN or was deleted for good, so a costlier block can be worth it for that.

A plain bug isn't speculative: report or fix code that would do the wrong thing in ordinary use, even if it hasn't run yet. This section is about guards and rules, not about how careful you are with your own actions: what waits for the user is in [AGENTS](../../../../AGENTS.md).

## 3. Speak up

When code, a doc, an agent or the user is wrong or weak, say so and propose a better way. In a doc, suggest the change, or leave a comment if you don't have a fix. In code, tell the owner: the manager of the subsystem whose directory it is in. If something keeps causing trouble, propose a fix for its `root_cause`.

## 4. Turn repeated work into code

Code is about 100 times faster, cheaper and more reliable than a prompt, and it can be fully tested. Find the mechanical steps in prompts (other than simple sequences or simple pass/fail) and move them into code, leaving only the judgment to a model (`CPC`). Where judgment is needed, use a `mini_agent` or a `smart_meta_tool` rather than an agent with a full context. Organize repeated processes into a `state_machine`.

## 5. Keep everything minimal, simple and said once

Code, tests, prose and docs should be as easy as possible to reuse, change, test and maintain. Split them into parts, remove duplicates and keep the syntax simple. Use full typing and precise inputs and outputs. Clean up as part of the work that made the mess, right away. Add a scheduled cleanup job only as a backstop, for what could otherwise slip through the cracks.

## 6. Decide whether information belongs in Pinfo, in temp, or nowhere

Pinfo is prose information, NN's docs, prompts and instructions, not code. Something goes in Pinfo only if it will be needed in the future to use, run or change the system. Write it once, where it belongs, and link to it from everywhere else. If no spot in any doc fits, ask pinfo\_manager. Use temp for information that is only needed until a task is finished. Don’t store one-offs.

`NN` looks forward, not back. How something came to be, or who decided it, is irrelevant to the future, so leave it out of `Pinfo`. There are no user rulings. What the user tells you holds for the work in front of you. In a later session it is out of its context and soon misleads, so what should last goes in `Pinfo`. If you think that `Pinfo` is wrong, suggest a better text, whoever wrote the old one. If a test or some research taught us something we will need, write only what we learned, as a rule or a fact. Give a reason only if a reader would apply the rule wrongly without it. Don't repeat in Pinfo what code or its data already says.

[directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) says where temp folders, logs and test results go.

## 7. Let agents act, and put right what breaks a rule

`undo_and_fix` is `NN`'s best way to get rules followed. The agent acts. Code then detects what breaks a rule and undoes it. Code also fixes it if only one way is right. Otherwise it tells the agent what to do, and the agent fixes it.

- It catches every way of breaking a rule, also those that nobody predicted. An agent can make a file in endless ways, but each of them leaves a file, and code can check that. `block_and_retry`, which stops a mistake before it happens, catches only the ways that someone thought of.
- It teaches at the right moment. An agent that is told that its file was moved, where to, and by which rule, takes notice. A page that it read an hour ago, or a polite reminder, is easily passed over.
- It lets agents work. They don't have to know every rule beforehand, so NN can have many rules while agents have little to read.
- It is safe inside NN, because almost everything there can be undone, and so can the undo.

AI agents tend to overlook `undo_and_fix`, because their training favors preventing a mistake over correcting it. So when you design a guard, first ask whether the mistake can be undone.

- If it can, use `undo_and_fix`. Add `block_and_retry` only where a block is easy to build. If you build a block and no `undo_and_fix`, write one sentence in the design on why `undo_and_fix` won't do.
- If it can't, because it leaves NN or deletes something for good, section 2 of this page says when to block it.
- If it takes judgment to see that a rule was broken, let a `mini_agent` on a fast, cheap model detect it. Where that isn't reliable enough, leave it to a reviewer, or change the rule so that code can see it.

[rule\_enforcement\_\_best\_practices](../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md) explains both methods in full, and what to do when an undo fails.

## 8. Work together in Google Docs

Google Docs is where people and agents work together. Use comments to comment and suggestions to suggest. Don't put a suggestion in a comment.

## 9. Keep improving the system

Research best practices, run quick and dirty experiments or A/B tests, and learn from past results. To answer a question about how agents work, look first in the logs we already have: NN's, and the old NedsNodes project's, which cover months (on ned-box: \~/nedsnodes-logs, \~/.claude/projects and \~/.codex/sessions). Collect new data only if they can't answer it.

## 10. Do the most valuable work first

`NN_value` is the time and tokens a change saves, minus what it costs, over 1000 days. Count or estimate how often it happens and how many people and agents it affects: something that happens 10 times a day to each of 10 agents matters 100 times more than something that happens once a day to one. Spend the tokens now to make the next 1000 days more efficient.

If an improvement is worth having, meaning that its `NN_value` is clearly above 0, build it now, not when its absence becomes a problem. Everything gets harder to build as NN grows, and what you build now helps from the first day. When several are waiting, [agent\_tasks\_\_HLD](../../agent_systems/agent_tasks/docs/agent_tasks__HLD.md) says which comes first. Wait only for something specific, such as a test that will show whether it works, or an unfinished change to the same code. This is about making NN faster, cheaper or better. For a guard against a failure, follow section 2.
