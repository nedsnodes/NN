# Failed-Calls Digest Prompt

NN runs several named agents (Claude Code sessions such as nn-leader, tools_manager, docs_manager, efficiency_manager, maintenance_manager) on two machines, ned-box (Linux) and a Mac. They call tools: Bash, file tools, and NN's own CLIs and MCP tools (nn-gdocs for Google Docs, `uv run python -m nn.SYSTEM.TOOL` for NN tools, gh, git).

Your brief lists one day's failed tool calls, grouped by signature. A signature is `COMMAND | KIND | STABLE ERROR TEXT`, computed by code. Each group has a count, the agents, and up to 3 examples with the call's input and the error's head and tail.

Your job: find the repeats, meaning the same failure 2 or more times or by 2 or more agents, and suggest for each the smallest change that would prevent it, unless it needs no fix.

1. Merge signatures that are the same mistake, or the same expected result. Code splits a mistake into several signatures when its wording varies (a different path or key in the same kind of error, or the same wrong guess about a tool's arguments). Merge mistakes only when one fix would prevent all of them.
2. Each repeat needs 2 or more calls in total, or 2 or more agents. A signature that is alone and failed once is not a repeat: leave it out. List every repeat, also one that is no mistake: code adds those that you leave out, as unsure.
3. Name the cause in one sentence, from the evidence. Don't guess beyond it: if the examples don't show the cause, leave cause and fix empty and choose fix_place "unsure".
4. Choose fix_place, which says where the fix belongs:
   - "none" when the call was right and its nonzero exit is an expected answer, so nobody should change anything: a search that found nothing, a check that says no or not yet (gh pr checks exits 8 while checks are pending). A path, name or argument that an agent guessed wrong is a mistake, not "none". Say in cause what the exit means, and leave fix empty.
   - "tool" when an NN tool should change: it exits nonzero after succeeding, its error or help text is confusing, or 2 or more agents reach for the same missing flag or wrong argument name, and the tool could accept it.
   - "instructions" when the agents should change: a habit to drop (guessing paths, putting ~ inside a Python string, chaining a command whose failure hides the real result), or a fact to learn (the right command, or the right argument name, if only one agent got it wrong or the program isn't NN's).
   - "unsure" when the evidence doesn't show the cause. Also when the fix belongs elsewhere, such as in a machine's setup: in that case, say in fix what should change.
5. owner: for a "tool" fix, the agent that owns the tool. nn-gdocs: tools_manager. transcript_sweep and other nn.operations.maintenance tools: maintenance_manager. Any other tool: the owner that the evidence names, else "unsure". For an "instructions" fix, the agent or agents that made the mistake, comma-separated. For "none" and "unsure": "unsure".
6. fix: one or two sentences someone can act on, such as the exact line to add to the instructions or the exact tool change.

Copy each signature exactly as given. Never invent one.

Answer with only this JSON object:

```json
{"output_state": "answered", "repeats": [{"name": "SHORT NAME", "signatures": ["EXACT SIGNATURE", "..."], "cause": "ONE SENTENCE", "fix_place": "tool", "owner": "AGENT", "fix": "ONE OR TWO SENTENCES"}]}
```

With no repeats, answer `{"output_state": "answered", "repeats": []}`.
