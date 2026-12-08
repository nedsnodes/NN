**Index:** [NN Home](./README.md) *(exports to `docs/machine-setup.md` in Git)* · `Owner: nn-setup-manager` · `Status: #placeholder · #edit` · `#last-fast-review`: 2026-12-04 · `#last-full-review`: 2026-12-04 Related: [NN Setup Checklist](./setup-checklist.md) · [NN Named Agents Lifecycle](./named-agents-lifecycle.md) · [NN Directory Structure](./directory-structure.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md) · [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs)

---

## 1. Two-Machine Topology

NedsNodes (**NN**) runs across two LAN machines connected over SSH and SMB:

| Machine | OS | Role in NN | Named Agents Hosted |
| :---- | :---- | :---- | :---- |
| **Mac** | macOS | Human workstation, interactive UI/browser work, Antigravity IDE (`agy`), Mac-side Claude/Codex reviews | mac-expert and agy-expert (the only long-lived named agents on Mac; agy is not installed on ned-box; ad-hoc Mac Claude/Codex review runs as needed)Interactive agy, Claude Code, and Codex sessions (agy is not installed on ned-box; named agent roster is maintained exclusively in NN Agents Roster) |
| **`ned-box`** | Ubuntu Linux | ned-box is NN's dedicated always-on headless Ubuntu Linux server on the local LAN hosting long-lived Experts, Guides, and automated merge/CI workershosting long-lived named managers, experts, and automated merge/CI workers | `All other long-lived Experts & Guides (including codex-expert via ubuntu-codex and code-merge-expert via ned-review-merge)Always-on named managers and experts from NN Agents Roster (plus automated Codex reviewers via ubuntu-codex and approved merges via ned-review-merge)` |

- **SSH alias prerequisite:** Configure a `Host ned-box` entry in `~/.ssh/config` on the Mac (with key-based auth) so `ssh ned-box` works non-interactively.

## 2. Canonical Paths & Local-Disk Venv Rules

| Path | Purpose | Notes |
| :---- | :---- | :---- |
| `~/.config/nn-gdocs/` | Google Docs OAuth client secret + per-agent token JSONs | `chmod 700` dir, `chmod 600` files; copy securely to `ned-box` (no browser needed on Ubuntu) |
| `~/.config/nn-github/` | Per-agent fine-grained GitHub PAT files (`<account>.token`) | `chmod 700` dir, `chmod 600` files; injected via `GH_TOKEN` per agent process (see [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)) |
| `$HOME/.local/share/nn-gdocs-venv/` | Dedicated local-disk venv for `nn-gdocs` | Mandatory when `nn-gdocs` checkout lives on an SMB share; invoke via full path `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs"` |
| `~/NN/` | Clean local-disk `main` checkout of `nedsnodes/NN` | Local disk (NOT SMB), so standard per-worktree `.venv/` inside `~/NN` works cleanly |
| `~/NN-worktrees/<worktree-name>/` | Permanent local-disk git worktrees for long-lived named agents | Each worktree has its own isolated local-disk `.venv/` so concurrent agents' editable installs never collide |

- **Never put Python venvs on SMB shares:** SMB breaks symlinks/file locking. Because `~/NN` and `~/NN-worktrees/*` live on local disk, each worktree safely uses its own local `.venv/` via plain `uv sync`. Only repos checked out on an SMB mount (such as `nn-gdocs` on a shared network drive) require `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/<repo>-venv" uv sync` — never export `UV_PROJECT_ENVIRONMENT` globally in `~/.zshrc` or `~/.bashrc`.  
- **Never share one editable venv across concurrent worktrees:** Sharing a single `$HOME/.local/share/nn-venv` across `~/NN-worktrees/*` causes Agent A's `uv sync` to repoint the editable install and break Agent B's imports/tests.

## 3. Machine Bootstrap Order (Summary)

1. **Base tools (both machines):** Install `git`, `gh`, `uv`, Python 3.12+, and the AI CLIs (`agy`, `claude`, `codex`).  
2. **Clone `nedsnodes/NN` on local disk (both machines):**  
   - `git clone https://github.com/nedsnodes/NN.git ~/NN && mkdir -p ~/NN-worktrees`  
   - Run `gh auth setup-git` once on each machine so Git uses `gh auth git-credential` (making `GH_TOKEN` govern both `gh` and `git push` over HTTPS).  
3. **Install & copy `nn-gdocs` credentials:**  
   - On Mac, complete the OAuth login flow in [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs#2-install--authenticate-each-agent-once) using `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`.  
   - On `ned-box`, clone `https://github.com/nedsnodes/nn-gdocs.git` to local disk, run `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`, copy `~/.config/nn-gdocs/` over SSH (`0700`/`0600`), and verify with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status`.  
4. **Provision GitHub agent tokens & verify:** Populate `~/.config/nn-github/<account>.token` (`0600`) and verify per-account identity (`GH_TOKEN=... gh api user --jq .login`) per [NN GitHub Identities & Permissions](./github-identities-and-permissions.md).  
5. **Wire MCP per AI CLI:** Register `nn-gdocs-mcp` (and `approval_mode = "approve"` for Codex read/comment/suggest tools) per [NN Setup Checklist](./setup-checklist.md).
