import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.leftover_processes_stop.leftover_processes_stop import run_leftover_processes_stop_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("leftover_processes_stop", error)

sys.exit(run_leftover_processes_stop_cli())
