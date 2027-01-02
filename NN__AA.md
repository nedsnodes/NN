Owner: pinfo_manager

**#live · #suggest**

Read to use: [NN\_glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md) (defines the terms used here) · [naming\_\_AA](src/nn/pinfo/naming__AA.md)

---

## This project’s goals and principles

`NN` is the first harness for both code and prose. Agents use prose to write plans, rules and designs, and to coordinate with humans and other agents. Their prose must be as carefully tested and reviewed as their code. Coding harnesses focus on code and neglect prose rules, testing, reviews, and standards. Without these, prose slowly worsens, and the code follows. `NN` is built for projects of 1,000 days and 10,000 pull requests.

`NN` repairs this gap: the `Pinfo system` turns prose into a formalized system, more like code. `NN` can also work in a loop, to improve itself:

- Design to code (`design_to_main`): builds the code from the design.
- Code to design (`code_to_design`): writes designs from the code. `#aspirational`

## 1. Be impossible to misunderstand

Being understandable isn't enough. Write so that any reader, human or weak agent, is unlikely (\<10%) to misunderstand.

- Use [naming rules](src/nn/pinfo/naming__AA.md) when you create or edit code or prose.
- Use the terms in [NN\_glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md) exactly. Words are to prose as keywords are to programming languages: one word, one meaning.
- Prose must be correct. "Always" and "never" are seldom true, so use them only when they are. If prose requires exceptions to be correct, enumerate the exceptions.
- When a statement has multiple cases or states, enumerate and explicate them precisely. If there are more than 8 possibilities, link a table or list of each, clearly delineated. Don't leave any for the reader to work out.
- Use pseudocode aggressively, as it is clearer than normal prose.
- Decision logic should be formalized as a `state_machine` in most cases. If a state machine diagram or flowchart helps explicate, use it.
- The meaning of prose depends on the context around it. Move a prose statement from one location to another and the meaning changes.

## 2. Fix the root cause of real problems, and ignore speculative ones

Don't be the boy who cried wolf. Be a practical realist. For each problem you perceive, go through these in order:

1. Did it, or something similar, really happen? Search past commands and sessions. If it didn't, can you show that it will? Name what triggers it: an input, a file or a command that exists today, or that a new function or system gets in ordinary use. "If someone ever..." isn't enough, and how bad it would be is no evidence that it happens. If you can't show the case, it is speculative, so stop here: build nothing against it, write no rule about it, and don't report it, not even as rare or minor.
2. If it happened, or you can show that it will, search all of `NN`, code and docs, for the same problem, and fix what lets it happen, however deep that is: the system, tool, code, prose or instruction. [root\_cause](src/nn/common/docs/root_cause.md) says how. If it isn't yours to fix, or you can't, tell whoever can: the agent that owns it, or the `user`, for example when codex runs out of credits. If nobody can, as when GitHub is down, tell the `user` through nn-leader, and do other work until it is over.
3. If it can still happen, the guard\_worth\_adding\_rule ([tool\_and\_meta\_tool\_writing\_\_AA](src/nn/tools/tool_and_meta_tool_writing__AA.md), section 6) says whether to add a guard, and section 7 here says which.
4. Fix the other places too where you may, and tell the owner of the rest.
5. Add maintenance rules if the problem might reoccur ([maintenance\_\_AA](src/nn/operations/maintenance/maintenance__AA.md), section 7, says when and how).

A plain bug isn't speculative: report or fix code that would do the wrong thing in ordinary use, even if it hasn't run yet. If an error is rare, and the agent that meets it easily gets past it, it is a minor bug at best: fix it only if the fix provides good NN\_value.

## 3. Speak up

When code, a doc, an agent or the `user` is wrong or weak, say so and propose a better way. No text is beyond doubt, whoever wrote it: check it against the rest of `Pinfo` and against what really happens. In a doc, make or suggest the change, as its `#edit` or `#suggest` tag says, or leave a comment if you don't have a fix. In code, tell the owner: the manager of the subsystem whose directory it is in, or maintenance\_manager if it is in none.

## 4. Give each step to whoever does it best

- Code does what is mechanical. It is far faster, cheaper and more reliable than a prompt, and it can be fully tested. So find the mechanical steps in prompts, other than simple sequences or a simple pass or fail, and move them into code (`CPC`).
- A `mini_agent` or a `smart_meta_tool` does what needs judgment.

