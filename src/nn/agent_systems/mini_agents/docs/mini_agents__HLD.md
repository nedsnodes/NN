Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/mini\_agents/docs/mini\_agents\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:20Z · #last\_fast\_review: 2026-12-26T06:45Z · #last\_full\_review: 2026-12-26T06:45Z

Related: [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md) · [agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md) · [coordination\_\_AA](../../coordination/coordination__AA.md)

---

Scope: what a mini-agent is, how its context is built, how it's started on each CLI, and what it returns. Out of scope: named agents and long-running sessions.

## 1. What a Mini-Agent Is

A mini-agent is a minimal-context agent: it has the context it needs to do its job, and as little other context as possible. A tool or a larger agent starts one for a single job. It's rung 3 of the cost ladder in [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) (Calls: Why Fewer Is Cheaper): used when a step needs judgment that plain code or a single prompt can't give. Its calls re-read only its own small context, and only its short answer reaches the agent that started it.

When to use one: for a step that passes all three tests. The step needs judgment; otherwise, write plain code. Everything it needs can be written down beforehand, in a pack and a brief; otherwise, the agent that has the context does it. And its answer is short, in a form that code can check; otherwise, the larger agent has to read as much as it saved.

## 2. Context Built for the Job, Not Forked

A mini-agent isn't a fork of a larger session. Its context is written for the job, in two parts:

1. A context pack: the stable part, shared by every mini-agent of the same kind. For example: [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../../pinfo/naming__AA.md) for a cold reader. Code assembles it from the kind's setup, which lists whole files, in a fixed order, and records its sha256. Because it's byte-identical every time, the provider's cache serves it cheaply on every start after the first.
2. A task brief: the part that changes each time: the job, the target (a doc, a diff, a question), and the answer format. It always comes after the context pack, so it never breaks the cached prefix.

Setups: each kind of mini-agent, such as cold-read, has one setup, NAME\_\_mini\_agent\_setup.json, in the directory of the subsystem that uses it, and that subsystem's manager owns the kind and its setup. The setup names a default model and effort, the ordered files of the context pack, the claude tools allowed and a timeout. mini\_agent\_start (src/nn/agent\_systems/mini\_agents/mini\_agent\_start/) builds the pack and runs the job. The setups so far are `cold_read`, code\_review and failed\_calls\_digest.

Why not fork: a fork only saves tokens when the provider caches the parent's prefix, and a context pack gets the same cache benefit through supported CLI flags. A pack holds only what the job needs, while a fork carries everything its parent happened to read. Session files are undocumented and differ per CLI (agy keeps its state in a database, not its log), so editing them by hand is fragile. Measured support: [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md), section 4, and [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) §8.

Start fresh: a mini-agent is always a new session that reads complete instructions and does one task. Resuming a saved session wouldn't make its answer better, because the model is sent the same text either way. It could only start sooner or cost less, which is still to be measured (section 6); a large gain would reopen the question. Resume a session only when it holds costly work that a prompt can't reproduce, such as documentation-expert's reading of every doc; that agent isn't a mini-agent. Each kind's pack gets two reviews when it changes: the zero-context cold read below, and the checks in section 5. A change to the setup file itself is also a code change, with a pull request and its review.

No AGENTS.md in the pack of a new kind: its rules are for agents that use Git, Drive and Python. A kind that needs some of them, such as the writing rules, gets those from a prompt file listed in its setup. Two setups still list it. The code-review setup keeps it: it costs about 1 cent per review, so the checks in section 5 would take at least 6 weeks to pay back, and reviewers use two of its rules that no other file in the pack has (code\_review\_system\_manager, 2026-12-26). Look again if AGENTS.md grows several times larger. The cold-read setup keeps it too: it costs at most $4 a week, and the planted-defect check alone costs about $4, before the six-task check and the time to judge the results (prose\_review\_system\_manager, 2026-12-26).

Keeping other instruction files out: by default, Claude Code also loads the repo's AGENTS.md and the user's \~/.claude/CLAUDE.md. --system-prompt-file alone still loads both files. Adding any one of --safe-mode, --restricted, --setting-sources "" or the claudeMdExcludes setting keeps both out (checked 2026-12-22, Claude Code 2.1.357). mini\_agent\_start passes --safe-mode and --restricted, so Claude Code loads neither file by itself. A setup can still list AGENTS.md as one of its files, as two do today. Starting claude in a new folder with its own small AGENTS.md can't replace a pack: Claude Code didn't load that file, whether or not the folder was a Git repo (cause unknown). --bare is untested, because it didn't accept this machine's sign-in.

Where pack text comes from: every file in a pack has a master in Google Docs, so the user can review it. The pack is built from the files exported from those masters into the repo. Fixes go to the master, never to the pack or the exported file.

