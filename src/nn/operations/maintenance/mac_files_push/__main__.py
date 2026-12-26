import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.mac_files_push.mac_files_push import run_mac_files_push_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("mac_files_push", error)

sys.exit(run_mac_files_push_cli())
