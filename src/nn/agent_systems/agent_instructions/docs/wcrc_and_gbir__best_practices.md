Parent: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · Exports To: src/nn/agent\_systems/agent\_instructions/docs/wcrc\_and\_gbir\_\_best\_practices.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T04:40Z

Related: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · [python\_tooling\_\_HLD](../../../tools/python_tooling/docs/python_tooling__HLD.md) · [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md) · [tools\_\_list](../../../tools/tools__list.md) · [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)

## 1. Pick the Strongest Channel That Pays

agent\_instructions\_\_AA §2 says where each instruction belongs; this doc adds when and how it reaches the agent. Its §3 sets the order of strength, and this doc keeps it: structure or a default beats a block, a block beats a reminder, and any of those beats a line of prose. The 2-condition guard rule (NN\_glossary) decides whether a channel is worth adding at all: the failure has happened or is predictable, and its harm over the days left outweighs the complexity. A hook or refusal that fails that test is #not\_worth\_checking.

Two facts shape every choice below:

- The nn-gdocs CLI bypasses every MCP-layer channel. Most Google Docs writes go through that CLI in Bash, which the ned-box and Mac CLAUDE.md cheat sheets teach. On that route, hooks matched on mcp\_\_nn-gdocs\_\_\* never fire and tool descriptions never load. A rule that code can check and that must hold on both routes belongs in the shared client code both routes call.
- A harness fact from docs or source is a hypothesis until an agent on that harness checks it live. Example: Antigravity's docs imply server instructions reach the model; agy found they are only saved to a file, and that Antigravity Desktop runs one MCP server process for all its conversations, so once per process is not once per session.

## 2. The Channels

Grades: L = live-checked by an NN agent on that harness, 2026-12-10; S = read in source (Codex at openai/codex ffbac58b7); D = docs only. Cost is extra prompt tokens and how often they're paid; for hooks and sweeps it is a process run, plus the tokens of any context they add. Gemini CLI is left out: no NN agent runs on it.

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
| SessionStart / UserPromptSubmit hooks | Start; each prompt | UserPromptSubmit can block a prompt | Yes (L: NN uses UserPromptSubmit) | Yes (S) | SessionStart, PreInvocation (can inject systemMessage or terminate), PostInvocation, Stop (D) | Per session or prompt |
| Deny rules, disabled tools or connectors | Always | Removes the tool | Yes (D) | enabled\_tools, disabled\_tools (S) | disabledTools (D) | Zero |
| After-the-fact detection | Later, in a sweep or review | Corrects, can revert | Harness-independent | Same | Same | Per sweep |

Notes:

- After-the-fact detection means NN's sweeps and reviews: transcript\_sweep, the instructions drift check, and the PR review panel.
- MCP proxying (an NN server that runs a third-party server as its own child process, so the inner one is never registered) puts a server's tools behind our refusals and descriptions. It doesn't help the CLI route.
- A hook's semantics differ per harness, so python\_tooling\_\_HLD still holds: enforce in one layer every harness shares (code, CI), and treat hooks as optional speed-ups. Codex and Antigravity now have hooks, which makes per-harness hooks possible but not shared.

## 3. Recommended Default per Kind of Rule

| **Kind of rule** | **Default channel** | **Why** |
| --- | --- | --- |
| Must never happen (hard stops, merge gate) | Structure: GitHub rulesets, scoped access tokens, a refusal in shared code | Prose can be missed, and a hook covers one harness only. |
| Depends on the target's state (a doc's #suggest tag) | Read the state in shared code and pick the right behaviour by default | Structure beats a block, and both routes call it. |
| A tool that's wrong for every NN job (a connector that competes with NN's own) | Deny the tool or connector | The tool disappears; no tokens, no reminder. |
| Needed only near one tool | Tool description, plus a refusal message that teaches, in shared code if the tool also has a CLI | Paid only when the tool is loaded or the rule fires. |
| Needed only in some files | A path-scoped rule where the harness has one (Claude Code paths), a conditional rule (Antigravity trigger: model\_decision) or ancestor-directory AGENTS.md/GEMINI.md, else the always-on file | Shown only when relevant. |
| Habit with no single call to hook (writing style, "the user") | After-the-fact detection; a short always-on line only while slips continue | No pre-call moment exists. |
| Session-wide orientation | Always-on file, kept lean | Every named agent needs it every turn. |

