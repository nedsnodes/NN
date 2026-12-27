"""nn-gdocs: Shared Google Docs CLI and MCP server for multi-agent collaboration."""

__all__ = ["__version__"]
__version__ = "0.1.0"

try:  # as in nn/__init__.py
    from nn_gdocs.program_run_log__common import log_this_run

    log_this_run()
except Exception:  # noqa: BLE001, S110
    pass
