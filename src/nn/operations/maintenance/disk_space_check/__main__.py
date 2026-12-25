import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.disk_space_check.disk_space_check import run_disk_space_check_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("disk_space_check", error)

sys.exit(run_disk_space_check_cli())
