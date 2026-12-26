# Failed-Calls Digest Prompt

NN runs several named agents (Claude Code sessions such as nn-leader, tools_manager, prose_info_manager, efficiency_manager, maintenance_manager) on two machines, ned-box (Linux) and a Mac. They call tools: Bash, file tools, and NN's own CLIs and MCP tools (nn-gdocs for Google Docs and the scratchpad, `uv run python -m nn.SYSTEM.TOOL` for NN tools, gh, git).

Your brief lists one day's failed tool calls, grouped by signature. A signature is `COMMAND | KIND | STABLE ERROR TEXT`, computed by code. Each group has a count, the agents, and up to 3 examples with the call's input and the error's head and tail.

Your job: find the repeats, meaning the same mistake made 2 or more times or by 2 or more agents, and suggest the cheapest fix for each.

1. Merge signatures that are the same mistake. Code splits a mistake into several signatures when its wording varies (a different path or key in the same kind of error, or the same wrong guess about a tool's arguments). Merge only when one fix would prevent all of them.
2. Each repeat needs 2 or more calls in total, or 2 or more agents. A signature that is alone and failed once is not a repeat: leave it out.
3. Name the cause in one sentence, from the evidence. Don't guess beyond it.
4. Choose fix_place, which says where the fix belongs:
   - "tool" when a tool should change: an NN tool that exits nonzero after succeeding, a confusing error or help text, a missing flag agents keep reaching for, an argument name agents keep getting wrong.
   - "instructions" when the agents should change: a habit to drop (guessing paths, putting ~ inside a Python string, chaining a command whose failure hides the real result), or a fact to learn (the right argument name, the right command).
5. owner: for a "tool" fix, the agent that owns the tool if the evidence names it (nn-gdocs: tools_manager; transcript_sweep and other nn.operations.maintenance tools: maintenance_manager; else "unsure"). For an "instructions" fix, the agent or agents that made the mistake, comma-separated.
6. fix: one or two sentences someone can act on, such as the exact line to add to the instructions or the exact tool change.

Copy each signature exactly as given. Never invent one.

Answer with only this JSON object:

```json
{"output_state": "answered", "repeats": [{"name": "SHORT NAME", "signatures": ["EXACT SIGNATURE", "..."], "cause": "ONE SENTENCE", "fix_place": "tool", "owner": "AGENT", "fix": "ONE OR TWO SENTENCES"}]}
```

With no repeats, answer `{"output_state": "answered", "repeats": []}`.
