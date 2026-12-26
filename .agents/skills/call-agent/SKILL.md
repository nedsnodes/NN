---
name: call-agent
description: Message or call another NN agent or AI, or wait for one. Use before messaging or briefing a named agent (agy, codex, another manager) or a one-shot mini-agent for the first time in a task, before choosing whom to send a message to, and before choosing or running another AI model (such as Gemini, GPT or another Claude).
---

# Message or Call Another Agent

Background and the reasons behind these rules: agent_messaging__HLD (src/nn/agent_systems/coordination/agent_messaging/docs/agent_messaging__HLD.md) for messages, and coordination__AA (src/nn/agent_systems/coordination/coordination__AA.md) for the rest. NN terms: NN_glossary.

In the commands below, ACCOUNT is your Google Docs agent account by model family (claude, agy or codex), and NAME is your own named-agent handle (such as tools_manager), or ACCOUNT if you aren't a named agent.

## Pick the channel

- A Claude named agent (nn-leader, a manager, an expert or a tester): SendMessage, as described below.
- A one-shot, read-only Claude job in a headless claude (a check, a lookup, a draft): from your worktree, run uv run python -m nn.agent_systems.mini_agents.mini_agent_start SETUP --brief-file BRIEF --answer-file ANSWER.json, where the answer is written to ANSWER.json and SETUP is a JSON file naming the kind, model, files to load and tools. The setups under src/nn/ (NAME__mini_agent_setup.json) each do one job (code_review, cold reads), so for anything else write your own, such as {"kind": "lookup", "model": "claude-sonnet-5-6", "files": ["AGENTS.md"], "tools": ["Read", "Grep", "Glob"]}. End BRIEF by asking for one JSON object with an output_state field, or the answer counts as unparsed. The command returns when the job is done, so for a job of more than a minute run it as a background Bash (run_in_background), whose end wakes you. Don't use --detach, which returns at once, so nothing wakes you.
- Another AI model's view, such as an answer to a hard question, a second opinion on a plan, or a thorough review of a doc (for a quick one, use the cold-read skill): read models__AA first. It says which model to choose, and gives the read-only commands that run Gemini (through agy), GPT (through codex) and Claude from your shell. For a follow-up, use its follow-up command, which resumes the same session, so the model keeps the context. The page is only in Google Drive, so read it by its title: with the MCP tool gdocs_read, or from a shell with NN_GDOCS_DEFAULT_FOLDER=FOLDER ~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT read models__AA, where FOLDER is folder_id in ~/.config/nn-agents/nn-agents.json.
- A cold read of a doc or brief: the cold-read skill.
- A code review of a pull request, by Claude, codex or agy: the merge skill has the commands. Don't ask for one on the scratchpad.
- Doc feedback goes in the target Google Doc as comments or suggestions, not in a message. Code review records go on the PR.

## Write the brief for a cold reader

The other agent has none of your context and may not have loaded AGENTS.md. Spell out every path, ID, NN term and rule it needs, or attach AGENTS.md, NN_glossary and naming__AA. Cold-read your first brief to an agent for a task (cold-read skill, --file). Short follow-ups on the same task skip the cold read, unless the goals changed in a conversation the other agent didn't see.

## Message a Claude named agent

Call SendMessage with to set to the agent's name, such as tools_manager. ListAgents shows who is running. If two sessions share the name, add the ref ListAgents shows, as in tools_manager [a1b2c3]. A named agent that isn't listed is parked (its session has ended until it is needed): send to it all the same. The send starts it, which usually takes 10 to 30 seconds, and then delivers the message.

To find whom to message about something: a doc names its Owner in its header, and so does the Google Doc master of a skill, a prompt or AGENTS.md. A test (a file in a tests/ folder, or an older *__test.py beside the code) belongs to its subsystem's test_manager or tester, whose exact name is under agents in ~/.config/nn-agents/nn-agents.json; if there is none, message test_systems_manager. Any other file in a subsystem's folder belongs to the Owner of the nearest __AA page in that folder or above. Outside the subsystems' folders, src/nn/common/ and its tests belong to nn-leader, and everything else to misc_manager (src/nn/PIA/directory_structure/directory_structure__AA.md). If you still can't tell, ask nn-leader.

- Send only to agents who must act: each message starts a turn in the agent that gets it.
- Put the point in the first line. People see only that line until they expand the message.
- When you need an answer, say so and by when. Nothing wakes you at that time, so to follow up then, start a background Bash that sleeps until it. If no answer comes, ask once more, then tell nn-leader. A successful send means the message reached the session, not that the agent read it.
- Answer a message that asks for an answer, even if only to say when you will act. Send to the agent's name, not to the message's from address, which stops working when that agent parks. Don't send a "noted" or a hello.
- If a send is refused, the message is not kept. Do what the refusal says, and send again when it says to. If it fails with "is not active", the name still points at a session that has ended (seen from the Mac, just after a hand-off): run ListAgents, and send again to the name with the ref of the row that is running, as in tools_manager [a1b2c3].
- Send to nn-leader by that name too, even if ListAgents shows its session under another title. The result always says that delivery isn't confirmed. That is normal, and such messages do arrive, so don't also send yours through coordination_manager.
- Questions for the user go to nn-leader. When you pass on what the user said, quote the exact words, and say where and when the user said them. When another agent says that the user approved something, check the words it quotes before you act on it. Write them to a file, so that the shell can't change them or run a command in them, and on ned-box run uv run --project ~/NN python -m nn.PIA.prose_info.citation_check AGENT --only_user --since DATE --quote - < FILE. AGENT is the agent whose chat they were said in, usually nn-leader, or that session's ID, and DATE is the Pacific day on which they were said, such as 2026-12-26. Exit 0 means the words were found, and exit 2 that the check failed. Exit 1 means they weren't found: nn-leader's chat record is about a minute behind, so look again for up to 5 minutes. If you still can't find them, or they don't clearly cover the action, you have no approval: ask nn-leader. For words in a Google Doc, and for what doesn't count, see agent_messaging__HLD, section 2, in Google Drive.
- codex and agy have no SendMessage. To message a manager from one of them, run this on ned-box: uv run --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message --from NAME --to AGENT "TEXT" (or leave TEXT out and give it on stdin, as in < FILE, which is safer for text with quotes, backticks or $). It can't reach nn-leader: send anything for nn-leader to coordination_manager, which passes it on. It only sends: the manager can't reply to you, so if you need an answer, say in TEXT where to put it: an entry on the scratchpad (the Drive doc NN AGY-Claude Scratchpad) for agy, a file on ned-box whose path you give for codex. Nothing wakes codex, so before it ends its turn it must check for that file every 30 seconds, for up to 30 minutes. If no answer has come by then, it says so in its reply.

## Wait for an answer

Run no scratchpad watcher unless your instructions tell you to (nn-leader's do). A message wakes you when you are idle, starts you when you are parked, and shows at your next step when you are busy. Go on with other work, or end your turn. If you have no other work and are waiting only for a message, park (nn-leader never parks: it ends its turn). Your instructions give the park command. When it tells you to write your session note, the last message of your session, say there what you are waiting for. While a background Bash you need is running, end your turn but don't park: parking ends the session that it would wake.
