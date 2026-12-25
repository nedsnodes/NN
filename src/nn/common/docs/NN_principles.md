(this doc exports to docs/goals.md)

Owner: documentation-manager · Status: #active · #last-fast-review: 2026-12-04 · #last-full-review: pending · #suggest

---

Parent-page: [NN Home](../../../../NN__AA.md)

- **Use Google Docs** as the primary human-agent interface. Use GDocs comments to comment, suggestions to suggest. Don’t put suggestions in comments.
- **Modularize, formalize and codify repeated tasks or actions into mini-agents, bespoke tools or meta-tools. Code is 100x faster, cheaper and more reliable than LLM interpreted prompts.** Find mechanical actions in prompts and replace them with CPC.  Unlike prose, code is fully testable, and has a clear and complete context. **Use Mini-Agents** **and Meta-Tools** aggressively. Both are faster, cheaper and more reliable than having a full context agent or subagent do many tasks.
- **Deduplicate, Modularize and minimize the syntactic complexity** of the whole system, code, tests, prose and docs, so the system and its components are as easy as possible to reuse, modify, test and maintain.
- **Aim not at being possible to understand, but at being impossible to misunderstand. Use the cold-read skill to ensure agents write impossible to misunderstand prose.** Agent’s current context is temporary. Neither humans, nor other agents, nor this agent will have this context 100,000 tokens in the future.
- **Fix root causes** in systems, tools, code, prose, hooks, path scoped rules, instructions, skills, mini-agents, meta-tools, instead of guarding against them or patching around them. (see [NN Root Cause](./root_cause.md)).
- Organize repeated processes into **state machines,** with mini-agents and meta-tools, to modularize the system.
- **Use WCRC (watch, check, revert, correct) and IBIR (Intercept, Block, Instruct, Retry)** to provide the right instructions at the right times, and to prevent mistakes. Use WCRC  to correct mistakes or missed instructions that can only be detected after the fact.
- **Speak up.** When code, document, agent or user is wrong or weak, say so and propose a better way, instead of patching or working around it. If something is causing ongoing problems, speak up with a root cause fix.
- **Don’t be paranoid.** Don’t add complexity to guard against unlikely, never seen, hypothetical problems. If frequency is near zero then value is near zero.
- **Look for ways to improve this system,** by researching best practices, running quick and dirty experiments or A/B tests, and by learning from past results.

| [NN-cost](../../PIA/naming/docs/file_subtypes__glossary.md) | NN-cost = Minutes humans will spend + Number of tokens agents will spend / 10,000,000 per 1000 days |
| --- | --- |
| [NN-savings](../../PIA/naming/docs/file_subtypes__glossary.md) | [NN-savings = Minutes humans will save + Number of tokens agents will save /10,000,000 per 1000 days](../../PIA/naming/docs/file_subtypes__glossary.md) |
| [NN-value](../../PIA/naming/docs/file_subtypes__glossary.md) | To help prioritize work, determine and document the value of proposed changes to this project:<br>NN-value = NN-savings - NN cost<br>Savings or cost is weighted by frequency: a step, a task, a call, an issue, or a problem that recurs once every 10 days is expected to occur 100 times over the next 1000 days, so its cost or savings is multiplied by 100 versus a one time cost. A thing that occurs 10 times a day for 10  actors (agents or human developers) is valued 100x beyond a thing that happens once a day for one actor. Bugs that impact many actors (and end users) are very expensive. |

Full manifesto [What is NedsNodes (NN)](../../../../README.md).
