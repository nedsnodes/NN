import json
import re
import subprocess
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_create import NamedAgentCreatePaths, check_named_agent_name, main
from nn.agent_systems.named_agents.named_agent_instructions_export import strip_google_markdown_escapes

SCRATCHPAD = "intro\n[2026-12-08 17:40 PST — agy → nn-leader] old\n[2026-12-08 17:50 PST — nn-leader → agy] newest\n"
ROSTER = "## 2. Named Agent Roster\n| Agent Name | Area |\n| --- | --- |\n| docs-manager | docs |\n"
CONFIG = {
    "folder_id": "FOLDER",
    "scratchpad_id": "SCRATCH",
    "agents_roster_id": "ROSTER",
    "handoffs_folder_id": "HANDOFFS",
    "instructions_folder_id": "INSTRUCTIONS",
}
INSTRUCTIONS = "You are NAME. Handoff doc: HANDOFF-DOC-ID. Scratchpad: SCRATCHPAD-ID.\n"


class FakeWorld:
    """Stands in for subprocess.run: gh, nn-gdocs (Drive held in self.files), git, uv and tmux."""

    def __init__(self, paths, *, files=None, gh_login="mac-claude", create_fails_for=None, session_running=False, uv_fails=False):
        self.paths = paths
        self.files = dict(files or {"ROSTER": ("agents_roster", ROSTER), "SCRATCH": ("NN AGY-Claude Scratchpad", SCRATCHPAD)})
        self.gh_login = gh_login
        self.create_fails_for = create_fails_for
        self.session_running = session_running
        self.uv_fails = uv_fails
        self.commands = []
        self.created = {}  # the title of each doc that a create command made, to the folder it was made in
        self.from_md_files = []

    def __call__(self, command, **options):
        command = list(command)
        self.commands.append(command)
        ok = lambda out="": subprocess.CompletedProcess(command, 0, out, "")
        if command[0] == "gh":
            return ok(json.dumps({"login": self.gh_login, "id": 42}))
        if command[0] == str(self.paths.nn_gdocs):
            verb = command[3]
            if verb == "list-folder":
                return ok(json.dumps({"files": [{"id": i, "name": title} for i, (title, _) in self.files.items()]}))
            if verb == "read":
                return ok(json.dumps({"text": self.files[command[4]][1]}))
            if verb == "create":
                title = command[command.index("--title") + 1]
                if title == self.create_fails_for:
                    return subprocess.CompletedProcess(command, 2, "", "Drive quota exceeded")
                doc_id = f"DOC{len(self.files)}"
                from_md = Path(command[command.index("--from-md") + 1])
                self.files[doc_id] = (title, from_md.read_text())
                self.from_md_files.append(from_md)
                self.created[title] = command[command.index("--folder") + 1]
                return ok(json.dumps({"output_state": "ok", "document_id": doc_id}))
            if verb == "export":
                assert "--drive-export" not in command  # it would merge pending suggestions into the instructions
                Path(command[command.index("-o") + 1]).write_text(self.files[command[4]][1])
                return ok(json.dumps({"output_state": "ok"}))
        if command[:3] == ["git", "-C", str(self.paths.repo)]:
            if "worktree" in command:
                Path(command[-2]).mkdir(parents=True)
            return ok()
        if command[0] == "git" and "config" not in command:  # named_agent_start's worktree refresh: git fails, so the worktree stays
            return subprocess.CompletedProcess(command, 128, "", "fatal: not a git repository")
        if command[0] == "git":  # the git-author step: report it already set, as named_agent_start's own tests cover it
            return ok({"extensions.worktreeConfig": "true", "user.name": "mac-claude", "user.email": "42+mac-claude@users.noreply.github.com"}[command[-1]])
        if command[0] == "uv":
            if self.uv_fails:
                return subprocess.CompletedProcess(command, 2, "", "network unreachable")
            (Path(options["cwd"]) / ".venv").mkdir()
            return ok()
        if command[:2] == ["tmux", "has-session"]:
            return subprocess.CompletedProcess(command, 0 if self.session_running else 1, "", "")
        if command[:2] == ["tmux", "new-session"]:
            self.session_running = True
            return ok()
        raise AssertionError(f"unexpected command {command}")

    def writes(self):
        return [c for c in self.commands if (len(c) > 3 and c[3] in ("create", "export")) or "worktree" in c or c[:2] == ["tmux", "new-session"]]

    def doc(self, title):
        [text] = [text for t, text in self.files.values() if t == title]
        return text


