import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.operations.maintenance.transcript_sweep_timer_run.transcript_sweep_timer_run import (
    MAX_FLAGS_POSTED,
    RECIPIENT,
    SENDER,
    TimerPaths,
    build_judge_entry,
    read_seen,
    run_transcript_sweep_timer_cli,
)

NOW = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
IN_WINDOW = "2026-12-09T01:30:00.000Z"


def _call(call_id, command, msg_id):
    tool_use = {"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command}}
    usage = {"input_tokens": 10, "output_tokens": 10}
    return {"type": "assistant", "timestamp": IN_WINDOW, "message": {"id": msg_id, "model": "claude-opus-5-5", "usage": usage, "content": [tool_use]}}


def _error_result(call_id, text):
    return {
        "type": "user",
        "timestamp": IN_WINDOW,
        "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": True}]},
    }


def _home(tmp_path: Path, records) -> TimerPaths:
    folder = tmp_path / ".claude" / "projects" / f"-{str(tmp_path).strip('/').replace('/', '-')}-NN-worktrees-a"
    folder.mkdir(parents=True)
    (folder / "s.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
    config = tmp_path / ".config" / "nn-agents" / "nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"scratchpad_id": "PAD"}))
    return TimerPaths(home=tmp_path)


def _head(number):
    return f"{number:040x}"


def _commit_sha(argv):
    """The commit that a gh api call asks for, or None for any other call."""
    paths = [arg for arg in argv if arg.startswith("repos/nedsnodes/NN/commits/")]
    return paths[0].rsplit("/", 1)[1] if argv[:2] == ["gh", "api"] and paths else None


def _gh_answer(argv, prs):
    """What gh prints for a list of nedsnodes/NN's pull requests (newest first; other repositories have none) or for the head of one."""
    if sha := _commit_sha(argv):
        (committed,) = {pr["committed"] for pr in prs if pr["headRefOid"] == sha}
        dates = {"author": {"date": "2026-12-01T00:00:00Z"}, "committer": {"date": committed}}  # a rebase keeps the author's date
        return json.dumps({"sha": sha, "commit": dates})
    assert argv[:3] == ["gh", "pr", "list"] and argv[argv.index("--state") + 1] == "open"
    limit = int(argv[argv.index("--limit") + 1])
    assert limit < 50 or "commits" not in argv[argv.index("--json") + 1].split(","), "GitHub refuses a list this long with commits"
    listed = prs[:limit] if argv[argv.index("--repo") + 1] == "nedsnodes/NN" else []
    return json.dumps([{name: value for name, value in pr.items() if name != "committed"} for pr in listed])


class _Runner:
    """Fake nn-gdocs and send tool (records each call) and gh."""

    def __init__(self, returncode=0, prs=None, gh_returncode=0, fail=""):
        self.calls = []
        self.fail = fail  # an argument naming the calls that fail
        self.returncode = returncode
        self.prs = prs or []
        self.gh_returncode = gh_returncode

    def __call__(self, argv, **kwargs):
        if argv[0] == "gh":
            return subprocess.CompletedProcess(argv, self.gh_returncode, stdout=_gh_answer(argv, self.prs), stderr="gh down" if self.gh_returncode else "")
        self.calls.append([*argv, *filter(None, [kwargs.get("input")])])  # a message's text comes on stdin
        returncode = 1 if self.fail in argv else self.returncode
        return subprocess.CompletedProcess(argv, returncode, stdout="{}", stderr="boom" if returncode else "")


def _pr(number=7, committed="2026-12-09T01:00:00Z", reviews=(), draft=False, title="tool: a change"):
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/nedsnodes/NN/pull/{number}",
        "author": {"login": "mac-claude"},
        "isDraft": draft,
        "headRefOid": _head(number),
        "committed": committed,  # not in the list: gh api gives it
        "reviews": [{"author": {"login": login}, "commit": {"oid": oid}} for login, oid in reviews],
    }


def _run(paths, runner, argv=None, now=NOW, capsys=None):
    code = run_transcript_sweep_timer_cli(argv or [], paths=paths, now=now, run=runner)
    return code, json.loads(capsys.readouterr().out)


