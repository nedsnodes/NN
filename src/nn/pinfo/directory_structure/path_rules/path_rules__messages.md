# Messages of path_rules, one section for each rule. For each rule that a file breaks, changed_files_check puts the section's text into its note, after the file's path; the end of the note names the owner of the rules. {subtype} is filled in with the file's own.

## files_directly_in_src_nn

Only __init__.py, conftest.py and directories go directly in src/nn/, because every other file belongs to a subsystem, whose manager owns it. Ask of each subsystem: if we deleted that subsystem, would this file go with it? Put the file in the directory of the lowest subsystem for which the answer is yes, or of the NN_module in it that the file is a part of. A file that is a part of several subsystems goes in the directory of the lowest subsystem that holds them all, or in src/nn/common/ if none does.

## directory_name

A directory in its path has a hyphen, a space or a double underscore. NN's directory names in src/nn/ are snake_case: Python can't import from a directory with a hyphen or a space, and a double underscore marks the subtype of a file, which a directory doesn't have. If an outside tool needs the name, keep it with keep_file and tell directory_structure_manager.

## job_file_name

The file name of a systemd service or timer, or of a launchd plist, starts with nn-, as in nn-doc-change-watcher.service, because systemd gives the settings that every NN job needs, such as its PATH, only to services whose names start with nn-, and because NN's timers are stopped by that prefix before ned-box is restarted. A plist gets the same form of name. After nn-, hyphens are fine.

## file_name

File names in src/nn/ have underscores between their words, not hyphens or spaces, so that each name is written in one way everywhere and Python can import it. Exceptions are names that a language or an outside tool requires, the nn- names of services, timers and plists, and the hyphen in an agent's name, such as nn-leader. If this name is required, keep it with keep_file and tell directory_structure_manager, who adds it to the exceptions.

## known_subtype

Inside a file name, a double underscore comes only before a subtype that NN_glossary defines, such as __test or __prompt, because the subtype tells readers and tools what kind of file it is. Between the other words, use one underscore, as in sort_lines_judge__prompt.md. If the file really needs a new subtype, use one underscore for now, and ask pinfo_manager to add the subtype.

## tests_folder

A __test.py or __outside_dependency_test.py file goes in the tests/ of the lowest directory that holds all that it tests, so that whoever opens the directory sees first the files that do its work.

## docs_folder

A __HLD, __contract, __runbook or __test_plan, or a list whose name ends in _risky_cases__list, goes in the docs/ of its NN_module if that has a directory of its own, as a tool with several files does, and otherwise in the docs/ of its subsystem, so that whoever opens the directory sees first the files that do its work.

## kept_out_of_docs

A __{subtype} doesn't go in docs/, but in the directory above it: that of its NN_module if that has one of its own, as a tool with several files does, and otherwise that of its subsystem. The directory itself holds the __AA page and what agents or programs load: prompts, messages, instructions, skills and lists, except lists of risky cases. docs/ holds HLDs, contracts, runbooks, test plans and lists of risky cases.
