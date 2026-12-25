import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.github_workflow_push_audit.github_workflow_push_audit import run_github_workflow_push_audit_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("github_workflow_push_audit", error)

sys.exit(run_github_workflow_push_audit_cli())
