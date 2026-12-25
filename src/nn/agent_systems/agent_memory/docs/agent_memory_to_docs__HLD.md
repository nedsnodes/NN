Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_memory/docs/agent\_memory\_to\_docs\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:48Z · #last\_fast\_review: 2026-12-25T06:48Z · #last\_full\_review: pending

Related: [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md) · [agent\_instructions\_\_AA](../../agent_instructions/agent_instructions__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md) · [NN AGENTS.md](../../../../../AGENTS.md)

---

This page plans how to move every rule now held in harness memory into places the user can see, edit and enforce, and then turn harness memory off. It covers Claude Code's auto-memory first, because that is where the rules are today. Codex and agy have their own stores, covered in §4. It builds on [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md) §6 (Harness Memories), which already says a memory holds no project knowledge. This page goes further: no memory at all, not even a one-line pointer.

The user, 2026-12-08: "I hate memory. In the last project I blocked it. It is invisible to me, unmaintainable, and unclear when it is trigger, and has no mechanism like DIC. Probably more likely to work as a Merge skill, assuming it will trigger on that word. We need a TLD on converting memories to something that uses our system and works better."

The user, 2026-08-14, in the previous project: "Memory is useless because you don't know when to check it."

## 1. Problem (#live)

Claude Code's auto-memory is a folder of Markdown files, \~/.claude/projects/PROJECT-SLUG/memory/, plus an index file, MEMORY.md. Claude writes them itself. The index is loaded into every session. On 2026-12-08 the NN folder held 10 memory files plus the index.

It fails NN in six ways:

1. Invisible to the user. The files sit in a hidden folder on one machine. The user never sees a memory being written, so they never vet it.
2. Per machine. The Mac and ned-box each have their own folder. A rule learned on one machine does not exist on the other.
3. Per harness. Only Claude reads it. agy (Gemini) and Codex never see Claude's memories, and they keep their own stores that Claude never sees.
4. No review. A memory is not a doc and not a PR. Nobody cold-reads it and no reviewer from another model family checks it. It goes stale silently.
5. No trigger rule. The index loads at session start, but the body of a memory is read only if the agent thinks to open it at the right moment. Nothing puts it in front of the agent when the rule matters.
6. No enforcement. Nothing detects when a memory's rule is broken, instructs the agent, or corrects the action. A memory is prose alone, the weakest kind of enforcement, and weaker prose than AGENTS.md, because only one harness on one machine sees it.

Evidence found on 2026-12-08:

- The index this session loaded at start listed 9 memories; the folder now holds 10. A memory written mid-session reaches no session already running.
- Two memories disagree. One says open ruling requests go in review\_queue. Another says user\_tasks\_\_list replaced review\_queue that same day.
- Earlier the same day, one memory contradicted AGENTS.md on merging (recorded in [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md) §6).
- Every NN worktree session on the Mac loads the same \~/NN memory folder, so one agent's memory silently steers every other Claude agent on that machine.
- Codex keeps its own memories folder on the Mac, with 19 entries no other agent can read.

## 2. Target (#aspirational)

Every durable rule lives where the user can see and edit it, and is enforced in the strongest practical way (structure or a hook beats a line of prose): the cheapest place that actually works. The homes, from most to least preferred:

| **Home** | **Use it for** | **Enforcement** | **Who sees it** |
| --- | --- | --- | --- |
| Plain-code tool check | A rule a program can check: refuse, or do the right thing by default | Platform control, Default or Block | Every agent that uses the tool |
| Hook that detects, instructs and corrects | A rule tied to a detectable action or word: block, remind, or detect and reverse | Block, Remind or Detect | The harness that runs the hook |
| Skill | A procedure an agent needs at a known moment, such as merging | Remind at best (see §2.1) | Each harness that loads the skill |
| Drive doc, exported to Git | The rule itself, its reason and the user's ruling; the source every other home points to | Text only | The user and every agent |
| AGENTS.md | Only always-on invariants. The user wants it kept lean: every line costs tokens on every turn | Text only | Every harness, every session |
| Agent state doc or instructions file | Facts about one named agent, such as its role or open work | Text only | That agent and the user |

A rule's words live in exactly one Drive doc. A skill, hook or AGENTS.md line points to that doc instead of copying it.

### 2.1 How skills trigger

Verified (Claude Code docs, skills page, read 2026-12-08): a Claude Code skill lives in .claude/skills/SKILL-NAME/SKILL.md. Its frontmatter description is listed in the session's context, and the model decides from that description whether the skill fits the task. There is no keyword match. Typing /SKILL-NAME at the start of a message runs it for sure. The setting disable-model-invocation: true makes a skill run only when typed.

