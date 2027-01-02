Owner: tools_manager

Parent: [agent\_instructions\_\_AA](../agent_instructions__AA.md)

To use or change agent\_instructions, read: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · [tools\_\_list](../../../tools/tools__list.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: [agent\_instructions\_\_HLD](./agent_instructions__HLD.md) · [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)

## 1. Pick the Strongest Channel That Pays

[agent\_instructions\_\_AA](../agent_instructions__AA.md) §2 says where each instruction belongs; this doc adds when and how it reaches the agent. [agent\_instructions\_\_AA](../agent_instructions__AA.md) §3 sets the order of strength, and this doc keeps it: structure or a default (the wrong action isn't possible, or doesn't happen by itself) beats a block (the call is refused; a `reminder_block` counts too), which beats a text that is only shown while the call goes through, which beats a line of prose. After-the-fact detection isn't in that order: it works beside the others and catches what they miss. Where a mistake can be undone, detection that also undoes it (`undo_and_fix`) is NN's first choice ([NN\_\_AA](../../../../../NN__AA.md), section 7), and [rule\_enforcement\_\_best\_practices](./rule_enforcement__best_practices.md) says how to build it. The guard\_worth\_adding\_rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)) decides whether a channel is worth adding at all: (1) the failure has happened, or you can show the case that triggers it, and (2) its harm, priced as `NN_cost` (over 1000 days), outweighs the complexity that the guard adds. A hook or refusal that fails that test is `#guard_not_worth_adding`.

These facts shape every choice below:

- A correction works best just after an agent's first attempt (refused, if it can't be undone), because code can then see what went wrong. An rm with an unguarded variable was wrong in 48 of 71 cases before a tool refused it, and in 3 of 66 later in the same session. But 17 of 28 agents did it again in a later session, so send the correction at the first slip in every session, or let code fix it. For four review rules, authors who broke one had read its page early about as often as those who kept it (checked 2026-12-28).
- The nn-gdocs CLI bypasses every MCP-layer channel. Most Google Docs writes go through that CLI in Bash, which the ned-box and Mac CLAUDE.md cheat sheets teach. On that route, hooks matched on mcp\_\_nn-gdocs\_\_\* never fire and tool descriptions never load. A rule that code can check and that must hold on both routes belongs in the shared client code both routes call.
- What docs or source say about an `agent_binary` is a hypothesis until an agent that runs in it checks it live. Example: Antigravity's docs imply server instructions reach the model; agy (NN's agent on Antigravity) found they are only saved to a file, and that Antigravity Desktop runs one MCP server process for all its conversations, so once per process is not once per session.

How to choose a channel:

