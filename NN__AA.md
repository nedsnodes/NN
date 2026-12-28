Owner: docs_manager

**#live · #suggest**

---

Our manifesto: [What is NedsNodes (NN)](README.md).

NedsNodes modularizes SDLC. It breaks software development into discrete steps or states, making it AI friendly. We assign the best ‘actor’ for each step, a human, an AI agent (or mini-agent), code, or a meta-tool.

- Humans manage the information architecture, set direction and make decisions, advised by agents.
- Code/Tools runs all the mechanical steps, from testing to state machines.
- AIs manage code and prose, advised by humans. Many repeated tasks use tightly focused mini-agents, faster, more reliable and efficient than full context agents.
- Meta-tools, a careful blend of code, tools and, where judgment is needed, mini-agents, help agents process a host of tasks fast, reliably and efficiently.

Humans and AIs coordinate with Google Docs, working together to build and maintain a complete information architecture including careful prose rules and reviews, project goals, rules, constraints, designs, test plans, etc.

**First and Second Level Subsystems and Their Agents**

[**agents\_roster**](src/nn/agent_systems/named_agents/agents_roster.md) **says what each manager is responsible for. What belongs to no subsystem goes to misc\_manager.**

- [pinfo\_\_AA](src/nn/pinfo/pinfo__AA.md) · pinfo\_manager
  - [docs\_system\_\_AA](src/nn/pinfo/docs_system/docs_system__AA.md) · docs\_manager
  - [prose\_review\_\_AA](src/nn/pinfo/prose_review/prose_review__AA.md) · prose\_review\_system\_manager
  - [glossaries\_\_AA](src/nn/pinfo/glossaries/glossaries__AA.md) · glossaries\_manager
  - [directory\_structure\_\_AA](src/nn/pinfo/directory_structure/directory_structure__AA.md) · directory\_structure\_manager
- [agent\_systems\_\_AA](src/nn/agent_systems/agent_systems__AA.md) · agent\_systems\_manager
  - [coordination\_\_AA](src/nn/agent_systems/coordination/coordination__AA.md) · coordination\_manager
  - [agent\_instructions\_\_AA](src/nn/agent_systems/agent_instructions/agent_instructions__AA.md) · agent\_instructions\_manager
- [code\_to\_design\_\_AA](src/nn/code_to_design/code_to_design__AA.md) · code\_to\_design\_manager
- [design\_to\_main\_\_AA](src/nn/design_to_main/design_to_main__AA.md) · design\_to\_main\_manager
  - [code\_review\_\_AA](src/nn/design_to_main/code_review/code_review__AA.md) · code\_review\_system\_manager
  - [git\_and\_github\_\_AA](src/nn/design_to_main/git_and_github/git_and_github__AA.md) · git\_and\_github\_manager
- [test\_systems\_\_AA](src/nn/test_systems/test_systems__AA.md) · test\_systems\_manager
- [benchmark\_systems\_\_AA](src/nn/benchmark_systems/benchmark_systems__AA.md) · benchmark\_systems\_manager
- [tools\_\_AA](src/nn/tools/tools__AA.md) · tools\_manager
  - [meta\_tools\_\_AA](src/nn/tools/meta_tools/meta_tools__AA.md) · meta\_tools\_manager
- [operations\_\_AA](src/nn/operations/operations__AA.md) · operations\_manager
  - [setup\_\_AA](src/nn/operations/setup/setup__AA.md) · setup\_manager
  - [maintenance\_\_AA](src/nn/operations/maintenance/maintenance__AA.md) · maintenance\_manager
  - [efficiency\_\_AA](src/nn/operations/efficiency/efficiency__AA.md) · efficiency\_manager
- [identity\_and\_security\_\_AA](src/nn/identity_and_security/identity_and_security__AA.md) · identity\_and\_security\_manager
- [user\_experience\_\_AA](src/nn/user_experience/user_experience__AA.md) · user\_experience\_manager
- [marketing\_\_AA](src/nn/marketing/marketing__AA.md) · marketing\_manager
- [external\_projects\_\_AA](src/nn/external_projects/external_projects__AA.md) · external\_projects\_manager
- [external\_benchmarks\_\_AA](src/nn/external_benchmarks/external_benchmarks__AA.md) · external\_benchmarks\_manager

**Foundational Documents**

- [NN\_principles](src/nn/common/docs/NN_principles.md)
- [NN\_glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md)
- [root\_cause](src/nn/common/docs/root_cause.md)
- [naming\_\_AA](src/nn/pinfo/naming__AA.md)
- [AGENTS](AGENTS.md)
- user\_tasks\_\_list (Drive only)
- [agents\_roster](src/nn/agent_systems/named_agents/agents_roster.md)
