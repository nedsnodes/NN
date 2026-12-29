import atexit
import gc

# Python then skips most of its last memory clean-up, which takes a short program much of its CPU time. Registered first, it runs last.
atexit.register(gc.freeze)

try:  # every program that imports nn loads this file first, so its log starts here, and nothing here may stop a program
    from nn.common.program_run_log__common import log_this_run

    log_this_run()
except Exception:  # noqa: BLE001, S110
    pass