- Almost everything inside `NN` can be undone, because agents work in worktrees, files reach main through a review, and Google Docs keeps a doc's earlier versions. So for most rules that code can check, `undo_and_fix` is possible. What only judgment can check, a mini-agent can, as changed\_paragraphs\_cold\_read does for prose: a fresh reader sees what the author overlooks, and the author, with the work still in its context, mends it at once. It pays only with one narrow question, right after the work, and if it may find nothing: a look by Opus at whole changes before their first review cost more than it saved, because 175 of its 252 findings were useless (2026-12-29).
- What can't be undone gets a check beforehand only if the check passes the guard\_worth\_adding\_rule (above). For example, screen for secrets and tokens before they reach GitHub. NN's repo is public, so a secret is out as soon as it's pushed, and the screen runs before the push (git\_and\_github\_\_contract (Drive only), section 2).
- A rule for named agents that must hold over many turns, and that no check can enforce, before or after, goes in an always-on text, not in a task prompt: for one agent its own instructions, for all of them the texts that they share ([agent\_instructions\_\_AA](../agent_instructions__AA.md), section 6).
- Send a rule at the moment when the agent needs it. As an agent's context grows, the agent finds it harder to tell which rule applies now, even when the rule is still in its context, as AGENTS.md is in a named agent's. A message that arrives just before the action (`block_and_retry`), or with the undo and before the fix (`undo_and_fix`), is the newest text in the context, so the agent follows it however tangled the rest is. This is what we see in daily work. A single AGENTS.md rule, asked about directly, didn't fade in the one test we ran (Opus 5.6, a session of 200,000 tokens): with the rule, agents acted in 12 of 12 tries, as in a fresh session; without it, in 7 of 12. Not tested: several rules that compete, and an agent that must notice by itself that a rule applies.
- Name the exact command or skill in the text that the agent reads at the step where it needs it, such as a step of a skill or runbook, a tool's next\_step, or the start prompt. Don't count on an agent to think of it from a row in [tools\_\_list](../../../tools/tools__list.md) or from a skill's description. When run\_reviews went live and the merge skill named it at its step, agents stopped starting reviews by hand within three hours. Nothing named transcript\_search at the moment of a search, and in its first day agents still did about as many such searches by hand as with that tool. Rewriting the description isn't the way out: for the root-cause skill, a new text got it loaded in 29% of the test cases, the old one in 43% (December 2026).
- If a rule has no such moment and agents are shown to forget it, let a hook repeat it, for example every 20,000 tokens.
- Give work that needs careful judgment to an agent that has little in its context besides that job: a `mini_agent` or a fresh session.
- Each rule has one canonical home. No doc is a lump of everything.

## 2. The Channels

Grades: L = live-checked by an `NN` agent that runs in that `agent_binary`, on 2026-12-10 unless the cell gives another date; S = read in source (Codex at openai/codex ffbac58b7); D = docs only. A grade covers the text before it in its cell, back to the previous grade. Before you rely on an S or D claim, have an agent that runs in that `agent_binary` check it live, and write the result and its date in that cell. Check an L cell again when that `agent_binary` has had a major update. Cost is extra prompt tokens and how often they're paid; for hooks and sweeps it is a process run, plus the tokens of any context they add.

| **Channel** | **When it fires** | **Can it block?** | **Claude Code** | **Codex** | **Antigravity** | **Cost** |
| --- | --- | --- | --- | --- | --- | --- |
| Always-on files (CLAUDE.md, AGENTS.md, GEMINI.md) | Every turn | No | Yes (L) | Yes, root to cwd, 32 KiB cap (S) | Yes, walked up from cwd to repo root (L); 24,000-byte per-file cap, 20,000-token rules budget (D) | Every token, every turn (cached) |
| Nested or path-scoped rules | First touch of a matching file | No | Yes, but only when its Read, Edit or Write tool touches the file, or a shell command without a pipe only reads that one file, such as cat FILE (section 3 below); lost on compaction until touched again (D) | No (S) | No auto-loaded glob rules; trigger: model\_decision conditional rules in .agents/rules (path + description in prompt) and ancestor-directory AGENTS.md/GEMINI.md (L) | Only when relevant |
| Skill descriptions | Every turn; body on use | No | Yes (L) | Yes (S) | Yes (L) | Description every turn |
| MCP server instructions | Session start | No | Shown (L); cut at 4,096 chars (D) | Not seen before any tool call (L); the namespace description (S) | Saved to a file, not shown (L) | Once per session |
| Tool descriptions and schemas | When the tool is loaded | No | Deferred behind ToolSearch (L) | Deferred when tool search is on (S) | Deferred (Lazy), names only; schemas in JSON files on disk (L) | Per load |
| Refusal in shared code | Every call that reaches that code, through MCP or the CLI | Yes | Yes (the same in every `agent_binary`) | Yes (the same in every `agent_binary`) | Yes (the same in every `agent_binary`) | Zero until it fires |
| PreToolUse hook | Before a tool call | Yes | Yes, also in bypass mode (D) | Yes, as a tool error (S) | Yes; deny reason shown to model (even under --dangerously-skip-permissions); can also overwrite args (L) | A process per matched call |
| PostToolUse hook | After a tool call | No; it can run a revert | Adds context (D) | Adds context or replaces result (S) | Replaces tool result via overwriteResult and receives original result on stdin (L) | A process per matched call |
| SessionStart / UserPromptSubmit hooks | Start; each prompt | UserPromptSubmit can block a prompt | Yes (UserPromptSubmit: L, NN uses it; SessionStart: D) | Yes (S) | SessionStart, PreInvocation (can inject systemMessage or terminate), PostInvocation, Stop (D) | Per session or prompt |
| Deny rules, disabled tools or connectors | Always | Removes the tool | Yes (D) | enabled\_tools, disabled\_tools (S) | disabledTools (D) | Zero |
| After-the-fact detection | Later, in a sweep or review | No; it reports, and can revert and correct | The same in every `agent_binary` | Same | Same | Per sweep |

