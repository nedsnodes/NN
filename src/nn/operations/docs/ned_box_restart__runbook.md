Owner: operations_manager

Parent: [operations\_\_AA](../operations__AA.md)

Read to use: [setup\_\_AA](../setup/setup__AA.md)

Read to change: [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md)

---

# How to restart ned-box: the steps

When to read this: before any planned restart of ned-box, and after one that nobody planned (then go straight to After an Unplanned Restart).

Who does it: operations\_manager, except the steps given to nn-leader, which runs on the Mac and so keeps running. Any other agent that wants a restart messages operations\_manager.

Done when: ned-box runs the newest installed kernel that starts, its services are up, and every agent that had work in hand is running again.

`#kiss`: these steps don't restore Docker containers or one-time timers, because no restart is known to have lost one that mattered.

## Who Decides

operations\_manager decides, once nn-leader agrees on the time. The `user`'s approval isn't needed, with one exception: if the `user` has a session of their own open on ned-box, even an idle one (Before the Restart, step 1), wait until they have closed it or have said yes through nn-leader.

Never restart while a session holds unsaved work, unless it is the user's own and they have said that the restart may end it. Automatic restarts are off. Updates still install by themselves. If one has been waiting for a restart for more than 7 days, or the kernel can't be mended any more without one, maintenance\_jobs\_check tells nn-leader, who agrees on a time with operations\_manager. The file `/var/run/reboot-required` exists while an update waits for a restart. Even then, pick a quiet time.

## Before the Restart

First run `export XDG_RUNTIME_DIR=/run/user/$(id -u)` in the same shell call as any `systemctl --user` command, because the command fails without it. A SessionStart hook sets it for named agents, but other shells may not have it.

1. Look for work that isn't a named agent's.
   - The user's own sessions in the Claude desktop app or codex: `pgrep -af 'remote/ccd-cli|bin/codex'`. Leave out lines with `codex exec` or `codex-code-mode-host`: those are NN's jobs, which step 6 covers. For each process ID, `readlink /proc/PID/cwd` gives its folder, and `ps -o lstart= -p PID` its start. The user's shells over ssh: `pgrep -af 'sshd-session: .*@(pts|notty)'` names each one's terminals, and `ps -t pts/N` shows what runs in one. For @notty (no terminal), use `ps --ppid PID`. If an agent runs such a command, only wait for it, as in step 6; if in doubt, count it as the `user`'s. An ssh session that only shows an agent's session (tmux attach) doesn't count, so it can end. If you find a desktop, codex or ssh session of the `user`'s, even an idle one, ask nn-leader to ask the user to close it, or to say that the restart may end it. If the `user` has neither closed it nor said yes by the time you agree on in step 2, agree on a later one.
