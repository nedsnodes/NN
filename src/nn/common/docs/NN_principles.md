Parent: [NN\_\_AA](../../../../NN__AA.md) · Exports To: src/nn/common/docs/NN\_principles.md · Owner: pia\_manager · Status: #live · #suggest · #last\_edit: 2026-12-26T21:02Z · #last\_fast\_review: 2026-12-26T16:20Z · #last\_full\_review: pending · #last\_user\_approval: 2026-12-23T00:33Z

Related: [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md), which defines the terms used here · [naming\_\_AA](../../PIA/naming__AA.md)

---

## 1. Be impossible to misunderstand

Being possible to understand isn't enough. Your context is temporary: people, other agents and you yourself will read what you write later, without it. Use the cold-read skill when you finish writing or rewriting documents, if the rewrite changes more than 30 words.

## 2. Fix the [root\_cause](./root_cause.md) of real problems, and ignore hypothetical ones

Don't be paranoid. This is one principle, in three parts that need each other:

- Safe inside: what an agent does inside NN can be undone, so block it there only when that is cheaper than undoing it.
- Watched exits: what leaves NN can't be taken back, so that is where checks belong. ways\_out\_of\_nn\_\_list (Drive only) lists the exits.
- Real problems get fixed at the root: find the cause of what really went wrong, however deep.

For each problem you meet or think of, go through these in order:

- Did it, or something similar, really happen? Search past commands and sessions. If not, stop here: build nothing against it and write no rule about it. That includes an email sent by mistake, wasted money and a secret that gets out some other way than a push: none of these has happened here so far.
- If it did happen, fix the system, tool, code, prose or instruction that let it happen, as [root\_cause](./root_cause.md) says.
- If it can still happen, choose the cheapest way to deal with it: block it beforehand, undo it afterwards, or both. An easy, safe block may stop half the cases, and a check afterwards then finds the rest. A block costs the work to build and maintain it, and the good work it stops by mistake. What leaves NN can't be undone, so there, add a check if it saves more than it costs.

A plain bug isn't hypothetical: report or fix code that would do the wrong thing in ordinary use, even if it hasn't run yet. This section is about guards and rules, not about how careful you are with your own actions: what waits for the user is in [AGENTS](../../../../AGENTS.md).

## 3. Speak up

When code, a doc, an agent or the user is wrong or weak, say so and propose a better way. In a doc, suggest the change, or leave a comment if you don't have a fix. In code, tell the owner: the manager of the subsystem whose directory it is in. If something keeps causing trouble, propose a fix for its `root_cause`.

## 4. Turn repeated work into code

Code is about 100 times faster, cheaper and more reliable than a prompt, and it can be fully tested. Find the mechanical steps in prompts (other than simple sequences or simple pass/fail) and move them into code, leaving only the judgment to a model (`CPC`). Where judgment is needed, use a `mini_agent` or a `smart_meta_tool` rather than an agent with a full context. Organize repeated processes into a `state_machine`.

## 5. Keep everything minimal, simple and said once

Code, tests, prose and docs should be as easy as possible to reuse, change, test and maintain. Split them into parts, remove duplicates and keep the syntax simple. Use full typing and precise inputs and outputs. Clean up as part of the work that made the mess, right away. Leave a cleanup to a scheduled job only when something could otherwise slip through the cracks.

## 6. Give everything we will need one place in the PIA, and leave out the rest

The `PIA` here means NN's docs, prompts and instructions. Something goes in it only if someone will need it in the future to use, run or change the system. Write it once, where it belongs, as what is true now, what to do or a principle, and link to it from everywhere else. If no doc fits, ask pia\_manager.

Leave out history: how we developed something, who decided what, and what a test or some research found. If we go by a finding from now on, write only the rule, setting or fact. Give a reason only if a reader would apply the rule wrongly without it. Don't repeat what code or its data already says.

[directory\_structure\_\_AA](../../PIA/directory_structure/directory_structure__AA.md) says where logs and temporary information go. Before you delete temporary information, move what will be needed to its place in the `PIA`.

## 7. Give instructions at the moment they are needed

To enforce a rule inside NN, try `NUR` first: let the agent act, notice what breaks the rule, undo it and redo it properly. It is often simpler than a `PBR` and works better, because nobody can predict every way an agent might do something. Use a `PBR` when a simple one is enough, such as a reminder.

## 8. Work together in Google Docs

Google Docs is where people and agents work together. Use comments to comment and suggestions to suggest. Don't put a suggestion in a comment.

## 9. Keep improving the system

Research best practices, run quick and dirty experiments or A/B tests, and learn from past results. To answer a question about how agents work, look first in the logs we already have: NN's, and the old NedsNodes project's, which cover months (on ned-box: \~/nedsnodes-logs, \~/.claude/projects and \~/.codex/sessions). Collect new data only if they can't answer it. If a change can be undone and you expect it to help, make it for all agents at once and fix what goes wrong, even if you aren't sure. It still needs its usual review and approval. Try it small first only if it can't be undone. If a task has to wait, name the event it waits for: something that will really happen, not a date you picked.

## 10. Do the most valuable work first

`NN_value` is the time and tokens a change saves, minus what it costs, over 1000 days. Count or estimate how often it happens and how many people and agents it affects: something that happens 10 times a day to each of 10 agents matters 100 times more than something that happens once a day to one. Until NN is at full scale, don't stop work to save money.
