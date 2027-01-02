"""Read the syntax of a repo's TypeScript and JavaScript files with the TypeScript package of the caller's choice, through Node."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from nn.common.command_run__common import run_command

NODE_SCRIPT = Path(__file__).with_suffix(".mjs")
NODE_TIMEOUT_S = 300


def read_typescript_syntax(repo: Path, paths: list[str], typescript: Path) -> dict[str, Any]:
    """By path: the functions and lists of statements in the file, in the form that typescript_syntax_read.mjs describes."""
    if not (typescript / "package.json").is_file():
        raise FileNotFoundError(f"there is no TypeScript package in {typescript}. Correct typescript in projects.json")
    absolute = {str(repo.absolute() / path): path for path in paths}
    command = ["node", str(NODE_SCRIPT), str(typescript.absolute())]
    printed = run_command(command, subprocess.run, timeout=NODE_TIMEOUT_S, error=RuntimeError, input=json.dumps(list(absolute))).stdout
    return {absolute[path]: syntax for path, syntax in json.loads(printed).items()}


if __name__ == "__main__":
    print("repeated_code_find: Run the package instead: uv run python -m nn.operations.maintenance.repeated_code_find", file=sys.stderr)
    sys.exit(2)
