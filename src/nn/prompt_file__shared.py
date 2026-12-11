"""Read a __prompt.md file: instruction text a tool sends to a model, kept in a file whose master is a Google Doc.

Every such file is a plain-text master (NN Agent Instructions; plain_text_masters_export writes it into the repo), so
the user can review each instruction an agent gets. The export ends the file with one newline the text never had, so
the reader drops it. Fields in {braces} are filled with str.format; write a literal brace as {{ or }}.
"""

from __future__ import annotations

from pathlib import Path


class PromptFileError(ValueError):
    """The prompt file is missing, unreadable, empty, or its {fields} don't match the ones the tool fills."""


def read_prompt_file(path: Path, **fields: object) -> str:
    """The file's text without its final newline, with fields filled in; raise PromptFileError naming the file if unusable."""
    try:
        text = path.read_text(encoding="utf-8").removesuffix("\n")
    except (OSError, UnicodeDecodeError) as error:
        raise PromptFileError(f"can't read prompt file {path}: {error}; restore it from main or re-export its master") from error
    if not text.strip():
        raise PromptFileError(f"prompt file {path} is empty; restore it from main or re-export its master")
    try:
        return text.format(**fields)
    except (KeyError, IndexError, ValueError) as error:
        raise PromptFileError(
            f"prompt file {path} doesn't fit its fields ({error!r}); it may use only {sorted(fields) or 'no fields'} and must write a literal brace as {{{{ or }}}}"
        ) from error
