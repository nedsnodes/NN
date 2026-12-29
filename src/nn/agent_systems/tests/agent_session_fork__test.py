import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from nn.agent_systems.agent_session_fork import AgentSessionForkPaths, main, measure_fork_own_usage
from nn.common.claude_api_price__common import price_turn

SOURCE_ID = "11111111-2222-3333-4444-555555555555"
TRANSCRIPT_LINES = [
    {"type": "user", "message": {"role": "user", "content": "hi"}},
    {"type": "assistant", "message": {"usage": {"input_tokens": 1, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 10}}},
    {"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 300}}},
]


@pytest.fixture
def paths(tmp_path):
    paths = AgentSessionForkPaths(
        repo=tmp_path / "NN",
        worktrees_folder=tmp_path / "NN-worktrees",
        claude_projects=tmp_path / "projects",
        forks_folder=tmp_path / "forks",
    )
    (paths.worktrees_folder / "tools_manager").mkdir(parents=True)
    source = paths.project_dir(paths.worktrees_folder / "tools_manager")
    source.mkdir(parents=True)
    (source / f"{SOURCE_ID}.jsonl").write_text("\n".join(json.dumps(line) for line in TRANSCRIPT_LINES) + "\nnot json\n")
    return paths


class FakeRun:
    """Stands in for subprocess.run: git worktree add/remove make and delete the folder; claude answers with set JSON."""

    def __init__(self, claude_returncode=0, claude_result=None, claude_error=None):
        self.commands, self.claude_options = [], None
        self.claude_returncode = claude_returncode
        self.claude_result = (
            claude_result if claude_result is not None else {"session_id": "FORK-ID", "result": "OK", "total_cost_usd": 0.01, "is_error": False}
        )
        self.claude_error = claude_error

    def __call__(self, command, **options):
        self.commands.append(command)
        if command[0] == "git" and "rev-parse" in command:
            return subprocess.CompletedProcess(command, 0, "abc123\n", "")
        if command[0] == "git" and "add" in command:
            Path(command[-2]).mkdir(parents=True)
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "git" and "remove" in command:
            shutil.rmtree(command[-1])
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "claude":
            self.claude_options = options
            if self.claude_error:
                raise self.claude_error
            return subprocess.CompletedProcess(command, self.claude_returncode, json.dumps(self.claude_result), "boom")
        raise AssertionError(f"unexpected command {command}")


def run_main(capsys, paths, run, *extra):
    code = main(["--agent", "tools_manager", "--prompt", "Do X.", "--label", "fork-a", *extra], paths, run=run, now=lambda: datetime(2026, 12, 8))
    output = json.loads(capsys.readouterr().out)
    assert code == {"forked": 0, "fork_failed": 1}.get(output["output_state"], 2)
    return code, output


def test_forks_the_newest_session_in_a_throwaway_worktree_with_github_and_docs_cut_off(paths, capsys, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "github_pat_secret")
    for key, value in {"NN_GITHUB_APP": "nn-x", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "!mint"}.items():
        monkeypatch.setenv(key, value)  # a named agent's App session: its gh shim and git helper must not reach the fork
    run = FakeRun()
    code, output = run_main(capsys, paths, run, "--", "--model", "sonnet")
    assert code == 0 and output["fork_session_id"] == "FORK-ID" and output["result"] == "OK"
    assert output["source_session_id"] == SOURCE_ID and output["source_context_tokens"] == 200_302
    assert output["fork_commit"] == "abc123"
    worktree = paths.forks_folder / "fork-a"
    assert ["git", "-C", str(paths.repo), "worktree", "add", "--detach", str(worktree), "abc123"] in run.commands
    claude = next(c for c in run.commands if c[0] == "claude")
    assert claude == ["claude", "-p", "--resume", SOURCE_ID, "--fork-session", "--output-format", "json", "--model", "sonnet"]
    assert run.claude_options["input"] == "Do X."
    assert run.claude_options["cwd"] == worktree
    environment = run.claude_options["env"]
    assert "GH_TOKEN" not in environment and environment["GH_CONFIG_DIR"] == environment["NN_GDOCS_CONFIG_DIR"]
    assert not [key for key in environment if key == "NN_GITHUB_APP" or key.startswith("GIT_CONFIG_")]
    assert (paths.project_dir(worktree) / f"{SOURCE_ID}.jsonl").is_file()
    assert not worktree.exists() and output["fork_worktree_removed"] is True


@pytest.mark.parametrize(("entrypoint", "is_forked"), [("cli", True), ("sdk-cli", False)], ids=["a session", "claude -p"])
def test_agent_forks_the_session_written_last_that_no_program_started(paths, capsys, entrypoint, is_forked):
    folder = paths.project_dir(paths.worktrees_folder / "tools_manager")
    newest = "00000000-2222-3333-4444-555555555555"  # the first by name
    (folder / f"{newest}.jsonl").write_text("".join(json.dumps({**line, "entrypoint": entrypoint}) + "\n" for line in TRANSCRIPT_LINES))
    for session_id, written_at in ((SOURCE_ID, 10_000), (newest, 20_000)):
        os.utime(folder / f"{session_id}.jsonl", (written_at, written_at))
    run = FakeRun()
    code, _ = run_main(capsys, paths, run)
    [claude] = [command for command in run.commands if command[0] == "claude"]
    forked, other = (newest, SOURCE_ID) if is_forked else (SOURCE_ID, newest)
    assert code == 0 and forked in " ".join(claude) and other not in " ".join(claude)


def test_agent_forks_nothing_when_a_program_started_every_session(paths, capsys):
    transcript = paths.project_dir(paths.worktrees_folder / "tools_manager") / f"{SOURCE_ID}.jsonl"
    transcript.write_text("".join(json.dumps({**line, "entrypoint": "sdk-cli"}) + "\n" for line in TRANSCRIPT_LINES))
    run = FakeRun()
    code, _ = run_main(capsys, paths, run)
    assert code != 0 and not any(command[0] == "claude" for command in run.commands)


def test_allow_docs_keeps_the_docs_login_and_keep_keeps_the_worktree(paths, capsys):
    run = FakeRun()
    code, output = run_main(capsys, paths, run, "--allow-docs", "--keep")
    assert code == 0 and "NN_GDOCS_CONFIG_DIR" not in run.claude_options["env"] and "GH_CONFIG_DIR" in run.claude_options["env"]
    assert (paths.forks_folder / "fork-a").is_dir() and "fork_worktree_removed" not in output


@pytest.mark.parametrize("returncode, result", [(1, {"session_id": "F", "is_error": False}), (0, {"session_id": "F", "is_error": True}), (0, {})])
def test_claude_error_is_fork_failed_exit_1_and_the_worktree_is_still_removed(paths, capsys, returncode, result):
    code, output = run_main(capsys, paths, FakeRun(claude_returncode=returncode, claude_result=result))
    assert code == 1 and output["output_state"] == "fork_failed" and "claude exited" in output["reasons"][0]
    assert not (paths.forks_folder / "fork-a").exists()


def test_timeout_is_an_error_and_the_worktree_is_removed(paths, capsys):
    code, output = run_main(capsys, paths, FakeRun(claude_error=subprocess.TimeoutExpired(["claude"], 5)), "--timeout", "5")
    assert code == 2 and "ran past --timeout 5s" in output["reasons"][0]
    assert not (paths.forks_folder / "fork-a").exists()


def test_agent_without_transcripts_is_an_error(paths, capsys):
    code = main(["--agent", "ghost-manager", "--prompt", "x"], paths, run=FakeRun())
    output = json.loads(capsys.readouterr().out)
    assert code == 2 and "no transcripts in" in output["reasons"][0] and "--transcript PATH" in output["reasons"][0]


def test_existing_label_is_refused_before_git(paths, capsys):
    (paths.forks_folder / "fork-a").mkdir(parents=True)
    run = FakeRun()
    code, output = run_main(capsys, paths, run)
    assert code == 2 and "already exists" in output["reasons"][0]
    assert not any("add" in c for c in run.commands)


def test_dry_run_writes_nothing(paths, capsys):
    run = FakeRun()
    code, output = run_main(capsys, paths, run, "--dry-run")
    assert code == 0 and output["dry_run"] is True and len(output["planned_actions"]) == 4
    assert [c for c in run.commands if "rev-parse" not in c] == []
    assert not paths.forks_folder.exists()


def test_git_failure_is_reported_with_its_cause(paths, capsys):
    def run(command, **options):
        if "add" in command:
            return subprocess.CompletedProcess(command, 128, "", "fatal: invalid reference")
        return FakeRun()(command, **options)

    code, output = run_main(capsys, paths, run)
    assert code == 2 and "exited 128: fatal: invalid reference" in output["reasons"][0]


def test_unexpected_exception_is_an_error_exit_2(paths, capsys):
    def run(command, **options):
        raise RuntimeError("nobody planned this")

    code, output = run_main(capsys, paths, run)
    assert code == 2 and output["reasons"][-1].startswith("unexpected RuntimeError: nobody planned this")


def test_blank_prompt_is_an_error(paths, capsys):
    code = main(["--agent", "tools_manager", "--prompt", " "], paths, run=FakeRun())
    assert code == 2 and "the prompt is blank" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_prompt_dash_reads_stdin(paths, capsys):
    run = FakeRun()
    code = main(["--agent", "tools_manager", "--prompt", "-", "--label", "fork-a"], paths, run=run, stdin=lambda: "From stdin.")
    capsys.readouterr()
    assert code == 0 and run.claude_options["input"] == "From stdin."


def test_missing_transcript_file_is_an_error(paths, capsys, tmp_path):
    code = main(["--transcript", str(tmp_path / "nope.jsonl"), "--prompt", "x"], paths, run=FakeRun())
    assert code == 2 and "no transcript" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_claude_not_installed_is_an_error_and_the_worktree_is_removed(paths, capsys):
    code, output = run_main(capsys, paths, FakeRun(claude_error=FileNotFoundError(2, "No such file", "claude")))
    assert code == 2 and output["reasons"][0].startswith("claude failed to run")
    assert not (paths.forks_folder / "fork-a").exists()


@pytest.mark.parametrize("case", ["no-matching-worktree", "rev-parse-fails"])
def test_source_commit_falls_back_to_origin_main(paths, capsys, tmp_path, case):
    run = FakeRun()
    if case == "no-matching-worktree":
        other = tmp_path / "elsewhere" / f"{SOURCE_ID}.jsonl"
        other.parent.mkdir()
        other.write_text("")
        arguments = ["--transcript", str(other)]
    else:
        arguments = ["--agent", "tools_manager"]
        original = run.__call__
        run = lambda command, **options: subprocess.CompletedProcess(command, 128, "", "") if "rev-parse" in command else original(command, **options)
    code = main([*arguments, "--prompt", "x", "--label", "fork-a", "--dry-run"], paths, run=run)
    assert code == 0 and json.loads(capsys.readouterr().out)["fork_commit"] == "origin/main"


def test_failed_worktree_removal_still_reports_the_fork_result(paths, capsys):
    fake = FakeRun()

    def run(command, **options):
        if "remove" in command:
            return subprocess.CompletedProcess(command, 1, "", "worktree locked")
        return fake(command, **options)

    code, output = run_main(capsys, paths, run)
    assert code == 0 and output["fork_session_id"] == "FORK-ID" and output["fork_worktree_removed"] is False
    assert "worktree locked" in output["warnings"][0] and "worktree remove --force" in output["warnings"][0]


def test_claude_printing_non_json_is_fork_failed_with_its_output(paths, capsys):
    fake = FakeRun()

    def run(command, **options):
        if command[0] == "claude":
            return subprocess.CompletedProcess(command, 0, "", "Error: session not found")
        return fake(command, **options)

    code, output = run_main(capsys, paths, run)
    assert code == 1 and output["output_state"] == "fork_failed" and "session not found" in output["reasons"][0]


def test_a_prompt_starting_with_a_dash_goes_to_claude_on_stdin_not_as_an_option(paths, capsys):
    run = FakeRun()
    code = main(["--agent", "tools_manager", "--prompt=--help me", "--label", "fork-a"], paths, run=run)
    capsys.readouterr()
    assert code == 0 and run.claude_options["input"] == "--help me"
    assert "--help me" not in next(c for c in run.commands if c[0] == "claude")


def test_structured_output_is_passed_through(paths, capsys):
    result = {"session_id": "F", "result": "", "is_error": False, "structured_output": {"answer": "NN Glossary"}}
    code, output = run_main(capsys, paths, FakeRun(claude_result=result))
    assert code == 0 and output["structured_output"] == {"answer": "NN Glossary"}


def test_default_labels_differ_within_the_same_second(paths, capsys):
    labels = []
    for _ in range(2):
        main(["--agent", "tools_manager", "--prompt", "x", "--dry-run"], paths, run=FakeRun(), now=lambda: datetime(2026, 12, 8))
        labels.append(json.loads(capsys.readouterr().out)["fork_worktree"])
    assert labels[0] != labels[1]


def test_cwd_runs_in_that_folder_without_git_and_copies_the_transcript_once(paths, capsys, tmp_path):
    folder = tmp_path / "expert"
    folder.mkdir()
    run = FakeRun()
    for _ in range(2):
        code, output = run_main(capsys, paths, run, "--cwd", str(folder))
        assert code == 0 and output["fork_commit"] is None and "fork_worktree_removed" not in output
    assert [c for c in run.commands if c[0] == "git"] == []
    assert run.claude_options["cwd"] == folder.resolve()
    assert [p.name for p in paths.project_dir(folder.resolve()).iterdir()] == [f"{SOURCE_ID}.jsonl"]


def test_cwd_that_is_the_source_folder_needs_no_copy(paths, capsys):
    source_folder = paths.worktrees_folder / "tools_manager"
    code, _ = run_main(capsys, paths, FakeRun(), "--cwd", str(source_folder))
    assert code == 0 and len(list(paths.project_dir(source_folder.resolve()).iterdir())) == 1


def test_cwd_that_is_not_a_folder_is_an_error(paths, capsys, tmp_path):
    code, output = run_main(capsys, paths, FakeRun(), "--cwd", str(tmp_path / "missing"))
    assert code == 2 and "is not a folder" in output["reasons"][0]


def write_transcript(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(record) for record in records) + "\nnot json\n")