@pytest.fixture
def paths(tmp_path):
    paths = NamedAgentCreatePaths(
        worktrees_folder=tmp_path / "NN-worktrees",
        instructions_folder=tmp_path / "nn-agents",
        github_token_folder=tmp_path / "nedsnodes",
        claude_json=tmp_path / ".claude.json",
        state_folder=tmp_path / "state",
        config=tmp_path / "nn-agents" / "nn-agents.json",  # in instructions_folder, where named_agent_start reads it
        nn_gdocs_bin_folder=tmp_path / "gdocs-bin",
        nn_gdocs=tmp_path / "gdocs-bin" / "nn-gdocs",  # in nn_gdocs_bin_folder, where named_agent_start runs it
        repo=tmp_path / "NN",
    )
    paths.instructions_folder.mkdir()
    paths.github_token_folder.mkdir()
    paths.github_token("mac-claude").write_text("github_pat_secret\n")
    paths.config.write_text(json.dumps(CONFIG))
    (paths.config.parent / "instructions.md").write_text(INSTRUCTIONS)
    return paths


def run_main(capsys, paths, world, *extra, name="docs-manager", **fakes):
    code = main([name, "mac-claude", "--instructions-md", str(paths.config.parent / "instructions.md"), *extra], paths, run=world, **fakes)
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert code == {"created": 0, "not_in_roster": 1}.get(output["output_state"], 2)
    assert all(line.startswith("named_agent_create: ") for line in captured.err.splitlines())
    assert "github_pat_secret" not in captured.out + captured.err
    return code, output


def test_creates_everything_then_starts_the_agent(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["output_state"] == "created" and output["changed"] is True
    state = world.doc("docs-manager__handoff")
    assert "Status: parked" in state and "Last scratchpad entry handled: [2026-12-08 17:50 PST — nn-leader → agy]" in state
    instructions = world.doc("docs-manager__instructions")
    assert f"Handoff doc: {output['handoff_doc_id']}. Scratchpad: SCRATCH." in instructions
    assert paths.instructions("docs-manager").read_text() == instructions
    assert paths.worktree("docs-manager").is_dir()
    assert ["uv", "sync"] in world.commands
    assert world.commands[-1][:2] == ["tmux", "new-session"]


OLD_SESSION = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"


def leave_an_earlier_session(paths, name):
    """What an agent that crashed leaves. Returns its session record and its session list."""
    transcript = paths.claude_projects_folder / "project" / f"{OLD_SESSION}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("{}\n")
    paths.state_folder.mkdir(exist_ok=True)
    record, session_list = paths.state_folder / f"{name}-session.json", paths.state_folder / f"{name}_sessions.jsonl"
    record.write_text(json.dumps({"session_id": OLD_SESSION, "resumed_at": None}))
    line = {"event": "start", "at": "2026-12-08T16:00:00-08:00", "session_id": OLD_SESSION, "resumed": False, "previous_session_id": None}
    session_list.write_text(json.dumps(line) + "\n")
    return record, session_list


def test_a_new_agent_does_not_resume_or_follow_an_earlier_one_of_its_name(paths, capsys, tmp_path):
    paths = replace(paths, claude_projects_folder=tmp_path / "projects")
    record, session_list = leave_an_earlier_session(paths, "docs-manager")
    others = leave_an_earlier_session(paths, "docs-manager-2")
    code, _ = run_main(capsys, paths, FakeWorld(paths))
    assert code == 0 and all(file.exists() for file in others)
    [line] = [json.loads(line) for line in session_list.read_text().splitlines()]  # the first start's own
    assert (line["event"], line["resumed"], line["previous_session_id"]) == ("start", False, None)
    assert line["session_id"] == json.loads(record.read_text())["session_id"] != OLD_SESSION


@pytest.mark.parametrize("case", ["the worktree is there already", "dry run"])
def test_a_run_that_adds_no_worktree_keeps_the_agents_session_record_and_list(paths, capsys, tmp_path, case):
    paths = replace(paths, claude_projects_folder=tmp_path / "projects")
    world = FakeWorld(paths)
    if case != "dry run":
        assert run_main(capsys, paths, world, "--no-start")[0] == 0
    files = leave_an_earlier_session(paths, "docs-manager")
    before = [file.read_text() for file in files]
    assert run_main(capsys, paths, world, "--no-start", *(["--dry-run"] if case == "dry run" else []))[0] == 0
    assert [file.read_text() for file in files] == before


def test_a_warning_from_the_start_is_reported(paths, capsys, monkeypatch):
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_start.write_session_record", fail)
    code, output = run_main(capsys, paths, FakeWorld(paths))
    assert code == 0 and "disk full" in output["warnings"][0]


def test_second_run_writes_nothing(paths, capsys):
    world = FakeWorld(paths)
    run_main(capsys, paths, world)
    world.commands.clear()
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["output_state"] == "created" and output["changed"] is False
    assert [c for c in world.writes() if c[3:4] != ["export"]] == []
    assert ["uv", "sync"] not in world.commands
    assert output["done"] == [] and len(output["skipped"]) == 6


def test_name_without_roster_row_is_refused_before_any_write(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, name="ghost-manager")
    assert code == 1 and output["output_state"] == "not_in_roster"
    assert "suggest the row" in output["reasons"][0]
    assert world.writes() == []


@pytest.mark.parametrize("name, extra", [("docs", []), ("Docs-Manager", []), ("docs-manager", ["--trial"]), ("docs-coder", [])])
def test_bad_names_are_refused_before_any_command(paths, capsys, name, extra):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, *extra, name=name)
    assert code == 2 and output["output_state"] == "error" and world.commands == []


