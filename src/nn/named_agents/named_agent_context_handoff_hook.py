"""Run the hook named_agent_context_handoff_hook from its old path, until no running session has the old hook command.

The hook runs by file path and may import nothing from nn, so this runs the file at its new path.
"""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).parents[1] / "agent_systems" / "named_agents" / "named_agent_context_handoff_hook.py"), run_name="__main__")
