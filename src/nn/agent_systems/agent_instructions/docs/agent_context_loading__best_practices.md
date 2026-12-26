Parent: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · Exports To: src/nn/agent\_systems/agent\_instructions/docs/agent\_context\_loading\_\_best\_practices.md · Owner: tools\_manager · Status: #raw · #edit · #last\_fast\_review: 2026-12-26T06:47Z · #last\_full\_review: 2026-12-26T04:41Z · #last\_edit: 2026-12-26T11:23Z

Related: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · [python\_tooling\_\_HLD](../../../tools/python_tooling/docs/python_tooling__HLD.md) · [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md) · [tools\_\_list](../../../tools/tools__list.md) · [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)

## 1. Pick the Strongest Channel That Pays

[agent\_instructions\_\_AA](../agent_instructions__AA.md) §2 says where each instruction belongs; this doc adds when and how it reaches the agent. [agent\_instructions\_\_AA](../agent_instructions__AA.md) §3 sets the order of strength, and this doc keeps it: structure or a default (the wrong action isn't possible, or doesn't happen by itself) beats a block (the call is refused), a block beats a reminder (text is shown, and the call goes through), and any of those beats a line of prose. After-the-fact detection isn't in that order: it works beside the others, catches what they miss, and suits anything that can be reverted. The guard\_worth\_adding\_rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)) decides whether a channel is worth adding at all: the failure has happened or is predictable, and its harm over the days left outweighs the complexity. A hook or refusal that fails that test is `#not_worth_checking`.

Two facts shape every choice below:

- The nn-gdocs CLI bypasses every MCP-layer channel. Most Google Docs writes go through that CLI in Bash, which the ned-box and Mac CLAUDE.md cheat sheets teach. On that route, hooks matched on mcp\_\_nn-gdocs\_\_\* never fire and tool descriptions never load. A rule that code can check and that must hold on both routes belongs in the shared client code both routes call.
- A harness fact from docs or source is a hypothesis until an agent on that harness checks it live. Example: Antigravity's docs imply server instructions reach the model; agy (NN's agent on Antigravity) found they are only saved to a file, and that Antigravity Desktop runs one MCP server process for all its conversations, so once per process is not once per session.

The user's words on choosing a channel:

- After-the-fact checks (2026-12-25): "the after the fact one's actually the most powerful, and almost always things can be reverted because the agents typically work in the work tree, and the files have to get pushed to main through a review process."
- What can't be undone (2026-12-25): "Perhaps there's some secrets and tokens that they can actually be undone up to the point they get into Git, or GitHub. So as long as we screen them there." NN's repo is public, so a secret is out as soon as it's pushed, and the screen runs before the push (git\_and\_github\_\_contract (Drive only), section 2).
- Always-on files (2026-12-10): "Things which are persistent should be in Claude and not in an instructions, persistent over many, many, many turns." That is: in an always-on file such as CLAUDE.md, not in a task prompt.
- Start instructions (2026-12-25): "If an agent is given some instructions at the start and then uses them, it kind of reminds itself. So those start instructions can last a pretty long time".
- One home for each rule (2026-12-25): "One doc should not be a lump of everything. Everything has to have a canonical location."

## 2. The Channels

Grades: L = live-checked by an NN agent on that harness, on 2026-12-10 unless the cell gives another date; S = read in source (Codex at openai/codex ffbac58b7); D = docs only. Before you rely on an S or D cell, check it live, and write the result and its date in that cell. Check an L cell again when that harness has had a major update. Cost is extra prompt tokens and how often they're paid; for hooks and sweeps it is a process run, plus the tokens of any context they add. Gemini CLI is left out: no NN agent runs on it.

