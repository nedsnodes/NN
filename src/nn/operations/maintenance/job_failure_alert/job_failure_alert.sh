#!/bin/sh
# Tell maintenance_manager that a systemd job on ned-box failed. nn-job-failure-alert@.service runs it.
# Shell, not Python run by uv, so that a failure is still logged when uv or the Python code is what's broken.
usage="usage: sh job_failure_alert.sh [--dry-run] JOB"
help="$usage

Log that a systemd job on ned-box failed, then message maintenance_manager, at most once a day for each job.
Exit 0 if maintenance_manager was told, now or earlier today, 1 if the message was refused, 2 if it could not tell.

Every failure is first written to ~/.local/state/nn-agents/maintenance_manager/job-failures.log, so one that can't be
sent still shows there. A message that failed is tried again at the job's next failure.
--dry-run writes and sends nothing."

dry_run=false
changed=true
case $1 in
    -h | --help) echo "$help"; exit 0 ;;
    --dry-run) dry_run=true; shift ;;
esac
case $1 in
    "" | -*) set -- ;;
esac
[ $# = 1 ] || { echo "job_failure_alert: give one job's name. $usage" >&2; exit 2; }
job=$1
folder=$HOME/.local/state/nn-agents/maintenance_manager
log=$folder/job-failures.log
today=$(date +%F)

finish() { # OUTPUT_STATE EXIT_CODE [LIST_NAME TEXT]
    echo "{\"output_state\": \"$1\", \"dry_run\": $dry_run, \"changed\": $changed${3:+, \"$3\": [\"$4\"]}}"
    [ "$3" = reasons ] && echo "job_failure_alert: $4" >&2
    exit "$2"
}
was_told_today() { cut -d ' ' -f 1,3- "$log" 2>/dev/null | grep -qxF "$today $job told"; }
add_log_line() { echo "$today $(date +%T) $job $1" >> "$log"; }

if $dry_run; then
    was_told_today && finish already_told 0 planned_actions "log the failure"
    finish told 0 planned_actions "log the failure, then message maintenance_manager"
fi
mkdir -p "$folder" && add_log_line failed || changed=false finish error 2 reasons "could not write to $log, so nothing was sent"
was_told_today && finish already_told 0
uv run --frozen --project "$HOME/NN" python -m nn.agent_systems.named_agents.send_named_agent_message \
    --from job-failure-alert --to maintenance_manager \
    "$job failed on ned-box. Why: journalctl --user -u $job -n 50. If the job isn't yours, tell its owner. You won't be told again today if it keeps failing; $log lists every failure." >&2
code=$?
if [ $code = 0 ]; then
    add_log_line told
    finish told 0
fi
add_log_line "not told: the send's exit code was $code"
reason="maintenance_manager may not have been told that $job failed: send_named_agent_message exited $code. $log has the failure, and the job's next failure tries again."
[ $code = 1 ] || code=2
finish not_told $code reasons "$reason"
