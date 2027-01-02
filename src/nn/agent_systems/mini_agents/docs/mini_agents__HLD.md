Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: [agent\_systems\_\_AA](../../agent_systems__AA.md) · [mini\_agent\_kind\_change\_\_runbook](./mini_agent_kind_change__runbook.md)

Read to change: [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md) · agent\_systems\_\_contract (Drive only)

---

Scope: what a mini-agent is, how its context is built, how it's started on each CLI, and what it returns. If you only start one, the call-agent skill is enough; if you add or change a kind, [mini\_agent\_kind\_change\_\_runbook](./mini_agent_kind_change__runbook.md) has the steps.

## 1. What a Mini-Agent Is

A mini-agent is a minimal-context agent: it has the context it needs to do its job, and as little other context as possible. It's rung 3 of the cost ladder in [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) (Calls: Why Fewer Is Cheaper): used when a step needs judgment that plain code or a single prompt can't give. Its calls re-read only its own small context, and only its short answer reaches the agent that started it.

When to use one: [agent\_systems\_\_AA](../../agent_systems__AA.md) has the three tests that a step must pass. The third, a short answer in a form that code can check, is there because the larger agent would otherwise have to read as much as it saved.

## 2. Context Built for the Job, Not Forked

Its context is written for the job, in two parts:

1. A context pack: the stable part, shared by every mini-agent of the same kind. For example: [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) for a cold reader. Code assembles it from the kind's setup, which lists whole files, in a fixed order, and records its sha256. For code-review, review\_rules in the reviewed project's project\_settings.json lists them instead.
2. A task brief: the part that changes each time: the job, the target (a doc, a diff, a question), and the answer format. It always comes after the context pack, so it never breaks the cached prefix.

Setups: each kind of mini-agent, such as cold-read, has one setup in the directory of the subsystem that uses it, and that subsystem's manager owns the kind and its setup. The setup names a default model and effort, the ordered files of the context pack, the claude tools allowed and a timeout. It can also say how long claude's prompt cache lasts, in cache\_ttl: five minutes by default, or an hour ("1h"). Writing the cache for an hour costs 1.6 times as much ($8 against $5 for a million tokens on Opus 5.6), so choose it only for a kind that often starts again with the same pack after more than five minutes and within the hour, as the cold read does. Within a run, and between runs that follow each other closely, five minutes are enough, because each use starts the time again. mini\_agent\_start (src/nn/agent\_systems/mini\_agents/mini\_agent\_start/) builds the pack and runs the job. Each setup is a file, NAME\_\_mini\_agent\_setup.json (git ls-files '\*\_\_mini\_agent\_setup.json' lists them), except that of agent-eval-judge, which stands in the code, as AGENT\_EVAL\_JUDGE in agent\_eval\_run.py.

Why not fork: a fork only saves tokens when the provider caches the parent's prefix, and a context pack gets the same cache benefit through supported CLI flags. A pack holds only what the job needs, while a fork carries everything its parent happened to read. Session files are undocumented and differ per CLI (agy keeps its state in a database, not its log), so editing them by hand is fragile. Measured support: [run\_cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/run_cold_read__HLD.md), "Reusing the same opening text", and [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) §8.

Start fresh: a mini-agent is always a new session that reads complete instructions and does one task. Resuming a saved session wouldn't make its answer better, because the model is sent the same text either way. It could only start sooner or cost less, which is still to be measured (section 6); a large gain would reopen the question. Agents that aren't mini-agents may be resumed, but only if their session holds costly work that a prompt can't reproduce, such as a long investigation. When a kind's pack changes, whether in its list of files, their order or their text, it needs two things: the cold read below, and the checks in section 5. When only the kind's model, effort or prompt outside the pack changes, it needs just the checks in section 5. Any change to the setup file, also one of only the tools or the time limit, is a code change too, so it needs a pull request and its review.

