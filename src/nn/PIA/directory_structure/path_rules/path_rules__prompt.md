# What path_rules tells an agent about a file, one section for each rule

## nothing_loose_at_the_top

Only directories, __init__.py and conftest.py go directly in src/nn/, because every other file belongs to a subsystem, which owns it. Put it in the directory of the subsystem that it is part of.

## directory_name

Directory names are snake_case, without hyphens, spaces or double underscores, because Python can't import from the others and a double underscore marks a file's subtype.

## unit_name

The name of a service, timer or plist starts with nn-, so that NN's jobs are easy to tell from the computer's own. A systemd user service also gets the settings in NN_job.conf only with such a name.

## snake_case

File names are snake_case, without hyphens or spaces, so that one name is written in one way everywhere and Python can import it.

## known_subtype

A double underscore comes only before a subtype that NN_glossary defines, because the subtype tells readers and tools what kind of file it is. Inside a name, use one underscore.

## tests_folder

Tests go in the tests/ of the subsystem that they test, so that its directory shows first what does the work.

## docs_folder

A design, contract, runbook, test plan or list of risky cases goes in the docs/ of its subsystem, so that its directory shows first what does the work.

## not_in_docs

A __{subtype} goes in its subsystem's own directory and not in docs/, because agents or programs use it as it is written.