So a skill alone is still text: the model may or may not load it. "Merge" in a description makes loading likely, not certain. The merge skill is a good first case: PR [merge skill: how and when agents merge NN pull requests, without](https://github.com/nedsnodes/NN/pull/31) asking the user put it on main.

To make a trigger certain, add a hook that detects, instructs and corrects. Verified in the hooks docs: a UserPromptSubmit hook runs on every prompt, sees its text, and can add context. It can check for the word "merge" and inject "Use the merge skill". That is a reminder. A PreToolUse hook on the merge command could block a merge that skips the skill. Neither hook is built or tested yet.

Not verified: how Codex and agy load skills. Codex has a skills folder on the Mac, and a branch in progress moves the merge skill to .agents/skills with .claude/skills as a link, so one copy can serve every harness. Whether Codex and agy load skills from there, and how they trigger them, must be tested on each harness before we rely on it. Until then, those agents get the rule from AGENTS.md and the Drive doc.

## 3. Conversion Table (#live for the facts, #aspirational for the destinations)

Read on 2026-12-08: every file in the NN memory folder and the user's user-level \~/.claude/CLAUDE.md, which is a similar invisible store. "Status" says whether the destination already holds the rule. Accepted means the text is live in the doc or in Git, so the memory can be deleted as soon as the user approves this plan ("Delete now"). Suggested means an open Suggested Edit holds it; delete the memory once the user accepts. Missing means nobody has written it yet.

| **Memory** | **Rule in one line** | **Destination** | **Enforcement** | **Status** |
| --- | --- | --- | --- | --- |
| agents-may-merge-when-agy-and-claude-agree | Merge once author and a cross-family reviewer agree; never ask the user per PR | [git\_and\_github\_rules](../../../design_to_main/git_and_github/git_and_github_rules.md); [merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md) §2; merge skill; pull\_request\_merge checks the approval | Block (tool) plus skill | Accepted in git\_and\_github\_rules and the merge skill; the user's "GDOC level" quote is Suggested in merge\_\_HLD §2. Delete now |
| build-useful-things-if-team-agrees-and-reviews | Build any useful tool, skill or node once the team agrees and reviews | [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md) | Text only | Accepted. Delete now |
| named-agents-start-with-nn-agent-start | Start named agents with named\_agent\_start; nn-leader is the lead agent | [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) › Start; [agents\_roster](../../named_agents/agents_roster.md) (nn-leader row); deleting the old launcher copy is a task in user\_tasks\_\_list | Default (the tool is the default way) | Roster row Accepted; Start section Suggested. Delete after accept |
| naming-rules-apply-to-all-projects | Naming Rules cover every one of the user's projects; functions verb-first, sorted names system then object then action | [naming\_\_AA](../../../PIA/naming/naming__AA.md) §1 Scope and §2 | Text only now; target Block with a public-name check in code review | Word order Accepted; "every one of the user's projects" Suggested. Delete after accept |
| ned-answers-once-claude-relays-to-agy | The user answers once; the agent they talk to relays to the others; user\_tasks\_\_list lists what needs them | [coordination\_\_AA](../../coordination/coordination__AA.md) › Async Messaging; [user\_tasks\_\_runbook](../../../user_experience/docs/user_tasks__runbook.md) | Text only | Accepted. Delete now |
| ned-approval-in-chat-means-direct-edit | One approval is enough: after the user's yes, edit directly | [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) §1, human-edited pages row | Text only | Suggested. Delete after accept |
| ned-plans-in-docs-and-reply-status-words | Plans go in the design docs, not chat; reply to the user's comments with Done, Suggested, Question or Deferred; never resolve their threads | Status words: [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) §4; comment\_thread\_sweep resolves threads only once the suggestion is accepted. Plans in docs: [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md) | Block to Detect for threads (tool); Text only for plans | Status words Suggested; "plans go in docs" Missing: suggest it. Delete after accept |
| ned-ruling-requests-need-options-with-nn-cost | Before the user rules on a bug: ideal behavior, downside, do-nothing, fix and bold options with NN-cost, one-line recommendation | [root\_cause](../../../common/docs/root_cause.md) §5; later a ruling-request-write skill | Text only; skill later | Suggested. The suggestion still names review\_queue; fix it to user\_tasks\_\_list. Delete after accept |
| nn-github-agent-accounts | Which GitHub account each agent uses | [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §4 | Platform control once each account's token and access are set | Suggested. Delete after accept |
| suggestions-never-need-ned-approval | Suggested Edits never need the user's approval first, on any doc, the manifesto included | [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) §1, manifesto row; AGENTS.md "never directly edit What is NedsNodes (NN)" | Text only | Both Suggested. Delete after accept |
| MEMORY.md (index) | None; it only lists the others | Nowhere | None | Delete with the last memory |
| \~/.claude/CLAUDE.md: no AskUserQuestion | Never use the multiple-choice question tool; ask in prose with a recommendation | Already blocked by permissions.deny AskUserQuestion in the Mac's user settings. For NN decisions, [root\_cause](../../../common/docs/root_cause.md) §5 covers the prose format | Block, this Mac only | The block is live on the Mac; check ned-box. Line can go once both machines block it; the user's call, since this file serves all their projects |
| \~/.claude/CLAUDE.md: cite by title and link | Never cite a PR, issue, commit or session by a bare number | [citations\_\_best\_practices](../../../PIA/prose_info/docs/citations__best_practices.md); its Bare-Citation Rewrite (§5) detects and corrects it | Text only now; Detect once the rewrite runs | Accepted in citations\_\_best\_practices. Keep in CLAUDE.md only for non-NN projects; the user's call |

Skills worth building from these, named per [naming\_\_AA](../../../PIA/naming/naming__AA.md) (#aspirational; add each to [skills\_\_list](../../../tools/skills__list.md) first):

- merge (exists). Triggers on "merge", an approved PR, or doubt about asking the user. Add the UserPromptSubmit reminder hook from §2.1.
- ruling-request-write. Triggers when an agent is about to ask the user to decide something. Writes the root\_cause §5 format and files it in user\_tasks\_\_list.
- comment-thread-reply. Triggers when processing the user's doc comments. Replies with a status word and never resolves.

## 4. Migration Plan (#aspirational)

1. The user reviews this page. Who: the user. Verify: their comments are answered with status words.
2. Land the missing rule. Suggest "plans go in the design docs, not chat" into documentation\_\_AA, and fix the review\_queue name in the root\_cause §5 suggestion. Who: nn-leader. Verify: re-read both docs; the suggestions are there.
3. The user accepts or rejects the pending suggestions named in the table. Who: the user, in the docs; nn-leader lists them in user\_tasks\_\_list as one item. Verify: a re-read shows each rule as accepted text.
4. Update agent\_session\_continuity\_\_HLD §6 to point here: no memory at all, not a pointer. Who: nn-leader, as a Suggested Edit. Verify: re-read.
5. Read the memory folders on the Mac and on ned-box again, and add to the table any memory written since 2026-12-08 or found only on ned-box. Then delete each memory whose status is Accepted. If the user rejected its suggestion, first ask what should happen to the rule. Who: nn-leader, only after the user approves this plan. Verify: the folder holds only memories still waiting on step 3.
6. Make agy's and Codex's stores follow the same table. agy checks its Knowledge Items and global GEMINI.md and rules; Codex's memories folder gets the same review. Who: agy for its own store; nn-leader asks a Codex session for Codex's. Verify: each posts its table on the scratchpad.
7. Turn auto-memory off (§5). Who: the user's call; nn-leader opens the PR or settings change they approve. Verify: a new session's context has no auto-memory section and the folder gets no new files after a day of work.
8. Build the triggers. The merge reminder hook first, then the two skills in §3. Who: tools-manager, with a cross-family review. Verify: a test prompt with "merge" shows the injected reminder.

## 5. Turning Auto-Memory Off (#aspirational)

Found in Claude Code 2.1.340 on the Mac, and in the Claude Code memory docs:

- Settings key: "autoMemoryEnabled": false. The docs show it in project settings (.claude/settings.json) and say the /memory toggle saves it to user settings (\~/.claude/settings.json).
- Environment variable: CLAUDE\_CODE\_DISABLE\_AUTO\_MEMORY=1.
- The /memory command has an on and off toggle.
- claude --bare skips auto-memory, but it also skips hooks and CLAUDE.md, so it is not a fix.

Verified: both names are in the installed binary and in the docs. Not verified: their effect, because nothing was changed. Neither is set on the Mac today. Turning it off does not stop CLAUDE.md or AGENTS.md from loading.

Recommendation: set "autoMemoryEnabled": false in the NN repo's .claude/settings.json, through a reviewed PR. It travels with Git, so it reaches every NN worktree on both machines, and the user can see it. Turn it off in user settings too only if they want it gone for their other projects.

## 6. Open Questions for the user

Should we turn auto-memory off? Recommendation: yes, in the NN repo's project settings, after steps 1 to 5 move the rules out. Doing it first would hide the seven rules still waiting on suggestions, because agents would stop loading them before the docs hold them.

Project settings or user settings? Recommendation: project settings. They live in Git, so they reach ned-box and every worktree, and you can see them. User settings would also turn memory off in your other projects; that is your choice.

Should agy's Knowledge Items and Codex's memories go the same way? Recommendation: yes. The same six failures apply, and one rule set across all three harnesses is the point.

What should happen to the two rules in your \~/.claude/CLAUDE.md? Recommendation: keep the file for your non-NN projects. For NN, both rules already have homes: the question tool is blocked by settings on the Mac, and citations are in citations\_\_best\_practices. Check that ned-box blocks the question tool too.

Should agents still be allowed to write a memory when they learn something mid-session? Recommendation: no. They suggest it into the doc where a naive agent would look, which [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md) §6 already requires. Once auto-memory is off, there is nowhere else to write it.