No AGENTS.md in the pack of a new kind: its rules are for agents that use Git, Drive and Python. A kind that needs some of them, such as the writing rules, gets those from a prompt file listed in its setup. Four kinds still get it. Code-review gets it through review\_rules in `NN`'s project\_settings.json, and keeps it: it costs about 1 cent per review, so the checks in section 5 would take at least 6 weeks to pay back, and reviewers use two of its rules that no other file in the pack has (code\_review\_system\_manager, 2026-12-26). Look again if AGENTS.md grows several times larger. The other three are those of tool\_message\_cold\_read. tool\_message\_read keeps it because its reader stands in for an agent that gets a program's message, and such an agent has read AGENTS.md. tool\_message\_list and tool\_message\_compare could do without it, but that tool's trials ran with it, and leaving it out would need a new trial (prose\_review\_system\_manager, 2026-12-27).

Keeping other instruction files out: by default, Claude Code also loads the repo's AGENTS.md and the user's \~/.claude/CLAUDE.md. --system-prompt-file alone still loads both files. Adding any one of --safe-mode, --restricted, --setting-sources "" or the claudeMdExcludes setting keeps both out (checked 2026-12-22, Claude Code 2.1.357). mini\_agent\_start passes --safe-mode and --restricted, so Claude Code loads neither file by itself. Starting claude in a new folder with its own small AGENTS.md can't replace a pack: Claude Code didn't load that file, whether or not the folder was a Git repo (cause unknown). --bare is untested, because it didn't accept this machine's sign-in.

Where pack text comes from: every file in a pack has a master in Google Docs, so the user can review it. Fixes go to the master, never to the pack or the exported file.

