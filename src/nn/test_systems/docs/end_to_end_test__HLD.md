Parent: [test\_systems\_\_AA](../test_systems__AA.md) · Exports To: src/nn/test\_systems/docs/end\_to\_end\_test\_\_HLD.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T16:26Z · #last\_fast\_review: 2026-12-26T11:49Z · #last\_full\_review: 2026-12-26T06:49Z

Related: test\_systems\_\_contract (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md)

---

How NN tests a whole tool against the real programs, and why it is built that way: the design

An `end_to_end_test` runs an NN tool against the real things it drives: tmux, a real Claude Code session, the nn-gdocs command and real Google Docs. It catches what a fake can't, such as a changed Claude Code start-up screen, a tmux quirk or a time limit that is too short.

There is one suite so far, for the life of a named agent: named\_agent\_lifecycle\_end\_to\_end\_test. This page says why it works as it does. What it promises exactly, with its commands, inputs, steps, time limits and results, is in test\_systems\_\_contract (Drive only), sections 1, 2 and 4. What starts it is in [test\_systems\_\_AA](../test_systems__AA.md), section 6.

## 1. Plain Code Runs the Test

A plain Python program, called the driver below, runs every step, checks the result and writes the report. No model does any of that, so a run costs little, always follows the same steps, and doesn't depend on an agent remembering to do it.

A model runs only as part of what is being tested. In this suite that is mainly a trial agent, nn-lifecycle-trial: it is set up like any named agent, but exists only for the test. NN's tool for sending messages also uses a small model, for one step. Once a run that hasn't passed is over, maintenance\_manager reads the report and decides what to do, because that needs judgment.

## 2. What the Lifecycle Suite Does

The suite takes the trial agent through everything that happens to a named agent, in this order: start; crash and resume; park, while a scratchpad entry for it arrives, which must start it again; park; wake up for a message; hand off; park.

- The driver plays nn-leader's part. Before each park or hand-off, it posts an entry on a test scratchpad, and writes the agent's status and that entry's header in the agent's handoff doc. The header marks what the agent has already handled: only entries after it count as new. The driver then types the named\_agent\_park command, with --hand-off for a hand-off, into the agent's tmux session. So the agent only has to run the command it is given. That command, called the parking tool below, starts a small program in a tmux session of its own, the park helper, which ends the agent's session.
- In the first park, the driver posts a second entry, the late entry, as soon as the park helper is running. The park helper finds it after it has ended the session, and starts the agent again. After a hand-off, the park helper always starts the agent again.
- The driver judges a step only by what it can observe: tmux sessions and their processes, the session's transcript, and the park helper's log. After the crash, the agent must come back in the same session, with the same session ID. After the late entry, the message and the hand-off, it must come back in a new one.
- A start counts once the session has finished a model turn, whatever the agent said in it. A small model sometimes skips part of its instructions, and that says nothing about NN's code.
- The wake-up uses the same two programs as real agents do: send\_named\_agent\_message, and a named\_agent\_resume\_daemon of the test's own.
- The time limits come from the tools' own limits plus some slack, not from one measured run. The driver records how long each step took, so a slowdown shows before a limit is reached.

Not tested: an ordinary park first waits until the session has been quiet for 10 minutes. The suite turns that wait off, because its three ordinary parks would then wait 30 minutes, which is the limit for a whole run.

## 3. What Happens After a Run

Each run, except a dry run and one that reports busy (section 4), adds one line to \~/.local/state/nn-tests/named\_agent\_lifecycle.jsonl on ned-box, with its result: pass, fail, no\_answer or error.

- fail means that a step didn't do what it should, or was still waiting at its time limit or at the 30-minute limit of the run, and the driver saw no sign that something outside NN was the cause. Usually NN's code is wrong. If Google Docs answers that the test scratchpad is missing, or refuses a change to it or to the trial agent's handoff doc, that also gives fail.
- no\_answer means that something outside NN was unavailable, such as Claude because of a usage limit, Google Docs or the network. It is reported too, but it never counts as a fault in NN's code.
- error means that the driver's checks before the first step found something wrong, such as the test config, a tmux session left by an earlier run, the trial agent's instructions, no handoff doc for the trial agent or more than one, or a start that would write \~/.claude.json (section 4). It also means that the driver itself hit an error it didn't expect.

