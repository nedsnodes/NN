Parent: [tools\_\_AA](../tools__AA.md) · Exports To: src/nn/tools/meta\_tools/meta\_tools\_\_AA.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:47Z · #last\_fast\_review: 2026-12-25T06:49Z · #last\_full\_review: pending

Related: [meta\_tool\_plans\_\_HLD](./docs/meta_tool_plans__HLD.md) · [mini\_agents\_\_HLD](../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)

---

Scope: what a meta-tool is (meta\_tool in Full, at the end), and ideas for NN's meta-tools from Stripe's Blueprints (its workflows that mix code steps and agent steps; Minions are the agents that run them) and Goose's recipes. The ideas in 7.1, 7.2 and 7.4 are proposals, not rules, except the isolation rule in 7.1. The design in force is in [meta\_tools\_\_HLD](./docs/meta_tools__HLD.md), which also covers Claude Code's [Code Mode](https://code.claude.com/docs/en/code-mode) (§6), and in [meta\_tool\_plans\_\_HLD](./docs/meta_tool_plans__HLD.md).

\### 7.1 From Stripe

- Fetch context before the agent starts. Before a run, Stripe runs MCP tools deterministically over the links in the request, so the agent starts with what it needs. NN's start preload does the same. It could be the default opening of a meta-tool: fetch steps first, then the judgment step.
- Give each agent node its own small box. Blueprint nodes can limit tools, change the system prompt and trim the conversation for their subtask. Stripe says agents do best with a small, curated tool set. NN's mini-agent step could declare its tools, model, max turns, prompt and the earlier outputs it reads.
- Loop on a cheap check before an expensive one. Stripe loops an agent fix step against a local lint step before pushing, allows at most two CI rounds, then hands the branch back to a person. This fix-then-check loop is the one loop worth having in version 1. meta\_tool\_plans\_\_HLD §7 rules out loops for now, so this is a proposal to revisit.
- Scope rules by path, keep global rules few. Almost all of Stripe's rules attach by directory or file pattern as the agent moves through the code, because global rules fill the context before work starts. Stripe keeps one rule source and syncs it to Cursor and Claude Code formats. NN could keep one source for CLAUDE.md, AGENTS.md and GEMINI.md.
- Limit harm with the environment, not prompts. Minions run with full permissions in isolated devboxes with no production access, so nothing asks for confirmation. The isolation is what makes full permissions safe. A headless NN meta-tool may run with full permissions only on an isolated machine with no production access; NN's pre-tool hooks run there too, but never replace the isolation. If a hook blocks a step, the run stops and returns a problem to the calling agent, because nobody is there to answer.
- Let projects write their own meta-tools. Stripe teams build custom Blueprints, for example for migrations a codemod can't handle.

\### 7.2 From Goose

- Inputs checked when loaded. Goose defines a recipe in YAML with typed parameters, checked when it loads: an optional parameter needs a default, a required one must not have one, and every parameter must be used. NN meta-tools could check their inputs the same way.
- Code-supplied values win. A parent's fixed values for a subrecipe override anything the model fills in. NN could apply the same rule: values from code beat values from a model.
- Success checks as shell commands. After a run, Goose runs shell checks, where exit 0 means success. On failure it runs a cleanup command, resets and retries up to a cap. This is the same shape as Stripe's fix-then-check loop.
- Per-step model and turn limits. Each subrecipe can set its own model and maximum turns, so judgment steps can be pinned to a small model.
- Schema-checked final answers. Goose's response.json\_schema setting checks the final output, like the $state check NN already gets from claude --json-schema.

\### 7.4 Proposed Changes to the Runner Design

- Add one bounded loop to version 1: judgment fix, then deterministic check, at most 2 rounds, then return a problem. Not in force: meta\_tool\_plans\_\_HLD §7 rules out loops in version 1.
- Each mini-agent step declares its tools, model, max turns, prompt and the earlier outputs it reads.
- Each meta-tool checks its inputs when it loads, the way Goose checks parameters.
- Fetch steps come first in every meta-tool.
- Values from code override values from a model.

Sources: [Goose recipes](https://goose-docs.ai/docs/guides/recipes/) · [Goose recipe reference](https://goose-docs.ai/docs/guides/recipes/recipe-reference) · [Goose subrecipes](https://goose-docs.ai/docs/guides/recipes/subrecipes) · [Goose subrecipes in parallel](https://goose-docs.ai/docs/tutorials/subrecipes-in-parallel) · [Headless Goose](https://goose-docs.ai/docs/tutorials/headless-goose). Goose has moved from block/goose to the aaif-goose organization on GitHub.

meta\_tool in Full

The short definition is in NN\_glossary.

When we need to add judgment to a tool, we use a meta-tool, in which code/tools handles the mechanical parts, mini-agents the parts that require judgement. Meta-tools increase agent efficiency. With normal, non meta-tools, AIs alternate between tool calls and ‘thinking’ or LLM processes. After each tool call, agents reload their entire context and add the results of the tool call and their thinking to it. Each step increases the cost and reduces the reliability of all subsequent steps. A meta-tool minimizes this noise and waste. It replaces many steps with a single, efficient ‘call’ to a meta-tool, a super tool that combines many tool calls and mini-agents to complete a task. Unlike the code an agent writes anew for each task in Claude Code's Code Mode, meta-tools can be designed, linted, reviewed, tested, tuned, used and shared, like a good Unix tool, anywhere. Meta-tools are super tools, combining the best external tools, bespoke internal tools, AIs, state-machines, strong type checking, and Unix-like modular tool design. Example: Instead of an agent A1 calling tool T1, then running prompt P1, then calling tool T2, then running prompt P2, then calling tool T3, we use a meta-tool MT1. A1 calls MT1, like it would invoke a standard tool. MT1 runs T1, then has a mini-agent MA1 run P1, then calls T2, then has a mini-agent (perhaps MA1 or MA2, depending on what is needed) run P2, then calls T3, then returns the clean result to A1. Since the prompts are run by fresh mini-agents (they can be Max Fable, Astra or Neons, but with minimal context, minimal AGENTS.MD, tools or skills) they are accurate and efficient, and the main agent context isn’t wasted on short lived byproducts. Meta-tools (and its components) could be built with a meta-tool compiler, and tested ahead of time, or built just in time. Once built and tested they can be reused, shared and iteratively improved.
