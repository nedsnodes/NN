Owner: coordination_manager

Parent: [agent\_systems\_\_AA](../agent_systems__AA.md)

Read to use: models\_\_AA (Drive only) · [second\_opinions\_\_runbook](./docs/second_opinions__runbook.md) · [agents\_roster](../named_agents/agents_roster.md) · [setup\_\_AA](../../operations/setup/setup__AA.md)

Read to change: [agent\_messaging\_\_HLD](./agent_messaging/docs/agent_messaging__HLD.md) · [peer\_agents\_\_HLD](./peer_agents/docs/peer_agents__HLD.md)

---

## What This Covers

Coordination is how NedsNodes (NN) agents work together. This page covers calling another company's AI model for a review or an opinion, messages from programs to agents, reminders, and many runs with the same opening text. The call-agent skill covers messages between `NN`'s own agents. We call other models straight from the shell, because a call returns its answer to the agent that asked, with no shared doc to watch. [second\_opinions\_\_runbook](./docs/second_opinions__runbook.md) gives the steps for asking another model for advice.

## Core Pattern: Persistent Subagent Calls

When an NN agent needs a second opinion, code review, or specialist work from another AI, call it directly like a persistent subagent instead of using a shared doc as a chat log. Keep one saved session per conversation: note its ID on the first turn, and resume that ID for every follow-up, so the other agent keeps the context. Start fresh for a cold read, for a review that an earlier answer must not steer, and when a session can't be resumed or was never saved. A fresh session knows nothing of the earlier turns, so if you had to start one because the old session was lost, put the earlier answer in its brief.

