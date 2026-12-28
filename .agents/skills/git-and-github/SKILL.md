---
name: git-and-github
description: Start a task's branch and open its pull request in NN. Use before your first edit of any file in the NN repo, when you are ready to push or open a pull request, when Git or a hook refuses something, as soon as you notice a secret or private data in a commit, and before you use a subagent's branch or stack one pull request on another.
---

# Branch, Push and Open a Pull Request in NN

Work in your own worktree, ~/NN-worktrees/AGENT, on a new branch for each pull request. ~/NN is shared: it stays on main and nobody edits it.

Put several changes in one pull request, because the reviews of even the smallest one cost a lot. Aim for 400 to 1,600 changed lines, tests included, by joining changes, not by padding one. Changed lines are the insertions plus the deletions that `git diff --shortstat origin/main...HEAD` prints (on a stacked branch, put the branch it is based on in place of main). A diff over 200,000 bytes (`git diff origin/main...HEAD | wc -c`) can't be reviewed: split it into pull requests that each work without the later ones.
- **Together:** your changes to one subsystem, even if they are unrelated or were assigned as separate tasks. Name each one in the description. Changes to different subsystems go in separate pull requests, unless one needs the other.
- **Alone:** an urgent fix, a risky change that may have to be reverted alone, and a change that waits on the user's decision.
- **Once the branch has 60 changed lines or more:** open the pull request when its changes are finished, even below 400 lines, unless you already have another change to make that belongs in it. Don't wait for work that you don't have yet.
- **While the branch has under 60 changed lines:** commit the finished change there, and wait for your next change to the same subsystem, up to 3 hours after the first one was finished. Make the next change on the same branch, without running `start` again. As soon as you begin to wait, run `sleep 3h` in the background, so that you are woken, and don't park while it runs. When it ends, open the pull request as it is. Don't wait if the change belongs alone, if another agent waits for it, or if a background command can't wake you.

1. **Start.** In your worktree:
   `uv run python -m nn.design_to_main.git_and_github.task_to_pull_request start TASK`
   It makes AGENT/TASK from the newest main. Read the open pull requests it lists: if one already does your task, stop and message the agent its branch is named for (the call-agent skill says how). To stack on another pull request's branch, first read "Stacked PRs" in git_and_github_rules, section 1 (src/nn/design_to_main/git_and_github/git_and_github_rules.md). Then run `start TASK --dry-run` instead, with a new TASK name if you have already run `start`. It makes the same checks and lists the same pull requests but makes no branch. If it isn't blocked, run `git switch --no-track --create AGENT/TASK origin/BRANCH && uv sync`.
2. **Work.** Commit as you go. From the worktree's top directory, run `uv run ruff format .`, `uv run ruff check .` and `uv run python -m nn.test_systems.affected_tests_run`, which runs only the tests that your changes can affect, or all of them when it can't tell. You don't need to run every test yourself: GitHub also runs only those on a pull request, and all tests run on main after the merge. To pass options to pytest, end that last command with `--` and the options, such as `-- --tb=line`. If your branch is too old to have affected_tests_run, run `uv run pytest -n 6` instead. Also do the other checks in step 1 of code_review__runbook (src/nn/design_to_main/code_review/docs/code_review__runbook.md), such as the privacy check: the repo is public.
3. **Open.** Write the description to a file outside your worktree, then:
   `uv run python -m nn.design_to_main.git_and_github.task_to_pull_request open --title TITLE --body-file FILE`
   It pushes the branch and opens the pull request. Add `--draft` if the change waits on the user's decision, or if you are a coder or test_coder starting a job with an empty first commit, and `--base BRANCH` if it is stacked on another pull request's branch. Take it out of draft with `gh pr ready NUMBER` just before step 4: when the user has decided, or, as a coder or test_coder, when everything that the pull request needs is pushed and the tests pass. But a test_coder's pull request into a coder's branch stays a draft and skips steps 4 and 5, because its commits are reviewed and merged in the coder's pull request.
4. **Review.** Get it reviewed as the merge skill says. Fix findings in new commits, then `git push` and get the new commit reviewed.
5. **Merge** with the merge skill.

Once a commit is pushed, never amend, rebase or force-push it: reviewers compare against the commit they read. Merge origin/main into your branch only when it conflicts or needs something from main, because every push voids the approval.

**If a secret or private data is in a commit you haven't pushed,** amend or rebase it out of every commit before you push. **If it was pushed,** by you or anyone else, act at once. The repo is public, and GitHub keeps every pushed commit, so a force-push or deleting the branch wouldn't take it back.
1. Message nn-leader and identity_and_security_manager: what kind of secret it is, the commit and the file. Never repeat the secret itself, there or anywhere else. Treat it as stolen: nn-leader asks the user to revoke it and make a new one. If it can't be revoked, such as a home address, say so: only the user can ask GitHub Support to delete the commit.
2. Keep it out of main. If it is in a file, push a new commit that removes it: the merge squashes the branch, so only the final files reach main. If it is in a commit message, don't merge the branch, because the squash commit copies every message: close its pull request, and commit the changes again, with new messages, on a new branch from origin/main. A cherry-pick would copy the old message. If the branch is another agent's, send the message in step 1 yourself, and ask that agent to do this step. If it is already in a file on main, remove it through a pull request. If it is in a commit message on main, leave it there: main's history can't be rewritten, so step 1 is all you can do.

**If something is refused,** do what the message says. Don't get around it with --no-verify, a script or another agent. If the refusal is wrong, tell git_and_github_manager.

**Post on GitHub only as your own account,** never as the user. If NN_GITHUB_APP is set, you act as your own GitHub App, and `gh api installation/repositories --jq .total_count` prints a number if your sign-in works. If it isn't set, `gh api user --jq .login` must print your model family's account: nn-claude, nn-codex or nn-agy. If it prints another name, such as nedlern, the user's, post nothing, and tell nn-leader.

For subagents' branches and GitHub Actions workflow files, read git_and_github_rules, section 1 (src/nn/design_to_main/git_and_github/git_and_github_rules.md).