def response(message_id, model="claude-sonnet-5-5", **usage):
    return {"type": "assistant", "message": {"id": message_id, "model": model, "usage": usage}}


def test_fork_own_usage_counts_only_new_responses_once_each(tmp_path):
    """A response's own counts hold only its requests of type "message", so those of the advisor tool are added, at the advisor's price."""
    source, fork = tmp_path / "source.jsonl", tmp_path / "fork.jsonl"
    own = {"input_tokens": 4, "cache_read_input_tokens": 184_881, "output_tokens": 40}
    advisor = {"input_tokens": 1_000, "cache_creation_input_tokens": 30, "cache_read_input_tokens": 200, "output_tokens": 100}
    requests = [
        {"type": "message", "input_tokens": 2, "cache_read_input_tokens": 92_000, "output_tokens": 10},
        {"type": "advisor_message", "model": "claude-fable-5-2", **advisor},
        {"type": "message", "input_tokens": 2, "cache_read_input_tokens": 92_881, "output_tokens": 30},
    ]
    write_transcript(source, [response("old", input_tokens=5, output_tokens=999_999)])
    write_transcript(
        fork,
        [
            response("old", input_tokens=5, output_tokens=999_999),  # replayed from the source
            response("new", cache_read_input_tokens=184_881, output_tokens=1),  # first record of a response
            response("new", **own, iterations=requests),  # its last record: the final count
            {"type": "user", "message": {"id": "u", "usage": {"input_tokens": 7}}},
            response("placeholder", model="<synthetic>", input_tokens=3, output_tokens=10),  # Claude Code's own: no model call
        ],
    )
    usage, warnings = measure_fork_own_usage(fork, source)
    assert warnings == []
    assert usage["requests"] == 1 and usage["cache_read_input_tokens"] == 185_081 and usage["output_tokens"] == 140
    assert usage["input_tokens"] == 1_004 and usage["cache_creation_input_tokens"] == 30
    assert usage["cost_usd"] == pytest.approx(price_turn("claude-sonnet-5-5", own) + price_turn("claude-fable-5-2", advisor), abs=1e-4)
    assert 0 < usage["cost_usd"] < 0.1


