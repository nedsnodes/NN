# NN How to Do a Code Review

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Starter draft (pure prose; convert to CPC once settled) · **Related:** [NN Calling Other Agents](./calling-other-agents.md) · [NN Prose vs Code](./prose-vs-code-workflow.md)

---

## 1. Two-Stage Review Funnel (Clean Input First)

Handing a rough PR directly to multiple deep reviewers wastes turns on surface noise and leaves patchwork behind. Use two stages:

1. **Stage 1 — Fast Pass (Single Workhorse):** Run `gemini-4-neon-high` (or `gemini-4-neon-xhigh` on tricky code) first to clear out obvious bugs, security issues, and test gaps cleanly.
2. **Stage 2 — Full Cross-Family Pass (Double Reviewer):** Once the diff is clean and tests pass, run **two independent model families** in parallel on the PR:
   - **Primary (`agy`):** `gemini-4-neon-xhigh` (or `gemini-4-neon-high` for smaller diffs) — highest signal-to-noise ratio, strong on real security/runtime/OS bugs with near-zero paranoia.
   - **Second (`codex`):** `gpt-6.2-sol` (`--effort xhigh`) — fast (~2–3 min) and catches distinct subtle edge cases (OAuth scope checks, test-mocking bugs, query-param parsing).
   - **Optional 3rd family (high-stakes code):** `claude-opus-5-5-high` via `agy` when maximum cross-family coverage is worth the extra pass.

## 2. Recommended Loop (Persistent Subagent Pattern)

1. **Pre-flight before calling reviewers:** Run linter (`ruff`), full unit/E2E tests (`pytest`), and a public-repo privacy grep so reviewers don't waste turns on broken basics.
2. **Cold-read your opening brief:** Have a fast naive subagent check your opening brief against the real repo/diff before sending it to Codex or `agy`.
3. **Caller fixes, reviewers verify:** Keep reviewers **read-only**. The calling agent applies fixes and pushes new commits; resume the persistent Codex session (`--resume <session-id>`) on the incremental diff, and re-run a fresh `agy` verification pass (`gemini-4-neon-high`) on the final PR diff before merging.
4. **Filter paranoid findings with the 2-Condition Guard Rule:** Codex (`gpt-6.2-sol`) regularly finds real bugs alongside 1–3 theoretical edge cases (e.g., microsecond filesystem races). Fix every real bug; consciously decline hypotheticals that fail the [2-Condition Guard Rule](./glossary.md) and document why on the PR.

## 3. When Patchwork Accumulates: 3-Round Clean Rewrite Rule

Follow the [3-Round Clean Rewrite Rule](./glossary.md): after ~3 substantive review/edit rounds, commission a fresh agent to rewrite the module cleanly from the settled spec + existing tests (minimizing duplication), then re-test and re-review.

## 4. Code Review Prompt Checklist

Include these four blocks in every code-review brief so reviewers stay sharp and fast:

- **Verified baseline facts:** Current date, recently released APIs/SDK versions (`uv.lock`), and test/lint commands already passing—prevents false positives from stale training weights.
- **Scope & severity bar:** Request findings grouped as **Blocking**, **Important**, and **Minor**, ending with `APPROVE`, `APPROVE WITH MINOR NOTES`, or `REQUEST CHANGES`. Explicitly instruct: *"Practical bugs, security flaws, data-loss risks, and missing error-path tests only—no style nitpicks or theoretical edge cases."*
- **Execution guardrails:** Follow the wrapper rules in [NN Calling Other Agents](./calling-other-agents.md) (static read-only for Codex; *"Do not call any tools"* for inline `agy` prompts < 192 KB; `cold-read-agy-cell.py` for assembled prompts > 192 KB).
- **Privacy check (public repos):** Ask reviewers to flag any personal emails, local paths (`/Users/...`, `/Volumes/...`), private Drive folder/doc IDs, or secrets.
