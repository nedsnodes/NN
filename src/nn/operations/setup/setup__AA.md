**Parent:** [**operations\_\_AA**](../operations__AA.md) *· Exports To: src/nn/operations/setup/setup\_\_AA.md* · `Owner: setup_manager` · `Status: #raw · #edit` · #last\_fast\_review: 2026-12-25T06:45Z · #last\_full\_review: 2026-12-05T01:03Z · #last\_edit: 2026-12-26T02:05Z Related: [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [directory\_structure\_\_AA](../../PIA/directory_structure/directory_structure__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md) · [nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

---

## 1. Two-Machine Topology

NedsNodes (**NN**) runs across two LAN machines connected over SSH and SMB. Before you set up either one, get the user's choices in §4.

| **Machine** | **OS** | **Role in NN** | **Named Agents Hosted** |
| --- | --- | --- | --- |
| **Mac** | macOS | Human workstation, interactive UI/browser work (Brave; see [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)), Antigravity IDE (`agy`), Mac-side Claude/Codex reviews | Interactive agy, Claude Code and Codex sessions ([agents\_roster](../../agent_systems/named_agents/agents_roster.md) lists the named agents) |
| **`ned-box`** | Ubuntu Linux | ned-box is NN's dedicated always-on headless Ubuntu Linux server on the local LAN hosting long-lived named managers, experts, and the review and merge tools | The live named managers and experts in [agents\_roster](../../agent_systems/named_agents/agents_roster.md). Reviews and merges run as the Unix user `nn-merge-gate` (see [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5) |

- **SSH alias prerequisite:** Configure a `Host ned-box` entry in `~/.ssh/config` on the Mac (with key-based auth) so ssh ned-box works non-interactively.
- SMB share: ned-box serves the user's home folder with Samba as the share nedhome, and the Mac mounts that share, so the user can open ned-box's files on the Mac.

## 2. Canonical Paths & Local-Disk Venv Rules

| **Path** | **Purpose** | **Notes** |
| --- | --- | --- |
| `~/.config/nn-gdocs/` | Google Docs OAuth client secret, plus one token JSON per AI tool (agy, claude, codex), not per named agent | `chmod 700` dir, `chmod 600` files; copy securely to `ned-box` (no browser needed on Ubuntu) |
| `~/.config/nedsnodes/` | GitHub credentials: each App's private key in `github-apps/`, and the token files of the AI family accounts (nn-claude, nn-codex, nn-agy) | `chmod 700` dir, `chmod 600` files. Which files each machine needs, and how agents use them: [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5 |
| `$HOME/.local/share/nn-gdocs-venv/` | Dedicated local-disk venv for `nn-gdocs` | Used on both machines, even though the checkout in \~/NN is on local disk, so the CLI and the MCP servers run from one fixed path; invoke via full path `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs"` |
| `~/NN/` | Clean local-disk `main` checkout of `nedsnodes/NN` | Local disk (NOT SMB), so standard per-worktree `.venv/` inside `~/NN` works cleanly |
| `~/NN-worktrees/<worktree-name>/` | Permanent local-disk git worktrees for long-lived named agents | Each worktree has its own isolated local-disk `.venv/` so concurrent agents' editable installs never collide |

- **Never put Python venvs on SMB shares:** SMB breaks symlinks/file locking. Because `~/NN` and `~/NN-worktrees/*` live on local disk, each worktree safely uses its own local `.venv/` via plain `uv sync`. Two cases need UV\_PROJECT\_ENVIRONMENT="$HOME/.local/share/\<repo\>-venv" uv sync instead: nn-gdocs on both machines (§3 step 3), and any repo checked out on an SMB mount. Set it on that one command; never export `UV_PROJECT_ENVIRONMENT` globally in `~/.zshrc` or `~/.bashrc`.
- **Never share one editable venv across concurrent worktrees:** Sharing a single `$HOME/.local/share/nn-venv` across `~/NN-worktrees/*` causes Agent A's `uv sync` to repoint the editable install and break Agent B's imports/tests.

## 3. Machine Bootstrap Order (Summary)

