# NN Calling Other Agents

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Active draft · **Related:** [NN How to Do a Code Review](./how-to-code-review.md) · [NN How to Do a Prose Review](./how-to-prose-review.md)
**Detailed Operating Notes & Wrappers (Predecessor Repo):** [nedsnodes-codex-and-gemini-operating-notes.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-codex-and-gemini-operating-notes.md) · [run-codex-task-from-brief.py](https://github.com/nedsnodes/nedsnodes/blob/main/scripts/run-codex-task-from-brief.py) · [agy-print-prompt-run-in-empty-home-sandbox.py](https://github.com/nedsnodes/nedsnodes/blob/main/nn-systems/general-tools/agy-print-prompt-run-in-empty-home-sandbox.py) · [cold-read-agy-cell.py](https://github.com/nedsnodes/nedsnodes/blob/main/nn-systems/cold-read/cold-read-agy-cell.py)

---

## Core Pattern: Persistent Subagent Calls

When one NedsNodes (**NN**) agent needs a second opinion, code review, or specialist work from another AI, **call it directly like a persistent subagent** instead of using a shared doc as a chat log:

- **Where wrappers live today:** Until NN 2.0 migrates its own wrappers into `nedsnodes/NN`, invoke the battle-tested Python wrappers from a local checkout of [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes).
- **First turn (Codex):** `python3 <nedsnodes>/scripts/run-codex-task-from-brief.py -C <dir> --brief <file> -o <report> -m gpt-6.2-sol --effort xhigh` — capture `session id:` from `<report>.run.log`.
- **Follow-ups (Codex & Claude Code — caller fixes, reviewer verifies):** Pass `--resume <session-id>` to `run-codex-task-from-brief.py` (with a new `-o <report-2>` path so you don't overwrite the first report), or `claude -p --output-format json "<prompt>"` (first turn, capturing `session_id`) followed by `claude -p --resume <session-id> "<follow-up>"`. The **calling agent** applies fixes while the **resumed reviewer** verifies the new diff.
- **Stateless headless `agy` calls:** `python3 <nedsnodes>/nn-systems/general-tools/agy-print-prompt-run-in-empty-home-sandbox.py --model gemini-4-neon-high - < brief.md > report.md` (prompts < 192 KB; use `cold-read-agy-cell.py` for larger checkouts). Headless `agy` sandbox wrappers are stateless (no `--resume`), so follow-up verifications run fresh on the updated diff.
- **Keep Google Docs & GitHub PRs clean:** Use Google Docs for human + multi-AI prose review and PRs for code review records—not agent-to-agent chatter.

## Cold-Read Rule for Briefs & Docs

Another agent starts **cold** with none of your chat context:

1. **Cold-read every opening brief:** Before sending the first brief in a series, have a fast **naive subagent** check it against the real files for missing context, wrong paths, or ambiguous scope.
2. **Follow-ups normally skip cold-read:** Once a persistent session is running, short follow-ups can go straight to that session.
3. **Re-cold-read after side conversations:** If you and the human change goals or constraints the other agent never saw, cold-read the next brief.
4. **Document cold-reads always start fresh:** Never use `--resume` when asking an agent to cold-read a doc.

## Sharp Gotchas (Full Flag Reference in Operating Notes)

- **Codex (`codex`):**
  - Always call via `run-codex-task-from-brief.py` (closed stdin, hard deadline, credential isolation, `<report>.run.log`).
  - Verify model slugs in `~/.codex/models_cache.json` (unknown slugs hang silently); prefer `gpt-6.2-sol` (`--effort xhigh`).
  - Headless MCP (`nn-gdocs`) requires per-tool `approval_mode = "approve"` in `~/.codex/config.toml` (see [NN Setup Checklist](./setup-checklist.md)).
  - Use `--prefetch-github` (`pr list/view`, `issue list/view`, read-only `api`) since the sandbox blocks `gh` credentials. Pass `--web-search` + point to lockfiles for recent APIs, tell static reviewers not to create `.venv` in read-only checkouts, and note `--writable-root` cannot combine with `--resume`.
- **Antigravity (`agy`):**
  - Never invoke bare `agy` from a shell—even without `--dangerously-skip-permissions` it reads files and runs permitted commands, and its own `--sandbox` does not isolate credentials. Always use `agy-print-prompt-run-in-empty-home-sandbox.py` (for inline prompts under 192 KB) or `cold-read-agy-cell.py` (for larger read-only checkouts via `--add-dir`).
  - **Prevent silent hangs & MCP boundary on headless `agy`:** `agy-print-prompt-run-in-empty-home-sandbox.py` runs without `--dangerously-skip-permissions` or `--print-timeout`. Always state *"Do not call any tools—all context is inline below"* in inline prompts so `agy` never stalls waiting for approval. For Google Docs prose reviews, headless `agy` reads **exported Markdown offline** via this wrapper, while interactive `agy` sessions and headless Codex use live `nn-gdocs` MCP directly.
  - Check available models (including `gemini-4-neon-high`, `gemini-4-neon-xhigh`, `gemini-4-carbon-high`, `claude-opus-5-5-high`) via `agy models`—`agy` encodes reasoning effort in the model ID.
- **Claude Code (`claude -p`):** Interactive `/login` kills active headless sessions; bound and checkpoint long batches against overnight login expiry.
- **Ask the agent about itself (then verify):** When stuck on Codex or Claude CLI flags/configs, you can ask Codex or Claude directly—just verify against `--help` or live docs, since models occasionally miss their own newest flags.
