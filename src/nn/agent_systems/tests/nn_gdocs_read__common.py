"""For the fakes of nn-gdocs: the option that each read of a program must have."""


def without_mark_option(command: list[str]) -> list[str] | None:
    """An nn-gdocs read without its --pending_suggestions mark, or None if it lacks that option after read: its text would then hide pending suggestions."""
    if "--pending_suggestions" not in command:
        return None
    place = command.index("--pending_suggestions")
    if "read" not in command[:place] or command[place + 1 : place + 2] != ["mark"]:
        return None
    return command[:place] + command[place + 2 :]