## 4. Mini-Agents Get Minimal Context

mini\_agent\_start runs claude -p --safe-mode --restricted --system-prompt-file PACK, so no CLAUDE.md, hooks or settings load. That is already minimal by structure: a mini-agent gets only the files its setup lists. AGENTS.md (493 words, about 660 tokens) is in the code\_review, cold\_read and public\_name\_vetting setups. In dollars it is small (under $0.003 a job on Sonnet 5.5 even uncached); the cost is attention on rules a read-only job can't break. glossary\_tiers\_\_HLD (Drive only) (owner prose\_info\_manager) proposes dropping AGENTS.md from these setups and giving each mini-agent only the glossary rows it needs, each change gated on an A/B test. This doc defers to it and proposes nothing more here.

## 5. Worked Example: Google Docs

Today change-list-apply reads the doc's tag and picks edit or suggest. The single-change tools (gdocs\_edit\_\*, gdocs\_suggest\_\*, and edit-replace and edit-insert in the CLI) take the mode from the tool's name and don't read the tag, so the server instructions have to tell agents to check it.

| **Layer** | **Proposal** | **Owner** |
| --- | --- | --- |
| Shared client code | Single-change writes read the tag and pick the mode, as change-list-apply does. A direct edit on a #suggest doc becomes a suggestion, and the result says so; a suggestion on an #edit doc stays a suggestion; a doc with no tag counts as #edit. An explicit --mode edit override would exist only for direct edits the user has approved on #suggest docs, such as an approved bulk formatting sweep across #suggest docs, and the run says so on the scratchpad. The new code must honour the exceptions in gdocs\_tools\_\_runbook §1: direct appends to the agent scratchpads, direct status updates on user\_tasks\_\_list, and suggestions only on the manifesto (What is NedsNodes (NN)). No direct edit on a #suggest doc has been seen yet; the failure is predicted, and the fix is cheap because the tag code exists. | tools-manager |
| Server instructions | Keep them short: account check, tag rule, change lists, reply-on-threads. The master is NN nn-gdocs MCP\_\_instructions; link it, don't copy it. | tools-manager |
| Tool descriptions | Each single-change tool says it reads the tag once the client change lands; until then, it says it doesn't. | tools-manager |
| Hooks | None. The CLI route makes an mcp\_\_nn-gdocs\_\_\* hook a partial guard, and the client change covers both routes. | none |
| Connector deny | On 2026-12-10 a tools-manager session on ned-box listed claude.ai Claude Docs tools, whose server instructions say to make docs there (L). Deny them in NN's project settings (\~/NN/.claude/settings.json, permissions.deny: mcp\_\_claude\_ai\_Claude\_Docs), so NN sessions lose them and the user's other sessions keep them; disableClaudeAiConnectors would drop every claude.ai connector for every session. On the Mac, deny the claude.ai Google Drive connector the same way, unless an NN agent there needs it. | agent-ops-manager |

## 6. Worked Example: Cuts from AGENTS.md

Each row moves a paragraph or row of main's AGENTS.md (2026-12-10) out of the always-on file, which keeps AGENTS.md lean (agent\_instructions\_\_AA §4). AGENTS.md reaches Claude Code, Codex and Antigravity, so cut a line only once its new channel is live on all three, or the rule can't arise on the ones without it.