2. Agree with nn-leader on a time for the reboot itself, and allow 90 minutes for step 3 and an hour for step 6, or three if a snapshot is running. Tell it that the restart ends every session on ned-box and that the Mac loses its mount of ned-box for some minutes. Avoid the first 10 minutes of an hour, when several hourly jobs start, and the 3 hours after 04:00, 12:00 and 20:00 Pacific, when Timeshift may still be making a snapshot. Ask it to do After the Restart, step 1, when you message it that you are restarting ned-box now, and not before.
3. Write in \~/.local/state/nn-agents/operations\_manager/restart\_under\_way.md that a restart is under way. Then message every other named agent that is running (`tmux ls` lists them; ignore fleet-anchor, which keeps the tmux server running, and names that end in -park, which close an agent's session and then end by themselves). Ask each one to commit and push its work, note any one-time timers it has set (a restart deletes them) where its next session will read it, answer whether it has work to go on with afterwards (a deleted timer that it still needs counts), and then park. Write in restart\_under\_way.md whom you ask and, as each answers, whether it has work to go on with. If one closed without an answer, count it as having work. A session closes about 10 minutes after its agent parks, but one of a manager or test\_manager can stay open for up to 55 minutes while the trial long\_park\_wait runs. If an agent hasn't answered after 15 minutes, look at its screen with `tmux capture-pane -p -t '=AGENT-NAME:'`. If it is busy, wait, and if need be agree on a later time with nn-leader. If it parked but is still open after 10 minutes, see Gotchas. If it is stuck, ask agent\_systems\_manager to close it safely. Don't restart while it is open. If a parked agent is open again later, a message or a timer woke it: ask it all of this again.
4. Save in restart\_under\_way.md, to compare with later, what has already failed (`systemctl --failed` and `systemctl --user --failed`) and which timers run (`systemctl --user list-timers 'nn-*'`). Save the timers made with systemd-run too, because stopping one deletes it: `cp -rT /run/user/$(id -u)/systemd/transient ~/.local/state/nn-agents/operations_manager/transient_units`. The .service file of each holds its command, which shows whose it is: a reminder names its sender after --from.
5. When `tmux ls` shows only your own session, fleet-anchor and any session that the `user` said the restart may end, stop new work from starting: `systemctl --user stop nn-named-agent-wake-daemon nn-doc-change-watcher nn-pages-folder-update nn-moved-pages-update 'nn-*.timer'`. From now on, a message to a parked agent is refused.
6. Check that nothing is still running. If something is, wait for it. Never kill it. If something still runs an hour after your first check (three hours if it is a snapshot), call the restart off (below).
   - `systemctl --user list-units 'nn-*.service' --state=running,activating` lists nothing.
   - `ps -u nn-merge-gate -o pid,lstart,args` lists no review or merge, and `pgrep -x 'timeshift|btrbk'` lists no snapshot.
   - `pgrep -af 'pytest|codex exec|claude -p'` lists no test run, review or other job. Ignore a line whose program is a shell, such as bash -c: a job that runs has a line of its own.
   - `tmux ls` still shows only what step 5 allows, and the check in step 1 finds no session of the `user`'s that they haven't said may end.
7. Commit and push your own work. Copy operations-manager-start-after-restart.service from \~/.local/state/nn-agents/operations\_manager to \~/.config/systemd/user/ and enable it: it starts you after the boot, in case nn-leader doesn't. Don't park, so that your next start resumes this session.

To call the restart off, undo only the steps you have done. First undo step 5: `systemctl --user start nn-named-agent-wake-daemon nn-doc-change-watcher nn-pages-folder-update nn-moved-pages-update $(systemctl --user list-unit-files 'nn-*.timer' --state=enabled --no-legend | cut -d' ' -f1)`. Leave out a service that step 4's list shows as already failed: it stays stopped until someone has found out why. Tell the agents that set them which timers of step 4's list are still missing: they were made with systemd-run and are gone. Put each one's time and command, from transient\_units, in the message. Then tell nn-leader and the agents that have work to go on with, delete restart\_under\_way.md and transient\_units, and disable and delete the copied service.

## The Restart

1. Repeat the checks of Before the Restart, step 6. Updates install by themselves, so check also that `pgrep -x 'apt|apt-get|dpkg'` finds nothing and that `systemctl is-active apt-daily.service apt-daily-upgrade.service` prints neither active nor activating. If something runs, do as step 6 says.
2. Tell nn-leader that you are restarting ned-box now.
3. Run `sudo systemctl reboot`. It ends your own session too. If the command fails, tell nn-leader at once that ned-box isn't restarting, so that it stops waiting. Then find out why and start again at step 1 here, or call the restart off.

## After the Restart

1. nn-leader, on the Mac: start when operations\_manager messages you that it is restarting ned-box now. Wait 2 minutes from that message, then run `ssh -o ConnectTimeout=10 ned-box uptime -s` every minute until it prints a time later than that message (in Pacific time). Then start operations\_manager with `ssh ned-box '~/.local/bin/uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start operations_manager nn-claude'`. If it prints neither started nor already\_running, or operations\_manager hasn't written to you 10 minutes after that command, message agent\_systems\_manager. If it still prints the old time after 10 minutes, find out over ssh why. If ned-box doesn't answer by then, tell the `user` at once, and keep checking: only someone at the machine can switch it off and on, or press Esc as it starts and choose the previous kernel under Advanced options.
2. operations\_manager does the rest. Tell nn-leader that you are running. Then check the machine, with XDG\_RUNTIME\_DIR set as in Before the Restart. If a check fails, find out why and fix it; if only the `user` can, tell nn-leader at once. Go on with step 3 meanwhile, unless the fault keeps agents from working.
   - `uname -r` prints the version that `readlink /boot/vmlinuz` names, and `/var/run/reboot-required` is gone, or is newer than the restart. If the `user` had to choose the previous kernel, stay on it until you know why the new one doesn't start.
   - `systemctl is-active ssh smbd docker cron fleet-tmux` prints active five times. fleet-tmux holds the tmux server that the agents run in, and smbd serves the Mac's mount.
   - `systemctl --user is-active nn-named-agent-wake-daemon nn-doc-change-watcher nn-pages-folder-update nn-moved-pages-update` prints active four times, and `systemctl --user list-timers 'nn-*'` lists every timer that `systemctl --user list-unit-files 'nn-*.timer' --state=enabled` names.
   - `systemctl --failed` and `systemctl --user --failed` show nothing new.
   - `findmnt /mnt/backup` prints the backup disk (ned-box starts without it if it is missing), and `findmnt /tmp` prints nothing, because /tmp is kept on the main disk (tmp.mount is masked). `/usr/sbin/swapon --show` lists /swap/swapfile: ned-box starts without swap if its line in /etc/fstab fails.
3. Message each agent that has work to go on with. The message starts it. Check with `tmux ls` that each is open, and start one that isn't as in step 4.
4. Find agents that the restart cut off: each has a file `~/.local/state/nn-agents/AGENT-NAME/session_record.json` without "parked": true in it, but no tmux session. (Parking deletes the file, or marks it "parked": true for a coder or test\_coder; leave those closed.) After a planned restart there are none. Start each one with `uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start AGENT-NAME GITHUB-ACCOUNT`, which resumes its session. Its account is in `~/.config/nn-agents/nn-agents.json`.
5. Check that the agents can be reached: `uv run --project ~/NN python -m nn.agent_systems.named_agents.check_named_agents_remote_control` exits 0. If it doesn't, tell agent\_systems\_manager what it printed.
6. Tell nn-leader that ned-box is back, what didn't come back, and to check that the Mac's mount of ned-box works: on the Mac, `ls /Volumes/nedhome/NN` lists files. Then delete restart\_under\_way.md and transient\_units, and disable and delete the copied service.

## After an Unplanned Restart

Whoever notices the restart messages operations\_manager. If the message is refused, or brings no answer within 10 minutes, tell nn-leader, which starts operations\_manager and checks that it runs, as in After the Restart, step 1. If ned-box hasn't answered ssh for 10 minutes, nn-leader tells the user at once. operations\_manager does this:

1. If restart\_under\_way.md exists (Before the Restart, step 3), the restart came while you were preparing one: instead of steps 2 to 4 here, do After the Restart from step 2, and then find out why ned-box restarted, as in step 4. If the file has no list of failed units yet, look into every failed unit. After step 4 there, send the message of step 3 here to each agent that tmux ls lists or that you had asked to park, even if it is parked, unless its answer is in the file.
2. Do After the Restart, step 2. Look into every failed unit, because there is no earlier list to compare with.
3. Do After the Restart, step 4, and leave out your own session file. Then message every other agent that `tmux ls` lists, except those that are parking (with a -park session beside them), because nn-named-agent-wake-daemon may have started some before you: say that ned-box restarted and that its one-time timers are gone, and ask it to go on with its work.
4. Do After the Restart, steps 5 and 6, without the deletions. Find out why ned-box restarted, starting with the end of `journalctl -b -1`, and tell nn-leader, also if you can't find the cause.

## Gotchas

A message cancels a park that is under way: if `tmux ls` shows an agent that you asked to park with no session beside it whose name starts with AGENT-NAME and ends in -park, ask it to run its park command again. If there is one, but the agent is still open 30 minutes after it parked (70 minutes if the `user` wrote to it in the hour before, because the park then waits an hour on purpose, and also for a manager or test\_manager while trial\_percentages in \~/.config/nn-agents/nn-agents.json has long\_park\_wait), ask agent\_systems\_manager to close it safely.

A timer with Persistent=true that missed a run starts its job as soon as ned-box starts, before the network is up. The job can then fail with Could not resolve host and show as a new failed unit in After the Restart, step 2. Once the network is up, start it again with `systemctl --user start UNIT`. A job whose name starts with nn- first waits up to a minute until api.github.com resolves (src/nn/operations/maintenance/NN\_job.conf), and then runs either way.
