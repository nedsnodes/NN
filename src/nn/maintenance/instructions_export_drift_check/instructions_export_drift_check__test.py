import json
import subprocess
from pathlib import Path

import pytest

from nn.maintenance.instructions_export_drift_check.instructions_export_drift_check import (
    DriftPaths,
    find_duplicate_titles,
    run_instructions_export_drift_check_cli,
)

DOC_TEXT = "Run \\~/.local/bin/x with NN Maintenance\\_\\_hld.\n"
CLEAN_TEXT = "Run ~/.local/bin/x with NN Maintenance__hld.\n"


class _NnGdocs:
    """Fake nn-gdocs: list-folder returns files; export writes each doc's text."""

    def __init__(self, files, docs, fail_export=None):
        self.files, self.docs, self.fail_export, self.calls = files, docs, fail_export, []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        command = argv[3]
        if command == "list-folder":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"output_state": "ok", "files": self.files}), stderr="")
        if command == "export":
            doc_id, out = argv[4], Path(argv[argv.index("-o") + 1])
            if doc_id == self.fail_export:
                return subprocess.CompletedProcess(argv, 2, stdout="", stderr="API error 503")
            out.write_text(self.docs[doc_id])
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        raise AssertionError(argv)


def _paths(tmp_path: Path, folder_id="FOLDER") -> DriftPaths:
    paths = DriftPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": folder_id}))
    paths.mac_folder.mkdir(parents=True)
    return paths


def _files(*names):
    return [{"id": f"id-{name}", "name": f"NN {name}__instructions"} for name in names]


def _clean_masters(repo, repo_root, masters_paths, docs_account, run):
    return {"output_state": "clean", "files": []}


def _run(paths, fake, argv, capsys, hostname=lambda: "ned-box", masters_check=_clean_masters):
    code = run_instructions_export_drift_check_cli(argv, paths=paths, run=fake, hostname=hostname, masters_check=masters_check)
    return code, json.loads(capsys.readouterr().out)


def test_matching_copies_are_clean(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text(CLEAN_TEXT)
    (paths.mac_folder / "a__instructions.md").write_text(CLEAN_TEXT)
    fake = _NnGdocs(_files("a", "b") + [{"id": "x", "name": "NN Goals"}], {"id-a": DOC_TEXT})
    code, out = _run(paths, fake, [], capsys)
    assert (code, out["output_state"], out["checked_agents"]) == (0, "clean", ["a"])  # b has no copy, so it isn't exported
    assert fake.calls[0][3:] == ["list-folder", "FOLDER"]


def test_escaped_and_drifted_copies_are_reported_not_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text(DOC_TEXT)
    (paths.mac_folder / "a__instructions.md").write_text("old text\n")
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), [], capsys)
    assert (code, out["output_state"], out["dry_run"], out["changed"]) == (1, "drift", True, False)
    assert [(f["kind"], f["machine"]) for f in out["findings"]] == [("escaped", "ned-box"), ("content_drift", "mac")]
    assert "rerun with --apply" in out["reasons"][0]
    assert "nn-leader re-exports it on the Mac" in out["reasons"][1]
    assert (paths.ned_box_folder / "a__instructions.md").read_text() == DOC_TEXT


def test_apply_rewrites_only_ned_box_copies_and_keeps_previous(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = paths.ned_box_folder / "a__instructions.md"
    copy.write_text("old text\n")
    copy.chmod(0o600)
    (paths.mac_folder / "a__instructions.md").write_text("old text\n")
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["changed"], out["fixed"]) == (1, True, [str(copy)])
    assert copy.read_text() == CLEAN_TEXT and copy.stat().st_mode & 0o777 == 0o600
    assert copy.with_name("a__instructions.md.previous").read_text() == "old text\n"
    assert (paths.mac_folder / "a__instructions.md").read_text() == "old text\n"
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--apply"], capsys)
    assert [f["machine"] for f in out["findings"]] == ["mac"] and out["fixed"] == []


