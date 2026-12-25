import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import run_instructions_export_drift_check_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("instructions_export_drift_check", error)

sys.exit(run_instructions_export_drift_check_cli())
