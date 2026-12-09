(this doc exports to docs/goals.md)

Owner: documentation-manager · Status: #aspirational · #last-fast-review: 2026-12-04 · #last-full-review: pending · #suggest

---

Parent-page: [NN Home](./README.md)

## NN Project Goals

- Create a bold, new AI powered SDLC, with bespoke tools and systems designed for tireless AIs.
- Rethink and rebuild software development as a large state machine, built from 4 node types.
  - 1\) Code, both high quality external and internal tools, for machine powered speed and precision.
  - 2\) AIs for intelligence, scalability, flexibility, error recovery.
  - 3\) Meta-tools: code does the mechanical work intertwined with mini-agents, tireless AIs following focused prompts that enable human-like judgment.
  - 4\) Humans for oversight.
- Optimize NN for the long term, not to quickly but minimally pass each PRs acceptance test. Optimize NN’s ability to write and maintain complex code bases over 1000+ days. Examine and optimize the cost-benefit ratio of each choice as it's being made. One time expenses; writing code, docs or tests are de minimis. Tasks or actions that repeat thousands or millions of times over a year must be optimized to avoid wasting months of CPU time, billions of tokens, or precious human attention. Make a suggestion or edit only when its benefit far exceeds its cost, both priced in dollars per day over the project's 1,000 days (NN-cost), with the first implementation counted only as the lines it adds to maintain; Ned, 2026-12-08: "every suggestion should be given some cost benefit analysis, and the benefits should far exceed the costs. If you're not sure, then that goes into the user tasks or into comments or something." Prioritize by the long-term benefit-to-cost ratio, and prove it with realistic tests before adopting (see [NN Agent Tasks\_\_hld](./agent-tasks__hld.md)).
- Modularize and minimize the syntactic complexity of code, tests and docs, so each file is easy to modify, test and maintain.Try codifying any repeated task or action into a tool or meta-tool, to save billions of tokens a month. Use logs combined with regular maintenance cycles to find hotspots to further modularize, reduce syntactic complexity, and significantly reduce wasted tokens, time or user attention.
- Quick and dirty proof of concept can be very helpful, but before landing them on main, take a second pass to rebuild it carefully, cleanly and correctly..
- Do not be satisfied with the status quo, even of long established tools and techniques.

## NN Principles:

1. **Aim not at being possible to understand, but at being impossible to misunderstand. Write for others, not yourself. Use the cold-read skill to ensure agents write impossible to misunderstand prose.** Your current context is temporary. Neither humans, nor other agents, nor this agent will have this context 60 minutes or 100,000 tokens in the future. Understanding prompts or docs must not depend on your current knowledge or context. Prose can only rely on what is documented, where agents will search and find it, either on main in this system, or on the internet. If you have non-obvious knowledge or context that will be valuable in the future, document it according to our documentation standards. The NN docs are the master design of the project: keep them current, delete what is obsolete, and mark which parts are live and which are aspirational, so everything live can be treated as true and tested (see [NN Documentation HLD](./documentation__hld.md)).
2. **Names and terms, in code and prose, must be self-explanatory,** easily findable by grep glob or RAG. (See [NN Naming Rules](./naming-rules.md) and [NN How to Do a Prose Review](./prose-review__runbook.md).)
3. **Code is 100x faster, cheaper and more reliable than LLM interpreted prompts.** Use meta-tools to turn mechanical steps in prompts into code. (Full rule: [NN AGENTS.md (Draft)](../AGENTS.md) › Code-Prompt-Code; definition: CPC in [NN Glossary](./glossary.md).) Unlike prose, code is fully testable, and has a clear and complete context. Context is the scarcest resource: tokens spent are paid once, but context filled is paid again on every later turn. Every change that adds to what agents load or carry states its context cost and must earn it (see [NN Token and Context Efficiency HLD](./token-and-context-efficiency__hld.md) › Acceptance Criteria).
4. **Make code, prose and tests modular and syntactically simple.** Clean, modular components are easier to write, test, and maintain. Use strictly typed, precise inputs and outputs, UNIX conventions, and helpful error messages that teach agents how to use our components.
5. Fix root causes; do not stack patches (see [NN Root Cause](./root-cause.md)). After 3+ code patches or prose edits, do clean rewrites to minimize tech debt.
6. Computers can remember things easily, but memories or rules are useless unless **the right memory or instruction is inserted at the right point, ideally before or just after it is needed.** Just after is usually the right solution, as every action in this system can be quickly reverted and corrected.  **Prevent simple issues, cure complex ones.** Block easily detected mistakes with DIC and path-scoped rules (see [NN Enforcement Ladder](./enforcement-ladder.md)). Otherwise find and fix problems that can not be prevented as soon as they are detected, either ASAP or in maintenance.
7. Keep context minimal; hand off instead of compressing. Noisy context degrades judgment, not just cost. Compressing a bloated session drops precision while keeping stale assumptions; instead, write the verified state to a doc or file and start a fresh session with only what the next step needs.
8. **Speak up.** When code, document, agent or user is wrong or weak, say so and propose a better way, instead of patching or working around it.
9. **Don’t be paranoid.** Don’t add complexity to guard against irrelevant, unseen, unlikely hypothetical problems.
10. Check in proportion to risk. Checking, not coding, sank the old project: review and rework took 47% of its spend, $6.5 per merged PR, 2.7 times the cost of building, while writing code took about 1%. Give each change one review sized to what a mistake would cost.
11. Keep designs simple enough to review in one pass. Rework after review cost $1.77 per merged PR, and most of it ran in forks that inherited a median 152K tokens of context; re-reading that context alone cost about half of each rework round. The cheapest change is one a reviewer approves the first time.
12. Run only the tests that cover the change. In the old project, 57% of test-run spend came inside review and rework sessions re-running suites, and test runs took 6.1 wall-hours a day. Pick tests from the files a change touches.
13. Use the cost levers priced from the old project: batching, small focused contexts, tools instead of prompt steps, and A/B-tested prompts (see [NN Token and Context Efficiency HLD](./token-and-context-efficiency__hld.md) › Core Optimizations).
14. Use Google Docs as the primary human-agent interface. Live shared docs—with inline suggestions, comments, and structured task lists—enable parallel, asynchronous collaboration far faster than serial terminal chat. Git exports provide the durable, versioned snapshot.
15. Plan for days 1 to 999: minimize total cost over all 999 days (NN-cost in NN Glossary), not today’s effort. Serialization—review, testing, and human attention—is the limiting factor, not parallel agent work. Recurring failures and manual steps multiply across the days left; pay once to remove them. Lists and processes that keep receiving new work, such as NN Weak Names, are permanent.

Full, but aging, manifesto [What is NedsNodes (NN)](../README.md).