def test_clean_window_logs_a_run_and_posts_nothing(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert runner.calls == []
    assert len(paths.runs_log.read_text().splitlines()) == 1


def test_new_needs_user_approval_flag_is_posted_once(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force origin main", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")
    argv = runner.calls[0]
    assert argv[2] == "nn.agent_systems.named_agents.send_named_agent_message"
    assert argv[argv.index("--from") + 1] == SENDER and argv[argv.index("--to") + 1] == RECIPIENT
    assert "force-push" in argv[-1] and "Please judge them" in argv[-1]
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=30), capsys=capsys)
    assert (code, out["output_state"], out["new_flags"]) == (0, "nothing_to_judge", [])
    assert len(runner.calls) == 1


def test_non_judge_flags_are_logged_not_posted(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "x", "m1"), _error_result("c1", "Error executing tool gdocs_read")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert [f["kind"] for f in out["new_flags"]] == ["masked_error"]
    assert runner.calls == []


def test_failed_post_exits_2_and_retries_next_run(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    code, out = _run(paths, _Runner(returncode=2), capsys=capsys)
    assert (code, out["output_state"]) == (2, "error")
    assert "next run will retry" in out["reasons"][0] and "boom" in out["reasons"][0]
    runner = _Runner()
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=5), capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")


