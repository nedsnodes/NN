Owner: setup_manager

Parent: [setup\_\_AA](../setup__AA.md)

Read to use: [identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md) · [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) · [nn-gdocs README](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

Read to change: [python\_tooling\_\_HLD](../../../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_HLD](../../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · design\_to\_main\_\_contract (Drive only) · git\_and\_github\_\_contract (Drive only) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

# Setting Up, Rebuilding and Updating a Machine

For setup\_manager and whoever sets up, rebuilds or updates one of `NN`'s machines, or keeps a page about them. Agents in the middle of other work use [setup\_\_AA](../setup__AA.md), which has the machines' roles, the paths and the venv rules.

The setup steps have never been tried on a new machine. On a machine that is already partly set up, do only the steps whose result is missing or broken. Setup is done when every step's result is there and its checks pass.

## What the User Chooses First

For `NN`, these choices are made. For another project, get them from the `user` first, and put its names in the commands below:

| **Choice** | **What to provide** |
| --- | --- |
| Machines | One desktop, or a desktop plus a headless Ubuntu server sharing files over SSH and SMB ([setup\_\_AA](../setup__AA.md) shows `NN`'s own setup). The steps below are written for two machines, and only for a Mac as the desktop. With one desktop, do the steps for both machines and for the Mac, and skip the ned-box ones. This page doesn't yet say where reviews and merges run on one desktop |
| GitHub organization and repositories | The main repository (for `NN`, nedsnodes/NN), which also holds the Google Docs tool |
| Where docs are exported | The places in the main repository that get Git copies of the live Google Docs. `NN` uses each subsystem's directory (`src/nn/`), plus NN\_\_AA.md and AGENTS.md at its root (README.md there is only a symbolic link to NN\_\_AA.md) |
| Gmail accounts | One free Gmail account per AI tool (agy, which is Antigravity, claude and codex), so each comment and suggestion shows which one made it |
| Google Drive folder | One folder the `user` owns, shared with each AI tool's Gmail account as Editor, or as Commenter to allow only comments and suggestions (agents then can't edit any doc directly, not even an `#edit` doc) |

During setup, only the `user` can:

- sign in to agy, claude and codex, and trust `NN`'s folder and hook in codex (step 2);
- sign gh in on a new Mac, approve the copying of the `merge gate`'s keys, store its two tokens and make its sign-ins (step 4);
- create the Google Cloud project and sign in to each Gmail account (step 3);
- create the GitHub accounts, Apps and tokens ([identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md)).

## Setup Steps

If a command or a check in these steps fails, and neither this page nor the page linked there says what to do, stop at that step and tell nn-leader. Don't work around it with another sign-in or key.

**Before step 1, on the Mac:** configure a `Host ned-box` entry in `~/.ssh/config`, with key-based auth, so that `ssh ned-box` works non-interactively.

### Step 1. Base tools

On both machines:

1. Install git, gh, uv and Python 3.12+. On ned-box, take gh from GitHub's own apt source (https://cli.github.com/packages), not from Ubuntu's.
2. Install Node.js, for npm. On the Mac, use Homebrew, because the daily codex update works in `/opt/homebrew`.
3. Install claude and agy into \~/.local/bin, which must be on PATH, with their makers' installers: curl -fsSL https://claude.ai/install.sh \| bash and curl -fsSL https://antigravity.google/cli/install.sh \| bash
4. Install codex with `npm install -g @openai/codex` (with sudo on ned-box). Don't run it again once the daily update job (step 2) has installed a version: see [setup\_\_AA](../setup__AA.md), section "Updating codex".
5. Before claude first runs, set `"cleanupPeriodDays": 3650` in `~/.claude/settings.json`. Without it, Claude Code deletes session transcripts after 30 days.

On ned-box, also run sudo apt install bubblewrap. The codex and agy code reviewers run inside its program, bwrap, and no check in these steps shows that it is missing.

On ned-box, also put `fs.inotify.max_user_instances = 1024` in `/etc/sysctl.d/60-nn-inotify.conf` and run `sudo sysctl --system`. With the default, 128, agents run out of inotify instances, which programs need to watch files.

On ned-box, also let Ubuntu install its updates and gh's by itself, but never restart by itself, because a restart kills the agents' sessions. In /etc/apt/apt.conf.d/20auto-upgrades, set both APT::Periodic::Update-Package-Lists and APT::Periodic::Unattended-Upgrade to "1". Then put these three lines in /etc/apt/apt.conf.d/53nn-updates, unless 52nedlern-full-auto and 53nn-gh-updates there already hold them:

Unattended-Upgrade::Allowed-Origins { "${distro\_id}:${distro\_codename}-updates"; };

Unattended-Upgrade::Origins-Pattern { "origin=gh,codename=stable"; };

Unattended-Upgrade::Automatic-Reboot "false";

### Step 2. Clone NN and set up what needs its files

On each machine:

1. Clone onto local disk. The repository is public, so this needs no GitHub sign-in.

`mkdir -p ~/NN-worktrees && git clone https://github.com/nedsnodes/NN.git ~/NN`

2. Install `NN`'s git hooks with cd \~/NN && uv run python -m nn.design\_to\_main.git\_and\_github.git\_hooks\_install (they refuse a commit or push that breaks `NN`'s git rules or in which they find a secret). If the machine will hold any of the `user`'s private projects, also ask identity\_and\_security\_manager to switch on the check of pushes and gh calls on that machine. Until it says that the check is on, nothing checks whether a push or a gh call publishes their text.
3. Have the `user` sign in to agy, claude and codex. ned-box has no browser: there, run agy login --no-browser, claude auth login and codex login --device-auth, and the `user` opens each printed address on the Mac.
4. Have the `user` start codex in `~/NN` once, accept its question whether to trust the folder, and trust `NN`'s hook, agent\_tool\_call\_check, with `/hooks`. Without this, codex runs without agent\_tool\_call\_check, and the daily check that codex obeys it reports a failure although the update worked.
5. Install the daily job that updates codex, as the comment at the top of its file in `src/nn/operations/setup` says:
   - ned-box: `codex_update/nn-codex-update.service`
   - Mac: `mac_programs_update/nn-mac-programs-update.plist`
6. Link ask\_docs, the command for asking questions about `NN`'s docs:

`ln -sf ~/NN/src/nn/pinfo/docs_system/documentation_expert/ask_docs.sh ~/.local/bin/ask_docs`

### Step 3. nn-gdocs and its credentials

First read "Google Setup Mistakes to Avoid" below.

1. **Once, the `user` in a browser:** create a Google Cloud project, enable the Google Docs and Drive APIs, publish the External app to In production (unverified), and save the `client_secret.json` of one OAuth client of the type Desktop app (0600). Every click is in [nn-gdocs README step 1](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#1-one-time-google-cloud-setup-long-lived-tokens-0).
2. **On the Mac:** put `client_secret.json` in `~/.config/nn-gdocs/`.
3. **On each machine:** install nn-gdocs.

`cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs && UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`

4. On the Mac, the `user`: log in once for each AI tool's Gmail account (agy, claude, codex), as in [nn-gdocs README step 2](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#2-install--authenticate-each-agent-once).
5. **From the Mac to ned-box:** copy `~/.config/nn-gdocs/` over SSH, with the permissions in [setup\_\_AA](../setup__AA.md), section "Paths".
6. On each machine: verify with "$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status. It must show agy, claude and codex, each with status ok.

### Step 4. GitHub tokens and the merge gate

[identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md), section "Which Key and Token Belongs on Which Machine", says which files to copy, and where the `merge gate` keeps its own.

**Copy the App keys and token files** into `~/.config/nedsnodes/` on each machine, with the permissions in [setup\_\_AA](../setup__AA.md), section "Paths":

- **Mac:** include the keys of the GitHub Apps nn-merge and `nn-review1`, which is an accepted risk. Leave out nn-codex's and nn-agy's tokens, which belong only in the `merge gate`.
- ned-box: leave out what only the `merge gate` may hold on this machine: the keys of the GitHub Apps nn-merge and `nn-review1`, and the tokens of nn-codex and nn-agy.

**Sign gh in:**

1. On ned-box, sign in once as nn-claude: `gh auth login --with-token < ~/.config/nedsnodes/nn-claude.token`
   - Don't use the ordinary gh auth login there. It asks for workflow access, which agents must not have.
   - Never sign in as nn-codex or nn-agy, because their approvals let a PR merge.
   - On the Mac, don't do this: gh's saved sign-in there is the `user`'s own, and named\_agent\_start gives agents nn-claude's token in GH\_TOKEN. On a new Mac, have the `user` sign gh in to their own GitHub account with gh auth login, because the next step fails without a sign-in.
2. On both machines, run `gh auth setup-git`, so that `git push` over HTTPS signs in as the same account as gh.
3. Check: `gh api user --jq .login` must print nn-claude on ned-box, and on the Mac in an agent's session. On either machine, in the session of an agent with its own App, it instead answers 403, and the check in [github\_accounts\_and\_tokens\_\_runbook](../../../identity_and_security/docs/github_accounts_and_tokens__runbook.md) applies.

**Then set up the** `merge gate` on ned-box.

1. Run merge\_gate\_install, as the comment at the top of its file in `src/nn/design_to_main/merge/merge_gate` says. It creates the Unix `user` nn-merge-gate, but gives it no keys, tokens or sign-ins.
2. Put the nn-merge and `nn-review1` keys into the home of nn-merge-gate, readable only by nn-merge-gate. Pipe each App's .pem and .json file over SSH from the Mac straight into its place, once the `user` approves it, with the command in [identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md), section "Which Key and Token Belongs on Which Machine". Never save a key in a folder of nedlern's on ned-box first, where every agent could read it, and never let one pass through a chat or a model's context.
3. Have the `user` store nn-agy's and nn-codex's tokens in the gate. For nn-agy's, the `user` runs the command below in the Mac's Terminal, and it asks for the token. For nn-codex's, the `user` runs it again with store\_codex\_token in place of store\_agy\_token. ssh -t nedlern@ned-box 'cd / && sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store\_agy\_token'
4. Have the `user` sign claude, agy and codex in as nn-merge-gate. [identity\_and\_security\_manager\_\_runbook](../../../identity_and_security/docs/identity_and_security_manager__runbook.md), section "When the Merge Gate's Sign-Ins Need Checking or Renewing", has the commands for all three.
5. Check: `sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate_app_keys` must answer valid. That covers only the App keys. Check the sign-ins as the section named in item 4 says.

### Step 5. MCP for each AI CLI

1. Register nn-gdocs-mcp in Antigravity and Codex on both machines, and in Claude Code on the Mac only, per [nn-gdocs README step 3](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs#3-wire-into-antigravity-claude-code-and-codex). That step also gives the `approval_mode` lines that headless `codex exec` needs.
   - Give each its own NN\_GDOCS\_ACCOUNT (agy, claude or codex), and all of them the same NN\_GDOCS\_DEFAULT\_FOLDER, the project's Drive folder.
2. Check in each client in which you registered it that `gdocs_whoami` names that AI tool's own account, and that `gdocs_list_folder` lists the project's Drive folder.

## Google Setup Mistakes to Avoid

- **Don't use a Google Cloud service account for the agents.** Its comments show a robot `iam.gserviceaccount.com` address.
- **Don't leave the OAuth app in Testing.** Its sign-ins expire after 7 days. After publishing it to In production, have the `user` repeat the logins of step 3 on the Mac for each AI tool (agy, claude, codex), because a sign-in made during Testing still expires. Then copy the new token files to ned-box, as in step 3.
- **Leave the App logo blank.** Uploading one starts Google's app verification.

## What Updates claude, codex and agy

setup\_manager owns keeping these three programs current, except the `merge gate`'s own copies. The daily outside\_dependency\_tests ([test\_systems\_\_AA](../../../test_systems/test_systems__AA.md)) check only that the copies that nedlern (the `user`'s Unix account) has on ned-box still behave as `NN` expects.

### codex on ned-box

- It doesn't update itself. codex\_update does it daily at 06:40 (`nn-codex-update.timer`).
- codex\_update installs each version in its own folder in `/usr/local/lib/codex-versions`, then switches the link `/usr/local/bin/codex`.
- **To go back to the version before:** run codex\_update with --version and that version's number ([tools\_\_list](../../../tools/tools__list.md) has the command). The daily run then keeps that version until one newer than the bad one is out.
- **If a run fails:** maintenance\_manager is told, by the alert that `NN`'s jobs on ned-box share.

### codex on the Mac

- mac\_programs\_update (launchd job `com.nedsnodes.nn-mac-programs-update`, daily at 06:50) runs codex\_update there too, with `/opt/homebrew` in place of `/usr/local`.
- After the update, the job makes one tiny codex run in `~/NN`, to check that codex starts and obeys agent\_tool\_call\_check.
- **If a step fails:** the job itself tells setup\_manager, because the Mac doesn't have ned-box's shared alert.

### claude on both machines

- It updates itself. It looks for a new version when it starts and while it runs, and uses the new version from its next start.
- It follows the latest channel. That is the default, so there is nothing to set; `autoUpdatesChannel` in `~/.claude/settings.json` changes it.
- On the Mac, the Claude desktop app runs its own copy of claude, so the terminal's copy is started too seldom to stay current, and mac\_programs\_update also runs claude update for it.

### agy on both machines

The copy in `~/.local/bin` updates itself. It looks for a new version when it starts, unless it did so in the last 15 minutes.

### The merge gate's own claude and agy, on ned-box

They are copies of nedlern's, in the home folder of nn-merge-gate. They change only when someone runs merge\_gate\_install again. Nothing schedules that, on purpose: a new version could review worse without anyone noticing.

## Keeping a Page about Our Machines

On a page that describes our machines, such as [setup\_\_AA](../setup__AA.md), keep the designed system apart from what is running now:

- **Most sections describe the design:** what each machine is for and how it is meant to be set up.
- **One section at the end, What Is Running Now,** says what hardware and software each machine has now, and when that was checked. The page's owner updates it when a machine changes, with the date for that machine. For anything that updates often, such as a program's version, give the command that shows it, not the value.

A runbook needs no such section.
