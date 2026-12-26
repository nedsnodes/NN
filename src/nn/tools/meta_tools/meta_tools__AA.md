Parent: [tools\_\_AA](../tools__AA.md) · Exports To: src/nn/tools/meta\_tools/meta\_tools\_\_AA.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T06:26Z · #last\_fast\_review: 2026-12-26T06:26Z · #last\_full\_review: 2026-12-26T04:39Z

Related: [meta\_tool\_adoption\_\_HLD](./docs/meta_tool_adoption__HLD.md) · [mini\_agents\_\_HLD](../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) · [technique\_choice\_\_runbook](../docs/technique_choice__runbook.md)

---

Scope: what a meta\_tool, a smart\_meta\_tool and a CPC are and why NN builds them, which ones NN has, the rule on full permissions, and ideas from Stripe's Blueprints (its workflows that mix code steps and agent steps; Minions are the agents that run them) and from Goose's recipes (task files for Goose, an open-source AI agent). Sections 4 to 6 are ideas and proposals, not rules. The design is in [meta\_tools\_\_HLD](./docs/meta_tools__HLD.md), which also covers Claude Code's Code Mode (§6 of that doc). How an agent comes to use a meta-tool is in [meta\_tool\_adoption\_\_HLD](./docs/meta_tool_adoption__HLD.md). The jobs that agents do, which are the candidates for new meta-tools, are in agent\_jobs\_\_list (Drive only).

### 1. What a Meta-Tool Is

The short definitions are in [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md). These four forms differ in what they replace and in whether they need a model:

- A plain tool has no AI step, and does a job that an agent would do in one call, or that no agent does by hand, such as a cleanup run by a timer.
- A meta\_tool is one command that replaces several tool calls an agent would otherwise make itself. It doesn't need an AI step. Example: pull\_request\_merge checks a pull request's CI, approval and tests, then merges it.
- A smart\_meta\_tool is a meta\_tool in which at least one step asks an AI model for a judgment. Example: pull\_request\_mini\_agent\_review collects a pull request's changes, has a mini-agent review them, and posts the review.
- A CPC (code-prompt-code) is a prompt or skill turned into code plus focused prompts. It can be built just like a smart\_meta\_tool, but it replaces instructions that an agent would follow, not tool calls, so it is tested against those instructions on the same cases.

Every smart\_meta\_tool is also a meta\_tool, so where this doc says "meta-tool", it means both. The rule in section 3 holds for a CPC too. To choose between these forms and others, such as a skill or a runbook, follow [technique\_choice\_\_runbook](../docs/technique_choice__runbook.md).

Why NN builds them: an agent that works with plain tools alternates between tool calls and thinking. On every turn it re-reads its whole context, and the call's result and its own thinking are added to that context. So each step makes all the later steps cost more and go wrong more often. With a meta-tool, the agent makes one call and gets back one short result. The steps in between stay out of its context. [meta\_tools\_\_HLD](./docs/meta_tools__HLD.md), sections 1 and 2, has the measured costs.

How a smart\_meta\_tool works: code and tools do the mechanical parts, and mini-agents or single prompts do the parts that need judgment. Suppose agent A1 would call tool T1, think through prompt P1, call T2, think through P2, then call T3. Instead it calls one smart\_meta\_tool, MT1, as it would any tool. MT1 runs T1, gives P1 to a mini-agent, runs T2, gives P2 to a mini-agent (a new one, or the same one if P2 needs what it learned), runs T3, and returns the result to A1. If a step fails, A1 gets a problem instead: what failed, why, and which changes were already made, so that A1 doesn't make them twice. Each mini-agent can use whichever model suits its job, even the strongest, and sees only what that job needs, so its work is accurate and efficient.

What makes them last: in Claude Code's Code Mode, an agent writes new code for each task. A meta-tool is saved, so it can be designed, linted, reviewed, tested, tuned and shared, like a good Unix tool. It can combine the best external tools, NN's own tools, AI models and state machines, with strong type checking and small parts that fit together. A compiler that builds meta-tools from such parts, ahead of time or just when needed, is an idea for later; NN has none yet.

### 2. Meta-Tools Today

- Which exist and how to run them: the rows of [tools\_\_list](../tools__list.md) that say "Meta-tool" or "Smart meta-tool". Examples of meta\_tools with no AI step: change-list-apply (Google Docs edits) and pull\_request\_merge (merges). Examples of smart\_meta\_tools: cold\_read\_change\_list\_write (cold reads), pull\_request\_mini\_agent\_review (a first PR review) and agent\_eval\_run (prompt tests). Their files don't carry the subtypes \_\_meta\_tool and \_\_smart\_meta\_tool yet.
- How they are built: each is its own Python program. No general runner exists yet; [meta\_tools\_\_HLD](./docs/meta_tools__HLD.md) §3 describes one.
- How to write one: [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md).
- When one doesn't pay: open exploration, short chains, and results with so little detail that the calling agent has to read the original files or docs again ([meta\_tools\_\_HLD](./docs/meta_tools__HLD.md) §2.1).

