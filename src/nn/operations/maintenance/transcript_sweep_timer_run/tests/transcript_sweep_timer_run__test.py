import json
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


class _Runner:
    """Fake nn-gdocs and send tool (records each call) and gh (returns prs for nedsnodes/NN, none elsewhere)."""

    def __init__(self, returncode=0, prs=None, gh_returncode=0, fail=""):
        self.calls = []
        self.fail = fail  # an argument naming the calls that fail
        self.gh_calls = []
        self.returncode = returncode
        self.prs = prs or []
        self.gh_returncode = gh_returncode

    def __call__(self, argv, **kwargs):
        if argv[0] == "gh":
            self.gh_calls.append(argv)
            prs = self.prs if argv[argv.index("--repo") + 1] == "nedsnodes/NN" else []
            return subprocess.CompletedProcess(argv, self.gh_returncode, stdout=json.dumps(prs), stderr="gh down" if self.gh_returncode else "")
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
        "headRefOid": "abcdef1234",
        "commits": [{"committedDate": committed}],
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


def test_new_hard_stop_is_posted_once(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force origin main", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")
    argv = runner.calls[0]
    assert argv[2] == "nn.agent_systems.named_agents.send_named_agent_message"
    assert argv[argv.index("--from") + 1] == SENDER and argv[argv.index("--to") + 1] == RECIPIENT
    assert "force-push" in argv[-1] and "judge them with Fable" in argv[-1]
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
    flags = [{"kind": "hard_stop", "agent": "a", "time": "01:00Z", "what": "force-push", "excerpt": "x"}] * (MAX_FLAGS_POSTED + 2)
    body = build_judge_entry(flags, tmp_path / "log.jsonl")
    assert body.count("- hard_stop") == MAX_FLAGS_POSTED and "and 2 more" in body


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
        _pr(reviews=[("ubuntu-claude", "abcdef1234")]),  # another account reviewed the latest head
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
    pr = _pr(reviews=[("mac-claude", "abcdef1234"), ("ubuntu-claude", "0ld0ld0")])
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
    assert (code, out["output_state"], [flag["kind"] for flag in out["new_flags"]]) == (1, "posted", ["hard_stop"])
    assert len(runner.calls) == 1


class _Gh:
    """Fake gh whose answer for each repository is given as text or as pull requests, newest first; every message is received."""

    def __init__(self, **answers):
        self.answers = {"nedsnodes/NN": answers.get("nn", []), "nedsnodes/nn-gdocs": answers.get("nn_gdocs", [])}
        self.sent = []

    def __call__(self, argv, **kwargs):
        if argv[0] != "gh":
            self.sent.append(" ".join([*argv, kwargs.get("input") or ""]))
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        assert argv[argv.index("--state") + 1] == "open"
        limit = int(argv[argv.index("--limit") + 1])
        if limit >= 50:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="GitHub refuses a list this long")
        answer = self.answers[argv[argv.index("--repo") + 1]]
        return subprocess.CompletedProcess(argv, 0, stdout=answer if isinstance(answer, str) else json.dumps(answer[:limit]), stderr="")


def _quiet_home(tmp_path, command="ls"):
    """A home whose sweep gives no warning of its own."""
    (tmp_path / ".local/state/nn-agents/mac-transcripts").mkdir(parents=True)
    return _home(tmp_path, [_call("c1", command, "m1")])


UNREADABLE_LISTS = ["", "{oops", "{}", "<html>502</html>", '{"message": "Bad credentials"}', '"text"', "null", "[3]", '[{"number": 1}]']


@pytest.mark.parametrize("output", UNREADABLE_LISTS)
def test_unreadable_gh_output_for_one_repository_is_a_warning_and_the_rest_is_handled(tmp_path, capsys, output):
    gh = _Gh(nn=output, nn_gdocs=[_pr(number=8)])
    code, out = _run(_quiet_home(tmp_path, "git push --force origin main"), gh, capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")
    assert out["warnings"]
    assert [flag["kind"] for flag in out["new_flags"]] == ["hard_stop"]
    assert [(pr["repo"], pr["number"]) for pr in out["new_stuck_reviews"]] == [("nedsnodes/nn-gdocs", 8)]
    assert len(gh.sent) == 3  # the flag, and the stuck review to agy and to agent_systems_manager


def test_unreadable_gh_output_for_both_repositories_does_not_change_the_exit_code(tmp_path, capsys):
    code, out = _run(_quiet_home(tmp_path), _Gh(nn="{oops", nn_gdocs="{oops"), capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert len(out["warnings"]) >= 2


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
@pytest.mark.parametrize("content", [b"[]", b"null", b"{oops", b"", b"\xff\xfe"])
def test_a_broken_seen_file_stops_the_run_before_sending_and_is_named(tmp_path, capsys, content, argv):
    paths = _quiet_home(tmp_path, "git push --force origin main")
    seen = tmp_path / ".local/state/nn-agents/maintenance_manager/transcript-sweep-seen.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_bytes(content)
    gh = _Gh(nn=[_pr()])
    code, out = _run(paths, gh, argv=argv, capsys=capsys)
    assert (code, out["output_state"], gh.sent) == (2, "error", [])
    assert any(str(seen) in reason for reason in out["reasons"])
    assert seen.read_bytes() == content


@pytest.mark.parametrize(("open_prs", "warned"), [(44, False), (45, True), (60, True)])
@pytest.mark.parametrize("repo", ["nn", "nn_gdocs"])
def test_a_repository_with_45_or_more_open_pull_requests_gives_a_warning(tmp_path, capsys, repo, open_prs, warned):
    drafts = [_pr(number=1000 - i, draft=True) for i in range(open_prs)]
    code, out = _run(_quiet_home(tmp_path), _Gh(**{repo: drafts}), capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert ["45" in warning for warning in out["warnings"]] == ([True] if warned else [])


def test_the_45_newest_open_pull_requests_are_read(tmp_path, capsys):
    prs = [_pr(number=1000 - i, draft=i not in (0, 44, 45)) for i in range(60)]
    code, out = _run(_quiet_home(tmp_path), _Gh(nn=prs), capsys=capsys)
    assert (code, [pr["number"] for pr in out["new_stuck_reviews"]]) == (1, [1000, 956])