Cold-read a changed pack before using it: join the new pack and a sample task brief in one file, and run the /cold-read skill's tool, run\_cold\_read, on that file with --zero-context. That reader knows exactly what the mini-agent will know, so a term it can't follow is a term the mini-agent can't follow. The kind's owner does this whenever the pack's sha256 changes, and settles the findings. For a change that the owner makes to the setup, that comes before the merge. For a change to a doc that is in the pack, it can only come after: mini\_agent\_start builds the pack at each run from the files in the repo, so a merged export puts the new text in use at once, and nobody tells the owner. Nothing keeps the old pack in use meanwhile, and we accept that, because these docs change often and mostly by a few words. Open question (#open-question): how does the owner learn of the change? Recommendation: the docs export names, in its pull request, each setup whose files it changes.

## 3. Starting One on Each CLI

| **CLI** | **Context pack** | **Task brief** |
| --- | --- | --- |
| claude | --system-prompt-file PACK-FILE, with --safe-mode and --restricted (tools off, or a read-only allow-list) | on stdin |
| codex | at the start of the prompt, in an empty temp git repo (so it loads no repo AGENTS.md) (`#aspirational`: mini\_agent\_start runs only claude today) | after the pack, in the same prompt |
| agy | at the start of the prompt (Gemini caches identical leading text automatically) (`#aspirational`) | after the pack |

## 4. What It Returns

A mini-agent returns a compact answer in the format its task brief names: a JSON object with an output\_state, plus findings or text kept as short as the job allows. Whoever writes the task brief, a tool or a larger agent, lists in it the values that output\_state may have and the fields that go with each. It never returns its working notes. The caller checks the answer against that list and treats anything else as a failed run.

mini\_agent\_start puts the answer in a file, with its own output\_state: answered (the reply is JSON with an output\_state), unparsed\_answer (the mini-agent finished, but its reply isn't that) or error (claude couldn't start, failed or timed out, or an input was unusable). Beside it, state holds the standard state: pass if answered, timed\_out if claude ran out of time, otherwise no\_answer. After an unparsed\_answer, or an answer that isn't in the list, the caller runs the job once more, unless its own doc says otherwise: the code review ends without a review and asks to be run again, and failed\_calls\_digest posts what code counted and doesn't run the model again. After an error, it first fixes what the message names. If the second run fails too, it reports the failure to its own caller and never guesses an answer.

## 5. How We'll Know It Works

The A/B harness (src/nn/operations/efficiency/) compares a job done by the big agent itself with the same job done by a mini-agent: quality, tokens spent, and context added to the big agent's session. The first candidates are the cold read, and one step of bare\_citation\_rewrite ([tools\_\_list](../../../tools/tools__list.md)), the tool that turns "PR 12" into a title with a link: deciding what a bare "#12" means when code can't tell.

For each change that an owner makes to what a pack holds, compare the current pack with the new one in the checks below. Each check has these two arms, and runs each task at least twice in each. The new pack passes if its average is no lower than the current pack's on any task. If the runs of a task disagree so much that they decide the result, run that task twice more in both arms.

If the new pack fails, don't merge the change to the setup; if the cause is the text of a doc, take it up with the doc's owner, because other setups and readers may use that text. Record the failure in this doc. If the current pack does badly too, that is a fault of its own to fix, and not a reason to pass the new one. A smaller pack that passes every check may be used, but fewer tokens never make up for a failed check.

A kind whose pack holds AGENTS.md, the glossary or the naming rules: the six-task A/B with tools off, which asks whether the agent knows and applies NN's terms and naming rules. [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md), section 8.2, describes the tasks and the scorer; the plan is in experiments/ab\_always\_on\_glossary\_naming/.

cold-read: the planted-defect A/B in [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md), section 3, finds as many planted defects as with the current pack, with no more wrong findings.

code-review: a replay of past PRs with known bugs (pull\_request\_review\_replay, in [code\_review\_\_AA](../../../design_to_main/code_review/code_review__AA.md)) finds as many of them, with no more wrong findings. code\_review\_system\_manager picks the PRs, and uses the same ones for both packs. Run both arms on the same machine with the same CASE.json, so that only the pack differs: uv run python -m nn.design\_to\_main.code\_review.pull\_request\_review\_replay run CASE.json for the pack on main, and the same with --review\_rules\_commit COMMIT for the new one, after you commit the changed setup locally. It takes the setup and its files from that commit. Don't use the merge gate's review-replay for either arm: its account, effort and PR description can differ, and a later description may name the bugs.

## 6. Open Questions

Open question (#open-question): which model each kind of mini-agent uses by default (the cheapest model good enough for its job).

Open question (#open-question): which instruction files codex and agy load when they start a mini-agent. Codex has a home file, \~/.codex/AGENTS.md, that an empty temp git repo may not keep out, so test this before mini\_agent\_start runs codex.

Still to measure (efficiency\_manager): time to first token, total time, tokens and cost for three ways to start the same mini-agent: fresh from a prompt file, resuming a saved session, and handing the prompt to an idle session started earlier.

Planned: a meta-tool that picks out the [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) terms that a kind of mini-agent needs, so its context stays small. It picks them once for each kind, not for each job, so the pack stays the same from run to run (moved from [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) at the user's request).
