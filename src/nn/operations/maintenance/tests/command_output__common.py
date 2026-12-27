"""Reads what a maintenance command printed, and checks what section 1 of maintenance__contract promises of stdout and stderr."""

import json
from typing import Any


def read_command_output(command: str, code: int, out: str, err: str) -> dict[str, Any]:
    """Return the JSON on stdout. command is the command's name, code its exit code, and out and err what it printed."""
    output: dict[str, Any] = json.loads(out)
    lines = err.splitlines()
    assert "Traceback" not in err
    if code == 0:
        assert err == ""
        return output
    assert lines and all(line.startswith(command) for line in lines)
    if code == 1:
        (line,) = lines
        for part in (output["output_state"], *output.get("reasons", [])):
            assert " ".join(part.split()) in " ".join(line.split())
    return output
