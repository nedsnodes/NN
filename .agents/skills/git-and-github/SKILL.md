---
name: git-and-github
description: Start a task's branch and open its pull request in NN. Use before your first edit of any file in the NN repo, when you are ready to push or open a pull request, when Git or a hook refuses something, and before you use a subagent's branch or stack one pull request on another.
---

# Branch, Push and Open a Pull Request in NN

Work in your own worktree, ~/NN-worktrees/AGENT, on one branch for each task. ~/NN is shared: it stays on main and nobody edits it.

1. **Start.** In your worktree:
   `uv run python -m nn.design_to_main.git_and_github.task_to_pull_request start TASK`
   It makes AGENT/TASK from the newest main. Read the open pull requests it lists: if one already does your task, message its agent instead. To stack on another pull request's branch, start from that branch: `git fetch origin && git switch --no-track --create AGENT/TASK origin/BRANCH`.
2. **Work.** Commit as you go. Run `uv run ruff format .`, `uv run ruff check .` and `uv run pytest`, and the other checks in step 1 of code_review__runbook (src/nn/design_to_main/code_review/docs/code_review__runbook.md), such as the privacy check: the repo is public.
3. **Open.** Write the description to a file outside your worktree, then:
   `uv run python -m nn.design_to_main.git_and_github.task_to_pull_request open --title TITLE --body-file FILE`
   Add `--draft` if the change waits on the user's ruling, and `--base BRANCH` if it is stacked on another pull request's branch.
4. **Review.** Get it reviewed as the merge skill says. Fix findings in new commits, then `git push` and get the new commit reviewed.
5. **Merge** with the merge skill.

Once a commit is pushed, never amend, rebase or force-push it: reviewers compare against the commit they read. Merge origin/main into your branch only when it conflicts or needs something from main, because every push voids the approval.

**If something is refused,** do what the message says. Don't get around it with --no-verify, a script or another agent. If the refusal is wrong, tell git_and_github_manager.

**Post on GitHub only as your own account,** never as the user. `gh api user --jq .login` shows who you are. If NN_GITHUB_APP is set, you act as your own GitHub App and that call fails; `gh api installation/repositories --jq .total_count` prints a number if your sign-in works.

For subagents' branches, stacked pull requests and workflow files, read git_and_github_rules, section 1 (src/nn/design_to_main/git_and_github/git_and_github_rules.md).
