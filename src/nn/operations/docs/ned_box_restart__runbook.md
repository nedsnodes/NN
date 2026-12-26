Parent: [operations\_\_AA](../operations__AA.md) · Exports To: src/nn/operations/docs/ned\_box\_restart\_\_runbook.md · Owner: operations\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:00Z · #last\_fast\_review: 2026-12-26T06:41Z · #last\_full\_review: 2026-12-26T06:41Z

Related: [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [setup\_\_AA](../setup/setup__AA.md)

---

# How to restart ned-box: the steps

When to read this: before any planned restart of ned-box, and after one that nobody planned (then go straight to After an Unplanned Restart).

Who does it: operations\_manager, except the steps given to nn-leader, which runs on the Mac and so keeps running. Any other agent that wants a restart messages operations\_manager.

Done when: ned-box runs the newest installed kernel, its services are up, and every agent that had work in hand is running again.

## Who Decides

operations\_manager decides, once nn-leader agrees on the time. The user's approval isn't needed: a restart isn't on the list of things that need it in [user\_tasks\_\_runbook](../../user_experience/docs/user_tasks__runbook.md), section 5. There is one exception: if the user has work of their own open on ned-box (Before the Restart, step 2), wait until they have closed it or have said yes through nn-leader.

Never restart while a session holds unsaved work, unless it is the user's own and they have said that the restart may end it. The user turned off automatic restarts on 2026-08-20, after one ended an agent session that had written no handoff. Updates still install by themselves, and nothing announces that one is waiting for a restart. The file `/var/run/reboot-required` exists when one is. That alone is no reason to hurry: pick a quiet time.

## Before the Restart

Run the commands on ned-box. First run `export XDG_RUNTIME_DIR=/run/user/$(id -u)` in the same shell call as any `systemctl --user` command, because an agent's shell doesn't have it set and the command fails without it.

1. Check that the machine can start again, because nobody sits at it. If a check fails, fix that first.
   - `sudo dpkg --audit` prints nothing, and `pgrep -x 'apt|apt-get|dpkg'` finds nothing: no update is half done.
   - `readlink /boot/vmlinuz /boot/initrd.img` names the same version twice, and `ls -L /boot/vmlinuz /boot/initrd.img` finds both files.
   - `sudo findmnt --verify` reports 0 parse errors and 0 errors. Warnings are fine.
2. Look for work that isn't a named agent's.
   - The user's own sessions in the Claude desktop app or codex: pgrep -af 'remote/ccd-cli\|bin/codex'. Leave out lines with codex exec or codex-code-mode-host: those are NN's jobs, which step 8 covers. For each process ID, readlink /proc/PID/cwd gives its folder, and ps -o lstart= -p PID its start. The user's shells over ssh: pgrep -af 'sshd-session: .\*@pts' names each one's terminals, and ps -t pts/N shows what runs in one. A tmux attach only shows an agent's session, so it can end. If you find any other work of the user's, ask nn-leader to ask the user to close it, or to say that the restart may end it. If the user hasn't answered by the time you agree on in step 3, agree on a later one.
   - Docker containers: `docker ps --format '{{.Names}}' | xargs -r docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}'`. One marked no or on-failure may stay down after a restart. Write down its name, to start it again afterwards.
3. Agree on a time with nn-leader. Tell it that the restart ends every session on ned-box and that the Mac loses its mount of ned-box for some minutes. Avoid the first 10 minutes of an hour, when the backup and several hourly jobs start. Ask it to do After the Restart, step 1, when you message it that you are restarting ned-box now, and not before.
4. Message every named agent that is running (`tmux ls` lists them; ignore fleet-anchor, and names that end in -park, which close an agent's session and then end by themselves). Ask each one to push its work, copy anything it needs out of /tmp (a restart empties it while findmnt /tmp shows tmpfs), update its handoff doc, answer whether it has work to go on with afterwards, and then park. Write down who says yes. A session closes about 10 minutes after its agent parks. If an agent hasn't answered after 15 minutes, look at its screen with tmux capture-pane -p -t '=AGENT-NAME:'. If the screen changes within 2 minutes, it is busy: wait, for up to an hour from your message, then call the restart off (below). If the screen doesn't change, it is stuck: ask agent\_systems\_manager to close it safely, and add it to those with work to go on with. Don't restart while it is open. If a parked agent is open again later, a message or a timer woke it: ask it to park again.
5. Save the one-time timers, which a restart deletes: ls /run/user/$(id -u)/systemd/transient/ \| grep timer lists them. Start with an empty file, \~/.local/state/nn-agents/operations\_manager/one\_time\_timers.txt (make the folder if it's missing), so that no timers from an earlier attempt come back. For each NAME.timer, append the output of systemctl --user cat NAME.timer NAME.service to it.
6. Save what has already failed, to compare with later: systemctl --failed and systemctl --user --failed. Step 9 says where.
7. When tmux ls shows only your own session and fleet-anchor, stop new work from starting: systemctl --user stop nn-named-agent-resume-daemon 'nn-\*.timer', then systemctl --user stop with the name of each one-time timer you saved. From now on, a message to a parked agent is refused.
8. Check that nothing is still running. If something is, wait for it. Never kill it. If it hasn't ended after an hour, call the restart off (below) and agree on a new time.
   - `systemctl --user list-units 'nn-*.service' --state=running,activating` lists nothing.
   - `ps -u nn-merge-gate -o pid,lstart,args` lists no review or merge.
   - `pgrep -af 'pytest|codex exec|claude -p'` lists no test run, review or other job. It may list old shells whose command line only mentions one.
   - tmux ls still shows only your own session and fleet-anchor, and the check in step 2 finds no new session of the user's.
9. Push your own work and copy anything you need out of /tmp. Then write in your handoff doc: that a restart is under way, who has work to go on with, which containers to start, and what had already failed. Leave the doc's Status: active and don't park, so that your next start resumes this session.

`To call the restart off after step 7, first run systemctl --user start nn-named-agent-resume-daemon $(systemctl --user list-unit-files 'nn-*.timer' --state=enabled --no-legend` \| cut -d' ' -f1). Whenever you call it off after step 4, message the agents that have work to go on with. Always tell nn-leader, and take the restart out of your handoff doc. If you had stopped the one-time timers, give them back as in After the Restart, step 4. If not, delete one\_time\_timers.txt.

## The Restart

1. Check again that pgrep -x 'apt\|apt-get\|dpkg' finds nothing, because updates install by themselves. If it finds something, wait until it ends, then do Before the Restart, step 1, again.
2. Tell nn-leader that you are restarting ned-box now.
3. Run sudo systemctl reboot. It ends your own session too. If the command fails, tell nn-leader at once that ned-box isn't restarting, so that it stops waiting. Then find out why, or call the restart off.

## After the Restart

1. nn-leader, on the Mac: start when operations\_manager messages you that it is restarting ned-box now. Wait 2 minutes from that message, then run ssh ned-box uptime -s every minute until it prints a time after operations\_manager's last message, which shows that ned-box has restarted (the time is in ned-box's time zone, Pacific). Then start operations\_manager with `ssh ned-box '~/.local/bin/uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start operations_manager nn-claude'`. If that command fails, message agent\_systems\_manager. If ned-box hasn't restarted within 10 minutes of operations\_manager's message, tell the user at once, and keep checking: only someone at the machine can switch it off and on, or press Esc as it starts and choose the previous kernel under Advanced options.
2. operations\_manager does the rest. Check the machine, with XDG\_RUNTIME\_DIR set as in Before the Restart. If a check fails, find out why and fix it; if only the user can, tell nn-leader at once.
   - `uname -r` prints the version that `readlink /boot/vmlinuz` names, and `/var/run/reboot-required` is gone.
   - `systemctl is-active ssh smbd docker cron fleet-tmux` prints active five times. fleet-tmux holds the tmux server that the agents run in, and smbd serves the Mac's mount.
   - `systemctl --user is-active nn-named-agent-resume-daemon` prints active, and systemctl --user list-timers 'nn-\*' lists every timer that systemctl --user list-unit-files 'nn-\*.timer' --state=enabled names.
   - `systemctl --failed` and `systemctl --user --failed` show nothing new.
3. Start each container that you wrote down: `docker start NAME`.
4. Give each agent that had one-time timers its part of one\_time\_timers.txt (the timer's name or its command shows whose it is), so that it can set again those that still matter. Put that part in the message itself. Delete the file when every agent has confirmed that it has its part.
5. Message each agent that has work to go on with. The message starts it.
6. Find agents that the restart cut off: each has a file `~/.local/state/nn-agents/AGENT-NAME-session.json`, which parking deletes, but no tmux session. After a planned restart there are none. Start each one with `uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start AGENT-NAME GITHUB-ACCOUNT`, which resumes its session. Its account is in `~/.config/nn-agents/nn-agents.json`.
7. Check that the agents can be reached: `uv run --project ~/NN python -m nn.agent_systems.named_agents.check_named_agents_remote_control` exits 0.
8. Tell nn-leader that ned-box is back, what didn't come back, and to check that the Mac's mount of ned-box works.

## After an Unplanned Restart

Nothing was written down beforehand, so whoever notices the restart messages operations\_manager. If the message is refused, or brings no answer within 10 minutes, tell nn-leader, which runs the start command in After the Restart, step 1. operations\_manager does this:

1. Do After the Restart, step 2. Look into every failed unit, because there is no earlier list to compare with, and run sudo dpkg --audit, because the restart may have cut an update short.
2. Run docker ps -a. NN runs no containers of its own, so they are all the user's: if one stopped at the time of the restart, ask nn-leader before you start it.
3. Do After the Restart, step 6, and leave out your own session file. Then message every agent that tmux ls lists, because nn-named-agent-resume-daemon may have started some before you: say that ned-box restarted, that /tmp may have been emptied, and that its one-time timers are gone, and ask it to go on with its work. A parked agent may have lost one-time timers too: journalctl --user -b -1 -o cat \| grep 'Started .\*\\.timer' shows those that were set since the start before. Leave out those with a file in \~/.config/systemd/user, which survive a restart, and message the owner of each other one that hadn't run yet.
4. Do After the Restart, steps 7 and 8. Find out why ned-box restarted, starting with the end of journalctl -b -1, and tell nn-leader.

## Gotchas

An agent that is already parking stays open if a message reaches it: the message cancels the park. If tmux ls shows an agent with no AGENT-NAME-quiet-park session beside it, ask it to run its park command again.

Timers that missed a run start their jobs as soon as ned-box starts, before the network is up. A job that needs the network can then fail with Could not resolve host, and it shows as a new failed unit in After the Restart, step 2. Check that its next run succeeds.

Stopping nn-named-agent-resume-daemon in Before the Restart, step 7, leaves it marked failed (status 143). That is harmless.
