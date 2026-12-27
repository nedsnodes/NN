try:  # every program that imports nn loads this file first, so its log starts here, and nothing here may stop a program
    from nn.common.program_run_log__common import log_this_run

    log_this_run()
except Exception:  # noqa: BLE001, S110
    pass
