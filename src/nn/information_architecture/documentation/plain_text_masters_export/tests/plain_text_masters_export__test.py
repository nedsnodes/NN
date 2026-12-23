import json
import os
import subprocess
from pathlib import Path

import pytest

from nn.information_architecture.documentation.plain_text_masters_export.plain_text_masters_export import (
    PLAIN_TEXT_MASTERS,
    MastersPaths,
    run_plain_text_masters_export_cli,
)

HEADER = "Index: [NN Agent Instructions](https://docs.google.com/document/d/AI/edit) · #edit\n\n\n"
HEADER_LINK = {"text": "NN Agent Instructions", "url": "https://docs.google.com/document/d/AI/edit"}
MERGE = ".agents/skills/merge/SKILL.md"
PROMPT = "src/nn/information_architecture/prose_review/cold_read/cold_read__defect_hunt__prompt.md"


def _source(relative: str) -> str:
    return f"---\nname: {relative}\n---\n\n```\ncode {{placeholder}}\n```\n"


class _NnGdocs:
    """Fake nn-gdocs: list-folder lists every master; read returns each master's read JSON."""

    def __init__(self, reads, files=None, fail=None, raise_on=None, garbage=None):
        self.reads, self.fail, self.raise_on, self.garbage, self.calls = reads, fail, raise_on, garbage, []
        self.files = files if files is not None else [{"id": f"id-{t}", "name": t} for t in PLAIN_TEXT_MASTERS]

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        command = argv[3]
        if command == self.raise_on:
            raise subprocess.TimeoutExpired(argv, 120)
        if command == self.garbage:
            return subprocess.CompletedProcess(argv, 0, stdout="Traceback: oops", stderr="")
        if command == self.fail:
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="API error 503")
        if command == "list-folder":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": self.files}), stderr="")
        if command == "read":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(self.reads[argv[4]]), stderr="")
        raise AssertionError(argv)


def _read(body: str, suggestions=(), links=(HEADER_LINK,)):
    return {"header_before_first_hr": HEADER, "text": HEADER + body, "suggestions": list(suggestions), "links": list(links)}


def _reads(overrides=None):
    reads = {f"id-{t}": _read(_source(r).rstrip("\n")) for t, r in PLAIN_TEXT_MASTERS.items()}  # the doc's text lacks the final newline
    for relative, read in (overrides or {}).items():
        title = next(t for t, r in PLAIN_TEXT_MASTERS.items() if r == relative)
        reads[f"id-{title}"] = read
    return reads


@pytest.fixture
def setup(tmp_path):
    paths = MastersPaths(home=tmp_path / "home")
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER"}))
    repo = tmp_path / "repo"
    for relative in PLAIN_TEXT_MASTERS.values():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(_source(relative))
    return paths, repo


def _run(setup, fake, extra, capsys):
    paths, repo = setup
    code = run_plain_text_masters_export_cli(["--repo-root", str(repo), *extra], paths=paths, run=fake)
    return code, json.loads(capsys.readouterr().out)


def test_matching_files_are_clean_byte_for_byte(setup, capsys):
    fake = _NnGdocs(_reads())
    code, out = _run(setup, fake, ["--check"], capsys)
    assert (code, out["output_state"], out["files"]) == (0, "clean", [])
    assert fake.calls[0][3:] == ["list-folder", "FOLDER"] and len(fake.calls) == 1 + len(PLAIN_TEXT_MASTERS)


def test_check_reports_a_differing_file_and_writes_nothing(setup, capsys):
    _paths, repo = setup
    fake = _NnGdocs(_reads({PROMPT: _read("New prompt text.")}))
    code, out = _run(setup, fake, ["--check"], capsys)
    assert (code, out["output_state"], out["files"], out["changed"]) == (1, "differs", [PROMPT], False)
    assert list(out["master_digests"]) == [PROMPT] and len(out["master_digests"][PROMPT]) == 12
    assert (repo / PROMPT).read_text() == _source(PROMPT)


def test_export_rewrites_the_file_atomically_with_a_final_newline_and_its_mode(setup, capsys):
    _paths, repo = setup
    (repo / PROMPT).chmod(0o640)
    fake = _NnGdocs(_reads({PROMPT: _read("New prompt text.")}))
    code, out = _run(setup, fake, [], capsys)
    assert (code, out["output_state"], out["changed"], out["files"], out["gate_approval_required"]) == (0, "exported", True, [PROMPT], False)
    assert (repo / PROMPT).read_text() == "New prompt text.\n" and (repo / PROMPT).stat().st_mode & 0o777 == 0o640
    assert sorted(p.name for p in (repo / PROMPT).parent.iterdir()) == sorted(
        Path(r).name for r in PLAIN_TEXT_MASTERS.values() if Path(r).parent == Path(PROMPT).parent
    )
    code, out = _run(setup, fake, [], capsys)  # nothing left to change: same success state
    assert (code, out["output_state"], out["changed"], out["files"]) == (0, "exported", False, [])


