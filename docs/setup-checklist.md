**Index:** [NN Home](./README.md) `(this doc exports to docs/setup-checklist.md) · Owner: nn-setup-manager` · `Status: #placeholder · #edit` · `#last-fast-review`: 2026-12-04 · `#last-full-review`: 2026-12-04 Related: [NN Machine Setup (Mac & ned-box)](./machine-setup.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md) · [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)

---

## Philosophy

Coding agents are capable—NedsNodes (**NN**) setup docs only state the **human-only choices**, the **big-picture flow**, and the **non-obvious gotchas**. Detailed Google Cloud click-throughs, CLI flags, and MCP configs live in [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs); host-specific Mac + Linux server details live in [NN Machine Setup (Mac & ned-box)](./machine-setup.md).

## 1. Choices the Human Gives the Agent Upfront

| **Choice** | **What to Provide** |
| --- | --- |
| **Docs publishing target** | `docs/` inside `nedsnodes/NN` (with `docs/README.md` as the published GitHub Home page, plus repo-root exports like `README.md` and `AGENTS.md`) |
| **GitHub org & repos** | Main SDLC repo (e.g., `nedsnodes/NN`, checkout at `~/NN`) + Google Docs tool repo (`nedsnodes/nn-gdocs`); see [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) |
| **Machine topology** | Single desktop, or desktop + headless Linux server sharing files over SSH/SMB (see [NN Machine Setup (Mac & ned-box)](./machine-setup.md)) |
| **Per-agent Gmail accounts** | One dedicated free Gmail per AI tool—Antigravity (`agy`), Claude Code (`claude`), Codex (`codex`)—for clean comment/suggestion attribution |
| **Shared Drive folder ID** | One Drive folder owned by you, shared with each agent Gmail as **Editor** (or **Commenter** for comment/suggestion-only access) |

## 2. Big-Picture Setup (5 Steps)

1. **Bootstrap repos & tools:** Install `uv`, `gh`, and your AI CLIs (`agy`, `codex`, `claude`), run gh auth login and gh auth setup-git once per machine, then clone nedsnodes/NN via HTTPS to \~/NN. See [NN Machine Setup (Mac & ned-box)](./machine-setup.md).
2. **One-time Google Cloud OAuth ($0, human in browser):** Enable Google Docs + Drive APIs, publish the External app to **In production (unverified)** (leave **App logo** blank), and save one Desktop `client_secret.json` (`0600`). Full click-through: [Step 1 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#1-one-time-google-cloud-setup-long-lived-tokens-0).
3. **Install `nn-gdocs` & sign in each agent once:** Clone `nedsnodes/nn-gdocs`, sync into its dedicated **local-disk** venv (`UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`), sign in each Gmail with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth login <agent>`, and verify with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status`. See [Step 2 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#2-install--authenticate-each-agent-once).
4. **Wire & verify MCP per agent (agent can do this):** Register `nn-gdocs-mcp` in Antigravity, Claude Code, and Codex with each agent's `NN_GDOCS_ACCOUNT` and `NN_GDOCS_DEFAULT_FOLDER`, then verify `gdocs_whoami` and `gdocs_list_folder` in each client. See [Step 3 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#3-wire-into-antigravity-claude-code-and-codex).
5. **Draft in Google Docs, publish to Git:** Link every doc to [NN Home](./README.md) at the top (or [`NN Home`](./README.md) `› <Subsystem Home>`). Export settled docs into a feature worktree via "$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" -a \<agent\> export \<DOC\_ID\> --output \~/NN-worktrees/\<agent\>-\<task\>/docs/\<file\>.md (or --output \~/NN-worktrees/\<agent\>-\<task\>/README.md / AGENTS.md for repo-root targets; keep \~/NN read-only on main), rewrite both clickable Google Doc links and any literal Google Doc URLs to relative ./\<file\>.md links inside docs/ (or docs/\<file\>.md in repo-root files), run a final grep for `docs.google.com`, and land via [NN Prose Code Data\_\_hld](./prose-code-data__hld.md).

## 3. Gotchas That Save Hours

- **Avoid GCP Service Accounts for Docs comments:** They display robot `iam.gserviceaccount.com` emails; free personal Gmail OAuth accounts support Docs API v1 Suggested Edits and anchored comments cleanly.
- **Codex headless MCP requires `approval_mode = "approve"`:** `codex exec` runs with `approval = "never"` and rejects MCP calls unless non-destructive `nn-gdocs` tools (read/comment/suggest) are approved in `~/.codex/config.toml` (keep live `gdocs_edit_*` unapproved). See [Codex config in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#codex-codexconfigtoml).
- **Cross-agent wrappers (until ported to `NN`):** Headless Codex and Antigravity wrappers currently live in nedsnodes/nedsnodes (porting these 3 wrappers into nedsnodes/NN is our planned first real code PR); clone nedsnodes/nedsnodes alongside \~/NN until that PR lands (see [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md)).
- **Headless servers need no browser:** Copy `~/.config/nn-gdocs/` (`0700`/`0600`) or use a private `NN_GDOCS_CONFIG_DIR` (note: any process reading a shared config dir can use every token in it). See [Headless Linux Server Setup](https://github.com/nedsnodes/nn-gdocs#headless-linux-server-setup-no-browser-needed).
- **Keep Python venvs off SMB shares (and separate per worktree):** Pass `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv"` only to `nn-gdocs`'s `uv sync` and invoke `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs"` by full path. For `~/NN` and `~/NN-worktrees/*` on local disk, use each worktree's own local `.venv/` (see [NN Machine Setup (Mac & ned-box)](./machine-setup.md)).
- **Leave App logo blank:** Uploading a logo on GCP Branding triggers Google app verification.
- Pending suggestions on Markdown export: docs/\*.md exports use nn-gdocs export --pending-suggestions apply (PREVIEW\_SUGGESTIONS\_ACCEPTED) and commit each doc's applied\_suggestion\_ids to docs/export-manifest.json (diffed against the previous manifest at each export so any rejected suggestion is caught and reverted); AGENTS.md stays accepted-only (--pending-suggestions exclude, the CLI default). Never use legacy --drive-export, which merges pending suggestions inline.
- **Testing mode expires tokens in 7 days:** Publish External OAuth apps to *In production (unverified)* and re-run `auth login` once afterward—tokens minted while in *Testing* still expire in 7 days.