| **Channel** | **When it fires** | **Can it block?** | **Claude Code** | **Codex** | **Antigravity** | **Cost** |
| --- | --- | --- | --- | --- | --- | --- |
| Always-on files (CLAUDE.md, AGENTS.md, GEMINI.md) | Every turn | No | Yes (L) | Yes, root to cwd, 32 KiB cap (S) | Yes, walked up from cwd to repo root (L); 24,000-byte per-file cap, 20,000-token rules budget (D) | Every token, every turn (cached) |
| Nested or path-scoped rules | First touch of a matching file | No | Yes; lost on compaction until touched again (D) | No (S) | No auto-loaded glob rules; trigger: model\_decision conditional rules in .agents/rules (path + description in prompt) and ancestor-directory AGENTS.md/GEMINI.md (L) | Only when relevant |
| Skill descriptions | Every turn; body on use | No | Yes (L) | Yes (S) | Yes (L) | Description every turn |
| MCP server instructions | Session start | No | Shown (L); cut at 4,096 chars (D) | Not seen before any tool call (L); the namespace description (S) | Saved to a file, not shown (L) | Once per session |
| Tool descriptions and schemas | When the tool is loaded | No | Deferred behind ToolSearch (L) | Deferred when tool search is on (S) | Deferred (Lazy), names only; schemas in JSON files on disk (L) | Per load |
| Refusal in shared code | Every call through NN's tools, MCP and CLI | Yes | Yes (harness-independent) | Yes (harness-independent) | Yes (harness-independent) | Zero until it fires |
| PreToolUse hook | Before a tool call | Yes | Yes, also in bypass mode (D) | Yes, as a tool error (S) | Yes; deny reason shown to model (even under --dangerously-skip-permissions); can also overwrite args (L) | A process per matched call |
| PostToolUse hook | After a tool call | No; it can run a revert (a post-block) | Adds context (D) | Adds context or replaces result (S) | Replaces tool result via overwriteResult and receives original result on stdin (L) | A process per matched call |
| SessionStart / UserPromptSubmit hooks | Start; each prompt | UserPromptSubmit can block a prompt | Yes (UserPromptSubmit: L, NN uses it; SessionStart: D) | Yes (S) | SessionStart, PreInvocation (can inject systemMessage or terminate), PostInvocation, Stop (D) | Per session or prompt |
| Deny rules, disabled tools or connectors | Always | Removes the tool | Yes (D) | enabled\_tools, disabled\_tools (S) | disabledTools (D) | Zero |
| After-the-fact detection | Later, in a sweep or review | Corrects, can revert | Harness-independent | Same | Same | Per sweep |

Notes:

- After-the-fact detection means NN's sweeps and reviews. When it also reverts and corrects, it is `WCRC` (explained at the end). Examples: transcript\_sweep, the instructions drift check, and the PR review panel.
- MCP proxying (an NN server that runs a third-party server as its own child process, so the inner one is never registered) puts a server's tools behind our refusals and descriptions. It doesn't help the CLI route.
- A hook's semantics differ per harness, so [python\_tooling\_\_HLD](../../../tools/python_tooling/docs/python_tooling__HLD.md) still holds: enforce in one layer every harness shares (code, CI), and treat hooks as optional speed-ups. Codex and Antigravity now have hooks, which makes per-harness hooks possible but not shared.

## 3. Recommended Default per Kind of Rule

