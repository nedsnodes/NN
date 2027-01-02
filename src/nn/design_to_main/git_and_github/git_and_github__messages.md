# What the programs of git_and_github tell agents, one section for each message or part of one. The program puts its own values in place of the words in {braces} and shows the rest as it stands here, line breaks included. If you change a text, keep its {words}. Short error messages without a next step are in the code.

## change_in_shared_checkout

this would change {file}. {shared} is the shared checkout, which stays on main and is never edited: other agents and running tools use its files.
Change your own copy, {own_copy}, on a branch named {agent}/TASK.
If you are undoing a stray change of your own in {shared}, use git -C {shared} restore FILE, or git -C {shared} clean -f FILE for a new file. If the change isn't yours, tell git_and_github_manager instead.
To delete ignored files there, such as a cache: git -C {shared} clean -ndX -- PATH lists them, and -fdX instead of -ndX deletes them.

## git_command_skips_hooks

this git {verb} would skip NN's Git hooks, which stop commits to the wrong branch and pushes that publish a secret.
Run it without --no-verify or -n. If a hook then refuses it, do what its message says.
If you think the hook is wrong, tell git_and_github_manager (the call-agent skill says how), and don't work around it.

## rm_after_variable

if ${name} were empty, this rm could delete from /. Claude Code refuses most such commands too, but only after 2 minutes.
Write {rewrite}, or write the folder's full path.

## rm_rewrite_for_wildcard

