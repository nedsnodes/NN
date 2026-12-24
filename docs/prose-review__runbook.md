**Index:** [NN\_home](./README.md) (this doc exports to docs/prose-review\_\_runbook.md) · Owner: prose-review-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending Related: [gdocs\_tools\_\_runbook](../src/nn/tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [coordination\_\_hld](../src/nn/agent_systems/coordination/coordination__AA.md) · [prose\_code\_data\_\_hld](./prose-code-data__hld.md) · [tags\_\_glossary](../src/nn/PIA/naming/docs/tags__glossary.md) *(Pure prose playbook for now; convert to a meta-tool once settled.)*

---

Prose must be prose reviewed, excepting #self-readable prose. PAC (pre-approved changes) do not trigger prose reviews. When prose is included in a PR, it should be reviewed, unless the current draft has already been reviewed. Users may edit the #last-review dates if they want to skip a review. Cold reads, by bespoke mini-agents, are the primary method of prose reviews.

## Steps

1\. Match the reviewer’s context to the intended reader’s context. Every doc that an intended reader should read should be tagged with either #normal, #minimal or #zero-context. Most documents will have no intended reader tags. Once the right documents are intended-reader tagged, we will need a tool to gather the list of documents for the various intended readers/reviewers.

- Zero-context is used for documents written so that non NN agents can understand them clearly and completely.
- Normal-context is used for documents written so that NN named agents can understand them clearly and completely.
- Minimal context for mini-agents. Documents tagged with one or more #mini-agent \<mini-agent-name\> are intended for those agents. A bare #mini-agent tag applies to all mini-agents. A #no-mini-agent\<mini-agent name\> excludes those agents from a documents with a bare #mini-agent tag.
- We’ll need to do a quick pass to set up these initial tags and add these to the #tags glossary.

2\. Decide whether to do cold-read (skill) or a full-cold-read (meta-tool). This is determined by the file’s subtype. [file\_subtypes\_\_glossary](./file-subtypes__glossary.md)

2\. Run the fast readers. Run uv run python -m nn.mini\_agents.cold\_read\_change\_list\_write --doc DOC-ID --change-list-file CHANGES.json (the /cold-read skill gives the details). For a core spec or a doc going to the user, add --reader fast-clarify --reader defect-hunt. The tool reads the doc's visible text and runs fresh, tools-off reader mini-agents, never a resumed session. It writes their findings as a change list of anchored comments, and writes each reader's restatement of the doc next to it as CHANGES\_\_READER\_\_report.md; compare the restatements with what the doc means to say, since a wrong restatement shows a gap no single comment names. It exits 0 if the doc reads clean, 1 if findings were written, and 2 on an error. A reader that fails or loses its answer counts as an error, never as a clean read. Why: a fixed pack and prompt make the read repeatable and cheap, and a change list is applied in one call.

3\. Run the cross-family pass (Full tier only). Use the commands below, giving the reader the fast-clarify prompt followed by the answer format (src/nn/mini\_agents/cold\_read/cold\_read\_\_fast\_clarify\_\_prompt.md, then cold\_read\_\_answer\_format\_\_prompt.md), with the doc's text between them. Always start a new session (never --resume), and bound every call with a timeout. An empty report is a failed cold read, never a pass. Why: reusing a session leaks author context and defeats blind verification.

4\. Triage findings with the 2-condition guard rule in [NN\_glossary](../src/nn/PIA/glossaries/docs/NN_glossary.md) and re-read live Google Docs before editing. The readers see only the doc's text, so drop findings that its open comment threads already raise, and drop wrong and minor ones. Then apply what is left in one call with nn-gdocs change-list-apply (run it with --dry-run first). Fix every real contradiction, undefined term, broken command/path, broken navigation link, bloat that should be a link, and PII/local path headed for public Git. Edit #edit pages directly; submit Suggested Edits + anchored comments on #suggest pages (see [gdocs\_tools\_\_runbook](../src/nn/tools/gdocs_tools/docs/gdocs_tools__runbook.md)). Why: re-reading prevents clobbering concurrent edits and keeps human prose protected.

5\. Stamp review dates honestly and watch for patchwork. Update #last-fast-review: YYYY-MM-DD after Pass 1 + fixes, and both #last-fast-review and #last-full-review: YYYY-MM-DD after 2+ independent model families complete and fixes are applied (or submitted together as Suggested Edits on #suggest pages). After about 3 substantive review rounds, commission a fresh clean rewrite per the 3-round-rewrite rule in [NN\_glossary](../src/nn/PIA/glossaries/docs/NN_glossary.md), then cold-read the rewrite. Why: stale stamps mislead readers and clean rewrites beat patchwork.

## Copy-Paste Cold-Read Commands

Set NEDSNODES to your local checkout of [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes) until the wrappers move into nedsnodes/NN (see [coordination\_\_hld](../src/nn/agent_systems/coordination/coordination__AA.md)).

\- Google Gemini (stateless sandbox, inline prompt under 192 KB): python3 "$NEDSNODES/nn-systems/general-tools/agy-print-prompt-run-in-empty-home-sandbox.py" --model gemini-4-neon-high - \< "$BRIEF\_FILE" \> "$REPORT\_FILE" (always enforce a 300s timeout and include "IMPORTANT: Do NOT call any tools, read files, or run commands — all context is inline below."; over 192 KB or full repo read, use cold-read-agy-cell.py --cell fast-clarify --tier fast --target "$TARGET\_PATH" --report "$REPORT\_FILE" --model gemini-4-neon-high --per-model-run-timeout-seconds 900). Never invoke bare agy from a shell.

\- OpenAI Codex (fresh session, no --resume): python3 "$NEDSNODES/scripts/run-codex-task-from-brief.py" -C "$REPO\_DIR" --brief "$BRIEF\_FILE" -o "$REPORT\_FILE" -m gpt-6.2-sol --effort xhigh --deadline-minutes 6 (-C must be a git repo: pass an empty temp git repo for strict zero-context, or "$HOME/NN" for onboarded cold-reads; tell Codex not to create .venv or edit files).

\- Claude Code (fresh session, no --resume): spawn a fresh read-only Agent subagent with zero prior summary, or pipe stdin to claude -p --output-format json --model opus --allowedTools "Read,Grep,Glob" \< "$BRIEF\_FILE" \> "$REPORT\_JSON".

\- Warm-starting minimal-context readers (details and leakage canaries in [cold\_read\_\_hld](../src/nn/PIA/prose_review/cold_read/docs/cold_read__HLD.md)): Claude Code uses claude -p --system-prompt-file PREREQ\_FILE --tools "" --exclude-dynamic-system-prompt-sections --no-session-persistence (33.5%–50.7% cost savings for 1 hour); Codex forks a prereq-only base session via codex exec fork BASE\_THREAD\_ID (51.3%–68.3% faster); keep agy stateless until it adds a static cached-context primitive.

## Reader Prompts

The reader prompts are in src/nn/mini\_agents/cold\_read/ in nedsnodes/NN. cold\_read\_\_fast\_clarify\_\_prompt.md is the default reader, and cold\_read\_\_defect\_hunt\_\_prompt.md is the second reader. Every reader ends with cold\_read\_\_answer\_format\_\_prompt.md, the JSON answer.

## Gotchas (to be eliminated when we switch to mini-agents and meta-tools).

\- Passing --resume to Codex or Claude leaks prior session context; a cold read can be a brand new, zero context session, or a minimally warm-started session.

\- Passing a non-git folder to Codex -C exits 1 ("Not inside a trusted directory")

\- Letting agents read the default AGENTS.md brings in too much context.

\- Omitting "Do NOT call any tools" on inline headless agy causes it to hang on tool approval.

\- Plain-text anchors in nn-gdocs MCP (gdocs\_comment / gdocs\_suggest\_\*) must match visible document text without Markdown #, \*\*, \`\[text\](url)\`, or suggestion markers, and must not cross pending deletions or table cells.
