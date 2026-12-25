import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.failed_calls_digest.failed_calls_digest import run_failed_calls_digest_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("failed_calls_digest", error)

sys.exit(run_failed_calls_digest_cli())