| **Kind of rule** | **Default channel** | **Why** |
| --- | --- | --- |
| Must never happen without approval (such as a merge to main without the reviews it needs) | Structure where it exists (GitHub rulesets, scoped access tokens), else a block: a refusal in shared code | Prose can be missed, and a hook covers one harness only. |
| Depends on the target's state (a doc's `#suggest` tag) | Read the state in shared code and pick the right behaviour by default | Structure beats a block, and both routes call it. |
| A tool that's wrong for every NN job (a connector that competes with NN's own) | Deny the tool or connector | The tool disappears; no tokens, no reminder. |
| Needed only near one tool | Tool description, plus a refusal message that teaches, in shared code if the tool also has a CLI | Paid only when the tool is loaded or the rule fires. |
| Needed only in some files | A path-scoped rule where the harness has one (Claude Code paths), a conditional rule (Antigravity trigger: model\_decision) or ancestor-directory AGENTS.md/GEMINI.md. Codex has none of these, so there it goes in the always-on file | Shown only when relevant, except in an always-on file. |
| Habit with no single call to hook (writing style, or the rule to write "the user" instead of the user's name) | After-the-fact detection; a short always-on line only while slips continue | No pre-call moment exists. |
| Session-wide orientation | Always-on file, kept lean | Every named agent needs it every turn. |

## 4. Mini-Agents Get Minimal Context

mini\_agent\_start runs claude -p --safe-mode --restricted --system-prompt-file PACK, so no CLAUDE.md, hooks or settings load. That is already minimal by structure: a mini-agent gets only the files its setup lists. AGENTS.md (493 words, about 660 tokens) is in the code\_review and `cold_read` setups. In dollars it is small (under $0.003 a job on Sonnet 5.5 even uncached); the cost is attention spent on rules that are for agents that use Git, Drive and Python. [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md), section 2, plans to drop AGENTS.md from these setups, one setup at a time, with the checks in its section 5.

## 5. Worked Example: Google Docs

The nn-gdocs commands that edit a doc's text read its `#edit` or `#suggest` tag and follow it, through the CLI and through MCP. On a `#suggest` doc, only these still write directly: a change wholly inside the header (never to the `#edit` or `#suggest` tag), entry-post and archive-entries, and an edit made with --mode edit, which needs the user's approval. tools\_\_contract (Drive only), section 3, has the exact rules. The table shows which layer does what.

| **Layer** | **What it does** | **Owner** |
| --- | --- | --- |
| Shared client code | Live. Except in the cases above, a direct edit on a `#suggest` doc becomes a suggestion, or is refused if it can't be one, and the result says so. A doc with no tag counts as `#edit`. --mode edit is only for direct edits that the user has approved on a `#suggest` doc. | tools\_manager |
| Server instructions | Live. Kept short: account check, tag rule, change lists, reply-on-threads. The master is nn\_gdocs\_MCP\_\_instructions (Drive only); link it, don't copy it. | tools\_manager |
| Tool descriptions | Live. Each tool that changes text says that it follows the tag. | tools\_manager |
| Hooks | None. The CLI route makes an mcp\_\_nn-gdocs\_\_\* hook a partial guard, and the client change covers both routes. | none |
| Connector deny | Live. NN's project settings (\~/NN/.claude/settings.json, permissions.deny) deny the claude.ai Claude Docs and Google Drive connectors, so NN sessions lose them and the user's other sessions keep them. disableClaudeAiConnectors would drop every claude.ai connector for every session. | agent\_systems\_manager |

## 6. Worked Example: Cuts from AGENTS.md

Each row says where a paragraph or row of AGENTS.md (as of 2026-12-10) should go, or that it stays. This keeps AGENTS.md lean ([agent\_instructions\_\_AA](../agent_instructions__AA.md) §4). AGENTS.md reaches Claude Code, Codex and Antigravity, so cut a line only once an agent on each of the three has been seen to get the rule through its new channel, except on one where the rule can't arise. A paragraph that has no row here stays.

| **AGENTS.md rule** | **Move it to** | **Owner** |
| --- | --- | --- |
| Live Docs: never edit exported docs in Git except in an export | A CI check that fails a PR touching an exported doc outside an export run (every harness goes through CI). It wouldn't catch a local edit that never reaches a pull request, and the rule that Drive is the source of truth stays in AGENTS.md. Check first whether the export drift check already does this | prose\_info\_manager |
| Git & GitHub paragraph | Done: the paragraph is gone from AGENTS.md, and the git-and-github skill covers its subject | unclaimed |
| Vocabulary & Naming | Stays, as a one-line pointer ([agent\_instructions\_\_AA](../agent_instructions__AA.md) §4) | prose\_info\_manager |
| Writing Code and Prose | Stays: a habit with no single call to hook (§3) | none |
| The rows of the "Before You Do X, Read Y" table | Skills, or a question to documentation-expert (agent\_tasks\_\_list (Drive only) row router-rows-to-skills). The row that says how to ask documentation-expert stays | unclaimed |

## 7. Worked Example: Server Instructions Across Harnesses

nn\_gdocs\_MCP\_\_instructions (Drive only) (the master, in Drive; link to it, not to the exported copy that the server reads) is sent by the nn-gdocs server to every client. Claude Code shows it at session start (L). Codex's source makes it the tool-namespace description (S), but a fresh codex exec on the Mac didn't have it before any tool call (L, nn-leader), likely because Codex defers MCP tools until it searches for them. So codex\_\_instructions (Drive only) (Drive-only) has one line pointing at the exported copy in \~/NN (src/nn/tools/gdocs\_tools/nn\_gdocs/src/nn\_gdocs/nn\_gdocs\_mcp\_\_instructions.md); a fresh codex exec, asked what to do before its first nn-gdocs call, read that file and quoted it (L, nn-leader). It was asked outright, so this doesn't show that an agent busy with another task reads the file. That costs about 40 tokens a turn, and it covers the CLI route too. No Codex agent runs on ned-box today; one that does gets the same line in its own instructions. Copying the essentials into every tool description would cost more, and Codex would see them only after finding a tool. Antigravity saves the server instructions to \~/.gemini/antigravity/mcp/nn-gdocs/instructions.md and doesn't show it (L), so agy\_\_instructions (Drive only) (Drive-only) points at that file. A first-call fallback (send the rules with the server's first result) was dropped: Antigravity Desktop shares one server process across all conversations, so only the first conversation would see it. The lesson for any per-session channel: check what a session is on that harness before relying on it.

`WCRC` and `IBIR` in Full

This is the full explanation of the two methods. [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) has a short definition.

`WCRC`: A method to reliably deliver instructions or rules to agents. We watch what is happening. If it’s not what we want, the system detects the change, removes it, and runs the correct command. E.G. If you want names to follow a name rule, watch for file changes (using inotifywait, fswatch, or check the file's SHA), check that those changes follow the project’s rules and recommendations, revert if the action did not follow the rules, and correct using the right prompt, tool or meta-tool, or mini-agent. `WCRC`  = Watch, Check, Revert, Correct. Correct only once: if the result breaks the rule again, or if the revert fails or would undo someone else's change, stop and message the owner of the file or doc. `WCRC` can enforce big rulebooks for big projects. `WCRC` is safe and secure because NN, like most software development projects, is isolated from the outside world (especially public files, messages, bills, accounts, secrets), until the changes pass a final review. That covers work on a branch. An action that can't be undone, such as sending a message, spending money or deleting something for good, needs a block beforehand. A live Google Doc is in between: its old version can be restored, but readers see the wrong text until then. Unfortunately, since AIs have been trained to not do anything that an evaluator might flag as insecure, they resist building `WCRC`, even when `IBIR` can’t handle the job. So when `IBIR` would miss cases, propose `WCRC`. `WCRC` can be paired to `IBIR` to ensure edge cases do not slip through un-corrected.

`IBIR`: A method of giving instructions or rules to an agent before they complete their action. It is not reliable as it is impossible to predict all ways an agent may implement an action. For a more reliable solution use `WCRC`. `IBIR` intercepts a tool call using a pre-tool hook or a check in shared code (a path-scoped rule only shows its text when a file is read, so it can't block), blocks the action using one of 4 kinds of pre-action blocks (hard, reminder, soft, user), inserts the instructions, rule or reminder, and tells the agent what to do next: usually to retry; after a hard block, to reach the goal another way; after a block that only the user can clear, to ask the user. `IBIR`  = Intercept, Block, Instruct, Retry. Since agents have many ways to perform actions, `IBIR` may not trigger, it might be triggered even when it’s not relevant to the action the agent was going to perform. We use a good command line parse to help `IBIR` intercept more potential rule violations, but there are many ways to do almost anything on a computer (including deleting files, as hackers have learned) so it is not reliable.
