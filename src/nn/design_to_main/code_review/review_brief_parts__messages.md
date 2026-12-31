What the reviewers' prompts say in place of the words in {braces}, one section for each. A project's own file, which the setting review_brief_parts in its project_settings.json names, replaces the sections that it has. If you change a text, read the prompts that name its section, to see what stands around it. The code fills in {project} itself, with the name of the repository, and uses private_repository_note only if the repository is private.

## private_repository_note

This repository is private. So where the text below calls it public or asks for names of private projects or home paths, leave that out: neither is private data here. Secrets, and personal details of people, still are.

## names_of_rules

the project's rules, if you were given any

## a_project_rule

a rule of the project

## tests_worth_asking_for

only a test that a rule of the project asks for, or without which a fault in ordinary use would go unnoticed, and that is not there

## missing_test_kind

behavior that the PR adds or changes lacks a test that is worth asking for, as described above. Name the behavior, and what harm breaking it would do.

## kinds_of_broken_rules

those that the project's rules, its AGENTS.md or its docs state.

## git_docs_rule

this project has no such docs, so never report one.

## cheap_failures

A failure that a rerun or a one-line repair fixes is cheap.

## guard_rule

two conditions (the failure, or a similar one, has happened or you can show the case that triggers it, and its harm outweighs the complexity that the guard adds)

## git_docs_to_find

## git_docs_to_find_beside_agent_texts

This project has no Git & GitHub docs, so never use the kind "git_doc" below.
