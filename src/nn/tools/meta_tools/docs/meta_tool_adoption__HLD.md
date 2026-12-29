Owner: meta_tools_manager

Parent: [meta\_tools\_\_AA](../meta_tools__AA.md)

To use or change meta\_tool\_adoption, read: [meta\_tools\_\_AA](../meta_tools__AA.md)

To change how meta\_tool\_adoption itself works (its rules, code or tests), also read: [meta\_tools\_\_HLD](./meta_tools__HLD.md)

---

Scope: how an agent comes to use a meta-tool at the moment of need: code or a hook starts it, the agent writes a plan, or the agent picks a saved one. Which meta-tools to build is in [meta\_tools\_\_HLD](./meta_tools__HLD.md) §4.

## 1. The Rules

- Have code start every sequence that it can. Where code can't start it, use the first of the other ways in §3 that fits, because agents don't reliably pick a saved meta-tool by its name alone ([meta\_tools\_\_HLD](./meta_tools__HLD.md) §4.1). If that way isn't a skill, a job on agent\_jobs\_\_list (Drive only) gets a skill as well.
- Keep a plan that an agent has just written read-only, because a wrong step that writes costs far more than one that reads (§3). A saved, tested meta-tool may write.
- For a few read-only steps, a plan pays even when it is usually wrong (§3).
- Don't build meta-tools from mined chains of tool calls, because most sequences of tools never come back. Start from jobs that repeat (agent\_jobs\_\_list (Drive only)).

## 2. Plan Format

A plan is a JSON list of typed steps, in which a step can read an earlier step's result and a guard can stop the run. The runner ([meta\_tools\_\_HLD](./meta_tools__HLD.md) §3, not built) would run the steps in order, in one call, stop at the first guard that fires or the first error, and return the named outputs or the problem. A saved, tested plan is one kind of meta-tool; today's are Python programs. The details wait until the runner is needed.

## 3. When Planning Pays and How an Agent Learns It

A removed turn is priced at $0.045 here: a short follow-up turn on ned-box (2026-12-10). When turns cost more, a chain pays at a slightly lower success rate.

Break-even: a read-only chain pays when each step, given that the ones before it went as planned, does so too at least 11% of the time for 2 steps, 18% for 3 and 24% for 4. (The saving is $0.045 for each turn removed; the cost is $0.0005 of output for each planned step and $0.0046 for each planned step that never runs.) A chain of 2 steps that writes, where a wrong step costs a $0.40 redo, needs 90%. If a guard stops it before a wrong write, the read-only figures apply again. Don't ask an agent to plan a whole job ahead: on PR reviews, agents foresaw about a third of their later steps, and over half of the steps they planned never happened (checked 2026-12-25).

Four ways to get a meta-tool used, the most reliable first:

1. Code starts the sequence. The example to copy is the start preload: named\_agent\_start runs an agent's start-up reads before its session begins, and the agent chooses nothing. Preload only what the agent will need, because a larger first prompt makes every later turn dearer.
2. A pre-tool hook. It sees a tool call that a meta-tool would do better and tells the agent which one to use, and the agent changes its call.
3. A prompt rule, placed where it applies. Don't add one that tells agents to join read-only steps: they already join the steps they can, and the rule saved nothing on look-up jobs (tested on Opus, 2026-12-26).
4. A skill that starts the meta-tool, which the agent picks by the skill's description. Each 100 tokens of description, loaded in every session, cost about $0.05 a day (2026-12), and more as NN's spend grows.

## 4. What Not to Build

- No interpreter for now, which means a runner for plans that agents have just written. The shell already does that job: it runs everywhere, NN's hooks check it, and it can call nn-gdocs, gh and git. It can't call tools that exist only as MCP tools or inside Claude Code, and nothing makes it read-only, so the agent itself has to keep its plan read-only (§1).
- No compiler that saves agents' plans, and no standing trace miner. The commands that agents write hardly ever repeat.
- No meta-tool for exploration ([meta\_tools\_\_HLD](./meta_tools__HLD.md) §2.1).
- No meta-tool that writes without a guard.

Look at an interpreter again if agents come to run long read-only sequences that a shell command can't hold. If it is built, ask identity\_and\_security\_manager how to keep it read-only.