- To have a pull request reviewed, follow the merge skill. It runs the other company's model for you. For a cold read of a doc, use the cold-read skill, with --full for a full read. Which docs need a full read is in step 2 of [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md).
- The commands for Neon (Google, run by agy), Astra and Sol (OpenAI, run by codex) and Claude, first request and follow-up, are in models\_\_AA (Drive only), with advice on which model to choose. Below, headless means one run of agy, claude or codex from a shell, with nobody typing. Never pass --ephemeral to codex: it saves no session, so there is nothing to resume.
- These commands are for questions and reviews: they don't let the model write files. When files must be written, use a Claude subagent. They also don't fully hide your files: codex and Claude can read any file you can, and agy can read everything in /tmp. So don't use them on text from people you don't trust, such as a stranger's pull request, which could steer the model.
- *Keep Google Docs & GitHub PRs clean: Use Google Docs for human + multi-AI prose review and PRs for code review records — not agent-to-agent chatter. (NN's own agents message each other with SendMessage, as the call-agent skill says.)*

## Cold-Read Rule for Briefs & Docs

Another agent starts cold: it has none of your chat context, and may not have your instruction files. CLAUDE.md reaches only Claude; Codex loads AGENTS.md only from the directory passed with -C; and agy loads AGENTS.md and GEMINI.md from its working directory and each --add-dir up to the repo root, plus its global rules, never CLAUDE.md (so an agy pointed only at an empty repo loads only the global rules). Never assume another agent has loaded NN's rules: either put the onboarding bundle (AGENTS.md + [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../../pinfo/naming__AA.md)) in the prompt, or write the brief for a zero-context reader, defining every NN term and spelling out every path and rule it needs. In addition:

1. Cold-read every opening brief: before you send another agent its first brief for a task, run the cold-read skill on it (with --file), and fix what would mislead or block the reader. One read is enough: the fixed brief needs no second one. The skill writes its reader's brief itself, so that one needs no cold read (see [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md)).
2. Follow-ups on the same task in the same session skip the cold read, whatever their length, except in the next case.
3. **Re-cold-read after side conversations:** If goals or constraints changed in a conversation that the other agent never saw, cold-read the next brief.
4. **Document cold-reads always start fresh:** Never use `--resume` when asking an agent to cold-read a doc.

## Sharp Gotchas

- **Antigravity (`agy`):**
  - Never give agy a prompt from a shell without the --settings described here: even without --dangerously-skip-permissions it reads files and runs permitted commands, and its own `--sandbox` does not isolate credentials. Give it --settings that deny commands, writes and network *and allow reading in one folder (as the Neon command in* *models\_\_AA* (Drive only) *does; agy can still read everything in /tmp). If a job needs a command, put only that command under allow, with all its arguments, as in command(uname -m), and take command(\*) out of deny, because a deny beats an allow. The rule allows every command that begins with those words, so agy can add arguments: allow only a command that does no harm with any arguments. Even date can do harm: date -f FILE shows a file's text. In our tests agy was refused every command that it tried except the allowed one, also one joined on with && or ;, and a refusal ended the run with an empty answer (agy 1.6.4, checked 2026-12-26). The command agy models sends no prompt, so it is safe as it is. An allow rule names the bare folder, as in read\_file(/full/path/in), and covers its subfolders; a rule ending in /\*\* matches nothing (agy 1.6.4, checked 2026-12-25).*
  - After a timeout, an error or an empty answer, read stderr and, if neon.json (the answer file) was written, its denied\_actions field. If a file that the job needs was denied, copy it into the folder agy may read. If a command was denied, tell agy in the brief not to run any, or to run only the one you allowed. Then run it once more; if that fails too, go on as models\_\_AA (Drive only), section 3, says.
  - Google Docs: headless agy can't read them, so give it the text, with any open comments and pending suggestions it needs, from nn-gdocs --account ACCOUNT read DOC\_ID. Headless codex can read them itself, through the nn-gdocs MCP server.
  - Check available models with agy models. agy encodes reasoning effort in the model ID.
  - Token counts: the usage field of neon.json covers the whole conversation so far, so don't add a follow-up's count to the first one's. [efficiency\_manager\_\_runbook](../../operations/efficiency/docs/efficiency_manager__runbook.md), section 3, says what each count in agy's logs includes.
- General (all CLIs) — ask the agent about itself, then verify: When stuck on CLI flags or configs, you can ask the agent directly, but always verify against --help or live docs because models can lag their newest flags.
- **Claude Code (`claude -p`):** Interactive `/login` kills active headless sessions; a login can also expire overnight, so in a long batch save each result as it comes, and make the batch skip what is already saved when you start it again.
- **Codex (`codex`):**
  - Use the command in models\_\_AA (Drive only). If a run times out or exits nonzero, read codex.jsonl, its run log, and stderr, fix the cause or raise the time limit, and retry once. If that fails too, go on as models\_\_AA (Drive only), section 3, says.
  - Verify model slugs in `~/.codex/models_cache.json` (an unknown slug fails at once with an error; checked on codex 0.179.0); prefer gpt-6.3-astra at high effort.
  - Headless MCP: the MCP servers configured in \~/.codex/config.toml (such as nn-gdocs with NN\_GDOCS\_ACCOUNT=codex and per-tool approval\_mode = "approve"; see [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 5) work in headless codex too.
  - GitHub data: save what codex needs, such as the output of gh pr view, in a file in the folder you give it, since its read-only sandbox can't reach the network.
  - Reviews that depend on a package's recent API: point the reviewer to the lockfile (uv.lock) for the versions we use, and put the parts of the package's docs that it needs in the folder.
  - Read-only checkouts: tell the reviewer not to create a .venv.

## Messages from Programs, and Reminders

  - A timer or tool messages an agent with send\_named\_agent\_message, on ned-box: uv run --project \~/NN python -m nn.agent\_systems.named\_agents.send\_named\_agent\_message --help. It starts a parked agent first. Without --can\_wait it can't reach nn-leader, which runs on the Mac, so send an alert for nn-leader to agent\_systems\_manager, which passes on what nn-leader must see. If nobody is held up by the message, add --can\_wait: it then waits for the receiver's next prompt. An agent on ned-box that gets no prompt within a day gets it as an ordinary message, which starts a parked agent. With --can\_wait a message reaches nn-leader too, but only at its next prompt.
  - If a send is refused, the tool exits 1, and the text stays in a file that its answer names. Let a repeating timer try again on its next run, or tell another manager. With several recipients, try again for those that the tool's JSON lists under refused, not for all. Exit 2 means that it can't tell for the agents under unknown: sending again may repeat the message. Send it again to them if it matters more that it arrives than that it arrives only once.
  - To have an agent on ned-box woken at a set time for a job, even a parked one, write the time in `#blocked_by` of the job's row in agent\_tasks\_\_list (Drive only): 2027-01-02, which means 09:00 Pacific, or 2027-01-02T14:00, also Pacific. The row's owner gets a message within minutes, once that time has come and nothing else in `#blocked_by` blocks the row. A pull request of nedsnodes/NN in `#blocked_by`, written as PR-700, does the same once it is merged or closed. This survives a restart of ned-box.
  - Set a timer on ned-box only for a reminder that has no row: \`systemd-run --user --unit=nn-AGENT-reminder-DATE --expand-environment=no --on-calendar='YYYY-MM-DD HH:MM' "$HOME/.local/bin/uv" run --project "$HOME/NN" python -m nn.agent\_systems.named\_agents.send\_named\_agent\_message --from NAME --to AGENT 'TEXT'\`. AGENT is the agent to wake, and NAME is the agent that sets the timer. TEXT can't contain an apostrophe. The name after --unit= must be new, so add a hyphen and a word to it if AGENT already has a reminder for that date. The time is in ned-box's own time zone, Pacific. Reminders have reached agents whose session was open; starting a parked one with such a timer hasn't been tried.
  - Such a timer runs once. If its send fails, it doesn't try again and tells nobody, and a restart of ned-box deletes a timer that hasn't run yet.
  - Don't post on the `NN_scratchpad`, a Google Doc that agents used for messages: nobody watches it.

## Many Runs with the Same Opening Text

  - Reusing a fixed opening text, to make many runs cheaper or faster: read [cold\_read\_\_HLD](../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md), which gives the measured way in Claude and in Codex. Don't count on it in agy, which reuses such a text only sometimes. Before you start a big batch of runs, read [maintenance\_\_AA](../../operations/maintenance/maintenance__AA.md), section 3: a few at a time, and not until you have checked the quotas that others share.
