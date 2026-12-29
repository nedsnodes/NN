Owner: git_and_github_manager

Parent: [git\_and\_github\_\_AA](../git_and_github__AA.md)

Read to use: [git\_and\_github\_rules](../git_and_github_rules.md)

Read to change: git\_and\_github\_\_contract (Drive only) (section 3: agent\_tool\_call\_check)

---

# Checks that git\_and\_github\_manager runs

This page is for git\_and\_github\_manager: the checks to run when a hook changes, and a ruleset that nn-gdocs lacks. What every author of a PR does is in [git\_and\_github\_\_AA](../git_and_github__AA.md).

## 1. Before a change to agent\_tool\_call\_check merges: replay recorded calls

On ned-box, run:

`python3 ~/.local/state/nn-agents/git_and_github_manager_replay/replay.py FOLDER`

FOLDER holds the changed `agent_tool_call_check.py`. The command replays about 10,000 recorded calls through it. It must report 0 CRASHED: when the check crashes, the hook lets the call through.

Main's version refuses 5 of these calls, all of the form `rm $VAR/*` or `rm $VAR/$NAME` (counted on 2026-12-28). Any other refusal must be one that the change is meant to add.

## 2. After a change to .codex/hooks.json merges: check that the hook is trusted

On ned-box, once the change is merged and \~/NN is pulled, run:

`python3 ~/.local/state/nn-agents/git_and_github_manager/codex_hooks_list.py ~/NN`

If it doesn't say trusted, the `user` must trust the hook again on each machine, in codex with `/hooks`. Ask through nn-leader.

## 3. Before nedsnodes/nn-gdocs is ever unarchived: add a ruleset

This archived repo has no ruleset against force-pushes. It needs one like `NN`'s `nn-all-branches-no-force-push` before it is unarchived. Only the `user` can add it: ask through nn-leader.
