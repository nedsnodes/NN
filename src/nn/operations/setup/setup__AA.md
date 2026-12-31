Owner: setup_manager

**Parent:** [**operations\_\_AA**](../operations__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](../../identity_and_security/docs/github_accounts_and_tokens__runbook.md) · [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) · [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md) · [agents\_roster](../../agent_systems/named_agents/agents_roster.md) · [nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

Read to change: [machine\_setup\_\_runbook](./docs/machine_setup__runbook.md), section "Keeping a Page about Our Machines" · [python\_tooling\_\_HLD](../../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md)

---

# Our Two Machines: Paths, Venvs and What Runs Where

For every NedsNodes (`NN`) agent in the middle of its own work: which machine does what, where things are, and how to use venvs safely. To set up, rebuild or update a machine, use [machine\_setup\_\_runbook](./docs/machine_setup__runbook.md).

## Which Machine Does What

The two machines are on the same LAN, connected over SSH and SMB.

| **Machine** | **OS** | **Role in NN** | **Agents there** |
| --- | --- | --- | --- |
| **Mac** | macOS | The human's workstation: interactive UI and browser work (Brave; see [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)), the Antigravity IDE (`agy`), and Mac-side Claude and Codex reviews | Interactive agy, Claude Code and Codex sessions ([agents\_roster](../../agent_systems/named_agents/agents_roster.md) lists the named agents) |
| **`ned-box`** | Ubuntu Linux | NN's dedicated, always-on, headless server: long-lived named managers and experts, and the review and merge tools | The live named managers and experts in [agents\_roster](../../agent_systems/named_agents/agents_roster.md). Reviews and merges run as the Unix user nn-merge-gate ([github\_accounts\_and\_tokens\_\_runbook](../../identity_and_security/docs/github_accounts_and_tokens__runbook.md) has its commands) |

- From the Mac to ned-box: ssh ned-box works non-interactively.
- ned-box's files on the Mac: ned-box serves the user's home folder with Samba as the share nedhome. The Mac mounts it, so the user can open ned-box's files there.

## Paths

| **Path** | **What it is** | **What to know** |
| --- | --- | --- |
| `~/.config/nn-gdocs/` | Google Docs OAuth client secret, plus one token JSON per AI tool (agy, claude, codex), not per named agent | `Folder chmod 700`, files `chmod 600`. Any process that can read this folder (or the folder NN\_GDOCS\_CONFIG\_DIR names) can act as every agent whose token is there, so sharing the folder shares every sign-in in it |
| `~/.config/nedsnodes/` | GitHub credentials: each App's private key in `github-apps/`, and nn-claude's token file | `Folder chmod 700`, files `chmod 600`. Which files each machine needs: [identity\_and\_security\_manager\_\_runbook](../../identity_and_security/docs/identity_and_security_manager__runbook.md), section "Which Key and Token Belongs on Which Machine". How agents use them: [github\_accounts\_and\_tokens\_\_runbook](../../identity_and_security/docs/github_accounts_and_tokens__runbook.md) |
| `$HOME/.local/share/nn-gdocs-venv/` | Dedicated venv for `nn-gdocs, on local disk` | Used on both machines, even though the checkout in \~/NN is on local disk, so that the CLI and the MCP servers run from one fixed path. Call it by its full path: `"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs"` |
| `~/NN/` | Clean `main` checkout of `nedsnodes/NN` | On local disk, not SMB, so a standard `.venv/` `per worktree` works inside it |
| `~/NN-worktrees/<worktree-name>/` | Permanent git worktrees for long-lived named agents, on local disk | Each has its own `.venv/ on local disk,` so concurrent agents' editable installs never collide |

## Venvs

- In \~/NN or a worktree: run plain uv sync. It uses that worktree's own .venv/.
- For nn-gdocs on both machines, and for any repo checked out on an SMB mount: run UV\_PROJECT\_ENVIRONMENT="$HOME/.local/share/\<repo\>-venv" uv sync instead. For nn-gdocs, the full command is in [machine\_setup\_\_runbook](./docs/machine_setup__runbook.md), step 3. Set the variable on that one command. Never export it globally in \~/.zshrc or \~/.bashrc.
- Never put a Python venv on an SMB share. SMB breaks symlinks and file locking.
- Never share one editable venv across concurrent worktrees, such as a single $HOME/.local/share/nn-venv for \~/NN-worktrees/\*. Agent A's uv sync repoints the editable install and breaks Agent B's imports and tests.

## Updating codex

Once the daily update job has installed a version of codex on a machine, don't run npm install -g for codex there any more: that job updates codex. For everything else about updates, see [machine\_setup\_\_runbook](./docs/machine_setup__runbook.md), section "What Updates claude, codex and agy".

## What Is Running Now

ned-box, checked 2026-12-27:

- Computer: an EliteMini mini PC, made by Micro Computer (HK) Tech Limited, with an AMD Ryzen 9 PRO 8945HS processor (8 cores, 16 threads), its built-in Radeon 780M graphics and 64 GB of memory.
- Main disk: a 1 TB WD\_BLACK SN7100 NVMe SSD, which holds the system, /home and /tmp, all in one btrfs subvolume. The swap file has a subvolume of its own, /swap, because btrfs can't snapshot a subvolume with an active swap file.
- Backup disk: a 4 TB WD hard disk on USB, at /mnt/backup.
- Snapshots and backups: [maintenance\_manager\_\_runbook](../maintenance/docs/maintenance_manager__runbook.md), section 8, describes them. To get a file back, follow [file\_restore\_\_runbook](../maintenance/docs/file_restore__runbook.md).
- Operating system: Ubuntu 26.04 LTS. uname -r shows the kernel.
- Programs: claude --version, codex --version and agy --version show the versions that nedlern's account runs.

The Mac, checked 2026-12-27:

- Computer: a MacBook Air (Mac14,2) with an Apple M2 processor (8 cores) and 16 GB of memory.
- Disk: 1 TB, built in.
- Operating system: macOS 26. sw\_vers shows the exact version.
- Programs: claude and agy run from \~/.local/bin, and codex from /opt/homebrew/bin. The same three --version commands show their versions.

## Child Pages

Open only the page that your job needs.

- [machine\_setup\_\_runbook](./docs/machine_setup__runbook.md): how to set up, rebuild or update a machine