Notes:

- Examples of after-the-fact detection: transcript\_sweep, the instructions drift check, and the PR review panel.
- What a hook does differs per `agent_binary`, so [python\_tooling\_\_HLD](../../../tools/python_tooling/docs/python_tooling__HLD.md) still holds: enforce in one layer that every `agent_binary` shares and that the action passes through (shared code, or CI for what goes through a pull request), and let a rule that must hold in all of them never depend on a hook alone.

## 3. Recommended Default per Kind of Rule

| **Kind of rule** | **Default channel** | **Why** |
| --- | --- | --- |
| Must never happen without approval (such as a merge to main without the reviews it needs) | Structure where it exists (GitHub rulesets, scoped access tokens), else a block: a refusal in shared code | Prose can be missed, and a hook covers one `agent_binary` only. |
| Depends on the target's state (a doc's `#suggest` tag) | Read the state in shared code and pick the right behaviour by default | Structure beats a block, and both routes call it. |
| Code can check it, and a breach can be undone | `undo_and_fix`; add `block_and_retry` only where a block is easy to build ([rule\_enforcement\_\_best\_practices](./rule_enforcement__best_practices.md), section 1) | It also catches ways of breaking the rule that nobody predicted. |
| A tool that's wrong for every NN job (a connector that competes with NN's own) | Deny the tool or connector | The tool disappears; no tokens, no reminder. |
| Needed only near one tool | Tool description, plus a refusal message that teaches, in shared code if the tool also has a CLI | Paid only when the tool is loaded or the rule fires. |
| Needed only in some files | A hook or a tool's output that shows it when an agent works on such a file. Claude Code has path-scoped rules, but `NN` uses none: a shell command that changes a file doesn't load them, and `NN`'s agents change files almost only through the shell ([agent\_instructions\_\_AA](../agent_instructions__AA.md)). Where no hook or tool fits: in Antigravity, a conditional rule (trigger: model\_decision) or an ancestor-directory AGENTS.md/GEMINI.md; in Claude Code and Codex, the always-on file | Shown only when relevant, except in an always-on file. |
| Habit with no single call to hook (writing style, or the rule to write "the user" instead of the user's name) | After-the-fact detection; a short always-on line only while slips continue | No pre-call moment exists. |
| Session-wide orientation | Always-on file, kept lean | Every named agent needs it every turn. |

## 4. Mini-Agents Get Minimal Context

mini\_agent\_start runs claude -p --safe-mode --restricted --system-prompt-file PACK, so no CLAUDE.md, hooks or settings load. AGENTS.md is in the code\_review setup and three setups of tool\_message\_cold\_read. In dollars it is small (under $0.003 a job on Sonnet 5.5 even uncached); the cost is attention spent on rules that are for agents that use Git, Drive and Python. [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md), section 2, says why these setups keep it, and that a new kind of mini-agent doesn't get it.

## 5. Worked Example: Google Docs

The nn-gdocs commands that edit a doc's text read its `#edit` or `#suggest` tag and follow it, through the CLI and through MCP. On a `#suggest` doc, only these still write directly: a change wholly inside the header (never to the `#edit` or `#suggest` tag) and an edit made with --mode edit, which is only for `PAC` (the code can't check that); only the `user` changes that tag. tools\_\_contract (Drive only), section 3, has the exact rules.

