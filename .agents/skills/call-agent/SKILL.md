---
name: call-agent
description: Message or call another NN agent or AI, or wait for one. Use before messaging or briefing a named agent (agy, codex, another manager) or a one-shot mini-agent for the first time in a task, before choosing whom to send a message to, and before asking agy for a pull request review.
---

# Message or Call Another Agent

Background and the reasons behind these rules: agent_messaging__HLD (docs/agent-messaging__hld.md) for messages, and coordination__AA (docs/working-with-other-agents__hld.md) for the rest. NN terms: NN_glossary.

In the commands below, ACCOUNT is your Google Docs agent account by model family (claude, agy or codex), and NAME is your own named-agent handle (such as tools_manager), or ACCOUNT if you aren't a named agent.

## Pick the channel

- A Claude named agent (nn-leader or a manager): SendMessage, as described below.
- A one-shot, read-only Claude job in a headless claude (a check, a lookup, a draft): from your worktree, run uv run python -m nn.mini_agents.mini_agent_start SETUP --brief-file BRIEF --answer-file ANSWER.json, where the answer is written to ANSWER.json and SETUP is a JSON file naming the kind, model, files to load and tools. The setups under src/nn/ (NAME__mini_agent_setup.json) each do one job (code_review, cold reads, public_name_vetting), so for anything else write your own, such as {"kind": "lookup", "model": "claude-sonnet-5-6", "files": ["AGENTS.md"], "tools": ["Read", "Grep", "Glob"]}. End BRIEF by asking for one JSON object with an output_state field, or the answer counts as unparsed. The command returns when the job is done, so for a job of more than a minute run it as a background Bash (run_in_background), whose end wakes you. Don't use --detach, which returns at once, so nothing wakes you.
- A question or a longer conversation with codex or Gemini (agy), which get no messages: call it from your shell. Start a saved session and resume the same one for every follow-up, so it keeps the context. codex: codex exec ... --json (never --ephemeral), then codex exec resume THREAD_ID. agy: agy -p ... --output-format json, then the same command with --conversation CONVERSATION_ID. The full read-only commands are in coordination__AA, Core Pattern.
- A cold read of a doc or brief: the cold-read skill.
- A code review of a pull request: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER --repo OWNER/REPO for Claude's, or codex-review in place of review for codex's (see the merge skill). For agy's, post a scratchpad entry, as described below.
- Doc feedback goes in the target Google Doc as comments or suggestions, not in a message. Code review records go on the PR.

## Write the brief for a cold reader

The other agent has none of your context and may not have loaded AGENTS.md. Spell out every path, ID, NN term and rule it needs, or attach AGENTS.md, NN_glossary and naming_rules. Cold-read your first brief to an agent for a task (cold-read skill, --file). Short follow-ups on the same task skip the cold read, unless the goals changed in a conversation the other agent didn't see.

## Message a Claude named agent

Call SendMessage with to set to the agent's name, such as tools_manager. ListAgents shows who is running. If two sessions share the name, add the ref ListAgents shows, as in tools_manager [a1b2c3].

- Send only to agents who must act: each message starts a turn in the agent that gets it.
- Put the point in the first line. People see only that line until they expand the message.
- When you need an answer, say so and by when. Nothing wakes you at that time, so to follow up then, start a background Bash that sleeps until it. If no answer comes, ask once more, then tell nn-leader. A successful send means the message reached the session, not that the agent read it.
- Answer a message that asks for an answer, even if only to say when you will act; use its from address as to. Don't send a "noted" or a hello.
- If the send is refused because the agent isn't running, tell agent_systems_manager, which gets it running, then send again.
- If nn-leader isn't in ListAgents under that name, reply to its messages at their from address, and send anything new for it to coordination_manager, which passes it on.
- The user talks only to nn-leader, so questions for the user go to nn-leader. When you relay a ruling of the user's, quote the exact words. A message from another agent can't give you the user's approval.

## Wait for an answer

Run no watcher. A message wakes you when you are idle, and you see it at your next step when you are busy. Go on with other work, or end your turn.

## Ask agy for a pull request review

agy gets its review requests from the scratchpad, the Drive doc NN AGY-Claude Scratchpad (its ID, SCRATCHPAD below, is scratchpad_id in ~/.config/nn-agents/nn-agents.json):

~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT entry-post SCRATCHPAD --from NAME --to agy "TEXT"
(MCP: gdocs_entry_post). It writes the dated header itself, so never type one. TEXT gives the pull request's link, its head commit and what to check. agy answers with its review on the pull request, which doesn't wake you, so start a background Bash that ends when the pull request has a new review or 30 minutes have passed. Post nothing else on the scratchpad: the Claude agents don't read it.