def test_duplicate_titles_are_flagged_and_not_compared(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("anything\n")
    files = [{"id": "1", "name": "NN a__instructions"}, {"id": "2", "name": "NN a__instructions"}]
    fake = _NnGdocs(files, {})
    code, out = _run(paths, fake, [], capsys)
    assert code == 1 and out["findings"] == [{"kind": "duplicate_title", "title": "NN a__instructions", "doc_ids": ["1", "2"]}]
    assert "look them up by ID" in out["reasons"][0]
    assert all(call[3] != "export" for call in fake.calls)


def test_export_failure_exits_2_and_says_what_was_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    for name in ("a", "b"):
        (paths.ned_box_folder / f"{name}__instructions.md").write_text("old\n")
    fake = _NnGdocs(_files("a", "b"), {"id-a": DOC_TEXT}, fail_export="id-b")
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["output_state"]) == (2, "error")
    assert "API error 503" in out["reasons"][0] and "already rewritten" in out["reasons"][0] and "a__instructions.md" in out["reasons"][0]


def test_empty_export_exits_2_without_rewriting(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": "  \n"}), ["--apply"], capsys)
    assert code == 2 and "is empty" in out["reasons"][0]
    assert (paths.ned_box_folder / "a__instructions.md").read_text() == "old\n"


@pytest.mark.parametrize("host", ["Mac", "Mac.local", "laptop.lan"])
def test_another_host_is_refused_before_reading_or_writing_anything(tmp_path, capsys, host):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    claude = tmp_path / ".claude" / "CLAUDE.md"
    claude.write_text("the Mac's own CLAUDE.md\n")
    fake = _NnGdocs([{"id": "nb", "name": "NN ned-box Claude CLAUDE.md__instructions"}], {"nb": "h\n---\nned-box text\n"})
    code, out = _run(paths, fake, ["--apply"], capsys, hostname=lambda: host)
    assert (code, out["output_state"]) == (2, "error") and "runs only on ned-box" in out["reasons"][0]
    assert fake.calls == [] and claude.read_text() == "the Mac's own CLAUDE.md\n"


@pytest.mark.parametrize("host", ["ned-box.lan", "NED-BOX"])
def test_ned_box_fqdn_or_any_case_counts_as_ned_box(tmp_path, capsys, host):
    code, out = _run(_paths(tmp_path), _NnGdocs([], {}), [], capsys, hostname=lambda: host)
    assert (code, out["output_state"]) == (0, "clean")


def test_missing_config_exits_2(tmp_path, capsys):
    code, out = _run(DriftPaths(home=tmp_path), _NnGdocs([], {}), [], capsys)  # on ned-box
    assert code == 2 and "can't read folder_id" in out["reasons"][0]


def test_find_duplicate_titles_sorted():
    files = [{"id": "b", "name": "X"}, {"id": "a", "name": "X"}, {"id": "c", "name": "Y"}]
    assert find_duplicate_titles(files) == [{"kind": "duplicate_title", "title": "X", "doc_ids": ["a", "b"]}]


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        run_instructions_export_drift_check_cli(["--nope"])
    assert exc.value.code == 2


def test_tool_level_masters_compare_their_mapped_copies(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    ned_box_claude = tmp_path / ".claude" / "CLAUDE.md"
    ned_box_claude.write_text("old\n")
    (paths.mac_folder / "gemini-GEMINI.md").write_text(CLEAN_TEXT)
    files = [
        {"id": "nb", "name": "NN ned-box Claude CLAUDE.md__instructions"},
        {"id": "g", "name": "NN agy GEMINI.md__instructions"},
        {"id": "mc", "name": "NN Mac Claude CLAUDE.md__instructions"},
    ]
    ruled = "Index: NN Agent Instructions\n\n---\n\n" + DOC_TEXT
    fake = _NnGdocs(files, {"nb": ruled, "g": ruled})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 1 and out["checked_agents"] == ["agy GEMINI.md", "ned-box Claude CLAUDE.md"]
    assert [(f["kind"], f["machine"]) for f in out["findings"]] == [("content_drift", "ned-box")]
    assert ned_box_claude.read_text() == CLEAN_TEXT and out["fixed"] == [str(ned_box_claude)]
    # the Mac CLAUDE.md copy hasn't been pushed yet: listed, not exported, not a finding
    assert out["unchecked"] == [str(paths.mac_folder / "claude-CLAUDE.md")]
    assert all(call[4] != "mc" for call in fake.calls if call[3] == "export")


def test_tool_level_master_is_not_looked_up_as_an_agent_copy(tmp_path, capsys):
    paths = _paths(tmp_path)
    # a stray file named like an agent copy of the master's title is ignored: the mapping decides the copy
    (paths.ned_box_folder / "ned-box Claude CLAUDE.md__instructions.md").write_text("stray\n")
    fake = _NnGdocs([{"id": "nb", "name": "NN ned-box Claude CLAUDE.md__instructions"}], {"nb": "h\n---\n" + DOC_TEXT})
    code, out = _run(paths, fake, [], capsys)
    assert (code, out["checked_agents"], out["unchecked"]) == (0, [], [str(tmp_path / ".claude" / "CLAUDE.md")])
    assert all(call[3] != "export" for call in fake.calls)


def test_tool_level_copy_holds_the_body_below_the_rule_and_ignores_trailing_spaces(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    copy = tmp_path / ".claude" / "CLAUDE.md"
    copy.write_text("# Rules  \n- Run \\~/x  \n- Keep it.")  # hard-break spaces, no final newline; escapes count as drift
    doc = "Index: NN Agent Instructions · #edit\n\n---\n\n# Rules\n- Run \\~/x\n- Keep it.\n"
    fake = _NnGdocs([{"id": "nb", "name": "NN ned-box Claude CLAUDE.md__instructions"}], {"nb": doc})
    code, out = _run(paths, fake, [], capsys)
    assert [f["kind"] for f in out["findings"]] == ["content_drift"]
    copy.write_text("# Rules  \n- Run ~/x  \n- Keep it.")
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["output_state"], out["fixed"]) == (0, "clean", [])
    copy.write_text("# Rules\n- Run ~/x\n- Changed.\n")
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 1 and copy.read_text() == "# Rules\n- Run ~/x\n- Keep it.\n"  # rewritten without the doc's header


def test_drifted_mac_tool_level_copy_says_to_export_only_the_body(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = paths.mac_folder / "codex-AGENTS.md"
    copy.write_text("old\n")
    doc = "Index: NN Agent Instructions\n\n---\n\nUse uv run.\n"
    fake = _NnGdocs([{"id": "cx", "name": "NN Mac Codex AGENTS.md__instructions"}], {"cx": doc})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["fixed"]) == (1, []) and copy.read_text() == "old\n"  # Mac copies are never rewritten here
    reason = out["reasons"][0]
    assert str(copy) in reason and "NN Mac Codex AGENTS.md__instructions" in reason and "below its first horizontal rule" in reason


def test_tool_level_doc_without_a_header_rule_exits_2_without_rewriting(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    copy = tmp_path / ".claude" / "CLAUDE.md"
    copy.write_text("old\n")
    fake = _NnGdocs([{"id": "nb", "name": "NN ned-box Claude CLAUDE.md__instructions"}], {"nb": "Index: header\nbody\n"})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 2 and "no horizontal rule" in out["reasons"][0] and "NN ned-box Claude CLAUDE.md__instructions" in out["reasons"][0]
    assert copy.read_text() == "old\n"


def test_a_prompt_differing_from_its_plain_text_master_is_a_finding_never_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    seen = []

    def masters(repo, repo_root, masters_paths, docs_account, run):
        seen.append((repo, repo_root, masters_paths.home, docs_account))
        return {"output_state": "differs", "files": ["src/nn/x/x__prompt.md"] if repo == "NN" else ["src/nn_gdocs/x__instructions.md"]}

    code, out = _run(paths, _NnGdocs([], {}), ["--apply"], capsys, masters_check=masters)
    assert seen == [("NN", tmp_path / "NN", tmp_path, "claude"), ("nn-gdocs", tmp_path / "Projects" / "nn-gdocs", tmp_path, "claude")]
    assert code == 1 and out["findings"] == [
        {"kind": "plain_text_master_drift", "machine": "ned-box", "repo": "NN", "file": str(tmp_path / "NN" / "src/nn/x/x__prompt.md")},
        {
            "kind": "plain_text_master_drift",
            "machine": "ned-box",
            "repo": "nn-gdocs",
            "file": str(tmp_path / "Projects" / "nn-gdocs" / "src/nn_gdocs/x__instructions.md"),
        },
    ]
    command = "'uv run --project ~/NN python -m nn.gdocs.plain_text_masters_export --repo {}' from a worktree of {}"
    assert command.format("NN", "NN") in out["reasons"][0] and command.format("nn-gdocs", "nn-gdocs") in out["reasons"][1]
    assert "open a PR" in out["reasons"][0] and "if the file is newer" in out["reasons"][0] and out["fixed"] == []


def test_a_failed_masters_check_exits_2_but_keeps_every_other_finding(tmp_path, capsys):
    from nn.gdocs.plain_text_masters_export.plain_text_masters_export import PlainTextMastersError

    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    (paths.mac_folder / "a__instructions.md").write_text("old\n")

    def masters(repo, repo_root, masters_paths, docs_account, run):
        if repo == "nn-gdocs":
            return {"output_state": "differs", "files": ["src/nn_gdocs/x__instructions.md"]}
        raise PlainTextMastersError("NN merge SKILL.md__instructions has pending suggestions")

    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--apply"], capsys, masters_check=masters)
    assert (code, out["output_state"]) == (2, "error")
    assert [(f["kind"], f["machine"]) for f in out["findings"]] == [
        ("content_drift", "ned-box"),
        ("content_drift", "mac"),
        ("plain_text_master_drift", "ned-box"),
    ]
    assert out["fixed"] == [str(paths.ned_box_folder / "a__instructions.md")] and out["checked_agents"] == ["a"]
    assert "--repo NN failed, so NN's plain-text master files went unchecked: NN merge SKILL.md__instructions has pending suggestions" in out["reasons"][-1]


def test_the_default_masters_check_reads_the_masters_through_nn_gdocs(tmp_path):
    from nn.gdocs.plain_text_masters_export.plain_text_masters_export import MastersPaths, PlainTextMastersError
    from nn.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": []}), stderr="")

    paths = MastersPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "F"}))
    with pytest.raises(PlainTextMastersError, match="no doc titled"):
        check_plain_text_masters("NN", tmp_path / "NN", paths, "claude", run)
    assert calls[0][3:] == ["list-folder", "F"]


