"""Tests of docs_export against section 1 of docs_system__contract. nn-gdocs is a fake program, passed in the ways the contract names."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.docs_export.docs_export import (
    DocsExportError,
    export_docs,
    load_export_config,
    rewrite_links,
    run_docs_export_cli,
    verify_export_gate,
)

MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
A, B, AGENTS = "DOC_A_1234567890123", "DOC_B_1234567890123", "DOC_AGENTS_12345678"
PRIVATE = "DOC_PRIVATE_1234567"
DOC_URL = "https://docs.google.com/document/d/"

FAKE_NN_GDOCS = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "calls.jsonl", "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
command, *options = sys.argv[3:]
docs = json.loads((here / "docs.json").read_text())
doc = docs.get("list-folder", {{}}) if command == "list-folder" else docs[options.pop(0)]
if command in doc.get("fails", []):
    print("no access", file=sys.stderr)
    sys.exit(2)
if "refuses" in doc:
    print("a warning", file=sys.stderr)
    print(json.dumps({{"output_state": "refused", "mode_reason": "x" * 500, "reasons": doc["refuses"]}}))
    sys.exit(1)
if "prints" in doc:
    sys.exit(print(doc["prints"]))
if command == "list-folder" and options == ["--open_to_anyone", "--drive_values"]:
    listed = [doc_id for doc_id, doc in docs.items() if doc.get("listed", True)]
    values = {{doc_id: {{"open_to_anyone": docs[doc_id].get("open_to_anyone", False), "drive_values": docs[doc_id].get("drive_values")}} for doc_id in listed}}
    print(json.dumps({{"files": [{{"id": doc_id, "name": "T", **values[doc_id]}} for doc_id in listed]}}))
elif options == ["--pending-suggestions", "exclude"]:
    print(json.dumps({{"markdown": doc.get("accepted_markdown", doc["markdown"])}}))
elif options == ["--pending-suggestions", "apply"]:
    print(json.dumps({{"markdown": doc["markdown"], "applied_suggestion_ids": doc.get("ids", [])}}))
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

    def git(self, *arguments: str) -> str:
        name = ["-c", "user.name=t", "-c", "user.email=t"]
        return subprocess.run(["git", *name, *arguments], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message: str, files: dict[str, str] | None = None) -> str:
        """Commits these files. Returns the commit's ID."""
        for path, text in (files or {}).items():
            write(self.repo / path, text)
        self.git("add", ".")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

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
        command = [sys.executable, "-m", "nn.pinfo.docs_system.docs_export"]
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
    assert setup.run("--verify-gate", fake=False)[0] == 0


# The config (1.1)


@pytest.mark.parametrize("content", [None, "{", '{"doc_export_map": {"DOC": "src/nn/a.md"}}', '{"account": "claude"}'])
def test_a_config_that_is_missing_or_bad_is_named_and_nothing_changes(setup: Setup, content: str | None) -> None:
    setup.config.unlink()
    if content is not None:
        write(setup.config, content)
    before = snapshot(setup.repo)
    code, output = setup.run("--export")
    assert (code, snapshot(setup.repo)) == (2, before)
    assert any(str(setup.config) in reason for reason in output["reasons"])
    if content is not None:
        with pytest.raises(DocsExportError):
            load_export_config(setup.config)


@pytest.mark.parametrize("forbidden", ["one", ["one", ""], [123], {}, None], ids=str)
@pytest.mark.parametrize("command", ["--export", "--verify-gate"])
def test_forbidden_substrings_must_be_a_list_of_non_empty_texts(setup: Setup, command: str, forbidden: Any) -> None:
    setup.manifest()
    setup.configure({A: "src/nn/a.md"}, forbidden_substrings=forbidden)
    before = snapshot(setup.repo)
    assert (setup.run(command)[0], snapshot(setup.repo)) == (2, before)


def test_config_fields_are_attributes_with_the_promised_defaults(setup: Setup) -> None:
    config = load_export_config(setup.config)
    assert config.account == "claude"
    assert config.doc_export_map == {A: "src/nn/a.md", B: "src/nn/sub/b.md"}
    assert list(config.hand_exported_files) == ["AGENTS.md"]
    assert list(config.never_overwrite_files) == ["README.md"]


