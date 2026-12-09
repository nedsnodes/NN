import json
import subprocess
from pathlib import Path

import pytest

from nn.named_agents.named_agent_create import NamedAgentCreatePaths, main, strip_google_markdown_escapes

SCRATCHPAD = "intro\n[2026-12-08 17:40 PST — agy → nn-leader] old\n[2026-12-08 17:50 PST — nn-leader → agy] newest\n"
ROSTER = "## 2. Named Agent Roster\n| Agent Name | Area |\n| --- | --- |\n| docs-manager | docs |\n"
INSTRUCTIONS = "You are NAME. State doc: STATE-DOC-ID. Scratchpad: SCRATCHPAD-ID.\n"


class FakeWorld:
    """Stands in for subprocess.run: gh, nn-gdocs (Drive held in self.files), git, uv and tmux."""

    def __init__(self, paths, *, files=None, gh_login="mac-claude", create_fails_for=None, session_running=False, uv_fails=False):
        self.paths = paths
        self.files = dict(files or {"ROSTER": ("NN Agents Roster", ROSTER), "SCRATCH": ("NN AGY-Claude Scratchpad", SCRATCHPAD)})
        self.gh_login = gh_login
        self.create_fails_for = create_fails_for
        self.session_running = session_running
        self.uv_fails = uv_fails
        self.commands = []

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
                self.files[doc_id] = (title, Path(command[command.index("--from-md") + 1]).read_text())
                return ok(json.dumps({"output_state": "ok", "document_id": doc_id}))
            if verb == "export":
                assert "--drive-export" not in command  # it would merge pending suggestions into the instructions
                Path(command[command.index("-o") + 1]).write_text(self.files[command[4]][1])
                return ok(json.dumps({"output_state": "ok"}))
        if command[:3] == ["git", "-C", str(self.paths.repo)]:
            if "worktree" in command:
                Path(command[-2]).mkdir(parents=True)
            return ok()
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
        config=tmp_path / "nn-agents.json",
        nn_gdocs=tmp_path / "nn-gdocs",
        repo=tmp_path / "NN",
    )
    paths.github_token_folder.mkdir()
    paths.github_token("mac-claude").write_text("github_pat_secret\n")
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "scratchpad_id": "SCRATCH"}))
    (tmp_path / "instructions.md").write_text(INSTRUCTIONS)
    return paths


def run_main(capsys, paths, world, *extra, name="docs-manager"):
    code = main([name, "mac-claude", "--instructions-md", str(paths.config.parent / "instructions.md"), *extra], paths, run=world)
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
    state = world.doc("NN Agent State — docs-manager")
    assert "Status: parked" in state and "Last scratchpad entry handled: [2026-12-08 17:50 PST — nn-leader → agy]" in state
    instructions = world.doc("NN docs-manager__instructions")
    assert f"State doc: {output['state_doc_id']}. Scratchpad: SCRATCH." in instructions
    assert paths.instructions("docs-manager").read_text() == instructions
    assert paths.worktree("docs-manager").is_dir()
    assert ["uv", "sync"] in world.commands
    assert world.commands[-1][:2] == ["tmux", "new-session"]
    assert any("NN Working Docs" in warning for warning in output["warnings"])


def test_second_run_writes_nothing(paths, capsys):
    world = FakeWorld(paths)
    run_main(capsys, paths, world)
    world.commands.clear()
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["output_state"] == "created" and output["changed"] is False
    assert [c for c in world.writes() if c[3:4] != ["export"]] == []
    assert ["uv", "sync"] not in world.commands
    assert output["done"] == [] and len(output["skipped"]) == 6
    assert not any("NN Working Docs" in warning for warning in output["warnings"])


def test_name_without_roster_row_is_refused_before_any_write(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, name="ghost-manager")
    assert code == 1 and output["output_state"] == "not_in_roster"
    assert "suggest the row" in output["reasons"][0]
    assert world.writes() == []