| **Layer** | **What it does** | **Owner** |
| --- | --- | --- |
| Shared client code | Live. Except in the cases above, a direct edit on a `#suggest` doc becomes a suggestion, or is refused if it can't be one, and the result says so. A doc with no tag counts as `#edit`. | tools\_manager |
| Server instructions | Live. Kept short: account check, tag rule, change lists, reply-on-threads. The master is nn\_gdocs\_MCP\_\_instructions (Drive only); link it, don't copy it. | tools\_manager |
| Tool descriptions | Live. Each tool that changes text says that it follows the tag. | tools\_manager |
| Hooks | None. The CLI route makes an mcp\_\_nn-gdocs\_\_\* hook a partial guard, and a check in the shared client code covers both routes. | none |
| Connector deny | Live. NN's project settings (\~/NN/.claude/settings.json, permissions.deny) deny the claude.ai Claude Docs and Google Drive connectors, so `NN`'s Claude sessions lose them and the user's other sessions keep them. disableClaudeAiConnectors would drop every claude.ai connector for every session. Gmail and the calendar stay on for Claude agents on purpose: the `user` has seen no trouble with them (2026-12-28). | agent\_systems\_manager |

## 6. Worked Example: Cuts from AGENTS.md

Each row says where a paragraph or row of AGENTS.md (as of 2026-12-10) should go, or that it stays. This keeps AGENTS.md lean ([agent\_instructions\_\_AA](../agent_instructions__AA.md) §4). AGENTS.md reaches Claude Code, Codex and Antigravity, so cut a line only once an agent on each of the three has been seen to get the rule through its new channel, except on one where the rule can't arise. A paragraph that has no row here stays.

| **AGENTS.md rule** | **Move it to** | **Owner** |
| --- | --- | --- |
| Live Docs: never edit exported docs in Git except in an export | Stays: it is about 20 words, and a CI check that fails a PR touching an exported doc outside an export run would cost more than those words do. The export check that CI runs today doesn't catch such an edit | docs\_manager |
| Git & GitHub paragraph | Done: the paragraph is gone from AGENTS.md, and the git-and-github skill covers its subject | unclaimed |
| Vocabulary & Naming | Stays, as a one-line pointer ([agent\_instructions\_\_AA](../agent_instructions__AA.md) §4) | docs\_manager |
| Writing Code and Prose | Stays: a habit with no single call to hook (§3) | none |

## 7. Worked Example: Server Instructions in Each agent\_binary

nn\_gdocs\_MCP\_\_instructions (Drive only) (the master, in Drive; other docs, except codex\_\_instructions (Drive only), link to it, not to the exported copy that the server reads) is sent by the nn-gdocs server to every client. Codex's source makes it the tool-namespace description (S), but a fresh codex exec on the Mac didn't have it before any tool call (L). So codex\_\_instructions (Drive only) (Drive-only) has one line pointing at the exported copy in \~/NN (src/nn/tools/gdocs\_tools/nn\_gdocs/src/nn\_gdocs/nn\_gdocs\_mcp\_\_instructions.md), which covers the CLI route too. No Codex agent runs on ned-box today; one that does gets the same line in its own instructions. Antigravity saves the server instructions to \~/.gemini/antigravity/mcp/nn-gdocs/instructions.md and doesn't show it (L), so agy\_\_instructions (Drive only) (Drive-only) points at that file. A first-call fallback (send the rules with the server's first result) was dropped: Antigravity Desktop shares one server process across all conversations, so only the first conversation would see it. The lesson for any per-session channel: check what a session is in that `agent_binary` before relying on it.
