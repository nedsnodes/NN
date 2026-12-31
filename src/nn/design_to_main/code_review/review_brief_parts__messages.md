What the reviewers' prompts say in place of the words in {braces}, one section for each. A project's own file, which the setting review_brief_parts in its project_settings.json names, replaces the sections that it has. If you change a text, read the prompts that name its section, to see what stands around it. The code fills in {project} itself, with the name of the repository, and uses private_repository_note only if the repository is private.

## private_repository_note

This repository is private. So names of private projects and home paths aren't private data here, not even a home path with the user's account name in it: don't look for them and don't report them, although the text below asks for that or calls the repository public. Secrets and people's email addresses, phone numbers, home addresses and other personal details still are private data.

## project_rules

the project's rules, if you were given any

## a_project_rule

a rule of the project

## tests_worth_asking_for

only a test that doesn't exist yet and that a rule of the project asks for, or without which nobody would notice that ordinary use gives a wrong result or loses data

## missing_test_kind

behavior that the PR adds or changes lacks a test that is worth asking for, as described above. Name the behavior, and what harm breaking it would do.

## kinds_of_broken_rules

those that the project's rules, its AGENTS.md or its docs state.

## git_docs_rule

this project has no Git & GitHub docs, so never report this.

## cheap_failures

A failure that a rerun or a one-line repair fixes is cheap.

## guard_rule

two conditions (the failure, or a similar one, has happened or you can show the case that triggers it, and its harm outweighs the complexity that the guard adds)

## git_docs_to_find

## git_docs_to_find_beside_agent_texts

This project has no Git & GitHub docs, so never use the kind "git_doc" below.
