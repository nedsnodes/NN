Owner: setup_manager

**Parent:** [**operations\_\_AA**](../operations__AA.md) Related: [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md) · [nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

---

## 1. Two-Machine Topology

This page says how to set `NN` up on its machines, what keeps its AI programs up to date, and what the machines are now. NedsNodes (**NN**) runs across two LAN machines connected over SSH and SMB. Before you set up either one, get the user's choices in §4.

| **Machine** | **OS** | **Role in NN** | **Named Agents Hosted** |
| --- | --- | --- | --- |
| **Mac** | macOS | Human workstation, interactive UI/browser work (Brave; see [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)), Antigravity IDE (`agy`), Mac-side Claude/Codex reviews | Interactive agy, Claude Code and Codex sessions ([agents\_roster](../../agent_systems/named_agents/agents_roster.md) lists the named agents) |
| **`ned-box`** | Ubuntu Linux | ned-box is NN's dedicated always-on headless Ubuntu Linux server on the local LAN hosting long-lived named managers, experts, and the review and merge tools | The live named managers and experts in [agents\_roster](../../agent_systems/named_agents/agents_roster.md). Reviews and merges run as the Unix user nn-merge-gate, which merge\_gate\_install creates (see [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5) |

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

1. **Base tools (both machines):** Install `git`, `gh`, `uv`, Python 3.12+, and the AI CLIs (agy, claude, codex). Install Node.js, for npm (on the Mac with Homebrew, because the daily codex update works in /opt/homebrew). Install claude and agy into \~/.local/bin, and codex with npm install -g @openai/codex (with sudo on ned-box). The steps that need `NN`'s files come after the clone, in step 2.
2. **Clone `nedsnodes/NN` on local disk (both machines):**
   1. `git clone https://github.com/nedsnodes/NN.git ~/NN && mkdir -p ~/NN-worktrees`
   2. The repository is public, so cloning needs no GitHub sign-in. Step 4 signs gh in.
   3. Then, on each machine, the user signs in to agy, claude and codex, starts codex in \~/NN once, accepts its question whether to trust the folder, and trusts `NN`'s hook, agent\_tool\_call\_check, with /hooks. Without this, codex runs without agent\_tool\_call\_check, and the daily check that codex obeys it (git\_and\_github\_\_contract (Drive only), section 1) reports a failure although the update worked.
   4. After that, install the daily job that updates codex, as the comment at the top of its file in src/nn/operations/setup says: codex\_update/nn-codex-update.service on ned-box, mac\_programs\_update/nn-mac-programs-update.plist on the Mac. §6 says what updates each program.
   5. Last, on each machine, link ask\_docs, the command for asking questions about `NN`'s docs: ln -s \~/NN/src/nn/pinfo/docs\_system/documentation\_expert/ask\_docs.sh \~/.local/bin/ask\_docs.
3. **Install & copy `nn-gdocs` credentials:**
   1. Once, the user in a browser: create a Google Cloud project, enable the Google Docs and Drive APIs, publish the External app to In production (unverified), and save the client\_secret.json of one OAuth client of the type Desktop app (0600). Every click is in [nn-gdocs README step 1](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#1-one-time-google-cloud-setup-long-lived-tokens-0).
   2. On the Mac, with `client_secret.json` in `~/.config/nn-gdocs/`, run `cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs && UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`. Then log in once for each AI tool's Gmail account (`agy`, `claude`, `codex`), as in [nn-gdocs README step 2](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#2-install--authenticate-each-agent-once).
   3. On `ned-box`, run `cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs && UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`, copy the Mac's \~/.config/nn-gdocs/ to ned-box over SSH (0700/0600), and verify with `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status`.
4. **Provision GitHub agent tokens & verify:** On each machine, copy the App keys and token files into \~/.config/nedsnodes/. The Mac also gets the keys of the GitHub Apps nn-merge and `nn-review1`, which is an accepted risk ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5), but not nn-agy's token, which belongs only in the `merge gate`. On ned-box, leave out those that only the merge gate may hold: the keys of the GitHub Apps nn-merge and nn-review1, and the tokens of nn-codex and nn-agy. Then sign gh in once as nn-claude: gh auth login --with-token \< \~/.config/nedsnodes/nn-claude.token. Don't use the ordinary gh auth login, because it asks for workflow access, which agents must not have. On ned-box, never sign in as nn-codex or nn-agy, because their approvals let a PR merge. On the Mac, nn-claude becomes gh's active account; the user's own login stays saved, and gh auth switch changes between them. Next, run gh auth setup-git, so that git push over HTTPS signs in as the same account as gh. Then check that gh acts as nn-claude: gh api user --jq .login must print nn-claude. Last, on ned-box, set up the merge gate, which runs reviews and merges, with merge\_gate\_install; the comment at the top of its file in src/nn/design\_to\_main/merge/merge\_gate says how. It creates the Unix user nn-merge-gate, but gives it no keys, tokens or sign-ins. So after it has run, put the nn-merge and `nn-review1` keys and nn-codex's token into the home of nn-merge-gate, readable only by nn-merge-gate. Move them with a script over SSH from the Mac, so that they never pass through a chat or a model's context. The user stores nn-agy's token there with the gate's launcher, /usr/local/bin/nn-merge-gate, and its store-agy-token verb. Then have the user sign claude, agy and codex in as nn-merge-gate. Then sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-app-keys must answer valid. Which files to copy, and where the gate keeps its own, are in [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §5.
5. **Wire MCP per AI CLI:** Register nn-gdocs-mcp in Antigravity, Claude Code (on the Mac only: on ned-box, Claude sessions use the nn-gdocs command alone) and Codex, each with its own `NN_GDOCS_ACCOUNT` (`agy`, `claude` or `codex`) and `NN_GDOCS_DEFAULT_FOLDER`, per [nn-gdocs README step 3](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#3-wire-into-antigravity-claude-code-and-codex). That step also gives the `approval_mode` lines that headless `codex exec` needs. Then check in each client that gdocs\_whoami names that AI tool's own account and that gdocs\_list\_folder lists the project's Drive folder.
6. If a check in this section fails and its page doesn't say what to do, stop at that step and tell nn-leader. Don't work around it with another sign-in or key.

## 4. What the User Chooses First

An agent can do most of the setup, but it needs these from the user before it starts. During setup, only the user can sign in to agy, claude and codex, trust `NN`'s folder and hook in codex (§3 step 2), create the Google Cloud project and sign in to each Gmail account (§3 step 3), and create the GitHub accounts, Apps and tokens ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §6).

| **Choice** | **What to provide** |
| --- | --- |
| Machines | One desktop, or a desktop plus a headless Linux server sharing files over SSH and SMB (§1 is NN's own setup). §3 is written for two machines: with one desktop, do its steps for both machines and for the Mac, and skip the ned-box ones. §3 has steps only for a Mac as the desktop. This doc doesn't yet say where reviews and merges run on one desktop |
| GitHub organization and repositories | The main repository (for NN, nedsnodes/NN), which also holds the Google Docs tool |
| Where docs are exported | The places in the main repository that get Git copies of the live Google Docs. NN uses each subsystem's directory (src/nn/), plus NN\_\_AA.md, README.md and AGENTS.md at its root |
| Gmail accounts | One free Gmail account per AI tool (`agy`, `claude`, `codex`), so each comment and suggestion shows which one made it |
| Google Drive folder | One folder the user owns, shared with each AI tool's Gmail account as Editor, or as Commenter to allow only comments and suggestions |

## 5. Google Setup Mistakes to Avoid

- **Don't use a Google Cloud service account for the agents.** Its comments show a robot `iam.gserviceaccount.com` address. A free Gmail account per AI tool supports suggestions and anchored comments cleanly.
- **Don't leave the OAuth app in Testing.** Its sign-ins expire after 7 days. After publishing it to In production, run nn-gdocs auth login again on the Mac for each AI tool (agy, claude, codex), because a sign-in made during Testing still expires. Then copy the new token files to ned-box (§3 step 3).
- **Leave the App logo blank.** Uploading one starts Google's app verification.
- **Sharing one `nn-gdocs` config folder shares every sign-in in it.** Any process that can read `~/.config/nn-gdocs/` (or the folder `NN_GDOCS_CONFIG_DIR` names) can act as every agent whose token is there.

## 6. Updates of claude, codex and agy

setup\_manager owns keeping these three programs current, except the merge gate's own copies (last item below). The daily outside\_dependency\_tests ([test\_systems\_\_AA](../../test_systems/test_systems__AA.md)) check only that the copies that nedlern (the user's Unix account) has on ned-box still behave as NN expects. This is what updates each copy:

- claude, on both machines: it updates itself. It looks for a new version when it starts and while it runs, follows the latest channel (autoUpdatesChannel in \~/.claude/settings.json), and uses the new version from its next start. On the Mac, the Claude desktop app runs its own copy of claude. The terminal's copy is started too seldom to stay current by itself, so mac\_programs\_update runs claude update for it daily at 06:50.
- agy, on both machines: the copy in \~/.local/bin updates itself. It looks for a new version when it starts, unless it did so in the last 15 minutes.
- codex, on ned-box: it doesn't update itself, so codex\_update does it daily at 06:40 (nn-codex-update.timer). It installs each version in its own folder in /usr/local/lib/codex-versions and then switches the link /usr/local/bin/codex, so runs in progress, such as the merge gate's codex reviews, keep their version. Once it has run, don't run npm install -g for codex again. To go back to the version before, run codex\_update with --version ([tools\_\_list](../../tools/tools__list.md) has the command); the daily run then keeps that version until one newer than the bad one is out. If a run fails, maintenance\_manager is told, by the alert that `NN`'s jobs on ned-box share.
- codex, on the Mac: mac\_programs\_update (launchd job com.nedsnodes.nn-mac-programs-update, daily at 06:50) runs codex\_update there too, with /opt/homebrew in place of /usr/local. There too, don't run npm install -g for codex once the job has run. After the update, the job makes one tiny codex run in \~/NN, to check that codex starts and obeys agent\_tool\_call\_check. That needs the user's trust in the folder and the hook (§3 step 2). If a step fails, the job itself tells setup\_manager, because the Mac doesn't have that shared alert.
- The merge gate's own claude and agy, on ned-box: they are copies of nedlern's, in the home folder of the Unix user nn-merge-gate. They change only when someone runs merge\_gate\_install again (design\_to\_main\_\_contract (Drive only)). Nothing schedules that, on purpose: a new version could review worse without anyone noticing.

## 7. What Is Running Now

The sections above say how the two machines are meant to be set up. This one says what hardware and software they have now.

ned-box, checked 2026-12-27:

- Computer: an EliteMini mini PC, made by Micro Computer (HK) Tech Limited, with an AMD Ryzen 9 PRO 8945HS processor (8 cores, 16 threads), its built-in Radeon 780M graphics and 64 GB of memory.
- Main disk: a 1 TB WD\_BLACK SN7100 SSD, which holds the system, /home and /tmp.
- Backup disk: a 4 TB WD hard disk on USB, at /mnt/backup.
- Operating system: Ubuntu 26.04 LTS. uname -r shows the kernel.
- Programs: claude --version, codex --version and agy --version show the versions that nedlern's account runs.

The Mac, checked 2026-12-27:

- Computer: a MacBook Air (Mac14,2) with an Apple M2 processor (8 cores) and 16 GB of memory.
- Disk: 1 TB, built in.
- Operating system: macOS 26. sw\_vers shows the exact version.
- Programs: claude and agy run from \~/.local/bin, and codex from /opt/homebrew/bin. The same three --version commands show their versions.
