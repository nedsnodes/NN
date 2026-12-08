**Index:** [NN Home](./README.md) (this doc exports to docs/prose-review__runbook.md) · Owner: prose-review-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending Related: [NN Google Docs__runbook](./google-docs__runbook.md) · [NN How to Do a Cold Read](./prose-review__runbook.md) · [NN Working with Other Agents HLD](./working-with-other-agents-hld.md) · [NN Prose Code Data HLD](./prose-code-data-hld.md) · [NN Tags__glossary](./tags__glossary.md) *(Pure prose playbook for now; convert to CPC once settled.)*

---

- When to read this: before asking the user to review or publish any #live or #aspirational NN doc, or before sending an opening brief to another agent.  
- Who does it: any agent authoring or reviewing NN prose (Owner: prose-review-manager).  
- Done when: the required cold-read tier (fast or full cross-family) has completed on a genuinely fresh session (never --resume), fixes are applied (directly on #edit pages, or as Suggested Edits on #suggest pages), and #last-fast-review / #last-full-review is stamped to today's date (leave #notes and #placeholder docs at pending until promoted).  
-   
- A cold read is the primary method of prose review: a genuinely fresh AI session with zero prior chat history reads the doc blind so it catches the context the author unconsciously filled in.  
- 

- ## Steps

- 1. Choose the review tier and reader persona. Fast cold-read (everyday #live/#aspirational drafts, opening briefs): single workhorse model (gemini-4-neon-high, or gemini-4-neon-xhigh for dense specs) using the Minimal-Context / Onboarded persona (AGENTS.md + [NN Glossary](./glossary.md) + [NN Naming Rules](./naming-rules.md), zero chat history — proven 98.6% recall and 37%–50% less noise in [NN Warm-Start Cold Readers](./warm-start-cold-readers.md)). Full cross-family cold-read (core specs, docs before human approval, major multi-doc updates): at least 2 independent model families — Pass 1 fast (Gemini Neon) + fixes, then Pass 2 cross-family (OpenAI gpt-6.2-sol xhigh), plus optional Pass 3 (Claude Opus) on high-stakes specs. Use the Zero-Context persona (target doc alone) for newcomer/public docs (README, [NN Setup Checklist](./setup-checklist.md)), opening briefs, and the second leg of dual-audience Full cold-reads. Why: firing all families at a rough draft wastes turns on surface noise, and matching persona to audience avoids false positives.  
- 2. Package the input cleanly. For Google Docs via offline snapshot: fetch live text, open comments, pending suggestions, and links via nn-gdocs --account AGENT read DOC_ID into BRIEF_FILE (render post-accept text when reviewing pending suggestions; keep inline headless agy prompts under 192 KB). For interactive sessions or headless Codex with nn-gdocs MCP (see [NN Setup Checklist](./setup-checklist.md)): use the Two-Step Live Hybrid — read all target docs and open threads first, synthesize holistically, then post at most 0–3 net-new comments/suggestions per doc under the reviewer's own account. Why: interleaving reads and comments biases reviewers toward local paragraph fixes, while offline exports miss open threads.  
- 3. Run the fresh cold-read session (never pass --resume). Use the copy-paste commands and prompt template below. Bound every headless call with a timeout and treat an empty report as a failed cold-read (never a pass). Why: reusing a session leaks author context and defeats blind verification.  
- 4. Triage findings with the 2-condition guard rule in [NN Glossary](./glossary.md) and re-read live Google Docs before editing. Fix every real contradiction, undefined term, broken command/path, broken navigation link, bloat that should be a link, and PII/local path headed for public Git. Edit #edit pages directly; submit Suggested Edits + anchored comments on #suggest pages (see [NN Google Docs__runbook](./google-docs__runbook.md)). Why: re-reading prevents clobbering concurrent edits and keeps human prose protected.  
- 5. Stamp review dates honestly and watch for patchwork. Update #last-fast-review: YYYY-MM-DD after Pass 1 + fixes, and both #last-fast-review and #last-full-review: YYYY-MM-DD after 2+ independent model families complete and fixes are applied (or submitted together as Suggested Edits on #suggest pages). After about 3 substantive review rounds, commission a fresh clean rewrite per the 3-round-rewrite rule in [NN Glossary](./glossary.md), then cold-read the rewrite. Why: stale stamps mislead readers and clean rewrites beat patchwork.  
- 

- ## Copy-Paste Cold-Read Commands

- Set NEDSNODES to your local checkout of [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes) until the wrappers move into nedsnodes/NN (see [NN Working with Other Agents HLD](./working-with-other-agents-hld.md)).  
- - Google Gemini (stateless sandbox, inline prompt under 192 KB): python3 "\$NEDSNODES/nn-systems/general-tools/agy-print-prompt-run-in-empty-home-sandbox.py" --model gemini-4-neon-high - \< "\$BRIEF_FILE" \> "\$REPORT_FILE" (always enforce a 300s timeout and include "IMPORTANT: Do NOT call any tools, read files, or run commands — all context is inline below."; over 192 KB or full repo read, use cold-read-agy-cell.py --cell fast-clarify --tier fast --target "\$TARGET_PATH" --report "\$REPORT_FILE" --model gemini-4-neon-high --per-model-run-timeout-seconds 900). Never invoke bare agy from a shell.  
- - OpenAI Codex (fresh session, no --resume): python3 "\$NEDSNODES/scripts/run-codex-task-from-brief.py" -C "\$REPO_DIR" --brief "\$BRIEF_FILE" -o "\$REPORT_FILE" -m gpt-6.2-sol --effort xhigh --deadline-minutes 6 (-C must be a git repo: pass an empty temp git repo for strict zero-context, or "\$HOME/NN" for onboarded cold-reads; tell Codex not to create .venv or edit files).  
- - Claude Code (fresh session, no --resume): spawn a fresh read-only Agent subagent with zero prior summary, or pipe stdin to claude -p --output-format json --model opus --allowedTools "Read,Grep,Glob" \< "\$BRIEF_FILE" \> "\$REPORT_JSON".  
- - Warm-starting minimal-context readers (details and leakage canaries in [NN Warm-Start Cold Readers](./warm-start-cold-readers.md)): Claude Code uses claude -p --system-prompt-file PREREQ_FILE --tools "" --exclude-dynamic-system-prompt-sections --no-session-persistence (33.5%–50.7% cost savings for 1 hour); Codex forks a prereq-only base session via codex exec fork BASE_THREAD_ID (51.3%–68.3% faster); keep agy stateless until it adds a static cached-context primitive.  
- 

- ## Copy-Paste Cold-Read Prompt Template

- You are a fresh naive cold-reader with zero prior context on NedsNodes (NN). [For inline headless agy ONLY: IMPORTANT — Do NOT call any tools, read files, or run commands. All context is inline below.] [For Codex static review: Read-only pass — do not modify files or create .venv.]  
- Read the [document(s) / brief / diff] below as (1) a human engineer onboarding to NN and (2) an AI agent trying to execute it without guessing.  
- Calibration: Practical reader friction only. Every finding must name the concrete confusion, contradiction, wrong path/command, or failure a real reader will hit. Skip style nitpicks and speculative edge cases.  
- Check specifically for: (1) self-contradictions or cross-doc conflicts; (2) missing steps, undefined terms/acronyms, or unrunnable commands/paths; (3) broken navigation/links or personal emails/local paths in docs headed for public Git.  
- Task probe (optional — highest signal): Using ONLY this document, complete [the one concrete task this doc exists for] and quote the exact sentence(s) you relied on.  
- Group findings by severity (Blocking, Important, Minor) with exact quotes or line references. End with PASS or NEEDS FIXES.  
- 

- ## Gotchas

- - Passing --resume to Codex or Claude leaks prior session context; a cold read is always a brand-new session.  
- - Passing a non-git folder to Codex -C exits 1 ("Not inside a trusted directory"), and passing a repo with AGENTS.md silently converts a zero-context run into an onboarded run.  
- - Omitting "Do NOT call any tools" on inline headless agy causes it to hang on tool approval.  
- - Plain-text anchors in nn-gdocs MCP (gdocs_comment / gdocs_suggest_\*) must match visible document text without Markdown #, \*\*, [text](url), or suggestion markers, and must not cross pending deletions or table cells.
