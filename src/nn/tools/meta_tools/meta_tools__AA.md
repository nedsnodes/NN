Parent: [tools\_\_AA](../tools__AA.md) · Exports To: src/nn/tools/meta\_tools/meta\_tools\_\_AA.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-22T23:50Z · #last\_fast\_review: pending · #last\_full\_review: pending

Related: [meta\_tool\_plans\_\_HLD](./docs/meta_tool_plans__HLD.md) · [mini\_agents\_\_HLD](../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)

---

Scope: a short summary of Stripe's Blueprints and of why NN's meta-tools make blending code and prompts useful in more places. The design itself is in meta\_tools\_\_HLD and meta\_tool\_plans\_\_HLD.

\### 7.1 From Stripe

- Fetch context before the agent starts. Before a run, Stripe runs MCP tools deterministically over the links in the request, so the agent starts with what it needs. NN's start preload does the same. Make it the default opening of every meta-tool: fetch steps first, then the judgment step.
- Give each agent node its own small box. Blueprint nodes can limit tools, change the system prompt and trim the conversation for their subtask. Stripe says agents do best with a small, curated tool set. NN's mini-agent step should declare its tools, model, prompt and the earlier outputs it reads.
- Loop on a cheap check before an expensive one. Stripe loops an agent fix step against a local lint step before pushing, allows at most two CI rounds, then hands the branch back to a person. This fix-then-check loop is the one loop worth having in version 1. meta\_tool\_plans\_\_HLD §7 rules out loops for now, so this is a proposal to revisit.
- Scope rules by path, keep global rules few. Almost all of Stripe's rules attach by directory or file pattern as the agent moves through the code, because global rules fill the context before work starts. Stripe keeps one rule source and syncs it to Cursor and Claude Code formats. NN could keep one source for CLAUDE.md, AGENTS.md and GEMINI.md.
- Limit harm with the environment, not prompts. Minions run with full permissions in isolated devboxes with no production access, so nothing asks for confirmation. Headless NN meta-tools could run the same way, with NN's pre-tool hooks still in place.
- Let projects write their own meta-tools. Stripe teams build custom Blueprints, for example for migrations a codemod can't handle.

\### 7.2 From Goose

- Inputs checked when loaded. Goose defines a recipe in YAML with typed parameters, checked when it loads: an optional parameter needs a default, a required one must not have one, and every parameter must be used. NN meta-tools could check their inputs the same way.
- Code-supplied values win. A parent's fixed values for a subrecipe override anything the model fills in. NN should apply the same rule: values from code beat values from a model.
- Success checks as shell commands. After a run, Goose runs shell checks, where exit 0 means success. On failure it runs a cleanup command, resets and retries up to a cap. This is the same shape as Stripe's fix-then-check loop.
- Per-step model and turn limits. Each subrecipe can set its own model and maximum turns, so judgment steps can be pinned to a small model.
- Schema-checked final answers. response.json\_schema checks the final output, like the $state check NN already gets from claude --json-schema.

\### 7.4 Proposed Changes to the Runner Design

- Add one bounded loop to version 1: judgment fix, then deterministic check, at most 2 rounds, then return a problem.
- Each mini-agent step declares its tools, model, max turns, prompt and reads.
- Each meta-tool checks its inputs when it loads, the way Goose checks parameters.
- Fetch steps come first in every meta-tool.
- Values from code override values from a model.

Sources: [Goose recipes](https://goose-docs.ai/docs/guides/recipes/) · [Goose recipe reference](https://goose-docs.ai/docs/guides/recipes/recipe-reference) · [Goose subrecipes](https://goose-docs.ai/docs/guides/recipes/subrecipes) · [Goose subrecipes in parallel](https://goose-docs.ai/docs/tutorials/subrecipes-in-parallel) · [Headless Goose](https://goose-docs.ai/docs/tutorials/headless-goose). Goose has moved from block/goose to the aaif-goose organization on GitHub.

meta\_tool in Full

This is the full explanation from the old NN\_glossary, moved here on 2026-12-22. The glossary keeps a short definition.

When we need to add judgment to a tool, we use a meta-tool, in which code/tools handles the mechanical parts, mini-agents the parts that require judgement. Meta-tools increase agent efficiency. With normal, non meta-tools, AIs alternate between tool calls and ‘thinking’ or LLM processes. After each tool call, agents reload their entire context, add more context, the results of the tool call and thinking. Each step increases the cost and reduces the reliability of all subsequent steps. A meta-tool minimizes this noise and waste. It replaces many steps with a single, efficient ‘call’ to a meta-tool, a super tool that combines many tool calls and mini-agents to complete a task. Unlike Claude’s upcoming Code-Mode, meta-tools can be designed, linted, reviewed, tested, tuned, used and shared, like a good Unix tool, anywhere. Meta-tools are super tools, combining the best external tools, bespoke internal tools, AIs, state-machines, strong type checking, and Unix-like modular tool design. Example: Instead of an agent A1 calling tool T1, then running prompt P1, then calling tool T2, then running prompt P2, then calling tool T3, we use a meta-tool MT1. A1 calls MT1, like it would invoke a standard tool. MT1 runs T1, then has a mini-agent MA1 run P1, then calls T2, then has a mini-agent (perhaps MA1 or MA2, depending on what is needed) run P2, then calls T3, then returns the clean result to A1. Since the prompts are run by fresh mini-agents (they can be Max Fable, Astra or Neons, but with minimal context, minimal AGENTS.MD, tools or skills) they are accurate and efficient, and the main agent context isn’t wasted on short lived byproducts. Meta-tools (and its components) could be built with a meta-tool compiler, and tested ahead of time, or built just in time. Once built and tested they can be reused, shared and iteratively improved.
