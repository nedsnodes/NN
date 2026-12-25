Index: [NN\_home](../../../../../NN__AA.md) (this doc exports to docs/project-and-agent-state\_\_hld.md) · Owner: agent-ops-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [named\_agent\_lifecycle\_\_hld](../../named_agents/docs/named_agent_lifecycle__HLD.md) · [efficiency\_\_hld](../../../operations/efficiency/efficiency__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [documentation\_\_aa](../../../PIA/prose_info/documentation__AA.md)

---

Scope: what project state and agent state are, and how an agent saves its state so that its next session can pick up its work. Out of scope: Claude, Codex and agy session internals, except as sources.

## 1. Two Kinds of State

Project state is what NN keeps for everyone: the design docs in Drive, the code on main, and GitHub issues and PRs. It is durable and shared, and most of NN's design work so far has gone into it.

Agent state is what a running agent knows that isn't in project state yet: discussions still in progress, decisions made but not yet written down, who is waiting on whom, where its work lives (branches, worktrees, PRs, background watchers), tool quirks it has learned, and its read of what the human wants right now.

## 2. The Goal: Stateless Agents

The user, 2026-12-08: "if I stop this agent and then brought up a new agent, I could feed it a tool or a file or a tool that grabbed a bunch of files, and it should be able to essentially know all the useful stuff that this agent knows." It doesn't have to be perfect; it has to be efficient. Losing detail is fine when the detail can be recovered from a log. That makes the checkpoint doc a hack in NN's sense: honest about what it leaves out, cheap, and better than the alternative.

## 3. The Checkpoint Doc

Each named agent keeps one checkpoint doc, a Drive working doc named "NN AGENT-NAME\_\_checkpoint" (for example "NN claude\_\_checkpoint"); named\_agent\_create creates it with the agent (Status: parked, cursor at the newest scratchpad entry). The agent saves a checkpoint by rewriting the doc (never appending): at the end of each round of work, before a compaction, before a handoff, and when its context passes 33% of the window (90% for -expert agents), which named\_agent\_context\_handoff\_hook reminds it of. It opens with a freshness line (Last updated: YYYY-MM-DD HH:MM PST · Session: HARNESS/SESSION-ID · Context: about N tokens), so a restoring agent knows how stale the checkpoint is. Then it holds these sections, in this order, and stays under about two pages:

1. What the human wants now, in one paragraph.
2. Active threads: each with its status, its next step and who it's waiting on.
3. Decisions made: where each is recorded, or that it still needs recording.
4. Open questions for the human.
5. Work in flight: branches, worktrees, PRs, background watchers.
6. Lessons learned this session that belong in project docs (then promote them).
7. Pointers for detail: the session transcript path and the coordination-doc entries.

Promotion rule: anything durable moves into project state (a doc or code) as soon as it's settled. The checkpoint doc holds only what's still in flight, so it stays small.

## 4. Restoring an Agent

A new session loads AGENTS.md and the onboarding bundle, then its checkpoint doc, then follows the pointers only when it needs the detail. Before acting on anything under Work in flight, it checks what's true now, read-only (gh pr list, git worktree list, the tail of the coordination doc), because another agent may have merged or changed that work while it was stopped. Each harness's own compaction summary is an agent-state snapshot too, but it is private to one harness and outside our control; the doc works across claude, codex and agy.

## 5. How We'll Know It Works

A restore test in the A/B harness: a new session with the checkpoint doc answers questions about the in-flight work (scored against the original agent's answers), and the report compares its context cost with continuing the original long session. For scale: the claude session that wrote this held 519,000 tokens of context (52% of its window) after 429 calls.

### 5.1 First Restore A/B Results (2026-12-08, 70/70 OK)

Tested using NN's efficiency harness (seed=0, order=interleaved, tool\_mode=none, runs\_per\_cell=2, frozen deterministic scorer sha256=d6127beed0157460da10f1b06ed14ba962202748901e24015ebf35ce3a716da2; raw snapshots kept in scratch, not committed to public Git). Each handoff ran 7 tasks: 5 in-flight handoff questions plus 2 boundary/pointer tasks (project\_doc\_boundary testing #aspirational from AGENTS.md while requiring the agent NOT to guess NN-costly and instead point to NN\_glossary; pointer\_vs\_detail testing pointers to transcripts, Scratchpad, Review Queue, and HLD §8).

Test 1 — Same-family Claude -\> Claude (28/28 OK; NN claude\_\_checkpoint = 4,509 B; prereq\_sha256: no-state=a67b76c0..., claude-state=6f05f20c...):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Cost USD \| Context end (%) \| Wall s \| CWC (10) \| CWC (20) \|

\| 1 \| claude-B:claude-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 1.000 (1.000-1.000) \| 6,204 \| 0.0087 \| 5,913 (0.6%) \| 3.0 \| 65,333 \| 124,462 \|

\| 2 \| claude-A:no-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 0.143 (0.000-1.000) \| 4,202 \| 0.0062 \| 4,047 (0.4%) \| 2.4 \| 44,671 \| 85,139 \|

Test 2 — Same-family agy -\> agy AND Cross-family Claude \<- agy (42/42 OK; NN agy\_\_checkpoint = 6,952 B; prereq\_sha256: no-state=a67b76c0..., agy-state=8ed20bf6...):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Cost USD \| Context end (%) \| Wall s \| CWC (10) \| CWC (20) \|

\| 1 \| claude-C:cross-from-agy-state \| claude-code / claude-sonnet-5-5 \| 14/0 \| 1.000 (1.000-1.000) \| 7,607 \| 0.0085 \| 7,318 (0.7%) \| 3.2 \| 80,783 \| 153,959 \|

\| 2 \| agy-B:agy-state \| agy / gemini-4-neon-high \| 14/0 \| 1.000 (1.000-1.000) \| 17,384 \| n/a \| 16,365 (1.6%) \| 11.7 \| 181,036 \| 344,688 \|

\| 3 \| agy-A:no-state \| agy / gemini-4-neon-high \| 14/0 \| 0.190 (0.000-1.000) \| 14,812 \| n/a \| 14,036 (1.4%) \| 11.1 \| 155,173 \| 295,534 \|

Key findings: (1) Both same-family restores (claude-B, agy-B) AND the cross-family restore (claude-C reading agy's checkpoint doc) achieved 1.000 quality across all 14 runs each (vs. 0.143–0.190 without the checkpoint doc), including 1.000 on project\_doc\_boundary (zero guessing — pointed cleanly to NN\_glossary) and pointer\_vs\_detail. (2) Context savings vs. continuing the live sessions: Claude restored at 5,913 tokens vs. 530,000 live (90x smaller per turn; saving \~524k tokens/turn = 5.24M over 10 later calls); agy restored at 16,365 tokens vs. 341,200 live (21x smaller per turn; saving \~325k tokens/turn); cross-family Claude \<- agy restored at 7,318 tokens (47x smaller than live agy). (3) Caveat: this trial scored recall, routing, and pointer fidelity in 1-turn tasks; a multi-step coding/editing continuation test (measuring how often the restored agent needs to follow pointers) is the natural follow-up.

## 6. Harness Memories

The user, 2026-12-08: memories "typically really need to be part of project state, not agent state, because almost all the memories are shared... they're not vetted, so they often become obsolete very quick, or they're summarized in a way that isn't correct."

Rule: a harness memory (Claude Code's memory files; agy's Knowledge Items under \~/.gemini/antigravity/knowledge/ and its global GEMINI.md and rules under \~/.gemini/; or any harness's equivalent) never holds project knowledge. When an agent learns something worth keeping, it suggests it into the project doc where a naive agent would look, so the human vets it; the memory keeps at most a one-line pointer to that doc. A rule about how the human likes to work belongs in AGENTS.md, where every agent sees it, not in one agent's memory.

Evidence from claude's own memories on 2026-12-08: of 7 memory files, 5 held rulings or facts that no project doc stated, and one contradicted AGENTS.md. The memory said agents may merge when agy and claude agree (The user's 2026-12-04 ruling); AGENTS.md said "never merge unilaterally". Four are now suggested into their home docs (NN AGENTS.md holds two of them, plus naming\_rules and coordination\_\_hld); the fifth, the per-agent GitHub accounts, waits on the user's ruling.

Mechanism (#aspirational): a memory-audit meta-tool compares each memory file with project state, proposes a suggestion for anything not yet there, and flags memories that contradict a doc.

## 7. Harness Task Lists

The user, 2026-12-08: tasks "seem to work pretty well for Claude... let Claude plan out more complicated things efficiently", but they aren't set up for handoffs, aren't vetted or tested, and don't follow the citation rules.

Rule: a harness task list is scratch work for one session. Whenever the agent saves a checkpoint, its open items go into the checkpoint doc's Active threads, run through the bare-citation rewrite. A task that must outlive the agent goes into agent\_tasks\_\_list, which holds every cross-agent task and its gate state; a GitHub issue is opened only when the work needs one (code tracked against a PR, or something outside NN to track), and the task record links it. A new agent starts from its checkpoint doc, never from another session's task list.

Mechanism (#aspirational): a meta-tool that reads the harness task list when the agent saves a checkpoint, writes it into Active threads, and rewrites bare citations, so the copy is cited and readable by any agent.

## 8. Open Questions

Settled: checkpoint docs live in Drive, as working docs, and named\_agent\_context\_handoff\_hook reminds a named agent to hand off once its context passes 33%. The user can read and comment on them there, and they hold Drive IDs, local paths and in-flight talk with the user, which must never reach the public repo. Saving a checkpoint rewrites the whole doc with nn-gdocs replace-all, or later with the content bridge (gdocs\_content\_bridge\_\_hld). Open question (#open-question): should a /handoff skill write the doc (skills\_\_list has one)?
