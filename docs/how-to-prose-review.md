# NN How to Do a Prose Review (Cold-Read)

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Starter draft (pure prose; convert to CPC once settled) · **Related:** [NN Calling Other Agents](./calling-other-agents.md) · [NN Prose vs Code](./prose-vs-code-workflow.md)

---

## 1. Why Cold-Reading Prose Is Mandatory

Coding agents naturally write assuming the reader shares their session context—which breaks down on custom projects like NN. **Almost all NN prose must be cold-read** by a genuinely **fresh session** (never `--resume`) before a human spends time reviewing or publishing it.

## 2. Two Tiers: Fast Cold-Read vs. Full Cross-Family Cold-Read

| Tier | When to Use | Reviewer(s) | Goal |
| :---- | :---- | :---- | :---- |
| **Fast Cold-Read** | Everyday drafts, opening cross-agent briefs, quick iterations | Single workhorse: **`gemini-4-neon-high`** (or `gemini-4-neon-xhigh` for dense specs) | Fast (~1–2 min) pass catching missing context, wrong paths, undefined terms, and broken links |
| **Full Cross-Family Cold-Read** | Core NN docs, specs before human approval, major multi-doc updates | Cross-family panel: **Google (`gemini-4-neon-high`/`xhigh`) + OpenAI (`gpt-6.2-sol` `xhigh`) + Claude (`claude-opus-5-5-high` via `agy`)** | Each model family brings a distinct outside worldview, catching blind spots a single model misses |

**Staged full cold-read (don't fire all families at a rough draft at once):**
1. **Pass 1 — Fast pass (`gemini-4-neon-high`):** Clear surface confusion, broken commands, and obvious cross-doc mismatches, then apply fixes.
2. **Pass 2 — Live cross-family pass (`gpt-6.2-sol` `xhigh` via `nn-gdocs` Two-Step Hybrid):** Read the cleaned-up live docs and open threads, catch cross-family blind spots, and post net-new inline comments/suggestions, then apply clear fixes.
3. **Pass 3 — Third-family deep pass (`claude-opus-5-5-high`, or `gemini-4-neon-xhigh` if 3rd-party quota is unavailable):** Run the third family on the tightened doc so its full budget goes to deep structural/conceptual gaps rather than surface noise.

## 3. Recommended Google Docs Workflow: Two-Step Live Hybrid

Empirical testing (offline Markdown export vs. live `nn-gdocs` MCP commenting) showed that interleaving reads and comments biases reviewers toward local paragraph fixes, while offline exports miss open comment threads and merge pending suggestions inline:

- **Interactive `agy`/`claude` sessions & headless Codex (`nn-gdocs` MCP):** Use the **two-step live hybrid**:
  1. **Read live & synthesize holistically first:** Call `gdocs_list_folder` + `gdocs_read` on **all** target docs (reading existing `[+SUGGESTED_INS:...]`/`[-SUGGESTED_DEL:...]` markers and open comment threads), and finish your cross-doc synthesis *before* posting anything.
  2. **Post selectively in Google Docs:** Post only the highest-value **net-new** findings under the reviewer's own account (`gdocs_comment` for contradictions/gaps/questions; `gdocs_suggest_replace` only for clear small fixes; **never** direct live edits). Cap at **0–3 comments per doc** (0 if clean).
- **Headless `agy` (`gemini-4-neon-*`, `claude-opus-5-5-high`):** Because headless `agy` runs inside an empty no-tools sandbox (see [NN Calling Other Agents](./calling-other-agents.md)), pass exported Markdown snapshots inline (under 192 KB) or via `cold-read-agy-cell.py`, then have the calling agent check live comment threads and pending suggestions before fixing obvious bugs or posting net-new comments.

*(For headless Codex MCP setup, see `approval_mode = "approve"` in [NN Setup Checklist](./setup-checklist.md).)*

## 4. When Patchwork Accumulates: 3-Round Clean Rewrite Rule

Follow the [3-Round Clean Rewrite Rule](./glossary.md): after ~3 substantive prose review/edit rounds, commission a fresh agent to rewrite the doc cleanly and concisely (pushing details into links), then always run a fresh cold-read afterward.

## 5. Prose Review Prompt Checklist

- **Reader personas:** Ask the reviewer to read as (1) a human developer onboarding to NN and (2) an AI agent trying to follow the doc without guessing.
- **What to flag:** Cross-doc contradictions, undefined terms/acronyms, broken top-of-doc `NN Home` navigation, non-runnable commands/paths, bloat that should be a link, and personal PII/local paths in docs headed for public Git.
- **Anti-paranoia calibration:** *"Practical reader friction only—every finding must name the concrete confusion, contradiction, or failure a real reader will hit. Skip style nitpicks and theoretical edge cases."*
- **Plain-text anchor rule (for `nn-gdocs` MCP):** Tell reviewers that `gdocs_comment` / `gdocs_suggest_*` match **plain visible document text** (no Markdown `#`, `**`, `[text](url)`, or suggestion markers, and no spans crossing pending deletions or table cells).
