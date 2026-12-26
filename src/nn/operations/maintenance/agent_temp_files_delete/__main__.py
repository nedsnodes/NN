import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import run_agent_temp_files_delete_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("agent_temp_files_delete", error)

sys.exit(run_agent_temp_files_delete_cli())
