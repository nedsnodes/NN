#!/bin/sh
# Tell maintenance_manager that a systemd job on ned-box failed, at most once a day for each job.
# Usage: job_failure_alert.sh JOB    (nn-job-failure-alert@.service runs it)
#
# Every failure is first written to job-failures.log, so one that can't be sent still shows there; maintenance_manager
# reads that log once a week. A message that failed is tried again at the job's next failure.
# Exit 0 if maintenance_manager was told, now or earlier today, else the exit code of the send.
job=${1:?usage: job_failure_alert.sh JOB}
folder=$HOME/.local/state/nn-agents/maintenance_manager
log=$folder/job-failures.log
today=$(date +%F)
mkdir -p "$folder" || exit
echo "$today $(date +%T) $job failed" >> "$log"
cut -d ' ' -f 1,3- "$log" | grep -qxF "$today $job told" && exit 0
uv run --project "$HOME/NN" python -m nn.agent_systems.named_agents.send_named_agent_message \
    --from job-failure-alert --to maintenance_manager \
    "$job failed on ned-box. Why: journalctl --user -u $job -n 50. If the job isn't yours, tell its owner. You won't be told again today if it keeps failing; $log lists every failure."
code=$?
[ $code = 0 ] && result=told || result="not told: the send's exit code was $code"
echo "$today $(date +%T) $job $result" >> "$log"
exit $code