def test_dry_run_exits_as_the_real_run_and_writes_nothing(setup, capsys):
    _paths, repo = setup
    code, out = _run(setup, _NnGdocs(_reads({PROMPT: _read("New prompt text.")})), ["--dry-run"], capsys)
    assert (code, out["output_state"], out["dry_run"], out["changed"], out["files"]) == (0, "exported", True, True, [PROMPT])
    assert "would be rewritten" in out["reasons"][0] and (repo / PROMPT).read_text() == _source(PROMPT)


def test_a_failed_write_names_what_was_and_wasnt_rewritten_and_leaves_no_temp_file(setup, capsys, monkeypatch):
    _paths, repo = setup
    real_replace = os.replace

    def replace_failing_on_the_prompt(source, target):
        if str(target).endswith(PROMPT):
            raise OSError(28, "No space left on device")
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_failing_on_the_prompt)
    code, out = _run(setup, _NnGdocs(_reads({MERGE: _read("skill v2"), PROMPT: _read("prompt v2")})), [], capsys)
    assert code == 2 and "No space left" in out["reasons"][0]
    assert f"already rewritten: ['{MERGE}']" in out["reasons"][0] and f"not rewritten: ['{PROMPT}']" in out["reasons"][0]
    assert (repo / MERGE).read_text() == "skill v2\n" and (repo / PROMPT).read_text() == _source(PROMPT)
    assert sorted(p.name for p in (repo / PROMPT).parent.iterdir()) == sorted(
        Path(r).name for r in PLAIN_TEXT_MASTERS.values() if Path(r).parent == Path(PROMPT).parent
    )


def test_modes_are_exclusive():
    with pytest.raises(SystemExit) as exc:
        run_plain_text_masters_export_cli(["--check", "--dry-run"])
    assert exc.value.code == 2


@pytest.mark.parametrize("gate_file", [MERGE, "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__prompt.md"])
def test_a_gate_file_change_says_its_pr_needs_another_model_family(setup, capsys, gate_file):
    code, out = _run(setup, _NnGdocs(_reads({gate_file: _read("changed text")})), ["--check"], capsys)
    assert code == 1 and out["gate_approval_required"] is True
    assert f"{gate_file} is a merge-gate file: its PR also needs an approval from another model family" in out["reasons"][-1]


def test_a_change_outside_the_gate_needs_no_extra_approval(setup, capsys):
    code, out = _run(setup, _NnGdocs(_reads({PROMPT: _read("changed text")})), ["--check"], capsys)
    assert code == 1 and out["gate_approval_required"] is False


@pytest.mark.parametrize(
    "read, words",
    [
        (_read("text", suggestions=[{"type": "insertion", "ids": ["suggest.1"]}]), "pending suggestions"),
        (
            _read(
                "see [NN Goals](https://docs.google.com/document/d/G/edit)",
                links=[HEADER_LINK, {"text": "NN Goals", "url": "https://docs.google.com/document/d/G/edit"}],
            ),
            "hyperlink in its body",
        ),
        ({"header_before_first_hr": "", "text": "no rule here", "suggestions": [], "links": []}, "no horizontal rule"),
        (_read("  \n"), "empty body"),
    ],
)
def test_a_master_that_cant_be_exported_exits_2_and_writes_no_file(setup, capsys, read, words):
    _paths, repo = setup
    reads = _reads({PROMPT: read, MERGE: _read("would change")})  # the merge skill differs too, and must stay unwritten
    code, out = _run(setup, _NnGdocs(reads), [], capsys)
    assert code == 2 and words in out["reasons"][0]
    assert all((repo / r).read_text() == _source(r) for r in PLAIN_TEXT_MASTERS.values())


def test_a_markdown_link_typed_as_plain_text_is_kept(setup, capsys):
    _paths, repo = setup
    body = "see [x](https://example.com)"  # plain text in the doc: no Docs hyperlink, so read shows it as typed
    code, _out = _run(setup, _NnGdocs(_reads({PROMPT: _read(body)})), [], capsys)
    assert code == 0 and (repo / PROMPT).read_text() == body + "\n"