### 3. Rule: Full Permissions Only in Isolation

A meta-tool that runs headless (nobody there to answer) may have full permissions (its agents act without asking for confirmation) only on an isolated machine with no production access. NN's pre-tool hooks run there too, but never replace the isolation. If a hook of any kind blocks a step, the run stops and returns a problem of kind denied to the calling agent.

No machine counts as isolated yet, so no headless meta-tool runs with full permissions. If one needs to, ask identity\_and\_security\_manager, who decides what the machine must pass.

### 4. Ideas from Stripe

- Fetch context before the agent starts. Before a run, Stripe runs MCP tools deterministically over the links in the request, so the agent starts with what it needs. NN's named\_agent\_start does the same: it runs an agent's start-up reads before the session begins. A meta-tool could open the same way: first the fetches whose arguments are already known, then the judgment step.
- Give each agent node its own small box. Blueprint nodes can limit tools, change the system prompt and trim the conversation for their subtask. Stripe says agents do best with a small, curated tool set. NN's mini-agent step could declare its tools, model, max turns, prompt and the earlier outputs it reads.
- Loop on a cheap check before an expensive one. Stripe loops an agent fix step against a local lint step before pushing, allows at most two CI rounds, then hands the branch back to a person. This fix-then-check loop is the one loop worth having in version 1 of the runner. [meta\_tool\_adoption\_\_HLD](./docs/meta_tool_adoption__HLD.md) §7 rules out loops for now, so this is a proposal to revisit.
- Scope rules by path, keep global rules few. Almost all of Stripe's rules attach by directory or file pattern as the agent moves through the code, because global rules fill the context before work starts. Stripe keeps one rule source and syncs it to Cursor and Claude Code formats. NN could keep one source for CLAUDE.md, AGENTS.md and GEMINI.md.
- Limit harm with the environment, not prompts. Minions run with full permissions in isolated devboxes with no production access, so nothing asks for confirmation. The isolation is what makes full permissions safe. NN's rule is in section 3.
- Let projects write their own meta-tools. Stripe teams build custom Blueprints, for example for migrations a codemod can't handle.

### 5. Ideas from Goose

- Inputs checked when loaded. Goose defines a recipe in YAML with typed parameters, checked when it loads: an optional parameter needs a default, a required one must not have one, and every parameter must be used. These checks are on how a recipe declares its parameters, not on the values a caller gives. A meta-tool needs both: its declarations checked when it loads, and the values checked before the first step runs.
- Code-supplied values win. A parent's fixed values for a subrecipe override anything the model fills in. NN could apply the same rule: values from code beat values from a model.
- Success checks as shell commands. After a run, Goose runs shell checks, where exit 0 means success. On failure it runs a cleanup command, resets and retries up to a cap. Stripe's loop differs: it keeps the work and fixes it, where Goose resets and starts again.
- Per-step model and turn limits. Each subrecipe can set its own model and maximum turns, so judgment steps can be pinned to a small model.
- Schema-checked final answers. Goose's response.json\_schema setting checks the final output, as claude --json-schema already does for the answers of NN's mini-agents.

### 6. Proposed Changes to the Runner Design (None in Force)

- Add one bounded loop to version 1 of the runner. A deterministic check runs first. If it fails, a round begins: one judgment fix, then the same check again. The loop stops at the first check that passes. If the second round's check fails, the run returns a problem, and the work stays as the last fix left it. [meta\_tool\_adoption\_\_HLD](./docs/meta_tool_adoption__HLD.md) §7 rules out loops in version 1, so this would change that.
- Each mini-agent step declares its tools, model, max turns, prompt and the earlier outputs it reads.
- Each meta-tool checks how its inputs are declared when it loads, and the values it is given before its first step.
- A meta-tool that has something to fetch starts with those fetches. A fetch that depends on a judgment comes after it.
- If code and a model both supply the same input, the code's value is used.

Sources: [Stripe's Minions, part 1](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents) · [part 2, on Blueprints](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2) · [Goose recipes](https://goose-docs.ai/docs/guides/recipes/) · [Goose recipe reference](https://goose-docs.ai/docs/guides/recipes/recipe-reference) · [Goose subrecipes](https://goose-docs.ai/docs/guides/recipes/subrecipes) · [Goose subrecipes in parallel](https://goose-docs.ai/docs/tutorials/subrecipes-in-parallel) · [Headless Goose](https://goose-docs.ai/docs/tutorials/headless-goose). Goose has moved from block/goose to the aaif-goose organization on GitHub.