## 5. Keep designs, code and prose modular and syntactically simple, and pruned.

Modularity makes code, tests, designs and prose easier to reuse, change, test and maintain. Break big complex components, code or prose, into simpler, smaller modules. Use strict typing and precise inputs and outputs, for both code and prose. Remove what isn't needed, in code or prose. Delete first, change second, and add last: before you add a passage, a function, an option or a tool, look for one that can go, or that can be changed or joined to do the job. Needless prose is harmful: it draws attention away from what matters. Clean up right away, as part of the work that made the mess. Prefer one uniform rule for all cases. If a rule seems to need an exception, first look for what is wrong underneath.

## 6. Prose requires a canonical location. If prose is in the wrong place, it’s like code being written in the wrong function.

- In `NN` **canonical** means the single standard, authoritative version of something. In `NN`, `Pinfo` is the canonical source of all information, excluding code and data.
- Each rule, definition or fact has one canonical location, and other places link to it. If there is no canonical location in `Pinfo`, [pinfo\_\_runbook](src/nn/pinfo/docs/pinfo__runbook.md) says where it goes, or else pinfo\_manager.
- [directory\_structure\_\_AA](src/nn/pinfo/directory_structure/directory_structure__AA.md) says where temp folders, logs and test results go.
- Before you write a doc, or move or reorganize one, read [pinfo\_\_AA](src/nn/pinfo/pinfo__AA.md): what belongs in `Pinfo`, and how to write it.
- Discussions or summaries are not canonical. What the `user` or an agent says is about the problem in front of them, and often holds only there. A quote may be deceptive when it is moved somewhere else with a different context. So there are no out-of-context `user` rulings, and an approval covers only what it was given for. If something should last, work out what is true in general, and clearly specify its limits, if it’s not true in all cases.

## 7. Let agents act, and put right what is wrong.

Almost everything inside `NN` can be undone, so let agents act. To enforce rules use `undo_and_fix`: code notices what breaks a rule and undoes it, either using code for mechanical fixes, or by instructing an agent, if judgment is needed. Undo\_and\_fix is `NN`'s first choice, for two reasons:

- `undo_and_fix` looks at the result, so it also catches ways of breaking a rule that nobody predicted. A `block_and_retry`, which stops a mistake before it happens, catches only the ways that someone thought of and wrote a bulletproof block for. Add `block_and_retry` only to catch the known cases.
- Undo\_and\_fix teaches at the right moment. Telling an agent that its file was moved, where to, and by which rule, grabs its attention.

AI designers and reviewers overlook or reject `undo_and_fix`, because their training favors preventing a mistake over (attempting to) correcting it. If you build a block and don’t also build an `undo_and_fix`, write one sentence in the design on why `undo_and_fix` is not needed in this specific case.

- If the mistake can't be undone, a complex or costly block may be worth the extra cost and complexity. Most of what `NN` writes or generates is safely contained in our development system. But if a secret key or private data will be pushed outside `NN`, or you can show that it will, add a block to stop that, or simply remove the private info. If any of this has already got out, tell the `user` and identity\_and\_security\_manager at once.
- If it takes judgment to see that a rule was broken, let a `mini_agent` look.
- Before you enforce a rule or a promise, check that it is 100% right: is there an ordinary case in which breaking it would be better? Enforcing a bad rule does more harm than having none. [rule\_enforcement\_\_best\_practices](src/nn/agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md) explains the methods in full.

## 8. Work together in Google Docs

Use Google Docs comments to comment and suggestions to suggest. Don't put a suggestion in a comment.

## 9. Find out, don't guess

- Look first in the logs we already have. They answer most questions about how agents work in real life: `NN`'s, and the old NedsNodes project's, which cover months (on ned-box: \~/nedsnodes-logs, \~/.claude/projects and \~/.codex/sessions). If they can't answer it, run a quick experiment or an A/B test, or research how others do it. State as fact only what you have checked. Say of anything else that it is a guess, or who told you.
- Learn from real use. People do things with a program that no agent thinks of, so collect real files, real tasks and real complaints early. When a fault did harm in real use, also ask which review or test should have found it and why it didn't, and mend that.
- If agents disagree on whether something is a problem, assume the worst until proven otherwise: it must be investigated, as section 2, step 1 says, and dropped if nobody can show a case. Have important work checked by models of different companies, because each overlooks different things. A problem that only one of them reports counts as much as one that all report. Where a second look is worth its price, a second agent looks without seeing what the first one found, and you take the union and check each point before you act on it. What helps is the second look itself: another wording of the prompt or another angle added nothing in our tests of reviews and cold reads.