@pytest.mark.parametrize(
    "name",
    [
        "tools_manager",
        "information_architecture_manager",
        "code_review_manager_2",
        "documentation_expert",
        "tools_expert_2",
        "tools_tester",
        "code_review_tester_2",
        "tools_coder",
        "tools_coder_2",
        "tools_test_coder",
        "tools_test_coder_2",
        "tools_test_manager",
        "docs-expert",
        "docs-tester",
        "nn-leader",
    ],
)
def test_system_agent_names_are_accepted(name):
    check_named_agent_name(name, trial=False)


@pytest.mark.parametrize(
    "name",
    [
        "tools",
        "tools-agent",
        "Tools_manager",
        "tools__manager",
        "tools_manager-2",
        "tools-coder",
        "tools-test-coder",
        "tools_coder-2",
        "tools_coders",
        "Tools_coder",
    ],
)
def test_other_agent_names_are_refused(name):
    with pytest.raises(ValueError, match="SYSTEM_manager"):
        check_named_agent_name(name, trial=False)


def test_trial_skips_the_roster_check(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, "--trial", "--no-start", name="nn-create-trial")
    assert code == 0 and "start nn-create-trial (--no-start)" in output["skipped"]
    world.doc("trial_nn-create-trial__instructions")
    world.doc("nn-create-trial__handoff")  # no trial_ in front: park finds it by this title
    assert not any(c[3:5] == ["read", "ROSTER"] for c in world.commands if len(c) > 4)


def test_dry_run_reads_everything_and_writes_nothing(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, "--dry-run")
    assert code == 0 and output["dry_run"] is True and output["changed"] is True
    assert len(output["planned"]) == 6 and output["done"] == []
    assert world.writes() == []
    assert not paths.instructions("docs-manager").exists()


def test_failure_partway_reports_what_was_done_and_a_rerun_finishes(paths, capsys):
    world = FakeWorld(paths, create_fails_for="docs-manager__instructions")
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "Drive quota exceeded" in output["reasons"][0]
    assert "run the same command again" in output["reasons"][0]
    assert output["done"][-1].startswith("create 'docs-manager__handoff'")
    world.create_fails_for = None
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["done"][0].startswith("create 'docs-manager__instructions'")
    assert len([t for t, _ in world.files.values() if t == "docs-manager__handoff"]) == 1


