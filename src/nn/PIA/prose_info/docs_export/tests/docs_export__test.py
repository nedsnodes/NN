"""Tests of docs_export against section 1 of prose_info__contract. nn-gdocs is a fake program, passed in the ways the contract names."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.docs_export.docs_export import (
    DocsExportError,
    export_docs,
    load_export_config,
    rewrite_links,
    run_docs_export_cli,
    verify_export_gate,
)

MANIFEST = "src/nn/PIA/prose_info/docs_export/docs_export_manifest.json"
A, B, AGENTS = "DOC_A_1234567890123", "DOC_B_1234567890123", "DOC_AGENTS_12345678"
PRIVATE = "DOC_PRIVATE_1234567"
DOC_URL = "https://docs.google.com/document/d/"

FAKE_NN_GDOCS = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "calls.jsonl", "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
command, doc_id, *options = sys.argv[3:]
doc = json.loads((here / "docs.json").read_text())[doc_id]
if command in doc.get("fails", []):
    print("no access", file=sys.stderr)
    sys.exit(2)
if "refuses" in doc:
    print(json.dumps({{"output_state": "refused", "mode_reason": "x" * 500, "reasons": doc["refuses"]}}))
    sys.exit(1)
if "prints" in doc:
    sys.exit(print(doc["prints"]))
if command == "read" and not options:
    print(json.dumps({{"title": "T", "text": "", "links": [], "suggestions": doc.get("suggestions", [])}}))
elif options == ["--pending-suggestions", "apply"]:
    mode = doc.get("export_mode", "docs_suggestions_applied")
    print(json.dumps({{"export_mode": mode, "markdown": doc["markdown"], "applied_suggestion_ids": doc.get("ids", [])}}))
elif options == ["--pending-suggestions", "exclude"]:
    print(json.dumps({{"export_mode": "docs_accepted", "markdown": doc.get("accepted", doc["markdown"])}}))
else:
    sys.exit("a call that the contract does not name")
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def snapshot(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def make_fake(folder: Path, docs: dict[str, dict[str, Any]], name: str = "nn-gdocs") -> Path:
    write(folder / "docs.json", json.dumps(docs))
    fake = write(folder / name, FAKE_NN_GDOCS.format(python=sys.executable))
    fake.chmod(0o755)
    return fake


def calls_to(fake: Path) -> list[list[str]]:
    log = fake.parent / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Setup:
    """A repo, a config and a fake nn-gdocs, and the command run on them."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.tmp, self.capsys = tmp_path, capsys
        self.repo = tmp_path / "repo"
        self.config = tmp_path / "config.json"
        write(self.repo / "AGENTS.md", "# Agents\n")
        self.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md"})
        self.docs({A: {"markdown": "# A\n"}, B: {"markdown": "# B\n"}})

    def configure(self, doc_export_map: dict[str, str], **fields: Any) -> None:
        write(self.config, json.dumps({"account": "claude", "doc_export_map": doc_export_map, **fields}))

    def docs(self, docs: dict[str, dict[str, Any]]) -> None:
        self.fake = make_fake(self.tmp / "bin", docs)

    def manifest(self, *paths: str, **more: Any) -> None:
        write(self.repo / MANIFEST, json.dumps({"files": {path: {"applied_suggestion_ids": []} for path in paths}, **more}))

    def file(self, path: str) -> str:
        return (self.repo / path).read_text(encoding="utf-8")

    def run(self, *arguments: str, fake: bool = True) -> tuple[int, dict[str, Any]]:
        options = ["--repo-root", str(self.repo), "--config", str(self.config)]
        if fake:
            options += ["--nn-gdocs-bin", str(self.fake)]
        code = run_docs_export_cli([*options, *arguments])
        captured = self.capsys.readouterr()
        self.printed = captured.out + captured.err
        output = json.loads(captured.out)
        if code == 2:
            assert output["output_state"] == "error"
            assert output["reasons"]
            assert captured.err.strip()
        return code, output

    def run_process(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """The command as a caller runs it. It must never print a traceback."""
        command = [sys.executable, "-m", "nn.PIA.prose_info.docs_export"]
        options = ["--repo-root", str(self.repo), "--config", str(self.config), "--nn-gdocs-bin", str(self.fake)]
        done = subprocess.run([*command, *options, *arguments], check=False, capture_output=True, text=True, timeout=60)
        has_traceback = "Traceback" in done.stderr
        assert not has_traceback
        output = json.loads(done.stdout)
        if done.returncode == 2:
            assert output["output_state"] == "error" and output["reasons"] and done.stderr.strip()
        return done.returncode, output


@pytest.fixture
def setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Setup:
    return Setup(tmp_path, capsys)


# Finding nn-gdocs (1.1)


@pytest.fixture
def places(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A working fake in each place where the command looks."""
    docs = {A: {"markdown": "# A\n"}, B: {"markdown": "# B\n"}}
    home = setup.tmp / "home"
    fakes = {
        "option": make_fake(setup.tmp / "option", docs),
        "variable": make_fake(setup.tmp / "variable", docs),
        "home": make_fake(home / ".local/share/nn-gdocs-venv/bin", docs),
        "PATH": make_fake(setup.tmp / "on_path", docs),
    }
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NN_GDOCS_BIN", str(fakes["variable"]))
    monkeypatch.setenv("PATH", str(fakes["PATH"].parent))
    return fakes


@pytest.mark.parametrize("expected", ["option", "variable", "home", "PATH"])
def test_nn_gdocs_is_looked_for_in_the_promised_order(setup: Setup, places: dict[str, Path], monkeypatch: pytest.MonkeyPatch, expected: str) -> None:
    arguments = ["--export"]
    if expected == "option":
        arguments += ["--nn-gdocs-bin", str(places["option"])]
    if expected in ("home", "PATH"):
        monkeypatch.delenv("NN_GDOCS_BIN")
    if expected == "PATH":
        places["home"].unlink()
    assert setup.run(*arguments, fake=False)[0] == 0
    assert [place for place, fake in places.items() if calls_to(fake)] == [expected]


@pytest.mark.parametrize("named_by", ["option", "variable"])
def test_a_named_nn_gdocs_that_is_missing_is_an_error_with_no_fallback(
    setup: Setup, places: dict[str, Path], monkeypatch: pytest.MonkeyPatch, named_by: str
) -> None:
    before = snapshot(setup.repo)
    arguments = ["--export"]
    if named_by == "option":
        arguments += ["--nn-gdocs-bin", str(setup.tmp / "gone")]
    else:
        monkeypatch.setenv("NN_GDOCS_BIN", str(setup.tmp / "gone"))
    assert setup.run(*arguments, fake=False)[0] == 2
    assert not any(calls_to(fake) for fake in places.values())
    assert snapshot(setup.repo) == before


def test_no_nn_gdocs_anywhere_is_an_error_for_export_but_not_for_the_gate_alone(setup: Setup, places: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NN_GDOCS_BIN")
    places["home"].unlink()
    places["PATH"].unlink()
    setup.manifest()
    assert setup.run("--export", fake=False)[0] == 2
    assert setup.run("--verify-gate", "--check-drive-suggestions", fake=False)[0] == 2
    assert setup.run("--verify-gate", fake=False)[0] == 0


# The config (1.1)


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--no-such-option"], 2)])
def test_help_exits_0_and_a_bad_argument_2_with_no_json(setup: Setup, arguments: list[str], code: int) -> None:
    with pytest.raises(SystemExit) as stopped:
        setup.run(*arguments)
    assert stopped.value.code == code and not setup.capsys.readouterr().out.startswith("{")


def test_neither_export_nor_verify_gate_is_an_error(setup: Setup) -> None:
    assert setup.run()[0] == 2


NULL = "null"  # a field that is there and null; None leaves the field out


@pytest.mark.parametrize(
    "change",
    [
        {"account": None},
        {"account": 5},
        {"account": ""},
        {"doc_export_map": None},
        {"doc_export_map": {}},
        {"doc_export_map": [A]},
        {"doc_export_map": {A: 5}},
        {"doc_export_map": {"": "src/nn/a.md"}},
        {"doc_export_map": {A: "src/nn/a.md", B: "src/nn/a.md"}},
        {"doc_export_map": {A: "docs/a.md"}},
        {"redirect_map": [B]},
        {"redirect_map": {B: 5}},
        {"drive_only_ids": "one"},
        {"drive_only_ids": [5]},
        {"retired_files": "one"},
        {"retired_files": [5]},
        {"retired_files": ["src/nn/a.md"]},
        {"accepted_only_files": "one"},
        {"accepted_only_files": [5]},
        {"never_overwrite_files": "one"},
        {"never_overwrite_files": [5]},
        {"forbidden_substrings": "one"},
        {"forbidden_substrings": [""]},
        {"forbidden_substrings": [123]},
        {"forbidden_substrings": {}},
        {"forbidden_substrings": NULL},
    ],
    ids=str,
)
def test_a_bad_config_is_an_error_and_changes_nothing(setup: Setup, change: dict[str, Any]) -> None:
    fields = {"account": "claude", "doc_export_map": {A: "src/nn/a.md"}, **change}
    write(setup.config, json.dumps({name: None if value is NULL else value for name, value in fields.items() if value is not None}))
    before = snapshot(setup.repo)
    code, output = setup.run("--export")
    assert (code, snapshot(setup.repo)) == (2, before)
    (field,) = change
    assert any(field in reason for reason in output["reasons"])
    if change == {"doc_export_map": {A: "docs/a.md"}}:
        assert any("docs/a.md" in reason for reason in output["reasons"])
    with pytest.raises(DocsExportError):
        load_export_config(setup.config)


@pytest.mark.parametrize("content", [None, "{", '["not an object"]'])
def test_a_config_that_is_missing_or_no_object_is_named(setup: Setup, content: str | None) -> None:
    setup.config.unlink()
    if content is not None:
        write(setup.config, content)
    code, output = setup.run("--export")
    assert code == 2 and any(str(setup.config) in reason for reason in output["reasons"])


def test_unknown_config_fields_are_ignored(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, something_new=[1])
    assert setup.run("--export")[0] == 0


def test_config_fields_are_attributes_with_the_promised_defaults(setup: Setup) -> None:
    config = load_export_config(setup.config)
    assert config.account == "claude"
    assert config.doc_export_map == {A: "src/nn/a.md", B: "src/nn/sub/b.md"}
    assert list(config.accepted_only_files) == ["AGENTS.md"]
    assert list(config.never_overwrite_files) == ["README.md"]


def test_the_gate_alone_runs_without_a_config_but_not_with_a_bad_one(setup: Setup) -> None:
    setup.manifest()
    setup.config.unlink()
    assert setup.run("--verify-gate")[0] == 0
    write(setup.repo / "src/nn/a.md", "[Gone](./gone.md)\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert code == 1 and any("src/nn/a.md" in reason for reason in output["reasons"])
    assert setup.run("--verify-gate", "--check-drive-suggestions")[0] == 2
    assert setup.run("--export")[0] == 2
    write(setup.config, "{")
    assert setup.run("--verify-gate")[0] == 2


# What --export changes (1.2)


def test_export_writes_the_docs_and_the_manifest_and_nothing_else(setup: Setup) -> None:
    git = ["git", "-C", str(setup.repo), "-c", "user.name=t", "-c", "user.email=t"]
    write(setup.repo / "src/nn/a.md", "# Old\n")
    write(setup.repo / "src/nn/code.py", "x = 1\n")
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "first"], check=True)
    git_before = snapshot(setup.repo / ".git")
    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md"}, retired_files=["src/nn/old.md", "src/nn/never_there.md"])
    setup.docs({A: {"markdown": "# A\n", "ids": ["suggest.b", "suggest.a"]}, B: {"markdown": "# B\n"}})

    code, output = setup.run("--export")

    assert (code, output["output_state"]) == (0, "ok")
    assert snapshot(setup.repo / ".git") == git_before
    files = {path: text for path, text in snapshot(setup.repo).items() if not path.startswith(".git/")}
    manifest = json.loads(files.pop(MANIFEST))
    assert files == {"AGENTS.md": b"# Agents\n", "src/nn/a.md": b"# A\n", "src/nn/code.py": b"x = 1\n", "src/nn/sub/b.md": b"# B\n"}
    assert manifest["files"] == {
        "src/nn/a.md": {"applied_suggestion_ids": ["suggest.a", "suggest.b"]},
        "src/nn/sub/b.md": {"applied_suggestion_ids": []},
    }
    assert output["export"]["exported_count"] == 2
    assert output["export"]["removed_retired_files"] == ["src/nn/old.md"]


def test_export_asks_only_for_reads_with_the_account_first(setup: Setup) -> None:
    setup.run("--export")
    calls = calls_to(setup.fake)
    for doc_id in (A, B):
        assert ["-a", "claude", "export", doc_id, "--pending-suggestions", "apply"] in calls
    assert {(call[0], call[1]) for call in calls} == {("-a", "claude")}
    assert {call[2] for call in calls} <= {"export", "read"}


@pytest.mark.parametrize(
    "problem", [{"fails": ["export"]}, {"export_mode": "docs_accepted_only"}, {"markdown": None}, {"prints": "{bad"}, {"prints": "[1, 2]"}], ids=str
)
def test_when_the_last_doc_cannot_be_read_nothing_has_changed(setup: Setup, problem: dict[str, Any]) -> None:
    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md"}, retired_files=["src/nn/old.md"])
    setup.docs({A: {"markdown": "# New\n"}, B: {"markdown": "# B\n", **problem}})
    write(setup.repo / "src/nn/a.md", "# Old\n")
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    setup.manifest("src/nn/a.md")
    before = snapshot(setup.repo)
    assert setup.run("--export")[0] == 2
    assert snapshot(setup.repo) == before


@pytest.mark.parametrize(
    "problem, words",
    [({"fails": ["export"]}, "no access"), ({"refuses": ["the doc is locked", "Nothing was written."]}, "the doc is locked; Nothing was written.")],
    ids=str,
)
def test_the_reason_says_why_nn_gdocs_failed(setup: Setup, problem: dict[str, Any], words: str) -> None:
    setup.docs({A: {"markdown": "# A\n"}, B: {"markdown": "# B\n", **problem}})
    code, output = setup.run("--export")
    assert code == 2 and any(all(part in reason for part in words.split("; ")) for reason in output["reasons"])


def test_accepted_only_and_never_overwrite_files_are_never_written(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md", AGENTS: "AGENTS.md", B: "README.md"})
    setup.docs({A: {"markdown": "# A\n"}, AGENTS: {"markdown": "# New\n"}, B: {"markdown": "# New\n"}})
    write(setup.repo / "README.md", "# Manifesto\n")
    assert setup.run("--export")[0] == 0
    assert (setup.file("AGENTS.md"), setup.file("README.md")) == ("# Agents\n", "# Manifesto\n")
    assert list(json.loads(setup.file(MANIFEST))["files"]) == ["src/nn/a.md"]


@pytest.mark.parametrize("field", ["accepted_only_files", "never_overwrite_files"])
def test_a_retired_file_is_deleted_even_if_another_list_has_it(setup: Setup, field: str) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"], **{field: ["src/nn/old.md"]})
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    code, output = setup.run("--export")
    assert (code, output["export"]["removed_retired_files"]) == (0, ["src/nn/old.md"])
    assert not (setup.repo / "src/nn/old.md").exists()


def test_the_same_docs_give_the_same_manifest(setup: Setup) -> None:
    assert setup.run("--export")[0] == 0
    first = snapshot(setup.repo)
    assert setup.run("--export")[0] == 0
    assert snapshot(setup.repo) == first


def test_a_doc_taken_out_of_the_map_keeps_its_file_and_the_gate_reports_it(setup: Setup) -> None:
    setup.run("--export")
    setup.configure({A: "src/nn/a.md"})
    code, output = setup.run("--export")
    assert (code, output["output_state"]) == (1, "gate_failed")
    assert setup.file("src/nn/sub/b.md") == "# B\n"
    assert any("src/nn/sub/b.md" in error for error in output["gate"]["errors"])


def test_files_stay_written_when_the_gate_fails_on_a_link_to_a_retired_file(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"])
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    setup.docs({A: {"markdown": "[Old](./old.md)\n"}})
    code, output = setup.run("--export")
    assert (code, output["output_state"]) == (1, "gate_failed")
    assert setup.file("src/nn/a.md") == "[Old](./old.md)\n"
    assert any("src/nn/a.md" in reason for reason in output["reasons"])


def test_export_always_checks_against_drive_and_an_unfinished_check_is_an_error(setup: Setup) -> None:
    assert setup.run("--export")[0] == 0
    assert {call[3] for call in calls_to(setup.fake) if call[2] == "read"} == {A, B}
    setup.docs({A: {"markdown": "# A\n"}, B: {"markdown": "# B\n", "fails": ["read"]}})
    assert setup.run("--export")[0] == 2


def test_the_gate_alone_changes_nothing(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"])
    write(setup.repo / "src/nn/a.md", "# Old\n")
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    setup.manifest("src/nn/a.md", "src/nn/old.md")
    before = snapshot(setup.repo)
    assert setup.run("--verify-gate")[0] == 0
    assert setup.run("--verify-gate", "--check-drive-suggestions")[0] == 0
    assert snapshot(setup.repo) == before
    setup.manifest()
    before = snapshot(setup.repo)
    assert setup.run("--verify-gate")[0] == 1
    assert snapshot(setup.repo) == before


# The Markdown it writes (1.3)


def rewrite(markdown: str, from_path: str = "src/nn/x/from.md", **more: Any) -> str:
    paths = {A: "src/nn/x/near.md", B: "top.md", AGENTS: "src/nn/y/docs/far.md"}
    return rewrite_links(markdown, from_repo_rel=from_path, doc_export_map=paths, redirect_map={"DOC_OLD_12345678901": "src/nn/x/near.md"}, **more)


def link_goes_to(markdown: str, from_path: str = "src/nn/x/from.md") -> str:
    (target,) = re.findall(r"\]\(([^)]*)\)", markdown)
    return os.path.normpath(os.path.join(os.path.dirname(from_path), target))


@pytest.mark.parametrize("from_path", ["src/nn/x/from.md", "from.md", "src/nn/z/docs/from.md"])
@pytest.mark.parametrize(
    "doc_id, path", [(A, "src/nn/x/near.md"), (B, "top.md"), (AGENTS, "src/nn/y/docs/far.md"), ("DOC_OLD_12345678901", "src/nn/x/near.md")]
)
def test_a_link_to_an_exported_or_redirected_doc_becomes_relative(from_path: str, doc_id: str, path: str) -> None:
    out = rewrite(f"See [The Doc]({DOC_URL}{doc_id}/edit).\n", from_path)
    assert out.startswith("See [The Doc](") and out.endswith(").\n")
    assert link_goes_to(out, from_path) == path


def test_a_link_to_a_doc_that_is_exported_and_redirected_goes_to_its_exported_file() -> None:
    link = f"[The Doc]({DOC_URL}{A}/edit)\n"
    out = rewrite_links(link, from_repo_rel="src/nn/x/from.md", doc_export_map={A: "src/nn/x/near.md"}, redirect_map={A: "top.md"})
    assert link_goes_to(out) == "src/nn/x/near.md"


@pytest.mark.parametrize(
    "address",
    [
        f"{DOC_URL}{A}/edit#heading=h.abc",
        f"{DOC_URL}{A}/edit?tab=t.0",
        f"{DOC_URL}{A}/edit?tab=t.0#heading=h.abc",
        f"{DOC_URL}{A}",
        f"https://www.google.com/url?q={DOC_URL}{A}/edit&sa=D",
        f"https://www.google.com/url?q=https%3A%2F%2Fdocs.google.com%2Fdocument%2Fd%2F{A}%2Fedit",
    ],
)
def test_heading_tab_and_google_redirect_are_dropped_from_a_link(address: str) -> None:
    assert link_goes_to(rewrite(f"[The Doc]({address})\n")) == "src/nn/x/near.md"


WAYS_TO_LINK = {
    "a link": "See [My Doc](URL) now.\n",
    "in a table": "| Doc | Use |\n| --- | --- |\n| [My Doc](URL) | x |\n",
    "in code marks": "Write `[My Doc](URL)` now.\n",
    "brackets in the text": "See [My [old] Doc](URL) now.\n",
    "escaped brackets in the text": "See [My \\[old\\] Doc](URL) now.\n",
    "code marks in the text": "See [`My` Doc](URL) now.\n",
}


@pytest.mark.parametrize("markdown", WAYS_TO_LINK.values(), ids=WAYS_TO_LINK.keys())
def test_every_way_to_link_an_exported_doc_becomes_relative(markdown: str) -> None:
    out = rewrite(markdown.replace("URL", f"{DOC_URL}{A}/edit"))
    before, after = markdown.split("URL")
    assert out.startswith(before) and out.endswith(after)
    assert os.path.normpath(os.path.join("src/nn/x", out[len(before) : -len(after)])) == "src/nn/x/near.md"


@pytest.mark.parametrize(
    "address", [f"{DOC_URL}{PRIVATE}/edit", f"https://www.google.com/url?q={DOC_URL}{PRIVATE}/edit", f"https://drive.google.com/file/d/{PRIVATE}/view"]
)
@pytest.mark.parametrize("markdown", WAYS_TO_LINK.values(), ids=WAYS_TO_LINK.keys())
def test_every_way_to_link_a_private_doc_becomes_its_text(markdown: str, address: str) -> None:
    out = rewrite(markdown.replace("URL", address), drive_only_ids=frozenset({PRIVATE}))
    assert PRIVATE not in out
    assert "google" not in out
    assert "Doc (Drive only)" in out
    assert "](" not in out


ADDRESS_FORMS = [
    "https://drive.google.com/file/d/ID/view?pli=1",
    "https://drive.google.com/open?id=ID",
    "https://drive.google.com/uc?export=download&id=ID",
    "https://drive.google.com/drive/folders/ID",
    "https://drive.google.com/drive/u/0/folders/ID",
    "https://docs.google.com/spreadsheets/d/ID/edit",
    "https://docs.google.com/spreadsheets/u/1/d/ID/edit",
    "https://docs.google.com/document/u/1/d/ID/edit",
    "https://docs.google.com/a/example.com/document/d/ID/edit",
    "https://docs.google.com/document/d/e/ID/pub",
]


@pytest.mark.parametrize("address", [form.replace("ID", "FILE_ID_1234567890") for form in ADDRESS_FORMS])
def test_every_address_of_a_drive_item_is_made_text_in_a_link_and_fails_the_gate_when_bare(setup: Setup, address: str) -> None:
    out = rewrite(f"Icon [Balloons.PNG]({address}) and [Ref Icon][r1].\n\n[r1]: {address}\n")
    assert out == "Icon Balloons.PNG (Drive only) and Ref Icon (Drive only).\n"
    write(setup.repo / "src/nn/a.md", f"# A\n\nSee {address}\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, "src/nn/a.md"), "FILE_ID_1234567890" in setup.printed) == (1, True, False)


@pytest.mark.parametrize("form", ["https://docs.google.com/document/u/1/d/ID/edit", "https://docs.google.com/a/example.com/document/d/ID/edit"])
def test_an_exported_doc_is_known_by_other_forms_of_its_address(form: str) -> None:
    assert link_goes_to(rewrite(f"[The Doc]({form.replace('ID', A)}#heading=h.1)\n")) == "src/nn/x/near.md"


def test_the_ids_of_all_unlisted_docs_in_one_file_are_collected() -> None:
    one, two, bare = "DOC_ONE_1234567890", "DOC_TWO_1234567890", "DOC_BARE_1234567890"
    listed = " ".join(f"[Listed]({DOC_URL}{doc_id}/edit)" for doc_id in (A, "DOC_OLD_12345678901", PRIVATE))
    definition = f"[t]: https://www.google.com/url?q={DOC_URL}{two}/edit"
    unlisted: set[str] = set()
    out = rewrite(
        f"[One]({DOC_URL}{one}/edit), [Two][t], {listed} and {DOC_URL}{bare}/edit\n\n{definition}\n",
        drive_only_ids=frozenset({PRIVATE}),
        unlisted_ids_out=unlisted,
    )
    assert unlisted == {one, two}
    assert out.startswith("One (Drive only), Two (Drive only), ")


def test_a_reference_link_to_a_private_doc_loses_its_definition() -> None:
    out = rewrite(f"See [My Doc][d] now.\n\n[d]: {DOC_URL}{PRIVATE}/edit\n")
    assert "See My Doc (Drive only) now." in out
    assert PRIVATE not in out and "[d]" not in out


def test_a_doc_that_is_exported_and_drive_only_is_drive_only() -> None:
    assert rewrite(f"[My Doc]({DOC_URL}{A}/edit)\n", drive_only_ids=frozenset({A})) == "My Doc (Drive only)\n"


def test_a_bare_address_becomes_the_path_only_for_an_exported_or_redirected_doc() -> None:
    for doc_id in (A, "DOC_OLD_12345678901"):
        out = rewrite(f"See {DOC_URL}{doc_id}/edit now.\n")
        path = out.removeprefix("See ").removesuffix(" now.\n")
        assert os.path.normpath(os.path.join("src/nn/x", path)) == "src/nn/x/near.md"
    bare = f"See {DOC_URL}{PRIVATE}/edit now.\n"
    assert rewrite(bare) == bare


def test_a_bare_private_address_reaches_the_file_and_the_gate_rejects_it(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, drive_only_ids=[PRIVATE])
    setup.docs({A: {"markdown": f"See {DOC_URL}{PRIVATE}/edit now.\n"}})
    assert setup.run("--export")[0] == 1


def test_all_other_text_stays_the_same() -> None:
    text = "#  Title \n\n\n* a\n- b  \n\n```\n<x> [w](https://example.com/a?b=1#c)\n```\n| a |\n|---|\n\\* 5 \u2028é\n"
    assert rewrite(text) == text


@pytest.mark.parametrize("ending", ["", "\n", "\n\n\n"])
def test_a_file_ends_with_exactly_one_newline(setup: Setup, ending: str) -> None:
    setup.docs({A: {"markdown": f"# A{ending}"}, B: {"markdown": "# B\n"}})
    setup.run("--export")
    assert setup.file("src/nn/a.md") == "# A\n"


# The gate (1.4)

SECRETS = {
    "Google Doc": f"{DOC_URL}abcdefghij12345/edit",
    "Drive item": "https://drive.google.com/open?id=abcdefghij12345",
    "spreadsheet": "https://docs.google.com/spreadsheets/d/abcdefghij12345/edit",
    "Users": "/Users/alice/x",
    "Volumes": "/Volumes/9disk/x",
    "home in capitals": "/HOME/bob/x",
    "home": "/home/_bob/x",
    "Claude Code Users": "-Users-alice-x",
    "Claude Code Volumes": "-Volumes-disk-x",
    "Claude Code home": "-home-bob-x",
    "email": "alice+tag@example.com",
    "email in capitals": "ALICE@EXAMPLE.COM",
    "another noreply address": "noreply@example.com",
    "Claude Code home with a dot": "-home-bob.smith-NN",
    "forbidden text": "hUsH-hush",
}


def found_on_line_3(output: dict[str, Any], path: str) -> bool:
    return any(path in error and re.search(r"\b3\b", error.replace(path, "")) for error in output["gate"]["errors"])


@pytest.mark.parametrize("secret", SECRETS.values(), ids=SECRETS.keys())
@pytest.mark.parametrize("place", ["file", "AGENTS.md", "manifest"])
def test_a_secret_fails_the_gate_and_is_located_but_never_repeated(setup: Setup, secret: str, place: str) -> None:
    setup.configure({A: "src/nn/a.md"}, forbidden_substrings=["Hush-Hush"])
    write(setup.repo / "src/nn/a.md", "# A\n")
    setup.manifest("src/nn/a.md")
    path = {"file": "src/nn/a.md", "AGENTS.md": "AGENTS.md", "manifest": MANIFEST}[place]
    if place == "manifest":
        write(setup.repo / path, f'{{"files": {{"src/nn/a.md": {{"applied_suggestion_ids": []}}}},\n\n"note": "see {secret} now"}}\n')
    else:
        write(setup.repo / path, f"# A\n\nsee {secret} now\n")
    code, output = setup.run("--verify-gate")
    assert (code, output["output_state"], output["gate"]["ok"]) == (1, "gate_failed", False)
    assert found_on_line_3(output, path)
    assert secret.lower() not in setup.printed.lower()


ALLOWED = {
    "an ID of 14 characters": f"{DOC_URL}abcdefghij1234/edit",
    "path placeholders": "/Users/... and /Volumes/<name> and /home/...",
    "a path with no name": 'search with -S "/Users/"',
    "Claude Code placeholder": "-Users-USER-x and -home-NAME-x",
    "words with hyphens": "agy-print-prompt and re-home-ed",
    "noreply address": "noreply@anthropic.com and NOREPLY@ANTHROPIC.COM",
    "a link to a page that exists": "[B](./sub/b.md) and [B](sub/b.md#part)",
    "a link to another kind of file": "[Icon](./gone.png)",
    "a link to a web page": "[Web](https://example.com/gone.md)",
    "a placeholder link in code marks": "`[Title](url)` and `[Title](https://...)`",
    "an ordinary bullet": "- a # b",
}


@pytest.mark.parametrize("text", ALLOWED.values(), ids=ALLOWED.keys())
def test_text_that_only_looks_like_a_problem_passes(setup: Setup, text: str) -> None:
    write(setup.repo / "src/nn/a.md", f"# A\n\n{text}\n")
    write(setup.repo / "src/nn/sub/b.md", "# B\n\n## part\n")
    setup.manifest("src/nn/a.md", "src/nn/sub/b.md")
    assert setup.run("--verify-gate")[1]["gate"]["errors"] == []


@pytest.mark.parametrize(
    "text",
    [
        "[Gone](./gone.md)",
        "[Gone](gone.md#part)",
        "x [+SUGGESTED_INS:new] y",
        "x [-SUGGESTED_DEL:old] y",
        "- ## Heading",
        "* # Heading",
        "[Title](url)",
        "[Title](https://...)",
    ],
)
def test_broken_markdown_fails_the_gate_and_names_the_file(setup: Setup, text: str) -> None:
    write(setup.repo / "src/nn/a.md", f"# A\n\n{text}\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert code == 1
    assert any("src/nn/a.md" in error for error in output["gate"]["errors"])


@pytest.mark.parametrize("problem", ["missing", "unreadable", "lists a missing file", "lacks a file"])
def test_a_manifest_that_does_not_match_fails_the_gate(setup: Setup, problem: str) -> None:
    write(setup.repo / "src/nn/a.md", "# A\n")
    if problem == "unreadable":
        write(setup.repo / MANIFEST, "{")
    elif problem == "lists a missing file":
        setup.manifest("src/nn/a.md", "src/nn/gone.md")
    elif problem == "lacks a file":
        setup.manifest()
    code, output = setup.run("--verify-gate")
    assert (code, output["output_state"]) == (1, "gate_failed")
    named = {"lists a missing file": "src/nn/gone.md", "lacks a file": "src/nn/a.md"}.get(problem, MANIFEST)
    assert any(named in error for error in output["gate"]["errors"])


CHECKED = ["AGENTS.md", "root.md", "docs/README.md", "docs/deep/x__prompt.md", "src/nn/p/x.md", "src/nn/p/docs/README.md"]
SKIPPED = ["README.md", "src/nn/p/README.md", "src/nn/p/x__prompt.md", "src/nn/p/x__instructions.md", "src/nn/.hidden/x.md", "src/other/x.md", "src/nn/p/x.txt"]


@pytest.mark.parametrize("path, checked", [*((path, True) for path in CHECKED), *((path, False) for path in SKIPPED)])
def test_the_gate_checks_the_promised_files(setup: Setup, path: str, checked: bool) -> None:
    write(setup.repo / path, "# A\n\nMail alice@example.com\n")
    setup.manifest()
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, path)) == ((1, True) if checked else (0, False))


@pytest.mark.parametrize("path, fails", [*((path, path != "AGENTS.md") for path in CHECKED), *((path, False) for path in SKIPPED)])
@pytest.mark.parametrize("field", [None, "accepted_only_files", "never_overwrite_files"])
def test_a_file_by_hand_where_exports_go_fails_the_gate_whatever_list_it_is_in(setup: Setup, path: str, fails: bool, field: str | None) -> None:
    setup.configure({A: "src/nn/a.md"}, **({field: [path]} if field else {}))
    write(setup.repo / "src/nn/a.md", "# A\n")
    write(setup.repo / path, "# Nothing is wrong with the text\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert (code, any(path in error for error in output["gate"]["errors"])) == (int(fails), fails)


@pytest.mark.parametrize("path", ["src/nn/p/README.md", "src/nn/p/x__prompt.md", "src/nn/p/x__instructions.md"])
def test_the_gate_checks_a_file_it_would_skip_when_the_manifest_lists_it(setup: Setup, path: str) -> None:
    write(setup.repo / path, "# A\n\nMail alice@example.com\n")
    setup.manifest(path)
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, path)) == (1, True)


# The check against Drive (1.4)


def replacement(old: str, new: str, suggestion_id: str = "suggest.1") -> list[dict[str, Any]]:
    return [{"type": "deletion", "text": old, "ids": [suggestion_id]}, {"type": "insertion", "text": new, "ids": [suggestion_id]}]


@pytest.mark.parametrize("old, new, found", [("abcd", "wxyz", True), ("abc", "wxyz", False)])
@pytest.mark.parametrize("new_first", [False, True])
def test_old_and_new_text_run_together_fail_from_8_characters(setup: Setup, old: str, new: str, found: bool, new_first: bool) -> None:
    setup.configure({A: "src/nn/a.md"})
    setup.docs({A: {"markdown": "", "suggestions": replacement(old, new)}})
    write(setup.repo / "src/nn/a.md", f"# A\n\nx {new + old if new_first else old + new} y\n")
    setup.manifest("src/nn/a.md")
    assert setup.run("--verify-gate", "--check-drive-suggestions")[0] == (1 if found else 0)
    assert setup.run("--verify-gate")[0] == 0


@pytest.mark.parametrize(
    "inserted, accepted, found",
    [("sixteen letters!", "# Agents\n", True), ("fifteen letters", "# Agents\n", False), ("sixteen letters!", "sixteen letters!\n", False)],
)
def test_a_pending_insertion_in_an_accepted_only_file_fails_from_16_characters(setup: Setup, inserted: str, accepted: str, found: bool) -> None:
    setup.configure({AGENTS: "AGENTS.md"})
    suggestions = [{"type": "insertion", "text": inserted, "ids": ["suggest.1"]}]
    setup.docs({AGENTS: {"markdown": inserted, "accepted": accepted, "suggestions": suggestions}})
    write(setup.repo / "AGENTS.md", f"# Agents\n\n{inserted}\n")
    setup.manifest()
    assert setup.run("--verify-gate", "--check-drive-suggestions")[0] == (1 if found else 0)


PENDING_NAME = "prose_review__AA"  # 16 characters


@pytest.mark.parametrize(
    "line, found",
    [
        ("See [the review page](src/nn/prose_review__AA.md).", False),
        ("See [the review page](src/nn/prose_review__AA.md#part) and [the web](https://example.com/prose_review__AA).", False),
        ("See `[the review page](src/nn/prose_review__AA.md)`.", False),
        ("| Page |\n| --- |\n| [the review page](src/nn/prose_review__AA.md) |", False),
        ("See [prose_review__AA](src/nn/other.md).", True),
        ("See [prose_review__AA](src/nn/prose_review__AA.md).", True),
        ("See [the review page](src/nn/prose_review__AA.md) or prose_review__AA.", True),
        ("See prose_review__AA (the review page).", True),
        ("See [the review page] (prose_review__AA).", True),
        ("See [one](src/nn/other.md) prose_review__AA [two](src/nn/other.md).", True),
        ("See `prose_review__AA`.", True),
        (r"See [prose\_review\_\_AA](src/nn/other.md).", True),
        (r"See prose\_review\_\_AA.", True),
        ("| Page |\n| --- |\n| prose\\_review\\_\\_AA |", True),
    ],
)
def test_a_pending_insertion_counts_only_outside_the_addresses_of_links(setup: Setup, line: str, found: bool) -> None:
    setup.configure({AGENTS: "AGENTS.md"})
    suggestions = [{"type": "insertion", "text": PENDING_NAME, "ids": ["suggest.1"]}]
    setup.docs({AGENTS: {"markdown": "", "accepted": "# Agents\n", "suggestions": suggestions}})
    pages = ("src/nn/prose_review__AA.md", "src/nn/other.md")
    for path in pages:
        write(setup.repo / path, "# Page\n")
    setup.manifest(*pages)
    write(setup.repo / "AGENTS.md", f"# Agents\n\n{line}\n")
    assert setup.run("--verify-gate")[0] == 0
    code, output = setup.run("--verify-gate", "--check-drive-suggestions")
    assert code == (1 if found else 0)
    assert any("AGENTS.md" in error for error in output["gate"]["errors"]) is found


@pytest.mark.parametrize(
    "accepted, line, found",
    [
        ("See [the review page](src/nn/prose_review__AA.md).", "See prose_review__AA.", True),
        ("See [the review page](src/nn/prose_review__AA.md).", r"See [prose\_review\_\_AA](src/nn/prose_review__AA.md).", True),
        (r"See prose\_review\_\_AA.", r"See prose\_review\_\_AA.", False),
        (r"See prose\_review\_\_AA.", "See prose_review__AA.", False),
        ("See prose_review__AA.", r"See [prose\_review\_\_AA](src/nn/other.md).", False),
    ],
)
def test_the_accepted_text_is_read_without_addresses_and_escapes_too(setup: Setup, accepted: str, line: str, found: bool) -> None:
    setup.configure({AGENTS: "AGENTS.md"})
    suggestions = [{"type": "insertion", "text": PENDING_NAME, "ids": ["suggest.1"]}]
    setup.docs({AGENTS: {"markdown": "", "accepted": f"# Agents\n\n{accepted}\n", "suggestions": suggestions}})
    pages = ("src/nn/prose_review__AA.md", "src/nn/other.md")
    for path in pages:
        write(setup.repo / path, "# Page\n")
    setup.manifest(*pages)
    write(setup.repo / "AGENTS.md", f"# Agents\n\n{line}\n")
    assert setup.run("--verify-gate")[0] == 0
    code, output = setup.run("--verify-gate", "--check-drive-suggestions")
    assert code == (1 if found else 0)
    assert any("AGENTS.md" in error for error in output["gate"]["errors"]) is found


def test_a_missing_exported_file_fails_the_check_against_drive(setup: Setup) -> None:
    write(setup.repo / "src/nn/a.md", "# A\n")
    setup.manifest("src/nn/a.md")
    assert setup.run("--verify-gate")[0] == 0
    code, output = setup.run("--verify-gate", "--check-drive-suggestions")
    assert code == 1
    assert any("src/nn/sub/b.md" in error for error in output["gate"]["errors"])


def test_never_overwrite_files_are_not_compared_with_drive(setup: Setup) -> None:
    setup.configure({A: "README.md"})
    setup.docs({A: {"markdown": "", "fails": ["read", "export"]}})
    setup.manifest()
    assert setup.run("--verify-gate", "--check-drive-suggestions")[0] == 0
    assert calls_to(setup.fake) == []


# Output (1.5)


def test_manifest_diff_counts_everything_as_added_at_the_first_export(setup: Setup) -> None:
    setup.docs({A: {"markdown": "# A\n", "ids": ["suggest.a"]}, B: {"markdown": "# B\n"}})
    diff = setup.run("--export")[1]["export"]["manifest_diff"]
    assert sorted(diff["added_files"]) == ["src/nn/a.md", "src/nn/sub/b.md"]
    assert diff["added_suggestion_ids"] == {"src/nn/a.md": ["suggest.a"]}
    assert not diff["removed_files"] and not diff["removed_suggestion_ids"]


def test_a_rejected_suggestion_is_gone_from_the_file_and_reported_as_removed(setup: Setup) -> None:
    setup.docs({A: {"markdown": "# A new\n", "ids": ["suggest.a"]}, B: {"markdown": "# B\n"}})
    setup.run("--export")
    setup.docs({A: {"markdown": "# A\n"}, B: {"markdown": "# B\n"}})
    diff = setup.run("--export")[1]["export"]["manifest_diff"]
    assert setup.file("src/nn/a.md") == "# A\n"
    assert diff["removed_suggestion_ids"] == {"src/nn/a.md": ["suggest.a"]}
    assert not diff["added_files"] and not diff["removed_files"] and not diff["added_suggestion_ids"]


def test_manifest_diff_compares_files_and_suggestions_with_the_last_export(setup: Setup) -> None:
    setup.docs({A: {"markdown": "# A\n", "ids": ["suggest.1", "suggest.2"]}, B: {"markdown": "# B\n", "ids": ["suggest.9"]}})
    setup.run("--export")
    setup.configure({A: "src/nn/a.md", AGENTS: "src/nn/c.md"}, retired_files=["src/nn/sub/b.md"])
    setup.docs({A: {"markdown": "# A\n", "ids": ["suggest.2", "suggest.3"]}, AGENTS: {"markdown": "# C\n", "ids": ["suggest.4"]}})
    code, output = setup.run("--export")
    assert (code, output["export"]["manifest_diff"]) == (
        0,
        {
            "added_files": ["src/nn/c.md"],
            "removed_files": ["src/nn/sub/b.md"],
            "added_suggestion_ids": {"src/nn/a.md": ["suggest.3"], "src/nn/c.md": ["suggest.4"]},
            "removed_suggestion_ids": {"src/nn/a.md": ["suggest.1"], "src/nn/sub/b.md": ["suggest.9"]},
        },
    )


def test_an_unreadable_earlier_manifest_is_an_error_before_anything_changes(setup: Setup) -> None:
    write(setup.repo / MANIFEST, "{")
    write(setup.repo / "src/nn/a.md", "# Old\n")
    before = snapshot(setup.repo)
    assert setup.run("--export")[0] == 2
    assert snapshot(setup.repo) == before


def test_unlisted_links_are_warned_about_without_changing_the_exit_code(setup: Setup) -> None:
    link = f"[P]({DOC_URL}{PRIVATE}/edit) and [Q]({DOC_URL}{AGENTS}/edit)\n"
    setup.docs({A: {"markdown": link}, B: {"markdown": link}})
    code, output = setup.run("--export")
    assert code == 0
    links = {doc_id: sorted(paths) for doc_id, paths in output["export"]["unlisted_drive_only_links"].items()}
    assert links == {doc_id: ["src/nn/a.md", "src/nn/sub/b.md"] for doc_id in (PRIVATE, AGENTS)}
    assert len(output["warnings"]) == 2 and all(any(doc_id in warning for warning in output["warnings"]) for doc_id in (PRIVATE, AGENTS))

    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md"}, drive_only_ids=[PRIVATE, AGENTS])
    code, output = setup.run("--export")
    assert code == 0
    assert not output["export"]["unlisted_drive_only_links"]
    assert "warnings" not in output


def test_reasons_holds_the_first_50_errors_and_the_gate_holds_all(setup: Setup) -> None:
    write(setup.repo / "src/nn/a.md", "Mail alice@example.com\n" * 60)
    setup.manifest("src/nn/a.md")
    output = setup.run("--verify-gate")[1]
    assert len(output["gate"]["errors"]) == 60
    assert output["reasons"] == output["gate"]["errors"][:50]


def test_the_gate_counts_the_files_and_links_it_checked(setup: Setup) -> None:
    write(setup.repo / "src/nn/a.md", "[B](./sub/b.md)\n")
    write(setup.repo / "src/nn/sub/b.md", "# B\n")
    setup.manifest("src/nn/a.md", "src/nn/sub/b.md")
    gate = setup.run("--verify-gate")[1]["gate"]
    assert (gate["ok"], gate["files_checked"], gate["relative_links_checked"], gate["errors"]) == (True, 3, 1, [])


def test_export_counts_docs_and_suggestions(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md", AGENTS: "src/nn/c.md"})
    no_ids = {"markdown": "# C\n"}
    setup.docs({A: {"markdown": "# A\n", "ids": ["suggest.1", "suggest.2"]}, B: {"markdown": "# B\n", "ids": ["suggest.3"]}, AGENTS: no_ids})
    export = setup.run("--export")[1]["export"]
    assert (export["exported_count"], export["docs_with_applied_suggestions"], export["total_applied_suggestion_ids"]) == (3, 2, 3)


def test_the_gate_counts_the_suggestions_it_compared_with_drive(setup: Setup) -> None:
    pending = [{"type": "insertion", "text": f"text {number}", "ids": [f"suggest.{number}"]} for number in range(3)]
    setup.docs({A: {"markdown": "# A\n", "suggestions": pending[:2]}, B: {"markdown": "# B\n", "suggestions": pending[2:]}})
    assert setup.run("--export")[1]["gate"]["drive_suggestions_checked"] == 3
    assert setup.run("--verify-gate")[1]["gate"]["drive_suggestions_checked"] == 0


# The functions (1.6)


def test_the_functions_do_the_same_with_a_runner_in_place_of_nn_gdocs(setup: Setup) -> None:
    config = load_export_config(setup.config)
    calls: list[list[str]] = []

    def runner(arguments: list[str]) -> dict[str, Any]:
        calls.append(arguments)
        if arguments[0] == "read":
            return {"suggestions": replacement("old text", "new text") if arguments[1] == A else []}
        return {"export_mode": "docs_suggestions_applied", "markdown": "# T\n\nold textnew text\n", "applied_suggestion_ids": []}

    export = export_docs(repo_root=setup.repo, config=config, runner=runner)
    assert (export["exported_count"], setup.file("src/nn/a.md")) == (2, "# T\n\nold textnew text\n")
    assert sorted(calls) == [["export", doc_id, "--pending-suggestions", "apply"] for doc_id in (A, B)]
    assert verify_export_gate(repo_root=setup.repo, config=config)["ok"] is True
    gate = verify_export_gate(repo_root=setup.repo, config=config, runner=runner, check_drive_suggestions=True)
    assert (gate["ok"], len(gate["errors"])) == (False, 1)
    assert "src/nn/a.md" in gate["errors"][0]


@pytest.mark.parametrize("missing", ["config", "runner"])
def test_a_check_against_drive_without_a_config_or_a_runner_raises(setup: Setup, missing: str) -> None:
    given: dict[str, Any] = {"config": load_export_config(setup.config), "runner": lambda _: {}}
    del given[missing]
    with pytest.raises(DocsExportError):
        verify_export_gate(repo_root=setup.repo, check_drive_suggestions=True, **given)


def test_a_failed_call_from_a_runner_stops_the_export_before_it_writes(setup: Setup) -> None:
    def runner(arguments: list[str]) -> dict[str, Any]:
        if arguments[1] == B:
            raise DocsExportError("no access")
        return {"export_mode": "docs_suggestions_applied", "markdown": "# New\n", "applied_suggestion_ids": []}

    before = snapshot(setup.repo)
    with pytest.raises(DocsExportError):
        export_docs(repo_root=setup.repo, config=load_export_config(setup.config), runner=runner)
    assert snapshot(setup.repo) == before


# The command as a real process: no traceback, whatever goes wrong with a file


def test_the_command_exports_and_checks_as_a_real_process(setup: Setup) -> None:
    assert setup.run_process("--export")[0] == 0
    assert setup.file("src/nn/a.md") == "# A\n"


@pytest.mark.parametrize("problem", ["not UTF-8", "a folder"])
def test_the_gate_stops_with_an_error_at_a_file_it_cannot_read(setup: Setup, problem: str) -> None:
    write(setup.repo / "src/nn/a.md", "# A\n")
    setup.manifest("src/nn/a.md")
    if problem == "not UTF-8":
        (setup.repo / "src/nn/a.md").write_bytes(b"# Caf\xe9\n")
    else:
        (setup.repo / "AGENTS.md").unlink()
        (setup.repo / "AGENTS.md").mkdir()
    assert setup.run_process("--verify-gate")[0] == 2


@pytest.mark.parametrize("problem", ["target is a folder", "parent is a file", "retired file is a folder"])
def test_export_stops_with_an_error_at_a_file_it_cannot_write_or_delete(setup: Setup, problem: str) -> None:
    if problem == "target is a folder":
        (setup.repo / "src/nn/sub/b.md").mkdir(parents=True)
    elif problem == "parent is a file":
        write(setup.repo / "src/nn/sub", "a file\n")
    else:
        (setup.repo / "src/nn/old.md").mkdir(parents=True)
        setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"])
    assert setup.run_process("--export")[0] == 2


def test_a_config_that_is_not_utf8_is_an_error_and_nothing_is_written(setup: Setup) -> None:
    setup.config.write_bytes(b'{"account": "caf\xe9", "doc_export_map": {"DOC_A_1234567890123": "src/nn/a.md"}}')
    before = snapshot(setup.repo)
    assert setup.run_process("--export")[0] == 2
    assert snapshot(setup.repo) == before


@pytest.mark.parametrize("problem", ["not UTF-8", "a folder"])
def test_a_manifest_that_cannot_be_read_fails_the_gate_and_stops_an_export(setup: Setup, problem: str) -> None:
    write(setup.repo / "src/nn/a.md", "# Old\n")
    if problem == "not UTF-8":
        write(setup.repo / MANIFEST, "").write_bytes(b'{"files": {"caf\xe9.md": {}}}')
    else:
        (setup.repo / MANIFEST).mkdir(parents=True)
    code, output = setup.run_process("--verify-gate")
    assert (code, output["output_state"]) == (1, "gate_failed")
    assert setup.run_process("--export")[0] == 2
    assert setup.file("src/nn/a.md") == "# Old\n"


@pytest.mark.parametrize("later_failure", ["the check against Drive", "a file the gate can't read"])
def test_an_error_after_everything_was_written_still_reports_the_export(setup: Setup, later_failure: str) -> None:
    if later_failure == "the check against Drive":
        setup.docs({A: {"markdown": "# A\n", "fails": ["read"]}, B: {"markdown": "# B\n"}})
    else:
        write(setup.repo / "src/nn/other.md", "").write_bytes(b"# Caf\xe9\n")
    code, output = setup.run_process("--export")
    assert (code, setup.file("src/nn/a.md"), output["export"]["exported_count"]) == (2, "# A\n", 2)
    assert output["export"]["manifest_diff"]["added_files"] == ["src/nn/a.md", "src/nn/sub/b.md"]