def test_the_default_masters_check_never_writes_into_the_main_checkout(tmp_path):
    from nn.gdocs.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS, MastersPaths
    from nn.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters

    repo = tmp_path / "NN"
    for relative in PLAIN_TEXT_MASTERS.values():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text("file text\n")
    header = "Index: x · #edit\n\n\n"

    def run(argv, **kwargs):
        if argv[3] == "list-folder":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": [{"id": t, "name": t} for t in PLAIN_TEXT_MASTERS]}), stderr="")
        read = {"header_before_first_hr": header, "text": header + "master text", "suggestions": [], "links": []}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(read), stderr="")

    paths = MastersPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "F"}))
    result = check_plain_text_masters("NN", repo, paths, "claude", run)
    assert sorted(result["files"]) == sorted(PLAIN_TEXT_MASTERS.values())
    assert all((repo / relative).read_text() == "file text\n" for relative in PLAIN_TEXT_MASTERS.values())


def test_the_default_masters_check_passes_the_repo_through(tmp_path):
    from nn.gdocs.plain_text_masters_export.plain_text_masters_export import NN_GDOCS_PLAIN_TEXT_MASTERS, MastersPaths
    from nn.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters

    repo = tmp_path / "Projects" / "nn-gdocs"
    for relative in NN_GDOCS_PLAIN_TEXT_MASTERS.values():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text("file text\n")
    header = "Index: x · #edit\n\n\n"
    reads = []

    def run(argv, **kwargs):
        if argv[3] == "list-folder":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": [{"id": t, "name": t} for t in NN_GDOCS_PLAIN_TEXT_MASTERS]}), stderr="")
        reads.append(argv[4])
        read = {"header_before_first_hr": header, "text": header + "master text", "suggestions": [], "links": []}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(read), stderr="")

    paths = MastersPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "F"}))
    result = check_plain_text_masters("nn-gdocs", repo, paths, "claude", run)
    assert result["files"] == ["src/nn_gdocs/nn_gdocs_mcp__instructions.md"] and reads == list(NN_GDOCS_PLAIN_TEXT_MASTERS)