1. **Base tools (both machines):** Install `git`, `gh`, `uv`, Python 3.12+, and the AI CLIs (`agy`, `claude`, `codex`).
2. **Clone `nedsnodes/NN` on local disk (both machines):**
   1. `git clone https://github.com/nedsnodes/NN.git ~/NN && mkdir -p ~/NN-worktrees`
   2. The repository is public, so cloning needs no GitHub sign-in. Step 4 signs gh in.
3. **Install & copy `nn-gdocs` credentials:**
   1. Once per Google Cloud project, the user in a browser: enable the Google Docs and Drive APIs, publish the External app to In production (unverified), and save one Desktop `client_secret.json` (`0600`). Every click is in [nn-gdocs README step 1](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#1-one-time-google-cloud-setup-long-lived-tokens-0).
   2. On the Mac, with `client_secret.json` in `~/.config/nn-gdocs/`, run `cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs && UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`. Then log in once for each AI tool's Gmail account (`agy`, `claude`, `codex`), as in [nn-gdocs README step 2](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#2-install--authenticate-each-agent-once).
   3. On `ned-box`, run `cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs && UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`, copy `~/.config/nn-gdocs/` over SSH (`0700`/`0600`), and verify with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status`.
4. **Provision GitHub agent tokens & verify:** On each machine, copy the App keys and token files into \~/.config/nedsnodes/. Then sign gh in once as nn-claude: gh auth login --with-token \< \~/.config/nedsnodes/nn-claude.token. Don't use the ordinary gh auth login, because it asks for workflow access, which agents must not have. On ned-box, never sign in as nn-codex or nn-agy, because their approvals count on protected files. On the Mac, nn-claude becomes gh's active account; the user's own login stays saved, and gh auth switch changes between them. Next, run gh auth setup-git, so that GH\_TOKEN governs both gh and git push over HTTPS. Last, check which identity gh acts as. Which files to copy, and the identity check, are in [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5.
5. **Wire MCP per AI CLI:** Register nn-gdocs-mcp in Antigravity, Claude Code (on the Mac only: on ned-box, Claude sessions use the nn-gdocs command alone) and Codex, each with its own `NN_GDOCS_ACCOUNT` (`agy`, `claude` or `codex`) and `NN_GDOCS_DEFAULT_FOLDER`, per [nn-gdocs README step 3](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#3-wire-into-antigravity-claude-code-and-codex). That step also gives the `approval_mode` lines that headless `codex exec` needs. Then check `gdocs_whoami` and `gdocs_list_folder` in each client.

## 4. What the User Chooses First

An agent can do most of the setup, but it needs these from the user before it starts. During setup, only the user can create the Google Cloud project (§3 step 3) and the GitHub accounts, Apps and tokens ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §6).

| **Choice** | **What to provide** |
| --- | --- |
| Machines | One desktop, or a desktop plus a headless Linux server sharing files over SSH and SMB (§1 is NN's own setup). §3 is written for two machines: with one desktop, do its steps for both machines and for the Mac, and skip the ned-box ones. This doc doesn't yet say where reviews and merges run on one desktop |
| GitHub organization and repositories | The main repository (for NN, nedsnodes/NN), which also holds the Google Docs tool |
| Where docs are exported | The places in the main repository that get Git copies of the live Google Docs. NN uses each subsystem's directory (src/nn/), plus NN\_\_AA.md, README.md and AGENTS.md at its root |
| Gmail accounts | One free Gmail account per AI tool (`agy`, `claude`, `codex`), so each comment and suggestion shows which one made it |
| Shared Drive folder | One folder the user owns, shared with each agent's Gmail account as Editor, or as Commenter to allow only comments and suggestions |

## 5. Google Setup Mistakes to Avoid

- **Don't use a Google Cloud service account for the agents.** Its comments show a robot `iam.gserviceaccount.com` address. A free Gmail account per AI tool supports suggestions and anchored comments cleanly.
- **Don't leave the OAuth app in Testing.** Its sign-ins expire after 7 days. After publishing it to In production, run nn-gdocs auth login again for each AI tool (agy, claude, codex), because a sign-in made during Testing still expires.
- **Leave the App logo blank.** Uploading one starts Google's app verification.
- **Sharing one `nn-gdocs` config folder shares every sign-in in it.** Any process that can read `~/.config/nn-gdocs/` (or the folder `NN_GDOCS_CONFIG_DIR` names) can act as every agent whose token is there.