@pytest.mark.parametrize("name, extra", [("docs", []), ("Docs-Manager", []), ("docs-manager", ["--trial"])])
def test_bad_names_are_refused_before_any_command(paths, capsys, name, extra):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, *extra, name=name)
    assert code == 2 and output["output_state"] == "error" and world.commands == []


def test_trial_skips_the_roster_check(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, "--trial", "--no-start", name="nn-create-trial")
    assert code == 0 and "start nn-create-trial (--no-start)" in output["skipped"]
    world.doc("NN Test — NN nn-create-trial__instructions")
    world.doc("NN Agent State — nn-create-trial")  # unprefixed: park finds it by this title
    assert not any(c[3:5] == ["read", "ROSTER"] for c in world.commands if len(c) > 4)


def test_dry_run_reads_everything_and_writes_nothing(paths, capsys):
    world = FakeWorld(paths)
    code, output = run_main(capsys, paths, world, "--dry-run")
    assert code == 0 and output["dry_run"] is True and output["changed"] is True
    assert len(output["planned"]) == 6 and output["done"] == []
    assert world.writes() == []
    assert not paths.instructions("docs-manager").exists()


def test_failure_partway_reports_what_was_done_and_a_rerun_finishes(paths, capsys):
    world = FakeWorld(paths, create_fails_for="NN docs-manager__instructions")
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "Drive quota exceeded" in output["reasons"][0]
    assert "run the same command again" in output["reasons"][0]
    assert output["done"][-1].startswith("create 'NN Agent State — docs-manager'")
    world.create_fails_for = None
    code, output = run_main(capsys, paths, world)
    assert code == 0 and output["done"][0].startswith("create 'NN docs-manager__instructions'")
    assert len([t for t, _ in world.files.values() if t == "NN Agent State — docs-manager"]) == 1


def test_existing_instructions_doc_is_kept_and_the_caller_is_told(paths, capsys):
    files = FakeWorld(paths).files | {"OLD": ("NN docs-manager__instructions", "edited by hand")}
    world = FakeWorld(paths, files=files)
    code, output = run_main(capsys, paths, world, "--no-start")
    assert code == 0 and output["instructions_doc_id"] == "OLD"
    assert paths.instructions("docs-manager").read_text() == "edited by hand"
    assert any("--instructions-md was not used" in warning for warning in output["warnings"])


def test_duplicate_doc_titles_stop_the_run(paths, capsys):
    files = FakeWorld(paths).files | {"A": ("NN Agent State — docs-manager", ""), "B": ("NN Agent State — docs-manager", "")}
    world = FakeWorld(paths, files=files)
    code, output = run_main(capsys, paths, world)
    assert code == 2 and "found 2 docs titled" in output["reasons"][0]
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
    files = FakeWorld(paths).files | {"OLD": ("NN docs-manager__instructions", escaped)}
    run_main(capsys, paths, FakeWorld(paths, files=files), "--no-start")
    assert paths.instructions("docs-manager").read_text() == "Run ~/NN/named_agent_start; cursor [HEADER]; a real \\n stays.\n"


def test_rerun_without_instructions_md_refreshes_the_export(paths, capsys):
    world = FakeWorld(paths)
    run_main(capsys, paths, world, "--no-start")
    world.files["DOC3"] = ("NN docs-manager__instructions", "edited in Drive")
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


def test_config_flag_points_at_another_drive_folder(paths, capsys, tmp_path):
    test_config = tmp_path / "nn-agents__test.json"
    test_config.write_text(json.dumps({"folder_id": "TESTFOLDER", "scratchpad_id": "SCRATCH"}))
    world = FakeWorld(paths)
    run_main(capsys, paths, world, "--dry-run", "--config", str(test_config))
    assert any(c[3:5] == ["list-folder", "TESTFOLDER"] for c in world.commands if len(c) > 4)