def test_existing_instructions_doc_is_kept_and_the_caller_is_told(paths, capsys):
    files = FakeWorld(paths).files | {"OLD": ("docs-manager__instructions", "edited by hand")}
    world = FakeWorld(paths, files=files)
    code, output = run_main(capsys, paths, world, "--no-start")
    assert code == 0 and output["instructions_doc_id"] == "OLD"
    assert paths.instructions("docs-manager").read_text() == "edited by hand"
    assert any("--instructions-md was not used" in warning for warning in output["warnings"])


def test_duplicate_doc_titles_stop_the_run(paths, capsys):
    files = FakeWorld(paths).files | {"A": ("docs-manager__handoff", ""), "B": ("docs-manager__handoff", "")}
    world = FakeWorld(paths, files=files)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and re.search(r"\b2\b", output["reasons"][0]) and "docs-manager__handoff" in output["reasons"][0]
    assert world.writes() == []


def test_token_for_another_account_stops_before_any_write(paths, capsys):
    world = FakeWorld(paths, gh_login="ubuntu-claude")
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "signs in as 'ubuntu-claude'" in output["reasons"][0]
    assert world.writes() == []


def test_running_session_counts_as_started(paths, capsys):
    world = FakeWorld(paths, session_running=True)
    code, output = run_main(capsys, paths, world)
    assert code == 0 and "start docs-manager (its tmux session is already running)" in output["skipped"]


def test_failed_uv_sync_is_retried_on_the_next_run(paths, capsys):
    world = FakeWorld(paths, uv_fails=True)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "network unreachable" in output["reasons"][0]
    assert output["done"] == [f"add worktree {paths.worktree('docs-manager')} on origin/main"]
    world.uv_fails = False
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["done"][0] == f"uv sync in {paths.worktree('docs-manager')}"


def test_export_strips_google_markdown_escapes_but_keeps_other_backslashes(paths, capsys):
    escaped = "Run \\~/NN/named\\_agent\\_start; cursor \\[HEADER\\]; a real \\n stays.\n"
    files = FakeWorld(paths).files | {"OLD": ("docs-manager__instructions", escaped)}
    run_main(capsys, paths, FakeWorld(paths, files=files), "--no-start")
    assert paths.instructions("docs-manager").read_text() == "Run ~/NN/named_agent_start; cursor [HEADER]; a real \\n stays.\n"


def test_rerun_without_instructions_md_refreshes_the_export(paths, capsys):
    world = FakeWorld(paths)
    run_main(capsys, paths, world, "--no-start")
    world.files["DOC3"] = ("docs-manager__instructions", "edited in Drive")
    code = main(["docs-manager", "mac-claude", "--no-start"], paths, run=world)
    output = json.loads(capsys.readouterr().out)
    assert code == 0 and output["output_state"] == "created" and output["warnings"] == []
    assert paths.instructions("docs-manager").read_text() == "edited in Drive"


def test_missing_instructions_md_for_a_new_doc_fails_before_any_write(paths, capsys):
    world = FakeWorld(paths)
    code = main(["docs-manager", "mac-claude"], paths, run=world)
    output = json.loads(capsys.readouterr().out)
    assert code == 2 and "--instructions-md FILE is needed" in output["reasons"][0]
    assert world.writes() == []


def test_code_spans_and_fences_keep_their_backslashes():
    text = "Prose \\~/x and \\_y; `jq '.a\\.b' \\$HOME` and ``x \\` y``.\n```\necho \\\"hi\\\" \\~\n```\nafter \\[z\\]\n"
    assert strip_google_markdown_escapes(text) == ("Prose ~/x and _y; `jq '.a\\.b' \\$HOME` and ``x \\` y``.\n```\necho \\\"hi\\\" \\~\n```\nafter [z]\n")


@pytest.mark.parametrize("name, extra", [("docs-manager-park", []), ("nn-trial-park", ["--trial"])])
def test_park_helper_suffix_is_refused(paths, capsys, name, extra):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, *extra, name=name)
    assert code == 2 and "-park" in output["reasons"][0] and world.commands == []


def test_config_flag_points_at_another_drive_folder_and_roster(paths, capsys, tmp_path):
    test_config = tmp_path / "nn-agents__test.json"
    test_config.write_text(json.dumps(CONFIG | {"folder_id": "TESTFOLDER", "agents_roster_id": "TESTROSTER"}))
    world = FakeWorld(paths)
    world.files["TESTROSTER"] = ("test roster", ROSTER)
    code, _ = run_main(capsys, paths, world, "--dry-run", "--config", str(test_config))
    assert code == 0
    assert any(c[3:5] == ["read", "TESTROSTER"] for c in world.commands if len(c) > 4)
    assert any(c[3:5] == ["list-folder", "TESTFOLDER"] for c in world.commands if len(c) > 4)