The cold read of a changed pack is run\_cold\_read --zero\_context: its reader gets nothing of `NN` but the pack, as the mini-agent does, so a term it can't follow is a term the mini-agent can't follow. The kind's owner does this whenever the pack's sha256 changes, and settles the findings. For a change that the owner makes to the setup, this cold read and the checks in section 5 come before the merge. For a change to a doc that is in the pack, both can only come after: mini\_agent\_start builds the pack at each run from the files in the repo, so a merged export puts the new text in use at once, and nobody tells the owner. Nothing keeps the old pack in use meanwhile, and we accept that, because these docs change often and mostly by a few words. Open question (#open-question): how does the owner learn of the change? Recommendation: the docs export names, in its pull request, each setup whose files it changes.

## 3. Starting One on Each CLI

| **CLI** | **Context pack** | **Task brief** |
| --- | --- | --- |
| claude | --system-prompt-file PACK-FILE, with --safe-mode and --restricted (tools off, or a read-only allow-list) | on stdin |
| codex | at the start of the prompt, in an empty temp git repo (so it loads no repo AGENTS.md) (`#aspirational`: mini\_agent\_start runs only claude today) | after the pack, in the same prompt |
| agy | at the start of the prompt (Gemini caches identical leading text automatically) (`#aspirational`) | after the pack |

## 4. What It Returns

A mini-agent returns a compact answer in the format its task brief names: a JSON object with an output\_state, plus findings or text kept as short as the job allows. Whoever writes the task brief, a tool or a larger agent, lists in it the values that output\_state may have and the fields that go with each. The caller checks the answer against that list and treats anything else as a failed run.

mini\_agent\_start puts the answer in a file, with an output\_state of its own, apart from the one in the reply: answered (the reply is, or holds, a JSON object with an output\_state, also between sentences), unparsed\_answer (the mini-agent finished, but its reply has no such object) or error (claude couldn't start, failed or timed out, or an input was unusable). In the same file, the field state holds the `NN_state`: pass if answered, whether or not the answer is on the caller's list, timed\_out if claude ran out of time, otherwise step\_malfunctioned. After an unparsed\_answer, the reply may still hold what the caller needs. An agent can judge that: the file's field called next and the call-agent skill give it the steps. A program can't, so it runs the job once more. It does the same after an error and after an answer that isn't in the list, whatever the cause: a run with an unusable input fails again before it calls the model, so it costs nothing. A program does otherwise only if its own doc says so: the code review ends without a review and asks to be run again. If the second run fails too, it reports the failure to its own caller and never guesses an answer. Code also logs each run, except those that pull\_request\_mini\_agent\_review and pull\_request\_review\_replay start; [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md), section 12, says where and what.

The request and answer of each run logged on ned-box are saved too, so that a past run can be repeated, with the same prompt or another one. agent\_systems\_\_contract (Drive only), section 9, says what is saved and where. A mini-agent keeps no transcript, so what isn't saved at the run is lost.

- One place saves them, the decorator log\_mini\_agent\_run (mini\_agent\_run\_log\_\_common.py), which also writes the log line. A caller can't forget it, and a new kind is saved without any work.
- Each day has a folder of its own. A text that many runs share, such as a pack, is saved once a day, and not once for all time: so a whole day can be deleted after 90 days without a search for texts that newer runs still need.
- The texts hold private docs and messages of the `user`. So a run on the Mac isn't saved, and those on ned-box stay there, in a folder that the nightly compressed archives on the Mac leave out, because those are never deleted. The log line, which goes into the compressed archives, holds none of these texts, only where they are saved. Timeshift leaves the folder out too, because it keeps snapshots for a year. So the only backups are the hourly snapshots on ned-box's own disk, which are kept for 48 hours. agent\_temp\_files\_delete deletes each day after 90 days.
- hide\_secrets blanks keys and tokens before a text is saved, as in our other logs. It misses some passwords, and it changes some harmless code: in a trial, 25 of 669 Python files. So a run whose brief held such code can't be repeated exactly, and secrets\_hidden in its line of runs.jsonl, beside the saved texts, says so.
- Not saved: the files that a mini-agent reads by itself with Read, Grep and Glob, because that could be a whole repo. The commit of its folder is saved instead, and whether the folder had uncommitted changes. So a run that reads such changes, or files that aren't in Git, such as those in \~/NN-pages, can't be repeated exactly.
- Not saved either: the commit of `NN`'s own code, which decides the other options that the model's program gets. For a run from \~/NN, its time and Git's history give it, except for a run during which \~/NN moved to a newer commit. For a run from a worktree, which may hold uncommitted code, no commit would be sure to be right.
- The reviews of the `merge gate` (pull\_request\_mini\_agent\_review) aren't saved here. They run as another Unix `user` and have a log of their own, and pull\_request\_review\_replay repeats them.

## 5. How We'll Know It Works

The A/B benchmark program, ab\_benchmark\_run (src/nn/operations/efficiency/) compares a job done by the big agent itself with the same job done by a mini-agent: quality, tokens spent, and context added to the big agent's session. The first job to compare is the cold read.

When an owner changes a kind's prompt, pack, model or effort, the current version and the new one are compared on real tasks, before the merge if the change is to the setup (section 2). The steps and the checks are in [mini\_agent\_kind\_change\_\_runbook](./mini_agent_kind_change__runbook.md). A new kind has no current pack, so it only gets the cold read of section 2. If a new pack fails, a change to the setup isn't merged, and one to a doc is taken up with the doc's owner. agent\_systems\_manager records the failure in this section.

## 6. Open Questions

Open question (#open-question): which model each kind of mini-agent uses by default (the cheapest model good enough for its job).

Open question (#open-question): which instruction files codex and agy load when they start a mini-agent. Codex has a home file, \~/.codex/AGENTS.md, that an empty temp git repo may not keep out, so test this before mini\_agent\_start runs codex.

Still to measure (efficiency\_manager): time to first token, total time, tokens and cost for three ways to start the same mini-agent: fresh from a prompt file, resuming a saved session, and handing the prompt to an idle session started earlier.

Planned: a meta-tool that picks out the [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) terms that a kind of mini-agent needs, so its context stays small. It picks them once for each kind, not for each job, so the pack stays the same from run to run.