def test_fork_own_usage_warns_on_a_model_with_no_price(tmp_path):
    source, fork = tmp_path / "source.jsonl", tmp_path / "fork.jsonl"
    write_transcript(source, [])
    write_transcript(fork, [response("a", model="claude-made-up-9", output_tokens=10)])
    usage, warnings = measure_fork_own_usage(fork, source)
    assert (usage["requests"], usage["output_tokens"], usage["cost_usd"]) == (1, 10, 0)
    assert len(warnings) == 1 and "claude-made-up-9" in warnings[0]
    advisor = {"type": "advisor_message", "model": "claude-made-up-8", "input_tokens": 1_000, "output_tokens": 500}
    write_transcript(fork, [response("b", output_tokens=40_000, iterations=[{"type": "message", "output_tokens": 40_000}, advisor])])
    usage, warnings = measure_fork_own_usage(fork, source)
    assert (usage["requests"], usage["input_tokens"], usage["output_tokens"]) == (1, 1_000, 40_500)
    assert usage["cost_usd"] == pytest.approx(price_turn("claude-sonnet-5-5", {"output_tokens": 40_000}), abs=1e-4)
    assert len(warnings) == 1 and "claude-made-up-8" in warnings[0]


def test_fork_own_usage_without_a_source_counts_every_response_but_claude_codes_own_placeholders(tmp_path):
    transcript = tmp_path / "session.jsonl"
    write_transcript(transcript, [response("a", output_tokens=40), response("b", model="<synthetic>", output_tokens=10), response("c", output_tokens=2)])
    usage, warnings = measure_fork_own_usage(transcript, None)
    assert warnings == [] and (usage["requests"], usage["output_tokens"]) == (2, 42)
    assert usage["cost_usd"] == pytest.approx(price_turn("claude-sonnet-5-5", {"output_tokens": 42}), abs=1e-4)


def test_forked_output_has_the_forks_own_usage(paths, capsys):
    source = paths.project_dir(paths.worktrees_folder / "tools_manager") / f"{SOURCE_ID}.jsonl"
    write_transcript(source, [response("old", input_tokens=1)])
    write_transcript(paths.project_dir(paths.forks_folder / "fork-a") / "FORK-ID.jsonl", [response("old", input_tokens=1), response("new", output_tokens=3)])
    code, output = run_main(capsys, paths, FakeRun())
    assert code == 0 and output["total_cost_usd"] == 0.01
    assert output["fork_own_usage"]["requests"] == 1 and output["fork_own_usage"]["output_tokens"] == 3


def test_missing_fork_transcript_is_a_warning_not_a_failure(paths, capsys):
    code, output = run_main(capsys, paths, FakeRun())
    assert code == 0 and output["fork_own_usage"] is None
    assert any("could not read the fork transcript" in warning for warning in output["warnings"])


def test_project_dir_replaces_underscores_as_claude_code_does(tmp_path):
    paths = AgentSessionForkPaths(claude_projects=tmp_path)
    assert paths.project_dir(Path("/home/a.b/NN-worktrees/tools_manager")) == tmp_path / "-home-a-b-NN-worktrees-tools-manager"
