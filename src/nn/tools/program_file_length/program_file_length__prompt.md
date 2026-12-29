# The message of program_file_length. changed_files_check puts it into its note, after the file's path. {lines} is filled in with the file's number of lines.

## program_file_length

It has {lines} lines. NN aims for under 500 lines in a program file and splits it at 800, because reviewers found more serious mistakes for each changed line in long files. This is only a reminder. If main doesn't have the file yet, split it before you merge, in this pull request. If main has it, also at another path, go on with your job: the manager who owns the file has it split, in a pull request of its own that only moves code. Tell that manager, unless a row in agent_tasks__list plans the split already. Split where a part has a job of its own and a name that says it, never at a line count. tool_and_meta_tool_writing__AA, section 11, has the whole rule.
