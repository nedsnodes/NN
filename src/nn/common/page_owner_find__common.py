"""How NN programs find the agent that owns a file: the one that the nearest __AA page names."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath

_OWNER = re.compile(r"\bOwner:[\s*`]*([a-z][\w-]*)")


def find_owner(file: str, paths: Iterable[str], read_page: Callable[[str], str]) -> str | None:
    """The owner in the header of the nearest __AA page at or above the file's folder, up to src/nn; None without such a page or an owner in it.

    file and paths start at the top of the repo, such as src/nn/tools/x.py. paths must have the __AA pages, and may have other files.
    read_page gives the text of one of paths.
    """
    pages = [PurePosixPath(path) for path in paths if path.endswith("__AA.md")]
    for folder in PurePosixPath(file).parents:
        if folder == PurePosixPath("src"):
            break
        if beside := [page for page in pages if page.parent == folder]:
            # A folder can hold a second __AA page, such as naming__AA: the folder's own is named after it.
            page = min(beside, key=lambda page: (not page.name.startswith(folder.name), str(page)))
            header = re.split(r"^---+\s*$", read_page(str(page)).replace("\\", ""), maxsplit=1, flags=re.MULTILINE)[0]
            match = _OWNER.search(header)
            return match[1] if match else None
    return None
