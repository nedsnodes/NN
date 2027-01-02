Owner: design_to_main_manager

Parent: [design\_to\_main\_\_AA](../../design_to_main__AA.md) · [git\_and\_github\_\_AA](../../git_and_github/git_and_github__AA.md)

Builds: NN's merge subsystem: the local gate script, the merge tool (pull\_request\_merge) and the rulesets on main.

Runbooks: the merge skill (.agents/skills/merge/SKILL.md)

To use or change merge, read: [design\_to\_main\_\_AA](../../design_to_main__AA.md)

To change how merge itself works (its rules, code or tests), also read: design\_to\_main\_\_contract (Drive only) · [code\_review\_\_HLD](../../code_review/docs/code_review__HLD.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · test\_systems\_\_contract (Drive only)

---

For whoever changes, reviews or tests the way an NN change gets from an agent's branch onto main: what must hold first, who merges it, the `merge gate` on ned-box (the launcher that runs the merge and review tools as the Unix `user` that holds the keys, §4), and the one gate at GitHub. This page doesn't cover how reviews run ([code\_review\_\_HLD](../../code_review/docs/code_review__HLD.md)) or how accounts, Apps and tokens are set up ([github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)). design\_to\_main\_\_contract (Drive only) says in detail what the tools promise.

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by the Claude reviewer and by codex or agy (with the exceptions in §2.1), and comes from exactly the PR head that was reviewed, at the lowest total `NN_cost`.

1\. Our system owns the process. The rules for approval, green CI and codex's or agy's review live in our code, where we can read, test and change them.

2\. GitHub is storage plus one simple gate. It stores the PRs, reviews and CI results that our tools read, and enforces one rule: only the App nn-merge can update main (besides the user's admin bypass). GitHub is complex and sometimes goes down, so we depend on as few of its rules as we can.

3\. Minimize total `NN_cost`. Review and testing serialize, so a step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (guard\_worth\_adding\_rule).

4\. Use plain code wherever no judgment is needed. Only review needs a model.

5\. Catch problems while the author has the context. The author runs the same gate script as CI before pushing (`#aspirational`: today the author runs ruff and the affected tests by hand, §5), and keeps the session open until the merge.

## 2. From a Branch to Main

### 2.1 The merge rule (#live)

Except in the `user`'s emergency merge (§5), a PR merges only through pull\_request\_merge, as the App nn-merge, once nn-review1 (the Claude reviewer's App) has approved its head commit, codex or agy has approved it too, and CI is green. A PR that changes nn\_gdocs's own code also needs a successful run on real Google (§2.3). pull\_request\_merge checks all of this, the approvals and CI whichever files the PR changes, and makes one exception, on trial, for the short way (§2.6). If neither codex nor agy can review, any other PR stays open and its author tells nn-leader. If both are down for long, the way out is the user's emergency merge (§5).

[pull\_request\_needed\_reviews\_\_HLD](../../code_review/docs/pull_request_needed_reviews__HLD.md) says who reviews a PR, and whom its author waits for.

Other projects: the rules on this page are those for `NN`. The same tool merges for every project whose repo is in nedsnodes, by the settings in the project's own project\_settings.json (design\_to\_main\_\_contract (Drive only), section 2.1). It reads them on GitHub's default branch, so a PR can't change them for itself. With reviewers \["claude"\], codex's or agy's approval isn't needed, for example because only Claude may read the project. With github\_checks none, a PR needs no check on GitHub, for example because the project has no workflow file there. Its checks and tests then run only in the combined test. On GitHub's free plan, a private repo can't have rulesets, so anybody with write access can push to its main. A Git hook refuses such a push, and after each merge the tool names the commits that came to main without it.

codex and agy post a request for changes as a comment, which pull\_request\_merge doesn't stop. So the agent that runs the merge command for a PR first checks that each one is settled. The merge skill says what settles one, and [pull\_request\_needed\_reviews\_\_HLD](../../code_review/docs/pull_request_needed_reviews__HLD.md) why. A relayed instruction is not an approval.

### 2.2 Who merges (#live)

The PR's author, or nn-leader, runs pull\_request\_merge through the merge gate's launcher (§4). Subagents (headless reviewers, fix-round helpers, mini-agents) report to the named agent that started them, and that agent acts under its own token. A subagent never posts an approval, closes a PR or calls the merge tool.

### 2.3 What our system checks

pull\_request\_merge checks the rules in this table itself, unless the row says otherwise. All are `#live` but the two marked `#aspirational` and the part of Green that says it isn't built yet. The names are only this page's: the code and its messages don't use them yet.

| **Rule** | **What it says** | **Why** |
| --- | --- | --- |
| Reviews that count | Claude's approval counts only from the Claude reviewer's App, nn-review1\[bot\], and only if its latest review approves the head commit. Besides it, only reviews by the repo's owner, org members, collaborators and NN's own GitHub Apps count, and any of them whose latest review, of whatever commit, asks for changes blocks | On a public repo anyone can leave a review. An account can't claim the login of an App (user type Bot) |
| Stale approvals | nn-review1's approval holds only for the head and the base branch that the marker on its review's last line names. codex's or agy's doesn't count either if its marker names another base. Without a marker, codex's counts and agy's doesn't | A stacked PR that is moved onto main brings in commits that its approval never covered, though its head is the same |
| codex's or agy's approval | Besides `nn-review1`'s, every PR of `NN`, except on the short way (§2.6), needs an approval of the head from another company's model than Claude: today nn-agy or nn-codex (OTHER\_FAMILY\_APPROVERS in pull\_request\_merge). They review through the merge gate, with pull\_request\_second\_family\_review. nn-agy's counts only when that tool posted it: its marker still starts with the tool's old name, pull\_request\_agy\_review. No account's approval of its own PR counts | One rule for every PR is simpler than a list of the files that could weaken the gate, and gives the same protection |
| Green | The head has at least one check run (unless the project's github\_checks is none), and the latest run of each check has completed with success or neutral. No check is required by name, with one exception: on the short way (§2.6), all-tests must have succeeded on the head. For every other PR, a skipped all-tests is ignored. Today GitHub's ruleset requires lint-and-test. Not built yet: before the cutover (§5), pull\_request\_merge must require it by name | A skipped check tested nothing, so it blocks. After the cutover GitHub no longer requires lint-and-test, so without our own requirement any other check that passed would be enough |
| No conflict | A PR that GitHub reports as conflicting is blocked. If GitHub doesn't know yet, the combined test (§2.5) finds the conflict | GitHub starts no checks for a PR that conflicts, so its author would be told only that there are none |
| Run of nn\_gdocs on real Google | A PR that changes nn\_gdocs's own code (src/nn/tools/gdocs\_tools/nn\_gdocs/src/) needs success as the newest result comment of nn\_gdocs\_end\_to\_end\_test for its head. The author starts the run beside the reviews: random edits on a scratch doc, compared after each step. A series of edits counts against the PR only if it fails twice on the head and then passes on main, whatever the reason was. So if Google stays away through main's run too, the run reports success, its output says that nothing is known about those series, and test\_systems\_manager is told. If Google is back only for main's run, the run reports failure, and the author starts it again | The tests of nn\_gdocs use a fake Google, so they can't show that real Google behaves differently. The result is a comment, because an agent's App may not post commit statuses. The agent that starts the run posts it, so the check guards against forgetting the run, not against a false report. An outage of Google that lasts must not hold up a merge, and one rule for every failure is simpler than telling an outage from a fault |
| Changes to AGENTS.md | A PR may change AGENTS.md only by exporting its Google Doc, as [docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md), section 10, says. Such a PR doesn't need the user's yes, even if suggestions that are still pending are part of the exported text. No code checks this; the agent that merges does | AGENTS.md has the rules that every agent works by |
| Pusher (#aspirational) | The codex or agy account that approved must not have pushed the head commit. Who pushed it comes from GitHub's repository activity API (GET /repos/nedsnodes/\<repo\>/activity?ref=refs/heads/\<branch\>): the actor of the push whose after SHA equals the head SHA. The commit's author or committer never stands in for it. If no such push is found, the tool stops with an error | It replaces GitHub's rule on approval of the most recent push (§3) |
| codex's and agy's requests for changes (#aspirational) | Today no code checks this: the agent that merges checks that they are settled (§2.1) | They are posted as comments |

- Findings that can block a merge: [review\_passes\_\_HLD](../../code_review/docs/review_passes__HLD.md) says which findings a reviewer may raise and how it rates them. A missing test counts only if [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) asks for it.
- Main's code: the launcher starts the review and merge tools from a fresh copy of main, never from the PR's branch, so a PR can't change them for its own review or merge. The combined test is the exception: its commands, and the programs they run, such as changed\_files\_check and affected\_tests\_run, come from the combined files (§2.5). There, only the reviews, and required\_test in project\_settings.json on main (§2.5), guard against a PR that weakens its own check. The launcher uses python -P, which keeps the current folder off Python's import path. A run keeps the code that it started with, even if the tools' code changes on main while it waits its turn. The project's settings it reads anew at each check.
- Changes to the checks themselves, meaning the tests on GitHub, the AI review programs with their instructions, and the merge program: they merge once they are reviewed, like any other change. But if one would make us check less, nn-leader must agree before the merge, as the merge skill says, and asks the `user` when in doubt. No code checks this.
- Changes made without a PR: rulesets aren't files, so changing them is an admin action that the user takes. App permissions, keys, secrets and token scopes also need the user's approval. Installing on ned-box exactly what a merged PR contains (merge\_gate\_install) needs no further yes.

### 2.4 Stacked PRs, recovery and picking up main

A stacked PR waits until its base has merged and it points at main, as the merge skill says, even if it passed its own review. No code checks this: pull\_request\_merge would merge it into its base branch. A rejected base is normally fixed, not dropped; if it is dropped, the PRs stacked on it are reworked or closed.

Nothing reaches main until the exact combination being merged has passed the tests that affected\_tests\_run picks for it, because PRs that each pass alone can still break main together. The combined test (§2.5) enforces it. CI alone doesn't: it tests each PR, but GitHub doesn't require the branch to be up to date with main. In a group of PRs, the rule holds for the last commit only (§2.5).

Running the combined test another way, such as in GitHub's merge queue, needs a change to the rulesets, so ask the `user` first.

Recovery: there is only main, with no release-candidate or last-known-good branch. Changes are tested before they reach main, and a change that still fails in use is reverted there. Squash merging makes each PR one commit on main, so the PR is the unit of revert. A red main blocks no merge by itself, so the fix or the revert merges like any other PR (§2.5). Only a PR whose picked tests include the broken one waits for that.

Picking up main: agents get updated tools, MCP servers, prompts and skills from their machine's \~/NN. `#live`: the Mac's \~/NN follows main within about a minute, and on ned-box whoever merges pulls \~/NN, as the merge skill says. `#aspirational`, the rest of this paragraph: ned-box pulls main by itself after every merge, and agents load tools, skills and prompts from the main checkout, not from their own worktree, except to test a change to them. A running MCP server and a session's standing instructions don't change until a restart, so agents that use them are told to restart at their next pause.

### 2.5 The combined test (#live)

Just before it merges a PR, pull\_request\_merge tests it combined with the latest main, and merges only if the tests pass. The PR gets no extra review, and its branch is never changed, so its approvals still count.

Steps, after every check in §2.3 has passed (design\_to\_main\_\_contract (Drive only), sections 1.4 and 2, has the details):

1\. Take the repo's merge lock, so that only one run at a time tests and merges. A run that finds it taken waits. A PR whose group didn't merge gets the lock before all others, because from then on it is tested alone. When the wait runs out, the PR is blocked, and the message says to run it again.

2\. Combine main's newest commit with the PR's head in a throwaway clone, giving the same files that the squash merge will give. Git gets the merge tool's token for cloning and fetching, because a private repo can't be read without one, and the PR's own code never gets it. The clone and the folder of step 3 are in memory (/dev/shm) if that has room, because on the disk, a btrfs file system, they would wait for the locks of every other program that makes files.

3\. Run the repo's test commands on those files as the Unix `user` nn-merge-test: first those in setup, such as uv sync, all at the same time, and once all have passed, those in checks and tests, also at the same time. The files are a Git repository of two commits, main's and the combined one, so a command can ask Git with HEAD^ what the PR changes. The commands are in project\_settings.json at the top of the repo, as setup, checks and tests, and a test compares them with ci.yml. They are read from the combined files, so a PR that changes CI, or moves a folder CI uses, is tested with its own. The file's required\_test, which is read from the base, names a command that tests must hold: a PR without it is blocked, because it would pass with no tests run. So is a PR that deletes the file. No program stops a PR that takes out another command: its reviewers see that in the diff. One of the commands, here and in ci.yml, checks where the PR puts files and how it names them: uv run python -m nn.tools.changed\_files\_check check\_changes --base HEAD^ \|\| \[ $? -eq 2 \]. A finding (exit 1) blocks the PR. If the check reports an error of its own (exit 2), it blocks nothing. If it can't even start, for example because the PR breaks a module that it imports, Python exits with 1, and that blocks the PR too. [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md) has the details.

4\. Repeat every check in §2.3 that pull\_request\_merge makes, because the wait and the tests take minutes. Last, check that main hasn't moved since step 2. If it has, the PR is blocked, and the message says to run it again.

5\. Merge, with the PR's head pinned, so that a push after the checks can't slip in. Main isn't pinned: the lock keeps out the tool's other merges, and if a commit came to main without the tool, a warning after the merge names it.

Which tests: affected\_tests\_run --base HEAD^ picks the tests that the PR's changes can reach, and all of them when it can't tell. Some changed files that no test reaches count as harmless and add no tests, such as pages, .service and .timer files, and files added to or deleted from src/nn. A test that goes through all of `NN`'s code, such as one that checks every call of a function, is picked whenever a Python file in src/nn changes that is no test. A README.md or SKILL.md picks no tests by its bare name, because many directories have one. test\_systems\_\_contract (Drive only), section 7, has the exact rules. A merge doesn't wait for the other tests, because they hardly ever find anything that the picked ones miss, and a merge that breaks main can be taken back.

- Before the merge, GitHub's check of the PR runs only the picked tests too, because a run of every test takes longer as `NN` grows. On the short way (§2.6), a second check, all-tests, runs all of them. It ends before the reviews do, so nobody waits for it. A test that lists another folder than `NN`'s code, and fails because of a new file there that nothing names, isn't picked. So it fails only after the merge, which we accept.
- Every few hours, all\_tests\_timer\_run runs every test on the newest main on ned-box, so that the cost of a full run no longer grows with the number of merges. A timer checks every 15 minutes, except from 03:00 to 04:00, whether a run is due: main has new merges, and since the last start at least 3 hours have passed, or 20 times as long as the last run took, if that is more. Several merges can stand behind one failure. So the job runs the failed tests a second time, to sort out chance failures, and then on the merges since the last tested commit, by halves, until it finds the merge at fault. That merge's author and test\_systems\_manager get a message, and the author fixes it or takes the merge back. If no merge can be named, only test\_systems\_manager gets one. Each failure is reported once, and new ones are reported even while main is already failing. Others go on merging meanwhile, unless main is so broken that nobody can work. test\_systems\_\_contract (Drive only), section 9, has the exact rules.

Groups: when a run gets the lock, it takes up to 7 of the ready PRs that wait for it, and tests them once, together with its own. It never waits for more to come. With today's number of merges this saves little. But in a replay with 10 times the merges of 2026-12-26, one at a time left half of the PRs waiting for over an hour, and groups kept 9 of 10 under 5 minutes. design\_to\_main\_\_contract (Drive only), section 1.5, has the details.

- If the test passes and every PR is still ready, they are merged one after another, each as its own commit, so each can be reverted by itself.
- If the test fails, two of the PRs conflict, or one of those that waited is no longer ready, each is tested and merged alone. There is no search for the PR at fault in smaller groups, because testing each PR alone shows which one fails. That is why a group has at most 8 PRs: one that fails costs all of them a test of their own.
- Each author gets the result for their own PR from their own run. The runs find each other by notes in a folder beside the lock file.
- One gap is accepted: the PRs of a group reach main within seconds of each other, and only the last of these commits was tested. If the run has to stop in the middle, the PRs already merged were tested only together with the rest. The rest are tested again on the new main.
- GitHub can refuse a merge that comes seconds after another one ("Base branch was modified"), so the run tries again, and checks the PR again before each new try.
- merge\_runs.jsonl, in /var/lib/nn-merge-gate/merge/ on ned-box, shows what groups save. Every agent on ned-box can read it.

When the PR doesn't merge, the reason in the output tells the author what to do. Whoever changes a reason keeps two cases apart. If the tests failed or the PR conflicts, the author has something to fix, and the new head needs new reviews. If the tests couldn't run, the reason says so, and not that they failed, because then running the merge again is usually enough.

Where the tests run: a PR's code can run during uv sync as well as during the tests, so both run as nn-merge-test. That user has no keys, no logins and no sudo, can't read nn-merge-gate's home, where the App keys are, and can't write to anything the gate runs. A sudoers rule lets nn-merge-gate run commands as nn-merge-test. Each run gets its own process list (bwrap --unshare-pid --die-with-parent), so when time runs out nothing is left running.

Installing: merge\_gate\_install creates nn-merge-test, the sudoers rule and the limits file that gives nn-merge-test's programs nice -10, and /etc/nn/installation\_settings.json, which says which companies may read which repo. It also copies the programs uv, claude and agy to nn-merge-gate's home. The gate runs those copies, so an update of ned-box's own programs reaches the gate only when merge\_gate\_install runs again. The same holds for the launcher: a merged change to merge\_gate\_launch.py does nothing until it is installed.

Left-behind checkouts: a launcher that is stopped or killed can't delete its checkout, so the next run does. Each run holds a lock on its checkout, which its tool inherits, so a free lock shows that both have ended. The checkout's age wouldn't show that, because a tool whose launcher is gone has no time limit.

Time: the wait for the lock (1,800 seconds) has a limit of its own, so a long queue never shortens a test. A PR's test has 480 seconds. A group's has 240, because the run may still have to test its own PR alone after it. All three, with the checks before and after, must fit in the 2,700 seconds after which the launcher stops a merge, in the same way as an agent does. An agent can stop its merge until the run sends its first merge call, or until its wait ends without the lock; the run then ends and merges nothing itself. If it was still waiting for the lock, another run may be merging its PR in a group: then changed in the output is null, and the agent looks on GitHub. A later stop, by an agent or at the limit, changes nothing, so that every merge is recorded. The launcher waits up to 600 seconds after the limit for the run to end. If it still goes on then, the launcher returns an error that says to check the PR, and another merge of that PR is refused until the run has ended. Killing the run at the limit instead could cut it off between a merge and its record. The tests run in at most 6 processes at once, which leaves 10 of ned-box's 16 CPUs to the agents. They run at nice -10, so that they get a processor before the agents' programs. That alone isn't enough: on 2026-12-31 they still ran out of time, because many test runs at once wait for the same locks in the kernel and the file system. nice counts only inside one cgroup, here fleet-tmux.service, where the agents run too. It doesn't hold back what runs in user.slice, such as systemd's `user` services, so a long run there needs a CPUQuota. A whole combined test takes about 15 to 30 seconds for a PR with few affected tests, and 60 to 90 for one that affects most or all.

Changing the combined test, in this order, because a gate that wrongly blocks everything would also block its own fix:

1\. Run the changed code on an open PR first, as nn-merge-test. The launcher can't do this, because it runs only main's code, so the agent that changes it uses its own sudo rights for this one step. Scripts for such trials are on ned-box in \~/.local/state/nn-agents/design\_to\_main\_manager/merge\_gate\_probes/. Each has a variable S that names a folder for its files: set it to your own scratchpad first.

2\. Merge the change, once the trial has given the result that the change should give.

3\. Right after that merge, run merge\_gate\_install if the change touches something that it copies or creates. Then, or as soon as an open PR is ready to merge, run the launcher with --dry-run on that PR, which runs the combined test but merges nothing. A dry run is never in a group, so a change to groups shows only in real merges, in merge\_runs.jsonl. If the gate is broken, the way out is the user's emergency merge (§5) of a revert.

### 2.6 Batches: what we do, what we try and what we left out

- Tests and merges: no larger batches than the groups of §2.5, because they would save only the computer's time. From 2026-12-27 to 2027-01-01, the combined tests of 644 merges took 14.6 hours in all, and the median wait for the lock was 0. A test run costs no tokens; the reviews and sessions that each PR brings do. Look at this again if merges begin to queue.
- Reviews (on trial): a fast pass before each merge, and a full pass over several merged changes together. Most of what a small change costs is its reviews. external\_benchmarks\_manager tries on past changes whether a full pass should cover 200, 400 or 800 lines.
- The short way (the first trial of this; the `user` approved it on 2027-01-01): a PR of `NN` with the label short\_way needs only the Claude reviewer's approval before the merge, in a review that repeats the quoted request. It must be small (at most 30 added and deleted lines of code; lines in its tests don't count), change only programs and their tests (not tests alone), have no review by codex or agy yet, quote the exact request for it in its description, and touch nothing that could do lasting harm. The repo is public, so the quote has ... in place of anything private; a request that can't be understood without it doesn't go this way. All tests must pass before the merge, in the check all-tests, but the author writes its tests, and leaves the contract as it is: the description names any promise that changes. external\_benchmarks\_manager has codex or agy read the merged changes together, once 10 of them wait, or 200 lines, or the oldest has waited 24 hours. From that limit until codex or agy has read them, no further PR may merge this way. design\_to\_main\_\_contract (Drive only), section 1.6, has the exact rules, and the merge skill all conditions and steps for authors.
- The trial closes after 20 merged changes, or at once at the third fault that somebody would meet in normal use. From then on every PR needs both approvals again, also one that is already open. After 20 changes it is judged only when the last batch has been read and 3 more days have passed. With at most two such faults, nn-leader then proposes to the `user` to keep the short way. external\_benchmarks\_manager keeps the count.
- Why labels on GitHub hold the count, and no file does: two lists could differ. Any agent could change a label, but the trial guards against mistakes, not against a determined agent.

## 3. What GitHub Does vs. What Our System Does

The Target ownership column is where each concern lives after the cutover (§5). Until then both rulesets on main stay active.

| **Concern** | **Target ownership** | **Note** |
| --- | --- | --- |
| Only nn-merge (and the user, for emergencies) updates main | GitHub ruleset (kept) | The one simple gate |
| Block force pushes and deletion of main | GitHub ruleset (kept) | Same ruleset |
| Block force pushes on every branch of nedsnodes/NN | GitHub ruleset (kept) | Its own ruleset, nn-all-branches-no-force-push, with no other rule |
| Squash merges only | GitHub repo setting (squash only); pull\_request\_merge also always squashes | A repo setting, not a ruleset rule. Today GitHub allows merge commits and rebases too |
| Agent tokens have no Workflows access | GitHub token scope (kept) | An agent's own token can't push a change to .github/workflows/; pull\_request\_workflow\_push adds and updates files there (§5). To have one deleted or renamed, the agent asks nn-leader. A PR can still change the combined test's list of commands, but only with both approvals (§2.5) |
| Run CI | GitHub Actions (kept) | After the cutover, only our tool requires its result |
| Required approving review | Our system (§2.3) | In GitHub until the cutover; GitHub counts nn-review1's approval only because the App holds Contents: write (tested on nedsnodes/nn-canary) |
| Required status checks | Our system (§2.3) | In GitHub until the cutover |
| Dismiss stale approvals on push | Our system: only an approval of the head SHA counts | In GitHub until the cutover |
| Approval of the most recent push | Our system: the codex or agy account that approved did not push the head commit (activity API) | In GitHub until the cutover |
| CODEOWNERS on protected files | Our system: codex's or agy's approval on every PR | In GitHub until the cutover |
| codex's or agy's approval and conflict checks | Our system | GitHub can't see which company's model an account runs |
| Delete head branch after merge | GitHub repo setting (kept, optional) | Off today; pull\_request\_merge deletes the branch by API, but keeps it while open PRs are based on it, because GitHub would close them ([git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md) §1) |

So the two rulesets on main (recorded in [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)) shrink to one, nn-main-merge-restriction, and nn-main-review-required is retired after the cutover. The remaining ruleset's shape:

- Rules: update, non\_fast\_forward and deletion on main.
- Bypass: the nn-merge App in pull-request-only mode, and the user as org admin, always.
- Agents hold Write only, so they can push branches and open PRs but can't update main.

## 4. Identities and the Boundary

Every push and review on GitHub shows which agent, or at least which model family, did it, and every merge whether our tool or the `user` made it: a named Claude agent acts as its own App if it has one, all other agents use their model family's account (nn-claude, nn-agy, nn-codex), the Claude reviewer posts as the App nn-review1, and pull\_request\_merge merges as the App nn-merge. `nn-review1` and nn-merge belong to the nedsnodes organization. Each tool mints a one-hour token per run with github\_token\_mint, narrowed to the PR's repository: the merge tool gets contents write, pull requests write and checks read; the Claude reviewer gets contents read and pull requests write. run\_reviews gets one of `nn-review1` with contents and pull requests read, and a new one after 45 minutes, because a run can take over an hour.

- The boundary today (`#live`): on ned-box, a separate Unix user, nn-merge-gate, alone holds both App keys and its own clone of `NN`, and runs the review and merge tools, for every repo of nedsnodes. Claude's reviews of another project keep a clone of it in \~/repos there. Agents reach it only through its launcher (sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate), which the PR's author, or nn-leader, runs by hand. The Mac keeps its copies of both keys (accepted). transcript\_sweep flags an agent's command that makes a token of nn-merge or `nn-review1` or reads their keys, unless the command names pull\_request\_merge or pull\_request\_mini\_agent\_review, or makes the token only for one gh api GET. It doesn't see the tokens that programs such as run\_reviews make inside the gate.

Agents keep passwordless sudo, so even the separate user guards against accidents, not a determined agent; full isolation would need agents to lose sudo. The `user` decided on 2026-12-24 that they keep it for now.

## 5. Today vs. Target, and the Emergency Merge

| **Piece** | **Today** | **Target** | **Owner** |
| --- | --- | --- | --- |
| Gate script | None; CI runs ruff check and pytest | Read-only script (lint, tests) run locally and called by CI. The formatting check runs only locally | design\_to\_main\_manager |
| CI calls the gate script | On a pull request, ci.yml runs ruff check, the tests that the change can affect (affected\_tests\_run --base HEAD^, which picks from `NN`'s tests and nn\_gdocs's own), pytest --collect-only on all outside\_dependency\_tests (it only loads them, because one that can't be imported would stop ned-box's run of them all), changed\_files\_check (§2.5) and the docs export gate (docs\_export --verify-gate). An agent changes ci.yml only through pull\_request\_workflow\_push. It never checks formatting or line length: ruff format stays a local habit | ci.yml calls the gate script | The user |
| Rulesets on main | Two: nn-main-merge-restriction (nn-merge is its bypass actor) and nn-main-review-required, both active | nn-main-merge-restriction only (shape in §3), after the cutover below | The user |
| pull\_request\_merge | Merges the PR it is run for and up to 7 that wait with it, as nn-merge; needs nn-review1's approval and codex's or agy's; reports merged, blocked or error; pins the head | Runs every check in §2.3 | design\_to\_main\_manager |
| Claude reviewer | The Claude reviewer (pull\_request\_mini\_agent\_review, whose code\_review setup sets its model and effort) posts APPROVE or REQUEST\_CHANGES as nn-review1 and logs its effort and claude version | The same | design\_to\_main\_manager |

Cutover, in order:

1\. Build each §2.3 check and the gate script, with tests, while nn-main-review-required stays active.

2\. The user runs deliberately bad throwaway PRs, and the tool must refuse each: unapproved, a stale approval (of an older SHA), red CI, no lint-and-test check, an approval for another base branch, an approval from another account in place of `nn-review1`'s, a PR that only `nn-review1` has approved, a head pushed by the codex or agy account that approved it, and an unsettled request for changes by codex or agy. One good throwaway PR must merge.

3\. Only then retire nn-main-review-required (open question 1).

Emergency merge: the `user` merges, by squash, as nedlern through the admin bypass of nn-main-merge-restriction and posts the reason as a PR comment. Until the cutover, GitHub still requires an approving review and a green lint-and-test then, because nn-main-review-required has no bypass.

## 6. Open Questions

1\. #open-question When is nn-main-review-required retired? Recommendation: in step 3 of the cutover (§5). Until then it stays as a second gate at no extra cost.