| **AGENTS.md rule** | **Move it to** | **Owner** |
| --- | --- | --- |
| Live Docs: never edit exported docs in Git except in an export | A CI check that fails a PR touching an exported doc outside an export run (every harness goes through CI); check first whether the export drift check already does this | prose\_info\_manager |
| Git & GitHub paragraph | The Git and GitHub meta-tool (agent\_tasks\_\_list row git-github-meta-tool, NN issue 86); keep one pointer line | unclaimed |
| Google Docs paragraph (account check, #edit/#suggest) | The tag check in shared client code (§5) plus the server instructions and the Codex and Antigravity pointers (§7); cut once agy and codex confirm a new session sees the rules | tools-manager |
| Vocabulary & Naming | Whatever glossary\_tiers\_\_HLD decides | prose\_info\_manager |
| Writing Code and Prose | Stays: a habit with no single call to hook (§3) | none |
| Router row 'Edit or create Google Docs' | The same pointers as the Google Docs paragraph; drop it with that paragraph | prose\_info\_manager |
| The other router rows | Skills, or a question to documentation-expert (agent\_tasks\_\_list row router-rows-to-skills) | unclaimed |

## 7. Worked Example: Server Instructions Across Harnesses

NN nn-gdocs MCP\_\_instructions (a Drive-only master) is sent by the nn-gdocs server to every client. Claude Code shows it at session start (L). Codex's source makes it the tool-namespace description (S), but a fresh codex exec on the Mac didn't have it before any tool call (L, nn-leader), likely because Codex defers MCP tools until it searches for them. So NN Mac Codex AGENTS.md\_\_instructions (Drive-only) has one line pointing at the exported copy in the nn-gdocs repo (src/nn\_gdocs/nn\_gdocs\_mcp\_\_instructions.md); a fresh codex exec, asked what to do before its first nn-gdocs call, read that file and quoted it (L, nn-leader). That costs about 40 tokens a turn, and it covers the CLI route too. No Codex agent runs on ned-box today; one that does gets the same line in its own instructions. Copying the essentials into every tool description would cost more, and Codex would see them only after finding a tool. Antigravity saves the server instructions to \~/.gemini/antigravity/mcp/nn-gdocs/instructions.md and doesn't show it (L), so NN agy GEMINI.md\_\_instructions (Drive-only) points at that file. A first-call fallback (send the rules with the server's first result) was dropped: Antigravity Desktop shares one server process across all conversations, so only the first conversation would see it. The lesson for any per-session channel: check what a session is on that host before relying on it.

WCRC and IBIR in Full

This is the full explanation from the old NN\_glossary, moved here on 2026-12-22. The glossary keeps a short definition.

WCRC: A method to reliably deliver instructions or rules to agents. We watch what is happening. If it’s not what we want, the system detects the change, removes it, and runs the correct command. E.G. If you want names to follow a name rule, watch for file changes (using inotifywait, fswatch, or check the file's SHA), check that those changes follow the project’s rules and recommendations, revert if the action did not follow the rules, and correct using the right prompt, tool or meta-tool, or mini-agent. WCRC  = Watch, Check, Revert, Correct. WCRC can enforce big rulebooks for big projects. WCRC is safe and secure because NN, like most software development projects, is isolated from the outside world (especially public files, messages, bills, accounts, secrets), until the changes pass a final review. Unfortunately, since AIs have been trained to not do anything that an evaluator might flag as insecure, they fight using WCRC, even when IBIR can’t handle the job. WCRC can be paired to IBIR to ensure edge cases do not slip through un-corrected.

IBIR: A method of giving instructions or rules to an agent before they complete their action. It is not reliable as it is impossible to predict all ways an agent may implement an action. For a more reliable solution use WCRC. IBIR intercepts a file read using a path-scoped rule or tool evocation using a pre-tool hook, blocks the action using one of 4 kinds of pre-action blocks (hard, reminder, soft, user), inserts the instructions, rule or reminder, and tells the agent to retry. IBIR  = Intercept, Block, Instruct, Retry. Since agents have many ways to perform actions, IBIR may not trigger, it might be triggered even when it’s not relevant to the action the agent was going to perform. We use a good command line parse to help IBIR intercept more potential rule violations, but there are many ways to do almost anything on a computer (including deleting files, as hackers have learned) so it is not reliable.
