# NN Setup Checklist (Human + Agent)

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Active draft · **Detailed Tool & OAuth Guide:** [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)

---

## Philosophy

Coding agents are capable—NedsNodes (**NN**) setup docs only state the **human-only choices**, the **big-picture flow**, and the **non-obvious gotchas**. Detailed Google Cloud click-throughs, CLI flags, and MCP configs live in [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs).

## 1. Choices the Human Gives the Agent Upfront

| Choice | What to Provide |
| :---- | :---- |
| **GitHub org & repos** | Main SDLC repo (e.g., `nedsnodes/NN`, checkout at `~/NN`) + Google Docs tool repo (`nedsnodes/nn-gdocs`) |
| **Per-agent Gmail accounts** | One dedicated free Gmail per AI tool—Antigravity (`agy`), Claude Code (`claude`), Codex (`codex`)—for clean comment/suggestion attribution |
| **Shared Drive folder ID** | One Drive folder owned by you, shared with each agent Gmail as **Editor** (or **Commenter** for comment/suggestion-only access) |
| **Machine topology** | Single desktop, or desktop + headless Linux server sharing files over SSH/SMB |
| **Docs publishing target** | `docs/` inside `nedsnodes/NN`, with `docs/README.md` as the published GitHub Home page |

## 2. Big-Picture Setup (5 Steps)

1. **Bootstrap repos & tools:** Install `uv` and your AI CLIs (`agy`, `codex`, `claude`), then clone `nedsnodes/NN` to `~/NN` (and `nedsnodes/nedsnodes` alongside it if invoking cross-agent wrappers).
2. **One-time Google Cloud OAuth (\$0, human in browser):** Enable Google Docs + Drive APIs, publish the External app to **In production (unverified)** (leave **App logo** blank), and save one Desktop `client_secret.json` (`0600`). Full click-through: [Step 1 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#1-one-time-google-cloud-setup-long-lived-tokens-0).
3. **Install `nn-gdocs` & sign in each agent once:** Clone `nedsnodes/nn-gdocs`, sync into its dedicated **local-disk** venv (`UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`), sign in each Gmail with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth login <agent>`, and verify with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status`. See [Step 2 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#2-install--authenticate-each-agent-once).
4. **Wire & verify MCP per agent (agent can do this):** Register `nn-gdocs-mcp` in Antigravity, Claude Code, and Codex with each agent's `NN_GDOCS_ACCOUNT` and `NN_GDOCS_DEFAULT_FOLDER`, then verify `gdocs_whoami` and `gdocs_list_folder` in each client. See [Step 3 in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#3-wire-into-antigravity-claude-code-and-codex).
5. **Draft in Google Docs, publish to Git:** Link every doc to [NN Home](./README.md) at the top (or `NN Home › <Subsystem Home>`). Export settled docs via `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" -a <agent> export <DOC_ID> --output ~/NN/docs/<file>.md`, rewrite Google Doc URLs to relative `./<file>.md` links inside `~/NN/docs/` (and `docs/<file>.md` in repo-root files like `~/NN/AGENTS.md`), and land via [NN Prose vs Code](./prose-vs-code-workflow.md).

## 3. Gotchas That Save Hours

- **Testing mode expires tokens in 7 days:** Publish External OAuth apps to *In production (unverified)* and re-run `auth login` once afterward—tokens minted while in *Testing* still expire in 7 days.
- **Leave App logo blank:** Uploading a logo on GCP Branding triggers Google app verification.
- **Avoid GCP Service Accounts for Docs comments:** They display robot `iam.gserviceaccount.com` emails; free personal Gmail OAuth accounts support Docs API v1 Suggested Edits and anchored comments cleanly.
- **Keep Python venvs off SMB shares (and separate per repo):** Pass `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv"` only to `uv sync` and invoke `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs"` by full path so it never collides with `~/NN`'s own venv (`$HOME/.local/share/nn-venv`).
- **Codex headless MCP requires `approval_mode = "approve"`:** `codex exec` runs with `approval = "never"` and rejects MCP calls unless non-destructive `nn-gdocs` tools (read/comment/suggest) are approved in `~/.codex/config.toml` (keep live `gdocs_edit_*` unapproved). See [Codex config in `nn-gdocs`](https://github.com/nedsnodes/nn-gdocs#codex-codexconfigtoml).
- **Headless servers need no browser:** Copy `~/.config/nn-gdocs/` (`0700`/`0600`) or use a private `NN_GDOCS_CONFIG_DIR` (note: any process reading a shared config dir can use every token in it). See [Headless Linux Server Setup](https://github.com/nedsnodes/nn-gdocs#headless-linux-server-setup-no-browser-needed).
- **Resolve suggestions before exporting Markdown:** Drive's Markdown export merges pending Suggested Edits inline without brackets.
- **Cross-agent wrappers (until ported to `NN`):** Headless Codex and Antigravity wrappers currently live in [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes); clone it alongside `~/NN` if calling other agents (see [NN Calling Other Agents](./calling-other-agents.md)).