def test_the_gate_alone_runs_without_a_config_but_not_with_a_bad_one(setup: Setup) -> None:
    setup.manifest()
    setup.config.unlink()
    assert setup.run("--verify-gate")[0] == 0
    write(setup.repo / "src/nn/a.md", "[Gone](./gone.md)\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert code == 1 and any("src/nn/a.md" in reason for reason in output["reasons"])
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
    listing, *exports = calls_to(setup.fake)
    assert listing == ["--account", "claude", "list-folder", "--open_to_anyone", "--drive_values"]
    assert sorted(exports) == [["--account", "claude", "export", doc_id, "--pending-suggestions", "apply"] for doc_id in (A, B)]


def test_suggestions_are_left_out_unless_drive_says_that_the_doc_is_not_open_to_anyone(setup: Setup) -> None:
    unknown, unlisted, no_suggestions = "DOC_UNKNOWN_1234567", "DOC_UNLISTED_123456", "DOC_PLAIN_123456789"
    setup.configure({unlisted: "src/nn/e.md", A: "src/nn/a.md", B: "src/nn/d.md", unknown: "src/nn/b.md", no_suggestions: "src/nn/c.md"})
    pending = {"markdown": "# Suggested\n", "accepted_markdown": f"[A]({DOC_URL}{A}/edit)\n", "ids": ["suggest.1"]}
    setup.docs(
        {
            A: {**pending, "open_to_anyone": False},
            B: {**pending, "open_to_anyone": True},
            unknown: {**pending, "open_to_anyone": None},
            unlisted: {**pending, "listed": False},
            no_suggestions: {"markdown": "# Plain\n", "open_to_anyone": True},
        }
    )
    code, output = setup.run("--export")
    assert code == 0
    left_out = ["src/nn/b.md", "src/nn/c.md", "src/nn/d.md", "src/nn/e.md"]
    texts = {path: setup.file(path) for path in ["src/nn/a.md", *left_out]}
    assert texts.pop("src/nn/a.md") == "# Suggested\n"
    assert texts.pop("src/nn/c.md") == "# Plain\n"
    assert all(link_goes_to(text, path) == "src/nn/a.md" for path, text in texts.items())
    ids = {path: entry["applied_suggestion_ids"] for path, entry in json.loads(setup.file(MANIFEST))["files"].items()}
    assert ids == {"src/nn/a.md": ["suggest.1"], **{path: [] for path in left_out}}
    export = output["export"]
    assert export["exported_without_suggestions"] == left_out
    assert (export["exported_count"], export["docs_with_applied_suggestions"], export["total_applied_suggestion_ids"]) == (5, 1, 1)


@pytest.mark.parametrize(
    "failing, problem",
    [
        *((B, problem) for problem in ({"fails": ["export"]}, {"markdown": None}, {"prints": "{bad"}, {"prints": "[1, 2]"})),
        *(("list-folder", problem) for problem in ({"fails": ["list-folder"]}, {"prints": "{bad"}, {"prints": "[1, 2]"})),
    ],
    ids=str,
)
def test_when_the_folder_or_the_last_doc_cannot_be_read_nothing_has_changed(setup: Setup, failing: str, problem: dict[str, Any]) -> None:
    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md"}, retired_files=["src/nn/old.md"])
    docs = {A: {"markdown": "# New\n"}, B: {"markdown": "# B\n"}}
    setup.docs({**docs, failing: {**docs.get(failing, {}), **problem}})
    write(setup.repo / "src/nn/a.md", "# Old\n")
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    setup.manifest("src/nn/a.md")
    before = snapshot(setup.repo)
    assert setup.run("--export")[0] == 2
    assert snapshot(setup.repo) == before


@pytest.mark.parametrize(
    "problem, cause",
    [({"fails": ["export"]}, "no access"), ({"refuses": ["the doc is locked", "Nothing was written."]}, "the doc is locked; Nothing was written.")],
    ids=str,
)
def test_the_reason_says_why_nn_gdocs_failed(setup: Setup, problem: dict[str, Any], cause: str) -> None:
    setup.docs({A: {"markdown": "# A\n"}, B: {"markdown": "# B\n", **problem}})
    code, output = setup.run("--export")
    assert code == 2 and any(cause in reason for reason in output["reasons"])
    assert not any("a warning" in reason for reason in output["reasons"])


def test_hand_exported_and_never_overwrite_files_are_never_written(setup: Setup) -> None:
    doc_export_map = {A: "src/nn/a.md", AGENTS: "AGENTS.md", PRIVATE: "src/nn/by_hand.md", B: "README.md"}
    setup.configure(doc_export_map, hand_exported_files=["AGENTS.md", "src/nn/by_hand.md"])
    setup.docs({A: {"markdown": "# A\n"}, **{doc_id: {"markdown": "# New\n"} for doc_id in (AGENTS, PRIVATE, B)}})
    write(setup.repo / "README.md", "# Manifesto\n")
    assert setup.run("--export")[0] == 0
    assert (setup.file("AGENTS.md"), setup.file("README.md")) == ("# Agents\n", "# Manifesto\n")
    assert not (setup.repo / "src/nn/by_hand.md").exists()
    assert list(json.loads(setup.file(MANIFEST))["files"]) == ["src/nn/a.md"]


def test_a_held_back_page_is_neither_read_nor_written_and_keeps_its_entry_and_its_links(setup: Setup) -> None:
    new = "DOC_NEW_12345678901"
    setup.configure({A: "src/nn/a.md", B: "src/nn/sub/b.md", new: "src/nn/new.md"}, held_back_files=["src/nn/a.md", "src/nn/new.md"])
    unread = {"markdown": "# Newer\n", "fails": ["export"]}
    setup.docs({A: unread, new: unread, B: {"markdown": f"[A]({DOC_URL}{A}/edit)\n"}})
    write(setup.repo / "src/nn/a.md", "# As it was\n")
    entry = {"applied_suggestion_ids": ["suggest.old"]}
    write(setup.repo / MANIFEST, json.dumps({"files": {"src/nn/a.md": entry}}))
    code, output = setup.run("--export")
    assert (code, output["output_state"]) == (0, "ok")
    assert (setup.file("src/nn/a.md"), setup.file("src/nn/sub/b.md")) == ("# As it was\n", "[A](../a.md)\n")
    assert not (setup.repo / "src/nn/new.md").exists()
    assert json.loads(setup.file(MANIFEST))["files"] == {"src/nn/a.md": entry, "src/nn/sub/b.md": {"applied_suggestion_ids": []}}
    assert output["export"]["exported_count"] == 1 and output["export"]["manifest_diff"]["removed_files"] == []


def test_a_readme_that_is_a_link_to_an_exported_file_stays_a_link(setup: Setup) -> None:
    setup.configure({A: "NN__AA.md"})
    write(setup.repo / "NN__AA.md", "# Old\n")
    (setup.repo / "README.md").symlink_to("NN__AA.md")
    code, output = setup.run("--export")
    assert (code, output["output_state"], output["gate"]["errors"]) == (0, "ok", [])
    assert (setup.repo / "README.md").readlink() == Path("NN__AA.md")
    assert not (setup.repo / "NN__AA.md").is_symlink() and setup.file("NN__AA.md") == "# A\n"
    assert list(json.loads(setup.file(MANIFEST))["files"]) == ["NN__AA.md"]


@pytest.mark.parametrize("field", ["hand_exported_files", "never_overwrite_files"])
def test_a_retired_file_is_deleted_even_if_another_list_has_it(setup: Setup, field: str) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"], **{field: ["src/nn/old.md"]})
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    code, output = setup.run("--export")
    assert (code, output["export"]["removed_retired_files"]) == (0, ["src/nn/old.md"])
    assert not (setup.repo / "src/nn/old.md").exists()


def test_a_retired_file_that_the_map_has_too_is_written_and_deleted_and_the_gate_fails(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/a.md"])
    code, output = setup.run("--export")
    assert (code, output["output_state"], output["export"]["removed_retired_files"]) == (1, "gate_failed", ["src/nn/a.md"])
    assert not (setup.repo / "src/nn/a.md").exists()
    assert list(json.loads(setup.file(MANIFEST))["files"]) == ["src/nn/a.md"]
    assert any("src/nn/a.md" in error for error in output["gate"]["errors"])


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


def test_the_gate_alone_changes_nothing(setup: Setup) -> None:
    setup.configure({A: "src/nn/a.md"}, retired_files=["src/nn/old.md"])
    write(setup.repo / "src/nn/a.md", "# Old\n")
    write(setup.repo / "src/nn/old.md", "# Retired\n")
    setup.manifest("src/nn/a.md", "src/nn/old.md")
    before = snapshot(setup.repo)
    assert setup.run("--verify-gate")[0] == 0
    assert snapshot(setup.repo) == before
    setup.manifest()
    before = snapshot(setup.repo)
    assert setup.run("--verify-gate")[0] == 1
    assert snapshot(setup.repo) == before
    assert calls_to(setup.fake) == []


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


@pytest.mark.parametrize(
    "around, ending",
    [
        ("See URL, then go.", "/edit"),
        ("See URL.", "/edit#heading=h.abc"),
        ("Open `URL` now.", "/edit?tab=t.0"),
        ("See **URL** now.", "/edit"),
        ("| a | URL<br>then go |", "/edit"),
        ("| a | URL<br>then go |", "/edit#heading=h.abc"),
        ("| a | URL<br>then go |", "/edit?tab=t.0"),
    ],
)
def test_what_stands_around_a_bare_address_stays(around: str, ending: str) -> None:
    before, after = around.split("URL")
    out = rewrite(f"{before}{DOC_URL}{A}{ending}{after}\n").removesuffix("\n")
    assert out.startswith(before) and out.endswith(after)
    assert os.path.normpath(os.path.join("src/nn/x", out[len(before) : len(out) - len(after)])) == "src/nn/x/near.md"


def test_an_address_in_the_text_of_a_link_changes_too() -> None:
    address = f"{DOC_URL}{A}/edit"
    address_as_text = address.replace("_", "\\_")  # as nn-gdocs writes it
    out = rewrite(f"See [{address_as_text}]({address}).\n")
    text = out.removeprefix("See [").partition("](")[0]
    assert os.path.normpath(os.path.join("src/nn/x", text)) == "src/nn/x/near.md"
    assert link_goes_to(out) == "src/nn/x/near.md"


@pytest.mark.parametrize(
    "around, query, page",
    [
        ("See [Page](URL).\n", "q=https%3A%2F%2Fexample.com%2Fmy%2520page%2529&sa=D", "https://example.com/my%20page%29"),
        ("See URL now.\n", "q=https://example.com/my%2520page&sa=D", "https://example.com/my%20page"),
        ("See [Page](URL).\n", "q=https://example.com/s?a%3D1%26b%3D2%23part&sa=D", "https://example.com/s?a=1&b=2#part"),
    ],
)
def test_an_address_through_google_becomes_the_address_it_leads_to(around: str, query: str, page: str) -> None:
    assert rewrite(around.replace("URL", f"https://www.google.com/url?{query}")) == around.replace("URL", page)


ESCAPED_PRIVATE = PRIVATE.replace("_", "\\_")  # as nn-gdocs writes an ID in text


@pytest.mark.parametrize("markdown", [f"See {DOC_URL}{PRIVATE}/edit now.\n", f"See [{DOC_URL}{ESCAPED_PRIVATE}/edit]({DOC_URL}{PRIVATE}/edit) now.\n"])
def test_a_private_address_that_can_be_read_reaches_the_file_and_the_gate_rejects_it(setup: Setup, markdown: str) -> None:
    setup.configure({A: "src/nn/a.md"}, drive_only_ids=[PRIVATE])
    setup.docs({A: {"markdown": markdown}})
    code, output = setup.run("--export")
    assert (code, output["output_state"]) == (1, "gate_failed")
    assert any("src/nn/a.md" in error for error in output["gate"]["errors"])
    assert "PRIVATE" not in setup.printed


def test_all_other_text_stays_the_same() -> None:
    text = "#  Title \n\n\n* a\n- b  \n\n```\n<x> [w](https://example.com/a?b=1#c)\n```\n| a |\n|---|\n\\* 5 \u2028é\n"
    assert rewrite(text) == text


OWNER_LINE = "Owner: docs_manager\n\n"
OWNED = {  # the text of a doc whose owner in Drive is docs_manager, and that of its copy
    "above the fields": ("Parent: x · Status: #not_user_approved\n\n---\n\nText.\n", OWNER_LINE + "Parent: x · Status: #not_user_approved\n\n---\n\nText.\n"),
    "below a title": ("# Title\n\nParent: x\n\n---\n\nText.\n", f"# Title\n\n{OWNER_LINE}Parent: x\n\n---\n\nText.\n"),
    "above a line of tags": ("# Title\n\n#live · #suggest\n\nText.\n", f"# Title\n\n{OWNER_LINE}#live · #suggest\n\nText.\n"),
    "above tags and a horizontal line": ("Words.\n\n**#live**\n\n---\n\nText.\n", f"Words.\n\n{OWNER_LINE}**#live**\n\n---\n\nText.\n"),
    "above a bold field": ("**Related:** x\n\nText.\n", f"{OWNER_LINE}**Related:** x\n\nText.\n"),
    "no field or tags in the header": ("# Title\n\nWords.\n\n---\n\nText.\n", f"{OWNER_LINE}# Title\n\nWords.\n\n---\n\nText.\n"),
    "no header": ("Only text.\n", f"{OWNER_LINE}Only text.\n"),
    "a mention of a tag": ("Use #live here.\n", f"{OWNER_LINE}Use #live here.\n"),
    "another Owner": (
        "Parent: x · Owner: old_manager · #not_user_approved\n\n---\n\nText.\n",
        "Parent: x · Owner: docs_manager · #not_user_approved\n\n---\n\nText.\n",
    ),
    "the right Owner": ("Owner: docs_manager · #not_user_approved\n\nText.\n", "Owner: docs_manager · #not_user_approved\n\nText.\n"),
    "a bold Owner": ("Parent: x\n**Owner:** old-manager\n\n---\n\nText.\n", "Parent: x\n**Owner:** docs_manager\n\n---\n\nText.\n"),
    "an Owner only in the text": ("Parent: x\n\n---\n\nOwner: old_manager\n", f"{OWNER_LINE}Parent: x\n\n---\n\nOwner: old_manager\n"),
    "an Owner in both": ("Owner: old_manager\n\n---\n\nOwner: old_manager\n", "Owner: docs_manager\n\n---\n\nOwner: old_manager\n"),
}


@pytest.mark.parametrize("text, copy", OWNED.values(), ids=OWNED.keys())
def test_the_copy_has_the_owner_that_drive_has(setup: Setup, text: str, copy: str) -> None:
    values = {"owner": "docs_manager", "owner_is_chosen": False, "last_full_review": None, "user_approval": None}
    setup.docs({A: {"markdown": text, "drive_values": values}, B: {"markdown": text, "open_to_anyone": True, "drive_values": values}})
    assert setup.run("--export")[0] == 0
    assert [setup.file(path).replace("\\_", "_") for path in ("src/nn/a.md", "src/nn/sub/b.md")] == [copy, copy]


@pytest.mark.parametrize(
    "doc", [{"drive_values": {"owner": None}}, {"drive_values": None}, {"drive_values": {"owner": "docs_manager"}, "listed": False}], ids=str
)
@pytest.mark.parametrize("text", ["Parent: x · Owner: old_manager\n\n---\n\nText.\n", "Parent: x\n\nText.\n"])
def test_a_doc_without_an_owner_in_drive_or_outside_the_folder_stays_as_it_is(setup: Setup, doc: dict[str, Any], text: str) -> None:
    setup.docs({A: {"markdown": text, **doc}, B: {"markdown": "# B\n"}})
    assert setup.run("--export")[0] == 0
    assert setup.file("src/nn/a.md") == text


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
    "Users on a mount": "/Volumes/disk/Users/9alice/x",
    "home in capitals": "/HOME/bob/x",
    "home": "/home/_bob/x",
    "Claude Code Users": "-Users-alice-x",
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


@pytest.mark.parametrize("secret", ["home/alice", "alice@example.com", "hush-hush"])
def test_a_secret_in_a_link_to_a_missing_file_is_never_repeated(setup: Setup, secret: str) -> None:
    setup.configure({A: "src/nn/a.md"}, forbidden_substrings=["Hush-Hush"])
    write(setup.repo / "src/nn/a.md", f"# A\n\n[Gone](../{secret}/gone.md)\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, "src/nn/a.md")) == (1, True)
    assert secret.lower() not in setup.printed.lower()


@pytest.mark.parametrize("forbidden", ["Hush_Word", "Hush\\_Word"])
def test_a_forbidden_text_is_found_in_the_form_that_an_export_gives_it(setup: Setup, forbidden: str) -> None:
    setup.configure({A: "src/nn/a.md"}, forbidden_substrings=[forbidden])
    setup.docs({A: {"markdown": "# A\n\nsee hush\\_word now\n"}})
    code, output = setup.run("--export")
    assert (code, found_on_line_3(output, "src/nn/a.md")) == (1, True)
    assert "hush_word" not in setup.printed.lower().replace("\\", "")


def with_commits(setup: Setup, **fields: Any) -> None:
    """The repo has a commit that origin/main has too. It holds a forbidden text, in its message and in a file."""
    setup.configure({A: "src/nn/a.md"}, **fields)
    setup.manifest("src/nn/a.md")
    setup.git("init", "-q")
    setup.commit("About hush-hush", {"src/nn/a.md": "# A\n", "old.py": "x = 'hush-hush'\n"})
    setup.git("update-ref", "refs/remotes/origin/main", "HEAD")


def main_gets(setup: Setup, files: dict[str, str]) -> None:
    """origin/main gets another commit with these files, while the branch topic stays as it is."""
    setup.git("switch", "-q", "--detach", "origin/main")
    setup.git("update-ref", "refs/remotes/origin/main", setup.commit("More about hush-hush", files))
    setup.git("switch", "-q", "topic")


@pytest.mark.parametrize(
    "message, line, command",
    [
        ("Ordinary\n\nAsk hUsH-hush.", "x = 1", "--verify-gate"),
        ("Ordinary", "x = 'hUsH-hush'", "--export"),
        ("Ordinary", "++ hUsH-hush", "--verify-gate"),
        ("Ordinary", "see hUsH\\-hush", "--verify-gate"),
    ],
    ids=["in the message", "in a line", "in a line that looks like a diff's header", "in a line as an export writes it"],
)
def test_a_forbidden_text_in_a_commit_that_main_lacks_fails_the_gate_also_once_it_is_gone(setup: Setup, message: str, line: str, command: str) -> None:
    with_commits(setup, forbidden_substrings=["Hush-Hush"])
    (setup.repo / "image.png").write_bytes(b"\x89PNG\xff\x00\n\xe9\n")
    clean = setup.commit("An image, which isn't UTF-8")
    (setup.repo / "latin.txt").write_bytes(b"caf\xe9\n")
    bad = setup.commit(message, {"new.py": f"{line}\n"})
    last = setup.commit("Take it out", {"new.py": "x = 2\n"})
    code, output = setup.run(command)
    assert (code, output["output_state"], output["gate"]["commits_checked"]) == (1, "gate_failed", 3)
    (error,) = output["gate"]["errors"]
    assert bad[:7] in error and clean[:7] not in error and last[:7] not in error
    assert "hush-hush" not in setup.printed.lower().replace("\\", "")


def test_a_forbidden_text_that_a_commit_takes_away_or_that_came_with_main_passes(setup: Setup) -> None:
    with_commits(setup, forbidden_substrings=["Hush-Hush"])
    setup.git("switch", "-q", "-c", "topic")
    setup.commit("Take it out", {"old.py": "x = 1\n", "both.py": "y = 1\n"})
    main_gets(setup, {"more.py": "z = 'hush-hush'\n", "both.py": "y = 'hush-hush'\n"})
    setup.git("merge", "-q", "-X", "theirs", "-m", "Merge main", "origin/main")  # in the conflict, main's line stays
    assert "hush-hush" in setup.file("both.py")
    code, output = setup.run("--verify-gate")
    assert (code, output["gate"]["errors"], output["gate"]["commits_checked"]) == (0, [], 2)


@pytest.mark.parametrize("message, line", [("Merge main\n\nAsk hush-hush.", "y = 3"), ("Merge main", "y = 'hush-hush'")], ids=["message", "conflict"])
def test_a_forbidden_text_that_a_merge_by_hand_brings_in_fails_the_gate_also_once_it_is_gone(setup: Setup, message: str, line: str) -> None:
    with_commits(setup, forbidden_substrings=["Hush-Hush"])
    setup.git("switch", "-q", "-c", "topic")
    setup.commit("Ordinary", {"both.py": "y = 1\n"})
    main_gets(setup, {"both.py": "y = 2\n"})
    setup.git("merge", "-q", "--no-commit", "-X", "ours", "origin/main")
    merge = setup.commit(message, {"both.py": f"{line}\n"})
    setup.commit("Take it out", {"both.py": "y = 3\n"})
    code, output = setup.run("--verify-gate")
    assert (code, output["gate"]["commits_checked"]) == (1, 3)
    (error,) = output["gate"]["errors"]
    assert merge[:7] in error and "hush-hush" not in setup.printed.lower()


@pytest.mark.parametrize("lacks", ["forbidden_substrings", "a config", "origin/main"])
def test_without_forbidden_texts_or_origin_main_no_commits_are_looked_at(setup: Setup, lacks: str) -> None:
    with_commits(setup, **({} if lacks == "forbidden_substrings" else {"forbidden_substrings": ["Hush-Hush"]}))
    setup.commit("Ask hush-hush")
    if lacks == "a config":
        setup.config.unlink()
    elif lacks == "origin/main":
        setup.git("update-ref", "-d", "refs/remotes/origin/main")
    code, output = setup.run("--verify-gate")
    assert (code, output["gate"]["commits_checked"]) == (0, 0)


ALLOWED = {
    "an ID of 14 characters": f"{DOC_URL}abcdefghij1234/edit",
    "path placeholders": "/Users/... and /home/...",
    "a path with no name": 'search with -S "/Users/"',
    "Claude Code placeholder": "-Users-USER-x and -home-NAME-x",
    "a mount": "/Volumes/9disk/x and -Volumes-disk-x",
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


@pytest.mark.parametrize("problem", ["missing", "lists a missing file", "lacks a file"])
def test_a_manifest_that_does_not_match_fails_the_gate(setup: Setup, problem: str) -> None:
    write(setup.repo / "src/nn/a.md", "# A\n")
    if problem == "lists a missing file":
        setup.manifest("src/nn/a.md", "src/nn/gone.md")
    elif problem == "lacks a file":
        setup.manifest()
    code, output = setup.run("--verify-gate")
    assert (code, output["output_state"]) == (1, "gate_failed")
    named = "src/nn/gone.md" if problem == "lists a missing file" else "src/nn/a.md"
    assert any(named in error for error in output["gate"]["errors"])


CHECKED = ["AGENTS.md", "root.md", "docs/README.md", "docs/deep/x__prompt.md", "src/nn/p/x.md", "src/nn/p/docs/README.md"]
SKIPPED = [
    "README.md",
    "src/nn/p/README.md",
    "src/nn/p/x__prompt.md",
    "src/nn/p/x__instructions.md",
    "src/nn/p/x__messages.md",
    "src/nn/.hidden/x.md",
    "src/other/x.md",
    "src/nn/p/x.txt",
]


@pytest.mark.parametrize("path, checked", [*((path, True) for path in CHECKED), *((path, False) for path in SKIPPED)])
def test_the_gate_checks_the_promised_files(setup: Setup, path: str, checked: bool) -> None:
    write(setup.repo / path, "# A\n\nMail alice@example.com\n")
    setup.manifest()
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, path)) == ((1, True) if checked else (0, False))


@pytest.mark.parametrize("path, fails", [*((path, path != "AGENTS.md") for path in CHECKED), *((path, False) for path in SKIPPED)])
@pytest.mark.parametrize("field", [None, "hand_exported_files", "never_overwrite_files"])
def test_a_file_by_hand_where_exports_go_fails_the_gate_whatever_list_it_is_in(setup: Setup, path: str, fails: bool, field: str | None) -> None:
    setup.configure({A: "src/nn/a.md"}, **({field: [path]} if field else {}))
    write(setup.repo / "src/nn/a.md", "# A\n")
    write(setup.repo / path, "# Nothing is wrong with the text\n")
    setup.manifest("src/nn/a.md")
    code, output = setup.run("--verify-gate")
    assert (code, any(path in error for error in output["gate"]["errors"])) == (int(fails), fails)


@pytest.mark.parametrize("path", ["src/nn/p/README.md", "src/nn/p/x__prompt.md", "src/nn/p/x__instructions.md", "src/nn/p/x__messages.md"])
def test_the_gate_checks_a_file_it_would_skip_when_the_manifest_lists_it(setup: Setup, path: str) -> None:
    write(setup.repo / path, "# A\n\nMail alice@example.com\n")
    setup.manifest(path)
    code, output = setup.run("--verify-gate")
    assert (code, found_on_line_3(output, path)) == (1, True)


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


# The functions (1.6)


def test_the_functions_do_the_same_with_a_runner_in_place_of_nn_gdocs(setup: Setup) -> None:
    config = load_export_config(setup.config)
    calls: list[list[str]] = []

    def runner(arguments: list[str]) -> dict[str, Any]:
        calls.append(arguments)
        if arguments[0] == "list-folder":
            return {"files": [{"id": A, "name": "T", "open_to_anyone": False}, {"id": B, "name": "T", "open_to_anyone": True}]}
        return {"markdown": "# T\n", "applied_suggestion_ids": []}

    export = export_docs(repo_root=setup.repo, config=config, runner=runner)
    assert (export["exported_count"], setup.file("src/nn/a.md")) == (2, "# T\n")
    assert calls[0] == ["list-folder", "--open_to_anyone", "--drive_values"]
    assert sorted(calls[1:]) == [["export", A, "--pending-suggestions", "apply"], ["export", B, "--pending-suggestions", "exclude"]]
    assert verify_export_gate(repo_root=setup.repo, config=config)["ok"] is True


@pytest.mark.parametrize("failing", ["list-folder", B])
def test_a_failed_call_from_a_runner_stops_the_export_before_it_writes(setup: Setup, failing: str) -> None:
    def runner(arguments: list[str]) -> dict[str, Any]:
        if failing in arguments:
            raise DocsExportError("no access")
        if arguments[0] == "list-folder":
            return {"files": [{"id": doc_id, "name": "T", "open_to_anyone": False} for doc_id in (A, B)]}
        return {"markdown": "# New\n", "applied_suggestion_ids": []}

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


@pytest.mark.parametrize("problem", ["not UTF-8", "a folder", "{", "[]"])
def test_a_manifest_that_cannot_be_read_stops_the_gate_and_an_export(setup: Setup, problem: str) -> None:
    write(setup.repo / "src/nn/a.md", "# Old\n")
    if problem == "not UTF-8":
        write(setup.repo / MANIFEST, "").write_bytes(b'{"files": {"caf\xe9.md": {}}}')
    elif problem == "a folder":
        (setup.repo / MANIFEST).mkdir(parents=True)
    else:
        write(setup.repo / MANIFEST, problem)
    before = snapshot(setup.repo)
    assert setup.run_process("--verify-gate")[0] == 2
    assert setup.run_process("--export")[0] == 2
    assert snapshot(setup.repo) == before


def test_an_error_after_everything_was_written_still_reports_the_export(setup: Setup) -> None:
    write(setup.repo / "src/nn/other.md", "").write_bytes(b"# Caf\xe9\n")
    code, output = setup.run_process("--export")
    assert (code, setup.file("src/nn/a.md"), output["export"]["exported_count"]) == (2, "# A\n", 2)
    assert output["export"]["manifest_diff"]["added_files"] == ["src/nn/a.md", "src/nn/sub/b.md"]