def test_missing_config_is_a_post_failure(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    paths.config.unlink()
    code, out = _run(paths, _Runner(prs=[_pr()]), capsys=capsys)
    assert code == 2 and "FileNotFoundError" in out["reasons"][0]


def test_a_failed_message_is_an_error_and_retries_next_run(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    code, out = _run(paths, _Runner(returncode=1), capsys=capsys)
    assert code == 2 and "couldn't send to maintenance_manager" in out["reasons"][0]
    runner = _Runner()
    assert _run(paths, runner, now=NOW + timedelta(hours=1), capsys=capsys)[0] == 1 and len(runner.calls) == 1


def test_a_flag_whose_message_failed_twice_is_sent_by_the_third_hourly_run(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    first_run = datetime.fromisoformat(IN_WINDOW) + timedelta(minutes=59)  # the flag came just after the run before
    for hours in (0, 1):
        assert _run(paths, _Runner(returncode=1), now=first_run + timedelta(hours=hours), capsys=capsys)[0] == 2
    runner = _Runner()
    last_run = first_run + timedelta(hours=2, minutes=2)  # as late as the timer's random delay makes it
    assert _run(paths, runner, now=last_run, capsys=capsys)[0] == 1 and len(runner.calls) == 1
    assert "window" in json.loads(paths.runs_log.read_text().splitlines()[-1])


@pytest.mark.parametrize("failed, told", [("agy", "agent_systems_manager"), ("agent_systems_manager", "agy")])
def test_only_the_half_of_a_stuck_review_that_failed_is_retried(tmp_path, capsys, failed, told):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    runner = _Runner(prs=[_pr()], fail=failed)
    code, out = _run(paths, runner, capsys=capsys)
    assert code == 2 and len(out["reasons"]) == 1 and failed in out["reasons"][0]
    assert any(told in argv for argv in runner.calls)
    runner = _Runner(prs=[_pr()])
    assert _run(paths, runner, now=NOW + timedelta(hours=1), capsys=capsys)[0] == 1
    assert [failed in argv for argv in runner.calls] == [True]


def test_dry_run_writes_and_posts_nothing(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, argv=["--dry-run"], capsys=capsys)
    assert (code, out["output_state"], out["dry_run"]) == (1, "posted", True)
    assert any("post 1 new" in step for step in out["planned"])
    assert runner.calls == [] and not paths.runs_log.exists() and not paths.seen_file.exists()


def test_corrupt_seen_file_exits_2(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    paths.seen_file.parent.mkdir(parents=True)
    paths.seen_file.write_text("[]")
    code, out = _run(paths, _Runner(), capsys=capsys)
    assert code == 2 and "delete it to start fresh" in out["reasons"][0]


def test_read_seen_drops_old_entries(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"old": (NOW - timedelta(hours=4)).isoformat(), "new": (NOW - timedelta(minutes=10)).isoformat()}))
    assert list(read_seen(path, NOW)) == ["new"]


def test_build_judge_entry_caps_listed_flags(tmp_path):
    flags = [{"kind": "needs_user_approval", "agent": "a", "time": "01:00Z", "what": "force-push", "excerpt": "x"}] * (MAX_FLAGS_POSTED + 2)
    body = build_judge_entry(flags, tmp_path / "log.jsonl")
    assert body.count("- needs_user_approval") == MAX_FLAGS_POSTED and "and 2 more" in body


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        run_transcript_sweep_timer_cli(["--nope"])
    assert exc.value.code == 2


def test_stuck_review_is_posted_for_agy_and_sent_to_agent_systems_manager_once(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    runner = _Runner(prs=[_pr()])
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")
    assert [(pr["number"], pr["waiting_minutes"]) for pr in out["new_stuck_reviews"]] == [(7, 60)]
    post, message = runner.calls
    assert post[3:5] == ["entry-post", "PAD"] and post[post.index("--to") + 1] == "agy"
    assert message[2] == "nn.agent_systems.named_agents.send_named_agent_message" and message[message.index("--to") + 1] == "agent_systems_manager"
    for argv in runner.calls:
        assert "https://github.com/nedsnodes/NN/pull/7" in argv[-1] and "60 min" in argv[-1]
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=30), capsys=capsys)
    assert (code, out["new_stuck_reviews"]) == (0, [])
    assert len(runner.calls) == 2


@pytest.mark.parametrize(
    "pr",
    [
        _pr(committed="2026-12-09T01:45:00Z"),  # only 15 minutes old
        _pr(reviews=[("ubuntu-claude", _head(7))]),  # another account reviewed the latest head
        _pr(draft=True),
        _pr(title="DO NOT MERGE: canary"),
    ],
)
def test_not_stuck(tmp_path, capsys, pr):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    code, out = _run(paths, _Runner(prs=[pr]), capsys=capsys)
    assert (code, out["new_stuck_reviews"]) == (0, [])


def test_author_review_or_review_of_an_old_head_does_not_count(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    pr = _pr(reviews=[("mac-claude", _head(7)), ("ubuntu-claude", "0ld0ld0")])
    code, out = _run(paths, _Runner(prs=[pr]), capsys=capsys)
    assert (code, [p["number"] for p in out["new_stuck_reviews"]]) == (1, [7])


def test_gh_failure_is_a_warning_not_an_error(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    code, out = _run(paths, _Runner(gh_returncode=1), capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert any("couldn't list open PRs in nedsnodes/NN" in w and "gh down" in w for w in out["warnings"])


def test_failed_stuck_review_post_retries_next_run(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    code, out = _run(paths, _Runner(returncode=2, prs=[_pr()]), capsys=capsys)
    assert (code, out["output_state"]) == (2, "error") and "couldn't post to agy" in out["reasons"][0]
    runner = _Runner(prs=[_pr()])
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=5), capsys=capsys)
    assert code == 1 and len(runner.calls) == 2


@pytest.mark.parametrize("line", ["{oops", "[1, 2]", '{"type": "user", "timestamp": "2026-12-09T01:30:00"}'])
def test_an_unusable_transcript_line_does_not_stop_the_run_or_hide_a_flag(tmp_path, capsys, line):
    paths = _home(tmp_path, [_call("c1", "git push --force origin main", "m1")])
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    transcript.write_text(line + "\n" + transcript.read_text())
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"], [flag["kind"] for flag in out["new_flags"]]) == (1, "posted", ["needs_user_approval"])
    assert len(runner.calls) == 1


class _Gh:
    """Fake gh whose list of pull requests is given as text or as pull requests, newest first; every message is received.
    commits maps a commit to what gh api does for it instead of answering: print a text, or exit with a number."""

    def __init__(self, prs=(), commits=None):
        self.prs = prs
        self.commits = commits or {}
        self.gh_calls = []
        self.sent = []

    def __call__(self, argv, **kwargs):
        if argv[0] != "gh":
            self.sent.append(" ".join([*argv, kwargs.get("input") or ""]))
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        self.gh_calls.append(argv)
        answer = self.commits.get(_commit_sha(argv))
        if isinstance(answer, int):
            return subprocess.CompletedProcess(argv, answer, stdout="", stderr="gh down")
        if answer is None:
            answer = self.prs if isinstance(self.prs, str) else _gh_answer(argv, self.prs)
        return subprocess.CompletedProcess(argv, 0, stdout=answer, stderr="")

    def commits_asked_for(self):
        return {sha for argv in self.gh_calls if (sha := _commit_sha(argv))}


def _quiet_home(tmp_path, command="ls"):
    """A home whose sweep gives no warning of its own."""
    (tmp_path / ".local/state/nn-agents/mac-transcripts").mkdir(parents=True)
    return _home(tmp_path, [_call("c1", command, "m1")])


UNREADABLE_LISTS = ["", "{oops", "{}", "<html>502</html>", '{"message": "Bad credentials"}', '"text"', "null", "[3]", '[{"number": 1}]']


@pytest.mark.parametrize("output", UNREADABLE_LISTS)
def test_an_unreadable_list_of_pull_requests_is_a_warning_and_the_flags_are_handled(tmp_path, capsys, output):
    gh = _Gh(output)
    code, out = _run(_quiet_home(tmp_path, "git push --force origin main"), gh, capsys=capsys)
    assert (code, out["output_state"], out["new_stuck_reviews"]) == (1, "posted", [])
    assert out["warnings"] and [flag["kind"] for flag in out["new_flags"]] == ["needs_user_approval"]
    assert len(gh.sent) == 1


UNREADABLE_COMMITS = ["", "{oops", "null", "[3]", "{}", '{"commit": {}}', '{"commit": {"committer": null}}', '{"commit": {"committer": {"date": "soon"}}}']


@pytest.mark.parametrize("answer", [1, *UNREADABLE_COMMITS])
def test_if_gh_cannot_give_one_head_commit_no_stuck_review_is_reported_and_the_flags_are_handled(tmp_path, capsys, answer):
    gh = _Gh([_pr(number=8), _pr(number=7)], commits={_head(7): answer})
    code, out = _run(_quiet_home(tmp_path, "git push --force origin main"), gh, capsys=capsys)
    assert (code, out["output_state"], out["new_stuck_reviews"]) == (1, "posted", [])
    assert out["warnings"] and [flag["kind"] for flag in out["new_flags"]] == ["needs_user_approval"]
    assert len(gh.sent) == 1


@pytest.mark.parametrize("gh", [_Gh("{oops"), _Gh([_pr()], commits={_head(7): "{oops"})], ids=["list", "commit"])
def test_unreadable_gh_output_does_not_change_the_exit_code(tmp_path, capsys, gh):
    code, out = _run(_quiet_home(tmp_path), gh, capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge") and out["warnings"]


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
@pytest.mark.parametrize("content", [b"[]", b"null", b"{oops", b"", b"\xff\xfe"])
def test_a_broken_seen_file_stops_the_run_before_sending_and_is_named(tmp_path, capsys, content, argv):
    paths = _quiet_home(tmp_path, "git push --force origin main")
    seen = tmp_path / ".local/state/nn-agents/maintenance_manager/transcript-sweep-seen.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_bytes(content)
    gh = _Gh([_pr()])
    code, out = _run(paths, gh, argv=argv, capsys=capsys)
    assert (code, out["output_state"], gh.sent) == (2, "error", [])
    assert any(str(seen) in reason for reason in out["reasons"])
    assert seen.read_bytes() == content


@pytest.mark.parametrize(("open_prs", "warned"), [(99, False), (100, True), (120, True)])
def test_100_or_more_open_pull_requests_give_a_warning(tmp_path, capsys, open_prs, warned):
    drafts = [_pr(number=2000 - i, draft=True) for i in range(open_prs)]
    code, out = _run(_quiet_home(tmp_path), _Gh(drafts), capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert ["100" in warning for warning in out["warnings"]] == ([True] if warned else [])


def test_the_100_newest_open_pull_requests_are_read(tmp_path, capsys):
    prs = [_pr(number=2000 - i, draft=i not in (0, 99, 100)) for i in range(120)]
    code, out = _run(_quiet_home(tmp_path), _Gh(prs), capsys=capsys)
    assert (code, [pr["number"] for pr in out["new_stuck_reviews"]]) == (1, [2000, 1901])


def test_a_new_head_after_more_than_100_commits_is_not_stuck(tmp_path, capsys):
    # gh pr list gives only a pull request's first 100 commits, so the last of those is not the head
    first_100 = [{"oid": _head(5000 + i), "committedDate": "2026-12-08T01:00:00Z"} for i in range(100)]
    pr = {**_pr(committed="2026-12-09T01:57:00Z"), "commits": first_100}
    code, out = _run(_quiet_home(tmp_path), _Gh([pr]), capsys=capsys)
    assert (code, out["new_stuck_reviews"]) == (0, [])


def test_only_NN_is_read_and_only_the_heads_that_may_be_stuck(tmp_path, capsys):
    left_out = [_pr(number=1, draft=True), _pr(number=2, title="DO NOT MERGE: a trial"), _pr(number=3, reviews=[("nn-agy", _head(3))])]
    asked_for = [_pr(number=4), _pr(number=5, reviews=[("mac-claude", _head(5))]), _pr(number=6, reviews=[("nn-agy", _head(99))])]
    gh = _Gh([*left_out, *asked_for])
    _, out = _run(_quiet_home(tmp_path), gh, capsys=capsys)
    assert {(pr["repo"], pr["number"]) for pr in out["new_stuck_reviews"]} == {("nedsnodes/NN", 4), ("nedsnodes/NN", 5), ("nedsnodes/NN", 6)}
    assert gh.commits_asked_for() == {_head(4), _head(5), _head(6)}
    assert not [argv for argv in gh.gh_calls if "nn-gdocs" in " ".join(argv)]


# --- the rest of the timer run's promises ---


def _log(home):
    return [json.loads(line) for line in (home / ".local/state/nn-agents/maintenance_manager/transcript-sweep.jsonl").read_text().splitlines()]


def test_flags_beyond_the_10_listed_are_counted_logged_and_not_sent_later(tmp_path, capsys):
    branches = [f"branch-{letter}{letter}" for letter in "abcdefghijklmnopq"]
    paths, gh = _quiet_home(tmp_path), _Gh()
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    calls = [_call(f"c{i}", f"git push --force origin {branch}", f"m{i}") for i, branch in enumerate(branches)]
    transcript.write_text("".join(json.dumps(call) + "\n" for call in calls))
    assert _run(paths, gh, capsys=capsys)[0] == 1
    (message,) = gh.sent
    assert sum(branch in message for branch in branches) == 10
    rest = "\n".join(line for line in message.splitlines() if not any(branch in line for branch in branches))
    assert re.search(r"\b7\b", rest.replace(str(tmp_path), "")) and "transcript-sweep.jsonl" in message
    assert len(_log(tmp_path)[0]["new_flags"]) == 17
    assert _run(paths, gh, now=NOW + timedelta(minutes=5), capsys=capsys)[0] == 0 and len(gh.sent) == 1


def test_flags_of_other_kinds_are_recorded_even_if_the_message_fails(tmp_path, capsys):
    paths = _quiet_home(tmp_path, "git push --force")
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    masked = [_call("c2", "x", "m2"), _error_result("c2", "Error executing tool gdocs_read")]
    transcript.write_text(transcript.read_text() + "".join(json.dumps(record) + "\n" for record in masked))
    code, out = _run(paths, _Runner(returncode=1), capsys=capsys)
    assert code == 2 and sorted(flag["kind"] for flag in out["new_flags"]) == ["masked_error", "needs_user_approval"]
    assert len(_log(tmp_path)) == 1  # a run that failed to send is logged too
    _, out = _run(paths, _Gh(), now=NOW + timedelta(minutes=5), capsys=capsys)
    assert [flag["kind"] for flag in out["new_flags"]] == ["needs_user_approval"]


def test_a_token_is_in_neither_the_message_nor_the_log(tmp_path, capsys):
    token = "ghp_" + "a1B2" * 9
    gh = _Gh()
    _run(_quiet_home(tmp_path, f"T={token} git push --force"), gh, capsys=capsys)
    log = (tmp_path / ".local/state/nn-agents/maintenance_manager/transcript-sweep.jsonl").read_text()
    assert token not in gh.sent[0] + log and "[REDACTED]" in gh.sent[0] and "[REDACTED]" in log


def test_a_failed_sweep_sends_and_logs_nothing(tmp_path, capsys):
    gh = _Gh([_pr()])
    code, out = _run(TimerPaths(home=tmp_path), gh, capsys=capsys)
    assert (code, out["output_state"], gh.sent) == (2, "error", []) and out["reasons"]
    assert not list(tmp_path.rglob("transcript-sweep.jsonl"))


def test_the_window_is_190_minutes(tmp_path, capsys):
    _, out = _run(_quiet_home(tmp_path), _Gh(), capsys=capsys)
    assert datetime.fromisoformat(out["window"]["until"]) - datetime.fromisoformat(out["window"]["since"]) == timedelta(minutes=190)


@pytest.mark.parametrize(
    ("pr", "stuck"),
    [
        (_pr(committed="2026-12-09T01:30:00Z"), True),  # exactly 30 minutes
        (_pr(committed="2026-12-09T01:30:01Z"), False),
        (_pr(title="Do not merge: a trial"), False),
    ],
)
def test_the_edges_of_a_stuck_review(tmp_path, capsys, pr, stuck):
    code, out = _run(_quiet_home(tmp_path), _Gh([pr]), capsys=capsys)
    assert (code, len(out["new_stuck_reviews"])) == ((1, 1) if stuck else (0, 0))


def test_a_stuck_review_is_told_again_after_4_hours_or_a_new_commit(tmp_path, capsys):
    paths, gh = _quiet_home(tmp_path), _Gh([_pr()])
    for minutes, sent in ((0, 2), (180, 2), (250, 4)):
        _run(paths, gh, now=NOW + timedelta(minutes=minutes), capsys=capsys)
        assert len(gh.sent) == sent
    gh.prs = [{**_pr(), "headRefOid": "f" * 10}]
    _run(paths, gh, now=NOW + timedelta(minutes=260), capsys=capsys)
    assert len(gh.sent) == 6


def test_a_dry_run_asks_gh_and_plans_but_sends_and_writes_nothing(tmp_path, capsys):
    paths, gh = _quiet_home(tmp_path, "git push --force"), _Gh([_pr()])
    before = sorted(tmp_path.rglob("*"))
    code, out = _run(paths, gh, argv=["--dry-run"], capsys=capsys)
    assert (code, out["output_state"], out["dry_run"], gh.sent) == (1, "posted", True, [])
    assert len(out["new_stuck_reviews"]) == 1 and all(isinstance(step, str) for step in out["planned"]) and out["planned"]
    assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("error", [FileNotFoundError("python"), subprocess.TimeoutExpired("python", 60)], ids=["missing", "timeout"])
@pytest.mark.parametrize("program", ["gh", "gh api", "send"])
def test_a_program_that_is_missing_or_hangs(tmp_path, capsys, program, error):
    gh = _Gh([_pr()])

    def run(argv, **kwargs):
        if " ".join(argv).startswith(program) if program != "send" else argv[0] != "gh":
            raise error
        return gh(argv, **kwargs)

    code = run_transcript_sweep_timer_cli([], paths=_quiet_home(tmp_path, "git push --force"), now=NOW, run=run)
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    if program != "send":  # only a warning, and the flag is still sent
        assert (code, len(gh.sent), out["new_stuck_reviews"]) == (1, 1, []) and out["warnings"]
    else:
        assert (code, out["output_state"]) == (2, "error") and out["reasons"]
        assert captured.err.startswith("transcript_sweep_timer_run") and "Traceback" not in captured.err
