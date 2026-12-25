**Owner: documentation-manager · Status: #live · #suggest · #last\_user\_approval: 2026-12-22**

**Exports to:** `docs/README.md` in nedsnodes/NN.

---

Our manifesto: [What is NedsNodes (NN)](README.md).

NedsNodes modularizes SDLC. It breaks software development into discrete steps or states, making it AI friendly. We assign the best ‘actor’ for each step, a human, an AI agent (or mini-agent), code, or a meta-tool.

- Humans manage the information architecture, set direction and make decisions, advised by agents.
- Code/Tools runs all the mechanical steps, from testing to state machines.
- AIs manage code and prose, advised by humans. Many repeated tasks use tightly focused mini-agents, faster, more reliable and efficient than full context agents.
- Meta-tools, a careful blend of code, tools and minimal context agents (aka mini-agents), helps agents process a host of tasks, fast, reliably and efficiently.

Humans and AIs coordinate with Google Docs, working together to build and maintain a complete information architecture including careful prose rules and reviews, project goals, rules, constraints, designs, test plans, etc.

**First and Second Level Systems and Their Agents**

- information\_architecture\_\_AA (Drive only) · information\_architecture\_manager
  - [documentation\_\_AA](src/nn/PIA/prose_info/documentation__AA.md) · documentation\_manager
  - [prose\_review\_\_AA](src/nn/PIA/prose_review/prose_review__AA.md) · prose\_review\_manager
  - [glossaries\_\_AA](src/nn/PIA/glossaries/glossaries__AA.md) · information\_architecture\_manager
  - [directory\_structure\_\_AA](src/nn/PIA/directory_structure/directory_structure__AA.md) · information\_architecture\_manager
- agent\_systems\_\_AA (Drive only) · agent\_systems\_manager
  - [coordination\_\_AA](src/nn/agent_systems/coordination/coordination__AA.md) · agent\_systems\_manager
  - [agent\_instructions\_\_AA](src/nn/agent_systems/agent_instructions/agent_instructions__AA.md) · agent\_systems\_manager
- code\_to\_design\_\_AA (Drive only) · code\_to\_design\_manager
- design\_to\_main\_\_AA (Drive only) · design\_to\_main\_manager
  - [code\_review\_\_AA](src/nn/design_to_main/code_review/code_review__AA.md) · code\_review\_manager
  - [git\_and\_github\_\_AA](src/nn/design_to_main/git_and_github/git_and_github__AA.md) · design\_to\_main\_manager
- [test\_systems\_\_AA](src/nn/test_systems/test_systems__AA.md) · test\_systems\_manager
- [benchmark\_systems\_\_AA](src/nn/benchmark_systems/benchmark_systems__AA.md) · benchmark\_systems\_manager
- tools\_\_AA (Drive only) · tools\_manager
  - meta\_tools\_\_AA (Drive only) · tools\_manager
- operations\_\_AA (Drive only) · operations\_manager
  - [setup\_\_AA](src/nn/operations/setup/setup__AA.md) · setup\_manager
  - [maintenance\_\_AA](src/nn/operations/maintenance/maintenance__AA.md) · maintenance\_manager
  - [efficiency\_\_AA](src/nn/operations/efficiency/efficiency__AA.md) · efficiency\_manager
- identity\_and\_security\_\_AA (Drive only) · identity\_and\_security\_manager
- user\_experience\_\_AA (Drive only) · user\_experience\_manager
- marketing\_\_AA (Drive only) · marketing\_manager

**Foundational Documents**

- [NN\_principles](src/nn/common/docs/NN_principles.md)
- [NN\_glossary](src/nn/PIA/glossaries/docs/NN_glossary.md)
- [naming\_rules](src/nn/PIA/naming/naming__AA.md)
- [AGENTS](AGENTS.md)
- user\_tasks\_\_list (Drive only)
- [NN Agents Roster](src/nn/agent_systems/named_agents/agents_roster.md)
