import atexit
import gc

__all__ = ["log_output_state", "log_unusual_event"]

# Python then skips most of its last memory clean-up, which takes a short program much of its CPU time. Registered first, it runs last.
atexit.register(gc.freeze)


def _do_nothing(*_arguments: object, **_values: object) -> bool:
    """Stands in for the functions of a log that can't be loaded: nothing was written."""
    return False


log_unusual_event = log_output_state = _do_nothing

try:  # every program that imports nn loads this file first, so its log starts here, and nothing here may stop a program
    from nn.common.program_run_log__common import log_output_state, log_this_run, log_unusual_event

    log_this_run()
except Exception:  # noqa: BLE001, S110
    pass
