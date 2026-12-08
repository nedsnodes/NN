{exports to docs/goals.md}(this doc exports to docs/goals.md)  
Owner: documentation-expertdocumentation-manager · Status: #activeStatus: #aspirational · #last-fast-review: 2026-12-04 · #last-full-review: pending · #suggest

---

Parent-page: [NN Home](./README.md) 

## NN Project Goals

* Create a bold, new AI powered SDLC, with bespoke tools and systems designed for tireless AIs.   
* Rethink and rebuild software development as a large state machine, built from 4 node types.   
  * 1) Code, both high quality external and internal tools, for machine powered speed and precision.   
  * 2) AIs for intelligence, scalability, flexibility, error recovery.   
  * 3) CPC: code does the mechanical work intertwined with tireless AIs following focused prompts that enable human-like judgment.   
  * 4) Humans for oversight.  
* Optimize NN for the long term, not to quickly but minimally pass each PRs acceptance test. Optimize NN’s ability to write and maintain complex code bases over 1000+ days. Examine and optimize the cost-benefit ratio of each choice as it's being made. One time expenses; writing code, docs or tests are de minimis. Tasks or actions that repeat thousands or millions of times over a year must be optimized to avoid wasting months of CPU time, billions of tokens, or precious human attention.   
* Modularize and minimize the syntactic complexity of code, tests and docs, so each file is easy to modify, test and maintain.Try codifying any repeated task or action into a tool or CPC, to save billions of tokens a month. Use logs combined with regular maintenance cycles to find hotspots to further modularize, reduce syntactic complexity, and significantly reduce wasted tokens, time or user attention.   
* Quick and dirty proof of concept can be very helpful, but before landing them on main, take a second pass to rebuild it carefully, cleanly and correctly..   
* Do not be satisfied with the status quo, even of long established tools and techniques. 

## NN Principles:

1. **Aim not at being possible to understand, but at being impossible to misunderstand. Write for others, not yourself. Use the cold-read skill to ensure agents write impossible to misunderstand prose.** Your current context is temporary. Neither humans, nor other agents, nor this agent will have this context 60 minutes or 100,000 tokens in the future. Understanding prompts or docs must not depend on your current knowledge or context. Prose can only rely on what is documented, where agents will search and find it, either on main in this system, or on the internet. If you have non-obvious knowledge or context that will be valuable in the future, document it according to our documentation standards. The NN docs are the master design of the project: keep them current, delete what is obsolete, and mark which parts are live and which are aspirational, so everything live can be treated as true and tested (see [NN Documentation HLD](./documentation-hld.md)).    
2. **Names and terms, in code and prose, must be self-explanatory,** easily findable by grep glob or RAG. (NN Naming Rules)(NN How to Do a Prose Review)(See [NN Naming Rules](./naming-rules.md) and [NN How to Do a Prose Review](./prose-review__runbook.md).)  
3. **Code is 100x faster, cheaper and more reliable than LLM interpreted prompts.** Use CPC to turn mechanical steps in prompts into code. (Full rule: NN AGENTS.md, CPC.)(Full rule: [NN AGENTS.md (Draft)](../AGENTS.md) › Code-Prompt-Code; definition: CPC in [NN Glossary](./glossary.md).) Unlike prose, code is fully testable, and has a clear and complete context. Context is the scarcest resource: tokens spent are paid once, but context filled is paid again on every later turn. Every change that adds to what agents load or carry states its context cost and must earn it (see [NN Token and Context Efficiency HLD](./token-and-context-efficiency-hld.md) › Acceptance Criteria).   
4. **Make code, prose and tests modular and syntactically simple.** Clean, modular components are easier to write, test, and maintain. Use strictly typed, precise inputs and outputs, UNIX conventions, and helpful error messages that teach agents how to use our components.   
5. **Fix root causes;** do not stack patches.Fix root causes; do not stack patches (see [NN Root Cause](./root-cause.md)). After 3+ code patches or prose edits, do clean rewrites to minimize tech debt.    
6. Computers can remember things easily, but memories or rules are useless unless **the right memory or instruction is inserted at the right point, ideally before or just after it is needed.** Just after is usually the right solution, as every action in this system can be quickly reverted and corrected.  **Prevent simple issues, cure complex ones.** Block easily detected mistakes with **DIC** and path-scoped rules.Block easily detected mistakes with DIC and path-scoped rules (see [NN Enforcement Ladder](./enforcement-ladder.md)). Otherwise find and fix problems that can not be prevented as soon as they are detected, either ASAP or in maintenance.  
7. **Speak up.** When code, document, agent or user is wrong or weak, say so and propose a better way, instead of patching or working around it.  
8. **Don’t be paranoid.** Don’t add complexity to guard against irrelevant, unseen, unlikely hypothetical problems.  
9. Plan for days 1 to 999. NN runs for 1000 days, and every day counts: anything that goes wrong today will probably go wrong again many times before the end. Price a problem, and its fix, over the days left (NN-cost in NN Glossary), and prefer the fix that removes the cause. Lists and processes that keep receiving new work, such as NN Weak Names, are permanent. 

Full, but aging, manifesto [What is NedsNodes (NN)](../README.md).