After a pass, nobody is told. After any other result, the driver sends one message to maintenance\_manager, with the step, the reason and where to find the report, a file in \~/.local/state/nn-tests/alerts/. The driver does this after an error of its own too, but not if it is killed. When the timer started the run, a second message covers that: systemd tells maintenance\_manager, at most once a day, about any run that didn't pass or was killed. If neither message can be sent, the report and systemd's log of failed jobs are still on ned-box, and maintenance\_manager looks through that log once a week. After a run by hand, whoever started it sees the result. maintenance\_manager passes each failure to the agent who can fix it. If only the user can act, maintenance\_manager tells nn-leader, who adds it to user\_tasks\_\_list (Drive only). The driver never alerts the user.

A suite that silently stopped running would look like one that always passes. No program notices that: maintenance\_manager looks at the last run of every timer once a week.

## 4. How a Test Stays Away From Real Agents

A test must never wake a real agent, change a real agent's state or alert the user. The one exception is the message to maintenance\_manager about a run that didn't pass, which may wake it.

1. A config of its own. The suite gives its own config, \~/.config/nn-agents/nn-agents\_\_test.json, to the tools that park the trial agent, send it a message and wake it. Real agents use nn-agents.json. The test config names a test scratchpad and lists only the trial agent. So the alert of a failed park reaches no real agent: it only goes into the alert log. It also sets park\_quiet\_wait\_s to 0, so that a park begins at once. The real daemon can also start an agent for a scratchpad entry that arrives after it has parked. The suite doesn't test that: its late entry arrives during the park, and the park helper handles it.
2. A name that ends in -trial. The driver refuses any other name, so it can't be pointed at a real agent: named\_agent\_create gives a real agent only a name such as SYSTEM\_manager, SYSTEM\_expert or SYSTEM\_tester. Trial agents aren't in [agents\_roster](../../agent_systems/named_agents/agents_roster.md). The trial agent's docs are in the NN folder in Google Drive, like those of real agents, and only the agent's name in their titles tells them apart.
3. Its own instructions. The driver refuses to run if the trial agent's instructions file names the scratchpad that real agents use. Each new session's start then replaces that file with the current text of the instructions doc, which the driver doesn't check. So if someone puts that scratchpad in the doc, one run uses it before the next run refuses.
4. ned-box only. A second session with the same name is refused only on the same machine, so a trial agent must live on one machine. This also avoids the notification that a failed park shows on a Mac.
5. One run at a time. The driver holds a lock file, so a run by hand and a run by the timer can't overlap: the second one reports busy and does nothing.
6. An end to every run. A run that is still waiting for something after 30 minutes stops there, with the result fail. However a run ends once its first step has begun, the driver then ends the tmux sessions of the trial agent, its park helper and the test's resume daemon, so that nothing keeps running or spending. If the driver itself is killed, the next run finds the leftover session, stops with error, and names the command that ends it.
7. Its own checkout, \~/NN-test. The driver moves it to the commit to test, which is the newest on main unless --sha names another, and the NN tools that start, park and wake the trial agent run from there. It never touches \~/NN, because real agents run their tools from there. The trial agent's own worktree doesn't move with it: each new session's start moves that to the newest main, unless it has uncommitted or untracked files, or a commit that hasn't reached main, directly or in a merged pull request. The driver doesn't check for that. So with --sha, only those tools come from the commit named. The agent's skills, project settings and most of its hooks come from its worktree, two hooks (agent\_tool\_call\_check and browser\_use\_runbook\_hook) from \~/NN, the driver's own code from the checkout it was started from, which is \~/NN for the timer, and nn-gdocs from its installed copy.

One shared file needs care: \~/.claude.json, which Claude Code and every agent's start may write. A start writes it only if the agent isn't in it yet. So the driver first asks named\_agent\_start whether it would write the file, and stops with error if it would. Someone then has to start the trial agent once by hand.

Two more things are still shared: the limit on how much the claude account may write to Google Docs, and the user's list of Remote Control sessions, where trial sessions show up.

## 5. Time and Cost

A run takes about 6 minutes and costs about $0.035. A timer starts a run when main has a change to the tools that start, park and wake agents, or to the suite's own code. So how often it runs depends on how often those change: 13 to 17 times a day from 2026-12-22 to 12-25, which cost about $0.50 a day at list prices, and once a week if nothing changes.

The trial agent runs on Claude Haiku, a small and cheap model. That is enough, because the suite tests NN's tools and Claude Code's start-up, not the model's judgment. The model is set in .claude/settings.local.json in the trial agent's worktree, because every start reads that file, including the ones by the park helper and the resume daemon. An option on the first start would miss those.
