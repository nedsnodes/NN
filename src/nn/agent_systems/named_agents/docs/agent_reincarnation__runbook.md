Index: [project\_and\_agent\_state\_\_hld](../../../../../docs/project-and-agent-state__hld.md) (this doc exports to docs/agent-reincarnation\_\_runbook.md) · Owner: nn-leader · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [named\_agent\_lifecycle\_\_hld](../../../../../docs/named-agent-lifecycle__hld.md) · [NN Agents Roster](../../../../../docs/named-agents-roster.md) · [tools\_\_list](../../../../../docs/tools-list.md)

---

When to run this: a named agent hands off on its own, without asking the user. Do it at the end of a round of work once context passes about a third of the window, or before a compaction, or when the user asks. Never hand off mid-task, or while subagents or background tasks are running that would have to restart; finish or record them first (step 1). Experts, agents whose job is to know a body of docs or code, wait until about 90% of the window, and their new session rereads that body before answering anything. No hand-off is ever forced. Planned: a hook that tells the agent when context passes a third of the window, so it hands off at the next good stopping point (agent\_tasks\_\_list row context-handoff-hook). Reincarnating replaces the running session with a fresh one that resumes from the agent's checkpoint doc, so context stays small and nothing important lives only in one session.

Who does it: the named agent itself (any Claude named agent started with named\_agent\_start; its GitHub account is in NN Agents Roster). Owner: nn-leader.

Done when: the new session has posted its hello on the scratchpad, confirmed the launch log says "launcher exit 0", and started on item 1 of "First Actions on Waking" without being prompted.

## Steps

1\. Finish or record running work. Wait for background workers (subagents, reviews) to report, or record each in the checkpoint doc with what it was doing, because a worker's report reaches only the session that started it. Commit and push work in progress, because the successor starts on whatever is checked out.

2\. Save a checkpoint: rewrite your checkpoint doc (NN NAME\_\_checkpoint; named\_agent\_create created it with the agent, so never create a second one) with gdocs\_replace\_all, then read it back once, because a cut-off rewrite is the one loss nothing else can repair. Put "0. First Actions on Waking" at the top: item 1 is whatever the user is waiting on, or if nothing, the task to start first; each item names its PR, doc or person. Record only what no other record holds (Git, GitHub and the docs already hold what merged): the heading of the last scratchpad entry you handled, so the tail read has a start point; questions put to the user and still unanswered, so the user isn't asked twice; each standing monitor or loop with the exact command to re-arm it; the reincarnation count and date; and the path of this session's transcript, \~/.claude/projects/-Users-USER-NN-worktrees-NAME/$CLAUDE\_CODE\_SESSION\_ID.jsonl on the Mac or \~/.claude/projects/-home-USER-NN-worktrees-NAME/$CLAUDE\_CODE\_SESSION\_ID.jsonl on ned-box (expand the variables). Save long drafts or scripts to a durable path, not the session scratchpad, and point to them.

3\. Preflight the launcher: uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start NAME GITHUB-ACCOUNT --dry-run. Expect exit 1, already\_running (the inputs are fine and this session exists). On exit 2, stop and tell the user what it says, because the relaunch would fail. Also run python3 -m json.tool \~/.claude.json \> /dev/null (the dry run stops before checking that file); if it fails, stop and tell the user. Tested 2026-12-08 with a throwaway agent that reincarnated itself: the successor started and acted on its first action in about 30 seconds, and tmux's environment stayed clean.

4\. Post on the scratchpad with nn-gdocs entry-post, to every agent that may message you: "Reincarnating now; my watcher is down for about a minute; my new session will say hello."

5\. Tell the user in one line: you are reincarnating, please don't message this chat until the new session reports, and the recovery if it doesn't (step 7's log and command).

6\. As the last tool call of the session, with nothing else pending, run uv run --project \~/NN python -m nn.named\_agents.named\_agent\_park NAME GITHUB-ACCOUNT --hand-off. It first checks, in plain code, that your checkpoint doc says Status: active and names the last scratchpad entry handled, and that nothing is uncommitted or unpushed; exit 1 lists what to fix. Then it starts the helper tmux session NAME-park, which outlives this session, keeps tmux's clean environment and is the lock against two hand-offs at once. The helper waits 20 seconds, ends NAME, runs named\_agent\_start NAME GITHUB-ACCOUNT, and logs to \~/.local/state/nn-agents/NAME-park.log; if the restart fails it posts an alert to nn-leader on the scratchpad (and shows a notification on the Mac). Tested 2026-12-08 on ned-box with a throwaway agent: the successor started 25 seconds after the command and posted its report.

Then reply with one line and end the turn.

7\. If the new session never reports (for the user or nn-leader): tmux ls shows no NAME. Read \~/.local/state/nn-agents/NAME-park.log, fix what it says, then run uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start NAME GITHUB-ACCOUNT.

8\. In the new session (automatic, from its instructions' start-up steps): check identities; read the checkpoint doc; read the scratchpad from the last handled entry; read the launch log and confirm "launcher exit 0"; find any watcher left by the old session (pgrep -fl "\[n\]n-gdocs.\*watch.\*--to NAME") and stop it before arming a new one, so two don't run; start the watcher; post a hello; give the user a short status; then start item 1 of "First Actions on Waking" in the same turn. When the checkpoint doc misses a detail, search the previous transcript it names before asking the user.

## Gotchas

A worker started by the old session can't report to the new one; its output file stays on disk, but nobody is notified.

A plain nohup background command from the agent's shell restarts tmux with the old session's environment (session IDs, GH\_TOKEN) once the last session closes; always use the helper tmux session in step 6.

Unquoted =NAME fails in zsh (it's =command expansion); keep the quotes.

Killing the old tmux session also stops its watcher (seen 2026-12-08: the pgrep in step 8 found none); step 8's check stays for the case where it survives. Never pkill -f or pgrep -f an unbracketed pattern from a Bash tool call; use the \[n\]n-gdocs bracket form. The tool runs your command as bash -c "\<whole command\>", so an unbracketed pattern matches that shell itself: pgrep always finds it, and pkill kills it (Claude Code reports exit 144), so nothing after it in the command runs. This is how two parks silently failed on 2026-12-09. Don't stop your watcher before named\_agent\_park: killing the tmux session stops it.

Previous transcripts are large .jsonl files: search them with a bounded grep or jq piped to tail, never read one whole, or the new session's context fills on its first search.
