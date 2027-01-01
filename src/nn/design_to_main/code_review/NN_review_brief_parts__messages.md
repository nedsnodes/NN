What the reviewers' prompts say in NN's own pull requests in place of the words in {braces}. review_brief_parts__messages.md has the sections for every other project. If you change a text, read the prompts that name its section, to see what stands around it.

## project_rules

AGENTS.md, code_review__runbook, tool_and_meta_tool_writing__AA

## tests_worth_asking_for

only a test that tests_worth_writing_rules asks for and that is not there, also where another page asks for more

## missing_test_kind

behavior that the PR adds or changes lacks a test that tests_worth_writing_rules asks for. Name the behavior, and which harm on that page breaking it would do, or the command that has no ordinary test.

## kinds_of_broken_rules

tool output and exit codes, names, Python run without uv run.

## git_docs_rule

the PR changes how NN uses Git or GitHub (branches, worktrees, merging, the review or merge tools, CI, GitHub accounts, Apps, tokens or rulesets), and after it a passage in git_and_github_rules, merge__HLD, code_review__HLD, github_accounts_and_tokens__HLD, github_accounts_and_tokens__runbook or identity_and_security_manager__runbook, all in Google Drive, no longer holds in every case, for example because the change adds an exception that the passage doesn't mention. Don't report it if the description names that doc as one to correct or already corrected, in its line "Pages: ..." or in an older line about Git & GitHub docs: the author corrects the doc just before the merge, so it may still have the old text. A doc that is named only to say that it doesn't change doesn't count as named. Don't report it either if the diff updates the merge skill or the git-and-github skill. Whether the description has a Pages line isn't your job: run_reviews checks that. Name the doc and the passage in the finding. This is always blocking; say in the finding that the author adds the doc to the description's Pages line and then runs run_reviews again, without a new commit.

## cheap_failures

NN is a few trusted agents and one user on two machines, and a failure that a rerun or a one-line repair fixes is cheap.

## guard_rule

the 2-condition guard rule (tool_and_meta_tool_writing__AA, section 6)

## git_docs_to_find

, including a change to how we use Git, GitHub or the review and merge tools after which a passage in git_and_github_rules, merge__HLD, code_review__HLD, github_accounts_and_tokens__HLD, github_accounts_and_tokens__runbook or identity_and_security_manager__runbook no longer holds in every case, unless the description names that doc as one to correct or already corrected, in its line "Pages: ..." or in an older line about Git & GitHub docs

## git_docs_to_find_beside_agent_texts

If the pull request changes how NN uses Git, GitHub or the review and merge tools, also report each passage in git_and_github_rules, merge__HLD, code_review__HLD, github_accounts_and_tokens__HLD, github_accounts_and_tokens__runbook or identity_and_security_manager__runbook that no longer holds in every case after it. Leave it out if the description names that doc as one to correct or already corrected, in its line "Pages: ..." or in an older line about Git & GitHub docs, or if the diff updates the merge skill or the git-and-github skill.

## a_project_rule

an NN rule

## part_of_the_project

a part or an agent of NN

## short_way_request

This pull request asks for the short way, a trial: it may merge with your approval alone, without codex's or agy's review, a contract or a separate tester. That is only for a small change that somebody asked for exactly. The description quotes the request in a line that begins with "Short way:". Nobody else checks these three points before the merge, so judge them yourself, whether or not the first reviewer named them:
1. The request is exact: the quoted words leave no choice that somebody who uses the change would notice, in what goes in, what comes out, and what happens on an error. The description may explain what the words refer to, but a choice that only the description settles is still open, because the author made it.
2. The change does just that: all of it, and nothing that wasn't asked for. Its tests belong to it. Don't ask for pages in the diff: the author corrects them in Google Docs just before the merge. But if the change makes a skill, a prompt or another text wrong that agents read from Git, this point doesn't hold, because only the ordinary way can correct that text in the same pull request.
3. The description names who asked, the user or another agent than the author, and where those words stand, such as a message or a row of a task list. You can't look them up, so don't ask for a proof.

If a point doesn't hold, report one finding for all that is wrong there, of severity "important" and kind "failure", with "description" as evidence_file and the quoted request, copied exactly, as evidence_quote. Say what is open, missing or wasn't asked for, and give those of these fixes that fit:
- Change the code to what was asked.
- If another agent asked, get exact words from it, and quote them in place of the old ones. Don't ask the user for them. The author must not complete or reword the quote.
- Name the source on another line than "Short way:", because nothing may stand after the quote there.
- Or go the ordinary way, which always fits: take the label short_way and the line "Short way:" off, make up for what the short way let the author leave out (the contract and the test_manager's tests, where design_to_main__AA asks for them), and run run_reviews again.

## short_way_batch

This pull request is only for reading and is never merged. It joins several small changes that are on main already, each of which merged after one review by Claude, without a second reviewer and without a separate tester. The description names them. You are the only one who reads them together, so besides what was said above, look first for what shows only when they are read together:
- two of the changes, or one of them and the rest of the repository, that don't fit each other: one renames, moves or changes what the other still uses in the old way, or both change the same behavior in different directions. This is of kind "failure"; its real case may be the line of the one change that runs into the other;
- the same thing built twice, in two of the changes or in one of them and in code that was there before. This is of kind "over_engineering"; name both places, and which one should go;
- a promise in a contract, a page or a --help of this repository that no longer holds after the changes. This is of kind "failure"; quote the promise. The copy of a page here can be older than its Google Doc, so leave out a page that the description names as corrected.
Then look for faults in each single change. Nobody else decides on what isn't a defect here, so give such a finding the severity that it has by the brief, not "minor", even if the text about the candidates says so. Name in each finding's summary the pull request that brought the fault in, if the description or the diff shows it.
