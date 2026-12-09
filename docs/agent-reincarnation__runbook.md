Index: [NN Project and Agent State\_\_hld](./project-and-agent-state__hld.md) (this doc exports to docs/agent-reincarnation\_\_runbook.md) · Owner: nn-leader · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Related: [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md) · [NN Agents Roster](./named-agents-roster.md) · [NN Tools List](./tools-list.md)

---

When to run this: a named agent's context passes half its window, it is about to be compacted, or Ned asks it to reincarnate. Reincarnating replaces the running session with a fresh one that resumes from the agent's state doc, so context stays small and nothing important lives only in one session.

Who does it: the named agent itself (any Claude named agent started with named\_agent\_start; its GitHub account is in NN Agents Roster). Owner: nn-leader.

Done when: the new session has posted its hello on the scratchpad, confirmed the launch log says "launcher exit 0", and started on item 1 of "First Actions on Waking" without being prompted.

## Steps

1\. Finish or record running work. Wait for background workers (subagents, reviews) to report, or record each in the state doc with what it was doing, because a worker's report reaches only the session that started it. Commit and push work in progress, because the successor starts on whatever is checked out.

2\. Rewrite the agent-state doc (NN Agent State — NAME) with gdocs\_replace\_all, then read it back once, because a cut-off rewrite is the one loss nothing else can repair. Put "0. First Actions on Waking" at the top: item 1 is whatever Ned is waiting on, or if nothing, the task to start first; each item names its PR, doc or person. Record only what no other record holds (Git, GitHub and the docs already hold what merged): the heading of the last scratchpad entry you handled, so the tail read has a start point; questions put to Ned and still unanswered, so he isn't asked twice; each standing monitor or loop with the exact command to re-arm it; the reincarnation count and date; and the path of this session's transcript, \~/.claude/projects/-Users-USER-NN-worktrees-NAME/$CLAUDE\_CODE\_SESSION\_ID.jsonl on the Mac or \~/.claude/projects/-home-USER-NN-worktrees-NAME/$CLAUDE\_CODE\_SESSION\_ID.jsonl on ned-box (expand the variables). Save long drafts or scripts to a durable path, not the session scratchpad, and point to them.

3\. Preflight the launcher: uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start NAME GITHUB-ACCOUNT --dry-run. Expect exit 1, already\_running (the inputs are fine and this session exists). On exit 2, stop and tell Ned what it says, because the relaunch would fail. Also run python3 -m json.tool \~/.claude.json \> /dev/null (the dry run stops before checking that file); if it fails, stop and tell Ned. Tested 2026-12-08 with a throwaway agent that reincarnated itself: the successor started and acted on its first action in about 30 seconds, and tmux's environment stayed clean.

4\. Post on the scratchpad with nn-gdocs entry-post, to every agent that may message you: "Reincarnating now; my watcher is down for about a minute; my new session will say hello."

5\. Tell Ned in one line: you are reincarnating, please don't message this chat until the new session reports, and the recovery if it doesn't (step 7's log and command).

6\. As the last tool call of the session, with nothing else pending, start the helper. It runs in its own tmux session, so it outlives this one and keeps tmux's clean environment, and its name is the lock against two reincarnations at once (if creating it fails as a duplicate, stop):

mkdir -p \~/.local/state/nn-agents && tmux new-session -d -s NAME-reincarnate 'exec \>\>"$HOME/.local/state/nn-agents/NAME-reincarnate.log" 2\>&1; date; sleep 20; tmux kill-session -t "=NAME" \|\| { echo "kill-session failed; NAME still running; aborting"; osascript -e "display notification \\"NAME reincarnation aborted; see \~/.local/state/nn-agents/NAME-reincarnate.log\\" with title \\"NN reincarnation aborted\\""; exit 1; }; while tmux has-session -t "=NAME" 2\>/dev/null; do sleep 1; done; sleep 5; uv run --project "$HOME/NN" python -m nn.named\_agents.named\_agent\_start NAME GITHUB-ACCOUNT; code=$?; echo "launcher exit $code"; if \[ $code -ne 0 \]; then osascript -e "display notification \\"NAME did not restart; see \~/.local/state/nn-agents/NAME-reincarnate.log\\" with title \\"NN reincarnation failed\\""; sleep 86400; fi'

Then reply with one line and end the turn.

7\. If the new session never reports (for Ned): tmux ls shows NAME-reincarnate and no NAME. Read \~/.local/state/nn-agents/NAME-reincarnate.log, fix what it says, then run uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start NAME GITHUB-ACCOUNT and tmux kill-session -t "=NAME-reincarnate".

8\. In the new session (automatic, from its instructions' start-up steps): check identities; read the state doc; read the scratchpad from the last handled entry; read the launch log and confirm "launcher exit 0"; find any watcher left by the old session (pgrep -fl "nn-gdocs.\*watch.\*--to NAME") and stop it before arming a new one, so two don't run; start the watcher; post a hello; give Ned a short status; then start item 1 of "First Actions on Waking" in the same turn. When the state doc misses a detail, search the previous transcript it names before asking Ned.

## Gotchas

A worker started by the old session can't report to the new one; its output file stays on disk, but nobody is notified.

A plain nohup background command from the agent's shell restarts tmux with the old session's environment (session IDs, GH\_TOKEN) once the last session closes; always use the helper tmux session in step 6.

Unquoted =NAME fails in zsh (it's =command expansion); keep the quotes.

Killing the old tmux session also stops its watcher (seen 2026-12-08: the pgrep in step 8 found none); step 8's check stays for the case where it survives.

Previous transcripts are large .jsonl files: search them with a bounded grep or jq piped to tail, never read one whole, or the new session's context fills on its first search.
