Owner: git_and_github_manager

Parent: [git\_and\_github\_\_AA](../git_and_github__AA.md)

Read to use: [git\_and\_github\_rules](../git_and_github_rules.md)

Read to change: git\_and\_github\_\_contract (Drive only) (section 3: agent\_tool\_call\_check)

---

# Checks that git\_and\_github\_manager runs

This page is for git\_and\_github\_manager: the checks to run when a hook changes, and a ruleset that nn-gdocs lacks. What every author of a PR does is in [git\_and\_github\_\_AA](../git_and_github__AA.md).

## 1. Before a change to agent\_tool\_call\_check merges: replay recorded calls

On ned-box, run:

`~/.local/state/nn-agents/test_systems_manager_work/agent_tool_call_check_replay/replay.sh origin/main BRANCH`

BRANCH is the pull request's branch, with its newest commit; run \`git fetch origin\` first. In about a minute the command puts 20,000 recorded calls through both versions, without carrying any out, and prints each group of calls that they answer differently or that crash either version, with the group's shortest call. A run without a line such as "4 groups" has failed. Each group must be one that the change is meant to bring. The calls are private: keep them on ned-box, and put none into a pull request.

The group "both =\> crash ValueError" had 8 calls on 2026-12-30. The change must not add to it, or bring another crash: when the check crashes, the hook lets the call through. The command shows no fault for which no such call was ever made, so it replaces no test.

## 2. After a change to .codex/hooks.json merges: check that the hook is trusted

On ned-box, once the change is merged and \~/NN is pulled, run:

`python3 ~/.local/state/nn-agents/git_and_github_manager/codex_hooks_list.py ~/NN`

If it doesn't say trusted, the `user` must trust the hook again on each machine, in codex with `/hooks`. Ask through nn-leader.

## 3. Before nedsnodes/nn-gdocs is ever unarchived: add a ruleset

This archived repo has no ruleset against force-pushes. It needs one like `NN`'s `nn-all-branches-no-force-push` before it is unarchived. Only the `user` can add it: ask through nn-leader.
