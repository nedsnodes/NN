"""What stands in place of a text that can't be read from git_and_github__messages.md (git_and_github__contract, section 1)."""

MESSAGES = "git_and_github__messages.md"
MESSAGES_CODE = "git_and_github_messages__common.py"
MISSING = "The text that says what to do is missing"


def assert_no_message_missing(said: str | None) -> None:
    """The program filled in every text that it needed. The tests without the file check that MISSING is what it says otherwise."""
    assert MISSING not in (said or ""), said