class PatchedWorld(FakeWorld):
    """A FakeWorld whose answer to one command is replaced: patch(command) returns a CompletedProcess, or None to fall through."""

    def __init__(self, paths, patch, **options):
        super().__init__(paths, **options)
        self.patch = patch

    def __call__(self, command, **options):
        answer = self.patch(list(command))
        if answer is None:
            return super().__call__(command, **options)
        self.commands.append(list(command))
        return answer


def answer(command, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


def test_empty_export_leaves_the_live_instructions_file_alone(paths, capsys):
    run_main(capsys, paths, FakeWorld(paths), "--no-start")
    before = paths.instructions("docs-manager").read_text()

    def empty_export(command):
        if "export" in command:
            Path(command[command.index("-o") + 1]).write_text("\n")
            return answer(command, 0, "{}")
        return None

    world = PatchedWorld(paths, empty_export)
    world.files = FakeWorld(paths).files | {"S": ("docs-manager__handoff", "x"), "I": ("docs-manager__instructions", "x")}
    code, output = run_main(capsys, paths, world, "--no-start")
    assert code == 2 and "export of instructions doc I is empty" in output["reasons"][0]
    assert paths.instructions("docs-manager").read_text() == before


def test_scratchpad_without_a_dated_header_stops_before_the_handoff_doc(paths, capsys):
    world = FakeWorld(paths)
    world.files["SCRATCH"] = ("NN AGY-Claude Scratchpad", "no entries here")
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "no dated entry header" in output["reasons"][0]
    assert not any(c[3:4] == ["create"] for c in world.commands if len(c) > 3)


def test_create_without_a_document_id_says_to_check_the_folder(paths, capsys):
    world = PatchedWorld(paths, lambda c: answer(c, 0, json.dumps({"output_state": "ok"})) if "create" in c else None)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "printed no document_id" in output["reasons"][0] and "check the folder" in output["reasons"][0]


def test_roster_is_found_by_id_whatever_its_title(paths, capsys):
    world = FakeWorld(paths)
    world.files["ROSTER"] = ("Renamed Roster", ROSTER)
    code, _ = run_main(capsys, paths, world)
    assert code == 0


@pytest.mark.parametrize("roster_id", [None, "", " ", 7])
def test_missing_or_bad_roster_id_is_an_error_before_any_write(paths, capsys, roster_id):
    paths.config.write_text(json.dumps(CONFIG | {"agents_roster_id": roster_id}))
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "lacks 'agents_roster_id'" in output["reasons"][0]
    assert world.writes() == []


def test_unreadable_roster_doc_is_an_error_before_any_write(paths, capsys):
    world = PatchedWorld(paths, lambda c: answer(c, 1, "", "document not found") if c[3:5] == ["read", "ROSTER"] else None)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "document not found" in output["reasons"][0]
    assert world.writes() == []


@pytest.mark.parametrize("token", [None, " \n"])
def test_missing_or_blank_token_is_an_error_before_any_command(paths, capsys, token):
    if token is None:
        paths.github_token("mac-claude").unlink()
    else:
        paths.github_token("mac-claude").write_text(token)
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "no token file" in output["reasons"][0] and world.commands == []


@pytest.mark.parametrize("content", ["", "  \n", b"\xff\xfe"])
def test_blank_or_unreadable_instructions_md_is_an_error_before_any_write(paths, capsys, content):
    source = paths.config.parent / "instructions.md"
    source.write_bytes(content if isinstance(content, bytes) else content.encode())
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "--instructions-md" in output["reasons"][0]
    assert world.writes() == []


@pytest.mark.parametrize("failing", ["fetch", "worktree"])
def test_git_failure_is_reported_with_its_cause(paths, capsys, failing):
    world = PatchedWorld(paths, lambda c: answer(c, 128, "", "fatal: no network") if c[:1] == ["git"] and failing in c else None)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "exited 128: fatal: no network" in output["reasons"][0]
    assert not paths.worktree("docs-manager").exists()


def test_unexpected_exception_is_an_error_exit_2_with_a_resume_hint(paths, capsys):
    def explode(command):
        if "list-folder" in command:
            raise RuntimeError("something nobody planned for")

    code, output = run_main(capsys, paths, PatchedWorld(paths, explode))
    assert code == 2 and output["output_state"] == "error"
    assert output["reasons"][0].startswith("unexpected RuntimeError: something nobody planned for")
    assert "--dry-run" in output["reasons"][0]


@pytest.mark.parametrize("failing", ["new-session", "gh"])
def test_start_failure_is_an_error_that_lists_the_steps_already_done(paths, capsys, failing):
    gh_calls = []

    def fail(command):
        if failing == "new-session" and command[:2] == ["tmux", "new-session"]:
            return answer(command, 1, "", "tmux said no")
        if failing == "gh" and command[:1] == ["git"] and "config" in command:  # git author unset, so start asks GitHub
            return answer(command, 1 if "--get" in command else 0)
        if failing == "gh" and command[0] == "gh":
            gh_calls.append(command)  # the first call is create's identity check; the second is start's git-author lookup
            return answer(command, 1, "", "bad credentials") if len(gh_calls) > 1 else None
        return None

    code, output = run_main(capsys, paths, PatchedWorld(paths, fail))
    assert code == 2 and output["reasons"][0].startswith("named_agent_start failed:")
    assert output["done"][-1].startswith("export the instructions doc")


@pytest.mark.parametrize("error", [FileNotFoundError(2, "No such file", "uv"), subprocess.TimeoutExpired(["uv", "sync"], 600)])
def test_uv_missing_or_hung_is_reported(paths, capsys, error):
    def fail(command):
        if command[0] == "uv":
            raise error

    code, output = run_main(capsys, paths, PatchedWorld(paths, fail))
    assert code == 2 and output["reasons"][0].startswith("uv sync failed to run")


@pytest.mark.parametrize("config", [None, "not json", "[]", json.dumps({"folder_id": "F"})])
def test_missing_or_bad_config_is_an_error_before_any_write(paths, capsys, config):
    if config is None:
        paths.config.unlink()
    else:
        paths.config.write_text(config)
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and str(paths.config) in output["reasons"][0]
    assert world.writes() == []


@pytest.mark.parametrize("verb", ["list-folder", "export"])
def test_nn_gdocs_failure_is_reported_with_its_cause(paths, capsys, verb):
    world = PatchedWorld(paths, lambda c: answer(c, 2, "", "Drive API 503") if verb in c else None)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and f"nn-gdocs {verb} exited 2: Drive API 503" in output["reasons"][0]


# --- The promises in section 8 of agent_systems__contract ---

HANDOFF_TITLE = "docs-manager__handoff"
INSTRUCTIONS_TITLE = "docs-manager__instructions"
FOLDER_KEYS = {HANDOFF_TITLE: "handoffs_folder_id", INSTRUCTIONS_TITLE: "instructions_folder_id"}


def world_with(paths, *titles):
    """A FakeWorld whose Drive already holds a doc with each of these titles."""
    return FakeWorld(paths, files=FakeWorld(paths).files | {f"OLD{i}": (title, "text") for i, title in enumerate(titles)})


@pytest.mark.parametrize(
    "name, extra, instructions_title",
    [("docs-manager", [], INSTRUCTIONS_TITLE), ("nn-create-trial", ["--trial"], "trial_nn-create-trial__instructions")],
)
def test_each_new_doc_is_created_in_its_own_folder(paths, capsys, name, extra, instructions_title):
    world = FakeWorld(paths)
    code, _ = run_main(capsys, paths, world, "--no-start", *extra, name=name)
    assert code == 0
    assert world.created == {f"{name}__handoff": "HANDOFFS", instructions_title: "INSTRUCTIONS"}
    assert not any(file.exists() for file in world.from_md_files)


@pytest.mark.parametrize("existing", [[HANDOFF_TITLE], [INSTRUCTIONS_TITLE], [HANDOFF_TITLE, INSTRUCTIONS_TITLE]])
def test_an_existing_doc_is_used_and_its_folder_key_is_not_checked(paths, capsys, existing):
    unneeded = [FOLDER_KEYS[title] for title in existing]
    paths.config.write_text(json.dumps({key: value for key, value in CONFIG.items() if key not in unneeded}))
    world = world_with(paths, *existing)
    code, output = run_main(capsys, paths, world, "--no-start")
    assert code == 0
    assert set(world.created) == set(FOLDER_KEYS) - set(existing)
    listed = {c[4] for c in world.commands if c[3:4] == ["list-folder"]}
    assert "FOLDER" in listed
    ids = {HANDOFF_TITLE: output["handoff_doc_id"], INSTRUCTIONS_TITLE: output["instructions_doc_id"]}
    assert {title: ids[title] for title in existing} == {title: f"OLD{i}" for i, title in enumerate(existing)}


def test_the_existing_docs_of_a_trial_agent_are_used_and_no_others_are_created(paths, capsys):
    world = world_with(paths, "nn-create-trial__handoff", "trial_nn-create-trial__instructions")
    code, output = run_main(capsys, paths, world, "--no-start", "--trial", name="nn-create-trial")
    assert (code, output["handoff_doc_id"], output["instructions_doc_id"], world.created) == (0, "OLD0", "OLD1", {})


@pytest.mark.parametrize("extra", [[], ["--dry-run"], ["--trial"]], ids=["plain", "dry run", "trial"])
@pytest.mark.parametrize("value", ["missing", "", " ", 7, None])
@pytest.mark.parametrize("key", FOLDER_KEYS.values())
def test_a_bad_folder_key_is_an_error_before_anything_is_created(paths, capsys, key, value, extra):
    config = CONFIG | {key: value}
    if value == "missing":
        del config[key]
    paths.config.write_text(json.dumps(config))
    world = FakeWorld(paths)
    name = "nn-create-trial" if "--trial" in extra else "docs-manager"
    code, output = run_main(capsys, paths, world, *extra, name=name)
    assert code == 2 and output["output_state"] == "error"
    assert key in output["reasons"][0] and str(paths.config) in output["reasons"][0]
    assert world.writes() == [] and not paths.worktree(name).exists()


@pytest.mark.parametrize("missing_doc", FOLDER_KEYS)
def test_a_bad_folder_key_is_an_error_when_only_its_doc_is_missing(paths, capsys, missing_doc):
    key = FOLDER_KEYS[missing_doc]
    paths.config.write_text(json.dumps(CONFIG | {key: ""}))
    world = world_with(paths, *(title for title in FOLDER_KEYS if title != missing_doc))
    code, output = run_main(capsys, paths, world)
    assert code == 2 and key in output["reasons"][0]
    assert world.writes() == []


def test_a_new_handoff_doc_says_in_utc_when_it_was_created(paths, capsys):
    now = datetime(2026, 12, 24, 23, 59, 59, tzinfo=timezone(timedelta(hours=-8)))
    world = FakeWorld(paths)
    code, _ = run_main(capsys, paths, world, "--no-start", now=lambda: now)
    assert code == 0
    header = next(line for line in world.doc(HANDOFF_TITLE).splitlines() if line.strip())
    assert "#last_edit: 2026-12-25T07:59Z" in header


@pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["real", "dry run"])
@pytest.mark.parametrize(("name", "agents"), [("docs_coder", {}), ("docs_test_coder_2", {}), ("docs_manager", {"docs_manager": {"github_account": "mac-claude", "session_note": True}})])  # fmt: skip
def test_an_agent_with_session_notes_gets_no_handoff_doc_and_needs_no_folder_for_one(paths, capsys, name, agents, extra):
    config = {key: value for key, value in CONFIG.items() if key != "handoffs_folder_id"}
    paths.config.write_text(json.dumps(config | {"agents": agents}))
    (paths.config.parent / "instructions.md").write_text("You are NAME.\n")
    world = FakeWorld(paths)
    world.files["ROSTER"] = ("agents_roster", ROSTER.replace("docs-manager", name))
    code, output = run_main(capsys, paths, world, *extra, name=name)
    assert (code, output["reasons"]) == (0, [])
    assert world.created == ({} if extra else {f"{name}__instructions": "INSTRUCTIONS"})