@pytest.mark.parametrize("files, words", [([], "no doc titled"), (None, "2 docs titled")])
def test_missing_or_duplicate_masters_exit_2(setup, capsys, files, words):
    all_files = [{"id": f"id-{t}", "name": t} for t in PLAIN_TEXT_MASTERS]
    if files is None:
        files = all_files + [{"id": "dup", "name": "NN merge SKILL.md__instructions"}]
    code, out = _run(setup, _NnGdocs(_reads(), files=files), [], capsys)
    assert code == 2 and words in out["reasons"][0]


def test_run_outside_a_checkout_exits_2(setup, capsys):
    _paths, repo = setup
    (repo / PROMPT).unlink()
    code, out = _run(setup, _NnGdocs(_reads()), [], capsys)
    assert code == 2 and "run this from the repo root" in out["reasons"][0]


@pytest.mark.parametrize("command", ["list-folder", "read"])
def test_nn_gdocs_failure_exits_2(setup, capsys, command):
    code, out = _run(setup, _NnGdocs(_reads(), fail=command), [], capsys)
    assert code == 2 and "API error 503" in out["reasons"][0]


def test_nn_gdocs_timeout_exits_2(setup, capsys):
    code, out = _run(setup, _NnGdocs(_reads(), raise_on="read"), [], capsys)
    assert code == 2 and "nn-gdocs read failed: TimeoutExpired" in out["reasons"][0]
    first_title = min(PLAIN_TEXT_MASTERS, key=PLAIN_TEXT_MASTERS.__getitem__)  # masters are read in file-path order
    assert f"reading the master {first_title}" in out["reasons"][0]


def test_nn_gdocs_non_json_output_exits_2(setup, capsys):
    code, out = _run(setup, _NnGdocs(_reads(), garbage="list-folder"), [], capsys)
    assert code == 2 and "nn-gdocs list-folder printed no JSON" in out["reasons"][0] and "Traceback: oops" in out["reasons"][0]


def test_missing_config_exits_2(tmp_path, capsys):
    code = run_plain_text_masters_export_cli(["--repo-root", str(tmp_path)], paths=MastersPaths(home=tmp_path), run=_NnGdocs({}))
    assert code == 2 and "can't read folder_id" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        run_plain_text_masters_export_cli(["--nope"])
    assert exc.value.code == 2


def test_map_points_at_files_in_this_repo():
    root = Path(__file__).resolve().parents[6]
    assert all((root / relative).is_file() for relative in PLAIN_TEXT_MASTERS.values())


MCP_INSTRUCTIONS = "src/nn_gdocs/nn_gdocs_mcp__instructions.md"
MCP_TITLE = "NN nn-gdocs MCP__instructions"


def _nn_gdocs_repo(tmp_path, text="old\n"):
    paths = MastersPaths(home=tmp_path / "home")
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER"}))
    repo = tmp_path / "nn-gdocs"
    (repo / MCP_INSTRUCTIONS).parent.mkdir(parents=True)
    (repo / MCP_INSTRUCTIONS).write_text(text)
    return paths, repo


def test_repo_nn_gdocs_exports_only_its_own_masters_into_that_checkout(tmp_path, capsys):
    paths, repo = _nn_gdocs_repo(tmp_path)
    fake = _NnGdocs({f"id-{MCP_TITLE}": _read("These are NN's Google Docs tools.")}, files=[{"id": f"id-{MCP_TITLE}", "name": MCP_TITLE}])
    code = run_plain_text_masters_export_cli(["--repo", "nn-gdocs", "--repo-root", str(repo)], paths=paths, run=fake)
    out = json.loads(capsys.readouterr().out)
    assert (code, out["files"]) == (0, [MCP_INSTRUCTIONS])
    assert (repo / MCP_INSTRUCTIONS).read_text() == "These are NN's Google Docs tools.\n"
    assert [call[3] for call in fake.calls] == ["list-folder", "read"]  # NN's masters are neither required nor read


def test_repo_nn_gdocs_outside_its_checkout_names_the_repo(tmp_path, capsys):
    paths, repo = _nn_gdocs_repo(tmp_path)
    (repo / MCP_INSTRUCTIONS).unlink()
    fake = _NnGdocs({f"id-{MCP_TITLE}": _read("x")}, files=[{"id": f"id-{MCP_TITLE}", "name": MCP_TITLE}])
    code = run_plain_text_masters_export_cli(["--repo", "nn-gdocs", "--repo-root", str(repo), "--check"], paths=paths, run=fake)
    assert code == 2 and "run this from the repo root of a checkout of nn-gdocs" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unknown_repo_is_a_usage_error():
    with pytest.raises(SystemExit) as exc:
        run_plain_text_masters_export_cli(["--repo", "nedsnodes"])
    assert exc.value.code == 2