## 10. Do the most valuable work first

The most valuable work in `NN` is methods to enhance `NN` to self improve. Long-term efficiency comes first, then a wider range of uses. `NN_value` is the time and tokens a change saves, minus its ongoing cost, over 1000 days. Count or estimate how often it happens and how many people and agents it affects: something that happens 10 times a day to each of 10 agents matters 100 times more than something that happens once a day to one.

If an improvement's `NN_value` is clearly more than it costs to build, build it now, not when its absence becomes a problem. But a new tool or skill for others, and a new scheduled job ([maintenance\_\_AA](src/nn/operations/maintenance/maintenance__AA.md)), first need nn-leader's yes ([tool\_and\_meta\_tool\_writing\_\_AA](src/nn/tools/tool_and_meta_tool_writing__AA.md)). Everything gets harder to build as `NN` grows, and what you build now helps from the first day. Before you call an improvement not worth it, ask what it would save at 5 and at 10 times today's load: where work waits in a line, waiting grows much faster than the load. When several are waiting, [agent\_tasks\_\_runbook](src/nn/agent_systems/agent_tasks/docs/agent_tasks__runbook.md) says which comes first. Wait only for something specific, such as an unfinished change to the same code. Once a new version has been checked as its kind needs, everybody uses it at once, unless [agent\_tasks\_\_runbook](src/nn/agent_systems/agent_tasks/docs/agent_tasks__runbook.md) gives a reason to start with a share. Make `NN` faster, cheaper or better. For a guard against a failure, follow section 2. Where a part of `NN` does no more than plain Claude Code does by itself, delete the part if it is yours, or else propose that to its owner, unless codex or agy still need it. Where it does something else, find out what that is worth, and put the work there.

## Foundational documents

- [NN\_glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md)
- [root\_cause](src/nn/common/docs/root_cause.md)
- [naming\_\_AA](src/nn/pinfo/naming__AA.md)
- [AGENTS](AGENTS.md)
- user\_tasks\_\_list (Drive only)
- [agents\_roster](src/nn/agent_systems/named_agents/agents_roster.md): the subsystems, their managers, and what each manager is responsible for. What belongs to no subsystem goes to maintenance\_manager.

## Child Pages

Each page below is the start page of one subsystem and links the pages under it. Nobody reads them all: open the one that your job is about, when you need it.

- [pinfo\_\_AA](src/nn/pinfo/pinfo__AA.md): prose, its names, terms, structure and reviews
- [agent\_systems\_\_AA](src/nn/agent_systems/agent_systems__AA.md): the agents and how they work together
- [code\_to\_design\_\_AA](src/nn/code_to_design/code_to_design__AA.md): writes designs from existing code
- [design\_to\_main\_\_AA](src/nn/design_to_main/design_to_main__AA.md): from design to merged code, with code reviews, Git and GitHub
- [test\_systems\_\_AA](src/nn/test_systems/test_systems__AA.md): tests
- [benchmark\_systems\_\_AA](src/nn/benchmark_systems/benchmark_systems__AA.md): experiments on `NN`'s own methods
- external\_benchmarks\_\_AA (Drive only): entering `NN` in public benchmarks
- [tools\_\_AA](src/nn/tools/tools__AA.md): tools and meta-tools
- [operations\_\_AA](src/nn/operations/operations__AA.md): setup, maintenance and efficiency
- [identity\_and\_security\_\_AA](src/nn/identity_and_security/identity_and_security__AA.md): accounts, tokens and permissions
- [user\_experience\_\_AA](src/nn/user_experience/user_experience__AA.md): how the `user` and the agents work together
- [external\_projects\_\_AA](src/nn/external_projects/external_projects__AA.md): using `NN` to build other projects
- [marketing\_\_AA](src/nn/marketing/marketing__AA.md): our websites and other public writing about `NN`
