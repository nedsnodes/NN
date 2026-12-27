Parent: [operations\_\_AA](../operations__AA.md) · Exports To: src/nn/operations/docs/ned\_box\_restart\_\_runbook.md · Owner: operations\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T01:26Z · #last\_fast\_review: 2026-12-26T23:35Z · #last\_full\_review: 2026-12-26T06:41Z

Related: [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [setup\_\_AA](../setup/setup__AA.md)

---

# How to restart ned-box: the steps

When to read this: before any planned restart of ned-box, and after one that nobody planned (then go straight to After an Unplanned Restart).

Who does it: operations\_manager, except the steps given to nn-leader, which runs on the Mac and so keeps running. Any other agent that wants a restart messages operations\_manager.

Done when: ned-box runs the newest installed kernel, its services are up, and every agent that had work in hand is running again.

`#kiss`: these steps don't restore Docker containers or one-time timers, because no restart is known to have lost one that mattered.

## Who Decides

operations\_manager decides, once nn-leader agrees on the time. The user's approval isn't needed: a restart isn't on the list of things that need it in [user\_tasks\_list\_updating\_\_runbook](../../user_experience/docs/user_tasks_list_updating__runbook.md), section 5. There is one exception: if the user has work of their own open on ned-box (Before the Restart, step 1), wait until they have closed it or have said yes through nn-leader.

Never restart while a session holds unsaved work, unless it is the user's own and they have said that the restart may end it. Automatic restarts are off. Updates still install by themselves, and nothing announces that one is waiting for a restart. The file `/var/run/reboot-required` exists when one is. That alone is no reason to hurry: pick a quiet time.

## Before the Restart

Run the commands on ned-box. First run `export XDG_RUNTIME_DIR=/run/user/$(id -u)` in the same shell call as any `systemctl --user` command, because the command fails without it. A SessionStart hook sets it for named agents, but other shells may not have it.

1. Look for work that isn't a named agent's.
   - The user's own sessions in the Claude desktop app or codex: `pgrep -af 'remote/ccd-cli|bin/codex'`. Leave out lines with `codex exec` or `codex-code-mode-host`: those are NN's jobs, which step 6 covers. For each process ID, `readlink /proc/PID/cwd` gives its folder, and `ps -o lstart= -p PID` its start. The user's shells over ssh: `pgrep -af 'sshd-session: .*@pts'` names each one's terminals, and `ps -t pts/N` shows what runs in one. A tmux attach only shows an agent's session, so it can end. If you find a desktop or codex session of the user's, even an idle one, or a shell in which something else runs, ask nn-leader to ask the user to close it, or to say that the restart may end it. If the user hasn't answered by the time you agree on in step 2, agree on a later one.
2. Agree with nn-leader on a time for the reboot itself, and allow for steps 3 and 6, which can take an hour each, or two for step 6 if a snapshot is running. Tell it that the restart ends every session on ned-box and that the Mac loses its mount of ned-box for some minutes. Avoid the first 10 minutes of an hour, when the backup and several hourly jobs start. Ask it to do After the Restart, step 1, when you message it that you are restarting ned-box now, and not before.
3. Message every named agent that is running (`tmux ls` lists them; ignore fleet-anchor, and names that end in -park, which close an agent's session and then end by themselves). Ask each one to push its work, note any one-time timers it has set (a restart deletes them) where its next session will read it, answer whether it has work to go on with afterwards (a deleted timer that it still needs counts), and then park. Write down which agents have work to go on with. A session closes about 10 minutes after its agent parks. If an agent hasn't answered after 15 minutes, look at its screen with `tmux capture-pane -p -t '=AGENT-NAME:'`. If it is busy, wait. If it parked but is still open after 10 minutes, see Gotchas. If it is stuck, ask agent\_systems\_manager to close it safely. Don't restart while it is open. If a parked agent is open again later, a message or a timer woke it: ask it to park again.
4. Save what has already failed, to compare with later: `systemctl --failed` and `systemctl --user --failed`. Step 7 says where.
5. When `tmux ls` shows only your own session and fleet-anchor, stop new work from starting: `systemctl --user stop nn-named-agent-resume-daemon nn-doc-change-watcher 'nn-*.timer'`. From now on, a message to a parked agent is refused.
6. Check that nothing is still running. If something is, wait for it. Never kill it. If it hasn't ended after an hour (two hours for a snapshot), call the restart off (below).
   - `systemctl --user list-units 'nn-*.service' --state=running,activating` lists nothing.
   - ps -u nn-merge-gate -o pid,lstart,args lists no review or merge, and pgrep -af '^timeshift' lists no snapshot. The daily snapshot can start right after an hourly one, and the two together can take over 90 minutes.
   - `pgrep -af 'pytest|codex exec|claude -p'` lists no test run, review or other job. It may list old shells whose command line only mentions one.
   - `tmux ls` still shows only your own session and fleet-anchor, and the check in step 1 finds no new session of the user's.
7. Push your own work. Then write in \~/.local/state/nn-agents/operations\_manager/restart\_under\_way.md that a restart is under way, who has work to go on with, and what had already failed. Copy operations-manager-start-after-restart.service from the same folder to \~/.config/systemd/user/ and enable it: it starts you after the boot, in case nn-leader doesn't. Don't park, so that your next start resumes this session.

To call the restart off, undo only the steps you have done. First undo step 5: `systemctl --user start nn-named-agent-resume-daemon nn-doc-change-watcher $(systemctl --user list-unit-files 'nn-*.timer' --state=enabled --no-legend | cut -d' ' -f1)`. Then tell nn-leader and the agents that have work to go on with, delete restart\_under\_way.md, and disable and delete the copied service.

## The Restart

1. Check again that `pgrep -x 'apt|apt-get|dpkg'` finds nothing, because updates install by themselves. If it finds something, wait until it ends.
2. Tell nn-leader that you are restarting ned-box now.
3. Run `sudo systemctl reboot`. It ends your own session too. If the command fails, tell nn-leader at once that ned-box isn't restarting, so that it stops waiting. Then find out why, or call the restart off.

## After the Restart

1. nn-leader, on the Mac: start when operations\_manager messages you that it is restarting ned-box now. Wait 2 minutes from that message, then run `ssh ned-box uptime -s` every minute until it prints a time after operations\_manager's last message, which shows that ned-box has restarted (the time is in ned-box's time zone, Pacific). Then start operations\_manager with `ssh ned-box '~/.local/bin/uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start operations_manager nn-claude'`. If it prints already\_running, operations\_manager has started by itself, which is fine. If it prints error, message agent\_systems\_manager. If ned-box hasn't restarted within 10 minutes of operations\_manager's message, tell the user at once, and keep checking: only someone at the machine can switch it off and on, or press Esc as it starts and choose the previous kernel under Advanced options.
2. operations\_manager does the rest. Check the machine, with XDG\_RUNTIME\_DIR set as in Before the Restart. If a check fails, find out why and fix it; if only the user can, tell nn-leader at once.
   - `uname -r` prints the version that `readlink /boot/vmlinuz` names, and `/var/run/reboot-required` is gone.
   - `systemctl is-active ssh smbd docker cron fleet-tmux` prints active five times. fleet-tmux holds the tmux server that the agents run in, and smbd serves the Mac's mount.
   - `systemctl --user is-active nn-named-agent-resume-daemon nn-doc-change-watcher` prints active twice, and `systemctl --user list-timers 'nn-*'` lists every timer that `systemctl --user list-unit-files 'nn-*.timer' --state=enabled` names.
   - systemctl --failed and systemctl --user --failed show nothing new.
   - findmnt /mnt/backup prints the backup disk (ned-box starts without it if it is missing), and findmnt /tmp prints nothing, because /tmp is kept on the main disk (tmp.mount is masked).
3. Message each agent that has work to go on with. The message starts it.
4. Find agents that the restart cut off: each has a file `~/.local/state/nn-agents/`AGENT-NAME-session.json without "parked": true in it, but no tmux session. (Parking deletes the file, or marks it "parked": true for a coder or test\_coder; leave those closed.) After a planned restart there are none. Start each one with `uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start AGENT-NAME GITHUB-ACCOUNT`, which resumes its session. Its account is in `~/.config/nn-agents/nn-agents.json`.
5. Check that the agents can be reached: `uv run --project ~/NN python -m nn.agent_systems.named_agents.check_named_agents_remote_control` exits 0.
6. Tell nn-leader that ned-box is back, what didn't come back, and to check that the Mac's mount of ned-box works. Then delete restart\_under\_way.md, and disable and delete the copied service.

## After an Unplanned Restart

Nothing was written down beforehand, so whoever notices the restart messages operations\_manager. If the message is refused, or brings no answer within 10 minutes, tell nn-leader, which runs the start command in After the Restart, step 1. If ned-box hasn't answered ssh for 10 minutes, nn-leader tells the user at once. operations\_manager does this:

1. If restart\_under\_way.md exists (Before the Restart, step 7), the restart came while you were preparing one: do After the Restart instead, from step 2, and then find out why ned-box restarted. Otherwise go on here.
2. Do After the Restart, step 2. Look into every failed unit, because there is no earlier list to compare with.
3. Do After the Restart, step 4, and leave out your own session file. Then message every agent that `tmux ls` lists, because nn-named-agent-resume-daemon may have started some before you: say that ned-box restarted and that its one-time timers are gone, and ask it to go on with its work.
4. Do After the Restart, steps 5 and 6. Find out why ned-box restarted, starting with the end of `journalctl -b -1`, and tell nn-leader.

## Gotchas

An agent that is already parking stays open if a message reaches it: the message cancels the park. If `tmux ls` shows an agent that you asked to park with neither AGENT-NAME-quiet-park nor AGENT-NAME-park beside it, ask it to run its park command again.

A timer with `Persistent=true` that missed a run starts its job as soon as ned-box starts, before the network is up. A job that needs the network can then fail with Could not resolve host, and it shows as a new failed unit in After the Restart, step 2. Check that its next run succeeds. A job whose service file has the ExecStartPre line of nn-disk-space-check.service first waits up to a minute until api.github.com resolves, and then runs either way, so it can still fail this way if the network takes longer. Timers without Persistent=true wait for their next scheduled time.

Stopping nn-named-agent-resume-daemon in Before the Restart, step 5, leaves it marked failed (status 143). That is harmless.
