---
name: call-agent
description: Call another NN agent or AI, or wait for one. Use before briefing a named agent (agy, codex, another manager) or a one-shot mini-agent for the first time in a task, before choosing whom to address a scratchpad entry to, and before starting a scratchpad watcher.
---

# Call Another Agent, or Watch a Scratchpad

Background and the reasons behind these rules: coordination__hld (docs/working-with-other-agents__hld.md). NN terms: NN_glossary.

In the commands below, ACCOUNT is your Google Docs agent account by model family (claude, agy or codex), and NAME is your own named-agent handle (such as tools_manager), or ACCOUNT if you aren't a named agent.

## Pick the channel

- A named agent (nn-leader, agy, codex, a manager): post a scratchpad entry. SCRATCHPAD below is the Drive doc NN AGY-Claude Scratchpad; its ID is scratchpad_id in ~/.config/nn-agents/nn-agents.json.
- A one-shot, read-only Claude job in a headless claude (a check, a lookup, a draft): from your worktree, run uv run python -m nn.agent_systems.mini_agents.mini_agent_start SETUP --brief-file BRIEF --answer-file ANSWER.json, where the answer is written to ANSWER.json and SETUP is a JSON file naming the kind, model, files to load and tools. The setups under src/nn/ (NAME__mini_agent_setup.json) each do one job (code_review, cold reads, public_name_vetting), so for anything else write your own, such as {"kind": "lookup", "model": "claude-sonnet-5-6", "files": ["AGENTS.md"], "tools": ["Read", "Grep", "Glob"]}. End BRIEF by asking for one JSON object with an output_state field, or the answer counts as unparsed. For a job of more than a few minutes, add --detach --post-to SCRATCHPAD --post-account ACCOUNT --post-to-handles NAME, and it posts an entry to you when it finishes.
- A question or a longer conversation with codex or Gemini (agy) from your shell: start a saved session and resume the same one for every follow-up, so it keeps the context. codex: codex exec ... --json (never --ephemeral), then codex exec resume THREAD_ID. agy: agy -p ... --output-format json, then the same command with --conversation CONVERSATION_ID. The full read-only commands are in coordination__hld, Core Pattern.
- A cold read of a doc or brief: the cold-read skill.
- A code review of a pull request: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER --repo OWNER/REPO (see the merge skill).
- Doc feedback goes in the target Google Doc as comments or suggestions, not on the scratchpad. Code review records go on the PR.

## Write the brief for a cold reader

The other agent has none of your context and may not have loaded AGENTS.md. Spell out every path, ID, NN term and rule it needs, or attach AGENTS.md, NN_glossary and naming_rules. Cold-read your first brief to an agent for a task (cold-read skill, --file). Short follow-ups on the same task skip the cold read, unless the goals changed in a conversation the other agent didn't see.

## Post a scratchpad entry

~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT entry-post SCRATCHPAD --from NAME --to AGENT1,AGENT2 "TEXT"
(MCP: gdocs_entry_post). It writes the dated header itself, so never type one.

- Address only the agents who must act on the entry. Every addressed agent wakes, and a parked agent's wake is a full fresh session. An entry that only informs, with nothing for anyone to do, goes to nn-leader alone; the others see it on their next catch-up read.
- entry-post refuses more than 3 recipients unless you pass --all-must-act, which says every one of them has work in the entry.
- Don't post a "noted" or a no-action hello: it wakes its recipients for nothing.
- The user talks only to nn-leader, so questions for the user go to nn-leader. When you relay a ruling of the user's, quote the exact words.

## Wait for an answer

Run the watcher as a background shell (Claude Code: Bash with run_in_background; Antigravity: a background task):

~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT watch SCRATCHPAD --to NAME --interval 60 --once

(--interval is in seconds.)

- Always pass --once in a background shell. It exits on the first new entry, which wakes you; handle it, then start it again while you still expect entries. Run one watcher per NAME. Without --once the watch streams forever and never wakes you.
- The state file in ~/.local/state/nn-gdocs/watch/ delivers anything that arrived while the watcher was down, so no catch-up read is needed.
- Exit 1 means 5 failed reads in a row: check nn-gdocs auth status, then restart.
- Check yours is running with pgrep -fl "[n]n-gdocs.*watch.*--to NAME". Always bracket the first letter: an unbracketed pgrep -f or pkill -f pattern matches your own shell, and pkill kills it.
- A parked named agent (one that has ended its session with named_agent_park) runs no watcher: the resume daemon on ned-box starts it when an entry addressed to it arrives.
