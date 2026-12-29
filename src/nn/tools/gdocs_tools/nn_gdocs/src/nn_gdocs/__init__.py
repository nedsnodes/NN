"""nn-gdocs: Shared Google Docs CLI and MCP server for multi-agent collaboration."""

import atexit
import gc

__all__ = ["__version__", "log_unusual_event"]
__version__ = "0.1.0"

atexit.register(gc.freeze)  # this and the next lines as in nn/__init__.py


def log_unusual_event(*_arguments: object, **_values: object) -> bool:
    """Stands in for the real one if the log can't be loaded: nothing was written."""
    return False


try:
    from nn_gdocs.program_run_log__common import log_this_run, log_unusual_event

    log_this_run()
except Exception:  # noqa: BLE001, S110
    pass
