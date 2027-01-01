What the reviewers' prompts say in place of the words in {braces}, one section for each. A project's own file, which the setting review_brief_parts in its project_settings.json names, replaces the sections that it has, except private_repository_note, which holds for every project. If you change a text, read the prompts that name its section, to see what stands around it. The code fills in {project} itself, with the name of the repository, uses private_repository_note only if the repository is private, and names_left_to_other_reviewers only if Claude isn't the project's only reviewer.

## private_repository_note

This repository is private, although the text below calls it public. So the project's own name, which is the repository's, isn't private data here: don't report it. Everything else that the text below names as private still is, also the names of the user's other private projects and home paths with the user's account name.

## project_rules

the project's rules, if you were given any

## a_project_rule

a rule of the project

## part_of_the_project

a part or an agent of this project, and isn't plainly one of the public project NN either, whose agents work on this one (an agent whose name seems to hold another project's name is not plainly NN's)

## names_left_to_other_reviewers

Leave names to the other reviewers: don't report that a name breaks the naming rules.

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
