Owner: agent_instructions_manager

Parent: [agent\_instructions\_\_AA](./agent_instructions__AA.md)

To use or change agent\_instructions, read: [agent\_instructions\_\_AA](./agent_instructions__AA.md) · [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: [agent\_instructions\_\_HLD](./docs/agent_instructions__HLD.md)

---

# The Google Doc master of every agent instruction

Every instruction or prompt that agents load again and again has a Google Doc master. This page links them all, so that everyone can find and read them. To change, export or add one, do what [agent\_instructions\_\_AA](./agent_instructions__AA.md), section 5, says. A link's text must be the doc's current title: when you rename a master, correct it here too. A daily check, instructions\_export\_drift\_check, reports an instructions doc, AGENTS or a master in PLAIN\_TEXT\_MASTERS that isn't linked here. PLAIN\_TEXT\_MASTERS, in the code of plain\_text\_masters\_export, says which file each skill, prompt and shared text is exported to.

A master may stand here before the PR that adds it to PLAIN\_TEXT\_MASTERS is merged. Until then it isn't exported or checked.

## 1. One Named Agent's Instructions

Exported to \~/.config/nn-agents/NAME\_\_instructions.md on the agent's machine.

- Mac: nn-leader\_\_instructions (Drive only)
- ned-box: agent\_instructions\_manager\_\_instructions (Drive only) · agent\_systems\_coder\_\_instructions (Drive only) · agent\_systems\_manager\_\_instructions (Drive only) · agent\_systems\_test\_coder\_\_instructions (Drive only) · agent\_systems\_test\_manager\_\_instructions (Drive only) · benchmark\_systems\_manager\_\_instructions (Drive only) · code\_review\_system\_manager\_\_instructions (Drive only) · code\_review\_system\_test\_manager\_\_instructions (Drive only) · code\_to\_design\_manager\_\_instructions (Drive only) · coordination\_manager\_\_instructions (Drive only) · design\_to\_main\_manager\_\_instructions (Drive only) · design\_to\_main\_test\_manager\_\_instructions (Drive only) · directory\_structure\_manager\_\_instructions (Drive only) · docs\_manager\_\_instructions (Drive only) · docs\_test\_manager\_\_instructions (Drive only) · efficiency\_manager\_\_instructions (Drive only) · efficiency\_test\_manager\_\_instructions (Drive only) · external\_benchmarks\_manager\_\_instructions (Drive only) · external\_projects\_manager\_\_instructions (Drive only) · gdocs\_tools\_coder\_\_instructions (Drive only) · gdocs\_tools\_test\_coder\_\_instructions (Drive only) · git\_and\_github\_manager\_\_instructions (Drive only) · git\_and\_github\_test\_manager\_\_instructions (Drive only) · glossaries\_manager\_\_instructions (Drive only) · identity\_and\_security\_manager\_\_instructions (Drive only) · identity\_and\_security\_test\_manager\_\_instructions (Drive only) · jhawk\_manager\_\_instructions (Drive only) · maintenance\_manager\_\_instructions (Drive only) · maintenance\_test\_manager\_\_instructions (Drive only) · marketing\_manager\_\_instructions (Drive only) · meta\_tools\_manager\_\_instructions (Drive only) · misc\_manager\_\_instructions (Drive only) · operations\_manager\_\_instructions (Drive only) · pinfo\_manager\_\_instructions (Drive only) · prose\_review\_system\_coder\_\_instructions (Drive only) · prose\_review\_system\_manager\_\_instructions (Drive only) · prose\_review\_system\_test\_coder\_\_instructions (Drive only) · prose\_review\_system\_test\_manager\_\_instructions (Drive only) · setup\_manager\_\_instructions (Drive only) · test\_systems\_manager\_\_instructions (Drive only) · test\_systems\_test\_manager\_\_instructions (Drive only) · tools\_manager\_\_instructions (Drive only) · tools\_test\_manager\_\_instructions (Drive only) · user\_experience\_manager\_\_instructions (Drive only)

## 2. Texts That Named Agents Share

nn-leader, on the Mac, gets none of these.

- All named agents on ned-box: named\_agent\_standing\_text\_\_prompt (Drive only)
- One kind, which the end of the agent's name shows (a test\_coder doesn't get the coder's text): test\_manager\_standing\_text\_\_prompt (Drive only) · coder\_standing\_text\_\_prompt (Drive only) · test\_coder\_standing\_text\_\_prompt (Drive only)
- The last line of the system prompt of each of them, on what happens after a compaction: named\_agent\_standing\_text\_after\_compaction\_\_prompt (Drive only)

## 3. Texts That a Program Loads in Every Session

- AGENTS.md: [AGENTS](../../../../AGENTS.md)
- The Mac's \~/.claude/CLAUDE.md: mac\_claude\_\_instructions (Drive only)
- ned-box's \~/.claude/CLAUDE.md: ned\_box\_claude\_\_instructions (Drive only)
- agy's \~/.gemini/config/GEMINI.md on the Mac: agy\_\_instructions (Drive only). Antigravity, the program that agy runs in, also loads \~/.gemini/config/AGENTS.md at start. That is a symlink to the Mac's \~/NN/AGENTS.md, so its master is AGENTS (checked 2026-12-09).
- \~/.codex/AGENTS.md on the Mac and on ned-box, one master for both: codex\_\_instructions (Drive only)
- The instructions that the nn-gdocs MCP server sends to every agent that loads it: nn\_gdocs\_MCP\_\_instructions (Drive only)

## 4. Skills

- ask\_docs\_skill\_\_instructions (Drive only) · call\_agent\_skill\_\_instructions (Drive only) · cold\_read\_skill\_\_instructions (Drive only) · git\_and\_github\_skill\_\_instructions (Drive only) · merge\_skill\_\_instructions (Drive only) · rename\_or\_move\_everywhere\_skill\_\_instructions (Drive only) · root\_cause\_skill\_\_instructions (Drive only)

## 5. Prompts

The texts that tools and hooks give to mini-agents, documentation-expert and named agents.

- AA\_writing\_rules\_\_prompt (Drive only) · advisor\_trial\_line\_\_prompt (Drive only) · agent\_eval\_run\_judge\_\_prompt (Drive only) · browser\_use\_runbook\_hook\_\_prompt (Drive only) · changed\_docs\_notice\_\_prompt (Drive only) · changed\_paragraphs\_cold\_read\_\_prompt (Drive only) · changed\_paragraphs\_new\_names\_\_prompt (Drive only) · changed\_paragraphs\_page\_\_prompt (Drive only) · cold\_read\_about\_document\_\_prompt (Drive only) · cold\_read\_answer\_format\_\_prompt (Drive only) · cold\_read\_defect\_hunt\_\_prompt (Drive only) · cold\_read\_defect\_hunt\_zero\_context\_\_prompt (Drive only) · cold\_read\_sentence\_restater\_\_prompt (Drive only) · cold\_read\_sentence\_restater\_zero\_context\_\_prompt (Drive only) · cold\_read\_linked\_docs\_hook\_\_prompt (Drive only) · cold\_read\_linked\_docs\_hook\_missing\_link\_\_prompt (Drive only) · cold\_read\_one\_message\_\_prompt (Drive only) · cold\_read\_writing\_guide\_\_prompt (Drive only) · cold\_read\_zero\_context\_reader\_\_prompt (Drive only) · design\_code\_differences\_find\_\_prompt (Drive only) · design\_code\_differences\_find\_role\_\_prompt (Drive only) · documentation\_expert\_refresh\_\_prompt (Drive only) · documentation\_expert\_refresh\_deleted\_\_prompt (Drive only) · documentation\_expert\_system\_\_prompt (Drive only) · documentation\_expert\_warm\_\_prompt (Drive only) · due\_agent\_messages\_send\_date\_question\_\_prompt (Drive only) · failed\_calls\_digest\_\_prompt (Drive only) · glossary\_conflict\_check\_\_prompt (Drive only) · glossary\_conflict\_check\_judge\_\_prompt (Drive only) · glossary\_definition\_check\_\_prompt (Drive only) · glossary\_definition\_check\_reader\_\_prompt (Drive only) · HLD\_writing\_rules\_\_prompt (Drive only) · link\_lines\_message\_\_prompt (Drive only) · mini\_agent\_start\_\_prompt (Drive only) · named\_agent\_context\_handoff\_hook\_\_prompt (Drive only) · named\_agent\_context\_handoff\_hook\_automatic\_park\_waits\_\_prompt (Drive only) · named\_agent\_context\_handoff\_hook\_park\_waits\_\_prompt (Drive only) · named\_agent\_park\_next\_\_prompt (Drive only) · named\_agent\_park\_next\_note\_saved\_\_prompt (Drive only) · named\_agent\_park\_next\_hand\_off\_\_prompt (Drive only) · named\_agent\_session\_handoff\_note\_\_prompt (Drive only) · named\_agent\_session\_handoff\_note\_previous\_dialog\_\_prompt (Drive only) · named\_agent\_session\_handoff\_note\_reopened\_\_prompt (Drive only) · named\_agent\_start\_context\_crashed\_again\_\_prompt (Drive only) · named\_agent\_start\_context\_resumed\_\_prompt (Drive only) · named\_agent\_start\_opening\_\_prompt (Drive only) · named\_agent\_start\_provenance\_\_prompt (Drive only) · named\_agents\_reconnect\_and\_continue\_go\_on\_\_prompt (Drive only) · pull\_request\_mini\_agent\_review\_\_prompt (Drive only) · pull\_request\_mini\_agent\_review\_check\_\_prompt (Drive only) · pull\_request\_mini\_agent\_review\_check\_role\_\_prompt (Drive only) · pull\_request\_mini\_agent\_review\_find\_\_prompt (Drive only) · pull\_request\_mini\_agent\_review\_opening\_\_prompt (Drive only) · pull\_request\_review\_agy\_brief\_\_prompt (Drive only) · pull\_request\_review\_check\_role\_\_prompt (Drive only) · recurrence\_judge\_\_prompt (Drive only) · reader\_report\_at\_park\_\_prompt (Drive only) · reader\_report\_notice\_\_prompt (Drive only) · runbook\_writing\_rules\_\_prompt (Drive only) · send\_named\_agent\_message\_recipient\_\_prompt (Drive only) · send\_named\_agent\_message\_sender\_\_prompt (Drive only) · tool\_message\_compare\_\_prompt (Drive only) · tool\_message\_list\_\_prompt (Drive only) · tool\_message\_notice\_\_prompt (Drive only) · tool\_message\_read\_\_prompt (Drive only) · user\_decision\_check\_\_prompt (Drive only) · user\_decision\_check\_message\_\_prompt (Drive only) · user\_decision\_check\_role\_\_prompt (Drive only)