"${{name}:?}"/ instead of ${name}/, with the wildcard outside the quotes, as in "${{name}:?}"/*

## rm_rewrite_for_two_variables

"${{name}:?}"/"${{second_name}:?}" instead of ${name}/${second_name}, with any wildcard outside the quotes

## rm_of_tmpdir

this rm would delete your session's own scratch folder, $TMPDIR. In a named agent's session, it also holds the socket through which messages reach you, which only a restart makes again, and the output of your background commands.
A variable that an earlier call set is gone in the next call, so $TMPDIR is your scratch folder again. To delete a folder that an earlier call made, write its full path.
To tidy your scratch folder, name the files and folders in it that you made, such as "${TMPDIR:?}"/my_test.

## rm_corrected

NN's agent_tool_call_check corrected this command and didn't stop it: its rm now has {guards}. If the call ran, it ran the corrected command, although your call still shows your own text.
If such a variable is empty, the shell stopped there with an error, where the rm could have deleted from /: set the variable in the same command when you run it again, because the next call doesn't keep it.
From now on, write the :? yourself.

## approval_question_of_subagent

NN's agent_tool_call_check refused this {tool} call, and nothing was run: Claude Code wanted a person's approval for it, and nobody sees such a question from a subagent.
If it had an rm, run the call's other commands without the rm. If you made all the files that the rm would delete yourself in this task, you may try the rm once more by itself, with the full path of each file or folder written out, without cd, variables or wildcards. Claude Code checks that command too.
Don't get around the check in any other way, such as with a script or another program. Do the rest of your job without what is still refused, and say in your report what that was and what is left to do or delete.

## transcript_search_reminder

transcript_search finds a word or phrase in past sessions in one call, also in the copies of the Mac's sessions: {command} (raise --days for older sessions; leave out --agent to search all agents; for a pattern, add --regex and write it in place of WORDS). To read what stands around a hit, or a time window of one session, use nn.operations.maintenance.transcript_part_read (see its --help). If you need counts or raw records, go on by hand.

## commit_in_shared_checkout

{top} is the shared checkout, which stays on main and is never edited: other agents and running tools use its files.
Commit in your own worktree, {worktrees}/{agent}, on a branch named {agent}/TASK.
If this is a merge, only undo it: git -C {top} merge --abort
Otherwise take your changes there: git -C {top} diff HEAD --binary -- FILES | git -C {worktrees}/{agent} apply --index
Then, once they are in your worktree, clear them here: git -C {top} restore --staged --worktree FILES

## commit_on_no_branch

{top} is on a detached HEAD, so this commit would be on no branch, and the worktree wouldn't move to the new main.
Make a branch here, which keeps your changes, then commit again: git switch --create {agent}/TASK

## commit_on_badly_named_branch

the branch {branch} isn't named AGENT/TASK, so nobody can tell whose it is.
If you or your subagent made it for your own work, rename it, then commit again: git branch --move {branch} {agent}/TASK
Otherwise, as when you checked out a branch that someone else pushed, or if you can't tell, don't rename it, because another agent may need it under that name. Make your own from here, which keeps your changes, then commit again: git switch --create {agent}/TASK

## push_to_another_agents_branch

the branch {branch} belongs to {owner}, and {caller}. Only a branch's own agent pushes to it.
Send {owner} the change, as the call-agent skill says, or push it to your own branch: git push {remote} {commit}:refs/heads/{agent}/TASK

## push_to_main_branch

nobody pushes to {branch}, this project's main branch.
Tell the project's manager. Or, only if the user has allowed agents to push branches of this project, push the same commit to a branch of your own from your own worktree: git push {remote} {commit}:refs/heads/OWNER/TASK, where OWNER is the name of the worktree's folder.

## deletion_of_main_branch

nobody deletes {branch}, the project's main branch.

## push_to_another_owners_branch_in_project

the branch {branch} belongs to {owner}, and you are in the worktree {folder}. In this project, the worktree's folder says whose branch it is, not NN_AGENT_NAME, and only its own owner pushes to a branch.
Tell the project's manager what should change there. Or, only if the user has allowed agents to push branches of this project, push your commit to a branch of your own: git push {remote} {commit}:refs/heads/{folder}/TASK

## project_settings_unusable

the project's settings file in {checkout}, which names the branch that nobody pushes to, can't be used, so every push from this repo is refused until it is right: {error}. Don't change it yourself: tell the project's manager. If the file is right, the hook has a fault: tell git_and_github_manager.

## branch_owner_not_checked

git_hook_check: didn't check whether the branch {branch} is yours: this isn't a worktree under {worktrees}, and no agent's name is known here. This check doesn't stop the push. But only a branch's own agent pushes to it.

## secret_in_push

this push would publish what looks like a secret, and GitHub keeps every pushed commit, so it couldn't be taken back:
{places}
If it is real, tell nn-leader and identity_and_security_manager at once which credential it is and in which commit and file, but never repeat the secret itself anywhere. If it is made up, as in a test, build it from two strings in the code, so that no line holds all of it.
Either way, {steps}

## steps_to_take_out_of_commits

a new commit that removes it isn't enough: take it out of every commit named above. On the branch you are pushing, with no uncommitted changes:
  git reset --soft {commit}
which undoes the commits after that one and keeps your files as they are, with every change staged. Take {what} out of the files, and rename a file that is named after it. Then
(the second command only for files you renamed):
  git add --update
  git add -- NEW_NAMES
  git commit
with a message that doesn't hold it either. If you had merged origin/main after that commit, merge it again.
Then push again. The git-and-github skill says more.

## ref_name_reveals_private_project

Push under another name: the name of the branch or tag gives the project away.

## secret_search_failed

the search for secrets failed, so nothing was pushed: {error}. It needs git 2.36 or newer. If yours is, tell git_and_github_manager.

## private_project_search_failed

the search for text of the user's private projects failed ({error_type}), so nothing was pushed. Run the push again once. If it fails the same way, tell identity_and_security_manager.

## project_settings_unusable_in_worktree

{file} can't be used: {error}. If you changed it on this branch, put your change right. Otherwise don't write or change it: in a project other than NN, tell the project's manager, and in NN, git_and_github_manager.

## not_in_an_agents_worktree

{worktree} is not an agent's worktree. Run this again from your own: cd {own_worktree}

## not_in_a_projects_worktree

{worktree} isn't one of this project's worktrees, which are directly in {worktrees}. Run this again from the worktree that you were given; its folder needn't have your agent's name. If you were given none there, ask the project's manager.

## in_another_agents_worktree

{worktree} is another agent's worktree; you are {agent}. Run this again from your own: cd {own_worktree}

## unusable_task_name

{task} can't be a task name: use lowercase letters, digits, _ and -, without the agent's name

## setup_left_to_do

{error}. You are on {branch}, and only the setup commands are left. Put right what failed, then run this command again.

## no_remote_to_start_from

this repo has no remote named origin, so the branch starts from the local {branch}, and nobody's pull requests could be listed

## no_remote_for_pull_request

this repo has no remote named origin, so no pull request can be opened. Tell the project's manager.

## branch_exists

{branch} already exists. To go on with it: git switch {branch}. For a new task, choose another name.

## branch_is_on_github

{branch} is already on GitHub. To go on with it: git switch {branch}. For a new task, choose another name.

## new_task_with_uncommitted_changes

{branch} has uncommitted changes. Commit them there, then run this again.

## new_task_would_leave_commits_behind

your detached HEAD has commits that no branch has, and this would leave them behind. To keep them: git switch --create {branch}, then run this again.

## simplify_new_code_before_review

When your code works and its tests pass, and before you ask for the first review, simplify it, if the pull request adds more than about 100 Python statements outside tests:
1. If this pull request added a behavior that neither the contract, your task nor another NN rule asks for, you may drop it. Run the tests, and commit that by itself.
2. Leave the tests as they are. Rewrite each other file that you added, or changed for the most part, so that it does exactly the same, and make its code clear, direct, specific and crisp. In any other file, do this only to the functions that you added, and to those of which you change about 20 lines or more anyway.
3. Keep every behavior that was there before this pull request. If you come across one that the contract doesn't promise, tell the subsystem's manager, who promises it or says that it may go. Don't wait for the answer: the manager has what may go removed in a later pull request.
4. Run the tests, and commit the rewrite as a commit of its own.
5. Put back each file that the rewrite didn't make clearly easier to understand and to change, together with the changes in other files that depend on it.
6. What is left of the rewrite must not change what the code does, and tests don't show every change: one of five rewrites that were checked had changed something although all tests passed. So look for an input on which the code before and after the rewrite differ. Also compare what other code can call, and what an error leaves behind. Repair each difference in the new code. If the code before was wrong and this pull request added it, mend that in a commit of its own; if it was there before this pull request, do as step 3 says. Then run the tests again. Don't do a second round.
7. Say in the pull request's description whether you simplified the code, which differences you found in step 6, and which behaviors you dropped in step 1. If there were none, say so.

## simplify_new_code_log_failed

task_to_pull_request {command} did its work, but a second log can't be written ({error}). Go on with your task, and tell maintenance_manager once, with this text.

## shared_checkout_not_on_main

{shared} is on {branch}, not main. Tell git_and_github_manager; don't fix it yourself, since someone may be using it.

## shared_checkout_has_changes

{shared} has changed files ({files}). If you made them, move them to your worktree; if not, tell git_and_github_manager.

## wrong_github_account

gh is signed in as {login}, but this worktree's git author is {author}, so the pull request would be under the wrong account. If {author} is your own agent account, set GH_TOKEN to its token for this command, and run it again. Otherwise use neither its token nor the user's: tell nn-leader, or in a project other than NN the project's manager.

## pages_line_missing

the description in {file} doesn't say which of NN's pages this change makes wrong or incomplete, so no pull request was opened.
{step}
Then run this command again.

## pages_line_step

Put one line in the description that starts with "Pages:", in one of these two forms:
Pages: TITLE, TITLE
Pages: none, because REASON
The titles are those of every page that this change makes wrong or incomplete, even if this pull request corrects it: any NN doc, prompt, skill or instruction, also of other subsystems. Look above all for behavior that is new or different while the names stayed the same, because a search for changed names misses that. ~/NN-pages has the copies of NN's pages: search it for the programs, files and settings that you changed, and read what the pages say of them.
Correct them as the merge skill says: a text that agents read from Git in this pull request itself, by way of its Google Doc if it has one, and any other page just before the merge, not earlier, because agents already go by it.

## pull_request_from_wrong_branch

you are {where}, not on a branch named {agent}/TASK. To make one from here: git switch --create {agent}/TASK

## pull_request_with_uncommitted_changes

there are uncommitted changes, which the pull request would lack: {files}. Commit them, or move them out of the worktree (the description file too, if it is one of them), then run this again.

## base_not_on_github

GitHub has no branch {base} to build on. Name one it has with --base, or leave --base out for {main}.

## conflict_with_base

{branch} conflicts with {base}. Run git merge origin/{base}, resolve and commit, then run this again. Don't rebase pushed commits.

## changes_already_in_base

{base} already has everything {branch} changes, so there is nothing to merge and it needs no pull request. For new work, run task_to_pull_request start TASK, in the way you ran this command.

## github_has_more_commits

GitHub's {branch} has commits yours lacks. Run git merge {remote_branch}, then run this again. Never force-push.

## pull_request_already_open

the pull request was already open, so its title, description and base are unchanged; gh pr edit changes them

## draft_option_did_nothing

--draft did nothing, for the same reason; to make it a draft: gh pr ready {number} --undo

## pull_request_not_opened

{error}. The branch is pushed; run this again to open its pull request.

## after_pull_request_opened

get it reviewed, then merge it, as the merge skill says: PR {number}

## after_pull_request_opened_in_project

PR {number} is open. Tell the project's manager, and don't merge it yourself. NN's merge skill is only for NN.

## push_may_have_landed

{error}, so {branch} may or may not have moved. Check before running this again: git ls-remote {remote_url} refs/heads/{branch} prints {commit} if the push landed

## no_project_settings_to_install_for

{checkout} has no project_settings.json, which names the branch that the hook protects, so nothing was installed, and no hook protects this repo yet. Tell the project's manager, and go on with your work.

## hooks_path_is_set

core.hooksPath is {path}, so git ignores .git/hooks. In NN, find out who set it, and unset it before running this again. In another project, leave it as it is, because the project's own hooks may run from there, and tell the project's manager.

## other_hooks_in_the_way

another program's hooks are in the way, and nothing was written: {files}. In NN, move them away if nothing needs them, then run this again. In another project, leave them, and tell the project's manager.
