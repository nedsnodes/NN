"""How every NN tool replaces a small text file in one step, so that a reader or a crash never meets half of it."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_file_atomically(path: Path, text: str, mode: int) -> None:
    """Write text to path through a temp file in its folder, so a crash never leaves a half-written or wrong-mode file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        pass
    try:
        Path(temporary.name).write_text(text, encoding="utf-8")
        os.chmod(temporary.name, mode)
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)
