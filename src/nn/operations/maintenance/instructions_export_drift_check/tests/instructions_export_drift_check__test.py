import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_worktree_refresh import refresh_named_agent_worktree
from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import (
    DriftPaths,
    find_duplicate_titles,
    finding_key,
    run_instructions_export_drift_check_cli,
)
from nn.operations.maintenance.instructions_export_drift_check.worktree_instructions import find_behind_worktrees

DOC_TEXT = "Run \\~/.local/bin/x with NN Maintenance\\_\\_hld.\n"
CLEAN_TEXT = "Run ~/.local/bin/x with NN Maintenance__hld.\n"


SECTION = "## 5. Every Instruction Has a Google Doc Master\n"


def _link(file, title=None):
    return f"[{title or file['name']}](https://docs.google.com/document/d/{file['id']}/edit)"


class _NnGdocs:
    """Fake nn-gdocs: list-folder returns files and the masters page; export writes each doc's text; read returns the
    masters page, which links every file unless page_text is given."""

    def __init__(self, files, docs, fail_export=None, page_text=None, fail_read=False, page_titles=("agent_instructions__AA",)):
        self.page_text = page_text if page_text is not None else SECTION + " ".join(_link(file) for file in files)
        self.fail_read = fail_read
        self.pages = [{"id": f"page-{number}", "name": title} for number, title in enumerate(page_titles)]
        self.files, self.docs, self.fail_export, self.calls, self.post_returncode = files, docs, fail_export, [], 0

    def __call__(self, argv, **kwargs):
        if argv[0] == "git":
            return subprocess.run(argv, check=False, **kwargs)
        self.calls.append([*argv, *filter(None, [kwargs.get("input")])])  # a message's text comes on stdin
        command = argv[3]
        if command == "list-folder":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"output_state": "ok", "files": self.files + self.pages}), stderr="")
        assert command != "read" or "--link_addresses" in argv, "without it, a read shows links to NN docs without their addresses"
        if command == "read" and self.fail_read:
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="API error 503")
        if command == "read":
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"text": self.page_text}), stderr="")
        if command == "export":
            doc_id, out = argv[4], Path(argv[argv.index("-o") + 1])
            if doc_id == self.fail_export:
                return subprocess.CompletedProcess(argv, 2, stdout="", stderr="API error 503")
            out.write_text(self.docs[doc_id])
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        if argv[2] == "nn.agent_systems.named_agents.send_named_agent_message":
            return subprocess.CompletedProcess(argv, self.post_returncode, stdout="{}", stderr="quota" if self.post_returncode else "")
        raise AssertionError(argv)


def _paths(tmp_path: Path, folder_id="FOLDER") -> DriftPaths:
    paths = DriftPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": folder_id}))
    paths.mac_folder.mkdir(parents=True)
    return paths


def _files(*names):
    return [{"id": f"id-{name}", "name": f"{name}__instructions"} for name in names]


def _clean_masters(repo_root, masters_paths, docs_account, run):
    return {"output_state": "clean", "files": []}


def _run(paths, fake, argv, capsys, hostname=lambda: "ned-box", masters_check=_clean_masters, platform=lambda: "linux"):
    code = run_instructions_export_drift_check_cli(argv, paths=paths, run=fake, hostname=hostname, platform=platform, masters_check=masters_check)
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
    files = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "a__instructions"}]
    fake = _NnGdocs(files, {})
    code, out = _run(paths, fake, [], capsys)
    assert code == 1 and out["findings"] == [{"kind": "duplicate_title", "title": "a__instructions", "doc_ids": ["1", "2"]}]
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
    assert (out["changed"], out["fixed"]) == (True, [str(paths.ned_box_folder / "a__instructions.md")])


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
    fake = _NnGdocs([{"id": "nb", "name": "ned_box_claude__instructions"}], {"nb": "h\n---\nned-box text\n"})
    code, out = _run(paths, fake, ["--apply"], capsys, hostname=lambda: host)
    assert (code, out["output_state"]) == (2, "error") and "runs only on ned-box or the Mac" in out["reasons"][0]
    assert fake.calls == [] and claude.read_text() == "the Mac's own CLAUDE.md\n"


@pytest.mark.parametrize("host", ["ned-box.lan", "NED-BOX"])
def test_ned_box_fqdn_or_any_case_counts_as_ned_box(tmp_path, capsys, host):
    code, out = _run(_paths(tmp_path), _NnGdocs([], {}), [], capsys, hostname=lambda: host)
    assert (code, out["output_state"]) == (0, "clean")


def test_missing_config_exits_2(tmp_path, capsys):
    code, out = _run(DriftPaths(home=tmp_path), _NnGdocs([], {}), [], capsys)  # on ned-box
    assert code == 2 and "can't read folder_id" in out["reasons"][0]


def test_masters_the_section_does_not_link_by_their_title_are_findings(tmp_path, capsys):
    linked, renamed, missing, before, after, broken = _files("a", "b", "c", "d", "e", "f")
    others = [{"id": "g", "name": "AGENTS"}, {"id": "p", "name": "failed_calls_digest__prompt"}, {"id": "m", "name": "agy__instructions"}]
    ignored = [{"id": "t", "name": "trial_x__instructions"}, {"id": "n", "name": "NN Goals"}]
    page = (
        f"See Every Instruction Has a Google Doc Master. {_link(before)}\n{SECTION}{_link(linked)} {_link(renamed, 'old__instructions')} "
        f"{_link(broken).removesuffix(')')}\n### 5.1 More\n## 6. Next\n{_link(after)}"
    )
    code, out = _run(_paths(tmp_path), _NnGdocs([linked, renamed, missing, before, after, broken, *others, *ignored], {}, page_text=page), [], capsys)
    assert (code, out["output_state"]) == (1, "drift")
    assert {(f["kind"], f["title"], *f["doc_ids"]) for f in out["findings"]} == {
        ("master_not_linked", file["name"], file["id"]) for file in (renamed, missing, before, after, broken, *others)
    }
    assert any("'b__instructions' (id-b)" in reason and "agent_instructions_manager" in reason for reason in out["reasons"])
    assert len({finding_key(finding) for finding in out["findings"]}) == 8


def test_a_link_copied_from_a_browser_with_several_accounts_counts(tmp_path, capsys):
    page = SECTION + "[a__instructions](https://docs.google.com/document/u/1/d/id-a)"
    assert _run(_paths(tmp_path), _NnGdocs(_files("a"), {}, page_text=page), [], capsys)[0] == 0


def test_a_duplicated_master_is_not_also_reported_as_unlinked(tmp_path, capsys):
    files = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "a__instructions"}]
    _, out = _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=SECTION + _link(files[0])), [], capsys)
    assert [f["kind"] for f in out["findings"]] == ["duplicate_title"]


@pytest.mark.parametrize(
    ("fake_options", "reason"),
    [({"fail_read": True}, "API error 503"), ({"page_text": "## 4. Earlier\n- " + SECTION}, "no level-2 heading")],
)
def test_an_unreadable_masters_page_exits_2_but_keeps_every_other_finding(tmp_path, capsys, fake_options, reason):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}, **fake_options), [], capsys)
    assert (code, [f["kind"] for f in out["findings"]]) == (2, ["content_drift"])
    assert "went unchecked" in out["reasons"][-1] and reason in out["reasons"][-1]


def test_a_master_whose_agent_has_a_second_doc_is_still_reported_as_unlinked(tmp_path, capsys):
    files = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "Old — a__instructions"}]
    _, out = _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=SECTION), [], capsys)
    assert [f["kind"] for f in out["findings"]] == ["duplicate_agent", "master_not_linked"]


@pytest.mark.parametrize("titles", [(), ("agent_instructions__AA", "agent_instructions__AA")])
def test_a_missing_or_duplicated_masters_page_is_an_error(tmp_path, capsys, titles):
    code, out = _run(_paths(tmp_path), _NnGdocs(_files("a"), {}, page_titles=titles), [], capsys)
    assert code == 2 and f"{len(titles)} docs titled agent_instructions__AA" in out["reasons"][-1]


def test_the_mac_does_not_check_the_masters_page(tmp_path, capsys):
    fake = _NnGdocs(_files("a"), {}, page_text="")
    code, out = _run(_paths(tmp_path), fake, [], capsys, hostname=lambda: "laptop", platform=lambda: "darwin")
    assert (code, out["findings"]) == (0, []) and all(call[3] != "read" for call in fake.calls)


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
        {"id": "nb", "name": "ned_box_claude__instructions"},
        {"id": "g", "name": "agy__instructions"},
        {"id": "mc", "name": "mac_claude__instructions"},
    ]
    ruled = "Index: NN Agent Instructions\n\n---\n\n" + DOC_TEXT
    fake = _NnGdocs(files, {"nb": ruled, "g": ruled})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 1 and {call[4] for call in fake.calls if call[3] == "export"} == {"nb", "g"}
    assert [(f["kind"], f["machine"]) for f in out["findings"]] == [("content_drift", "ned-box")]
    assert ned_box_claude.read_text() == CLEAN_TEXT and out["fixed"] == [str(ned_box_claude)]
    # the Mac CLAUDE.md copy hasn't been pushed yet: listed, not exported, not a finding
    assert out["unchecked"] == [str(paths.mac_folder / "claude-CLAUDE.md")]
    assert all(call[4] != "mc" for call in fake.calls if call[3] == "export")


OLD_TOOL_TITLES = {
    "agy__instructions": "NN agy GEMINI.md__instructions",
    "mac_claude__instructions": "NN Mac Claude CLAUDE.md__instructions",
    "codex__instructions": "NN Mac Codex AGENTS.md__instructions",
    "ned_box_claude__instructions": "NN ned-box Claude CLAUDE.md__instructions",
}
OLD_TITLES = {
    "a__instructions": "NN a__instructions",
    "merge_skill__instructions": "NN merge SKILL.md__instructions",
    "failed_calls_digest__prompt": "NN failed_calls_digest__prompt",
    **OLD_TOOL_TITLES,
}


@pytest.mark.parametrize("title", [*OLD_TOOL_TITLES, "merge_skill__instructions"])
def test_a_tool_level_or_skill_doc_is_never_an_agents_doc(tmp_path, capsys, title):
    paths = _paths(tmp_path)
    copies = [folder / f"{title}.md" for folder in (paths.ned_box_folder, paths.mac_folder)]
    for copy in copies:
        copy.write_text("stray\n")
    fake = _NnGdocs([{"id": "doc", "name": title}], {"doc": "h\n---\n" + DOC_TEXT})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["fixed"], out["unmapped"]) == (1, [], [])
    assert sorted((f["kind"], f["machine"], f["file"]) for f in out["findings"]) == [
        ("orphan_copy", "mac", str(copies[1])),
        ("orphan_copy", "ned-box", str(copies[0])),
    ]
    assert all(call[3] != "export" for call in fake.calls) and all(copy.read_text() == "stray\n" for copy in copies)


def test_tool_level_copy_holds_the_body_below_the_rule_and_ignores_trailing_spaces(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    copy = tmp_path / ".claude" / "CLAUDE.md"
    copy.write_text("# Rules  \n- Run \\~/x  \n- Keep it.")  # hard-break spaces, no final newline; escapes count as drift
    doc = "Index: NN Agent Instructions · #edit\n\n---\n\n# Rules\n- Run \\~/x\n- Keep it.\n"
    fake = _NnGdocs([{"id": "nb", "name": "ned_box_claude__instructions"}], {"nb": doc})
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
    fake = _NnGdocs([{"id": "cx", "name": "codex__instructions"}], {"cx": doc})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["fixed"]) == (1, []) and copy.read_text() == "old\n"  # Mac copies are never rewritten here
    reason = out["reasons"][0]
    assert str(copy) in reason and "below its first horizontal rule" in reason


def test_ned_box_codex_agents_md_is_rewritten_from_the_body_while_the_mac_copy_is_only_reported(tmp_path, capsys):
    paths = _paths(tmp_path)
    mac_copy = paths.mac_folder / "codex-AGENTS.md"
    mac_copy.write_text("old\n")
    (tmp_path / ".codex").mkdir()
    copy = tmp_path / ".codex" / "AGENTS.md"
    copy.write_text("old\n")
    doc = "Index: NN Agent Instructions\n\n---\n\nUse uv run.\n"
    fake = _NnGdocs([{"id": "cx", "name": "codex__instructions"}], {"cx": doc})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, out["fixed"]) == (1, [str(copy)])
    assert copy.read_text() == "Use uv run.\n" and mac_copy.read_text() == "old\n"


def test_tool_level_doc_without_a_header_rule_exits_2_without_rewriting(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    copy = tmp_path / ".claude" / "CLAUDE.md"
    copy.write_text("old\n")
    fake = _NnGdocs([{"id": "nb", "name": "ned_box_claude__instructions"}], {"nb": "Index: header\nbody\n"})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 2 and "no horizontal rule" in out["reasons"][0]
    assert copy.read_text() == "old\n"


def test_a_prompt_differing_from_its_plain_text_master_is_a_finding_never_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    seen = []

    def masters(repo_root, masters_paths, docs_account, run):
        seen.append((repo_root, masters_paths.home, docs_account))
        return {"output_state": "differs", "files": ["src/nn/x/x__prompt.md"], "master_digests": {"src/nn/x/x__prompt.md": "abc123"}}

    code, out = _run(paths, _NnGdocs([], {}), ["--apply"], capsys, masters_check=masters)
    assert seen == [(tmp_path / "NN", tmp_path, "claude")]
    assert code == 1 and out["findings"] == [
        {"kind": "plain_text_master_drift", "machine": "ned-box", "file": str(tmp_path / "NN" / "src/nn/x/x__prompt.md"), "doc_digest": "abc123"},
    ]
    edited = {**out["findings"][0], "doc_digest": "def456"}  # a new edit to the master is posted again
    assert finding_key(out["findings"][0]) != finding_key(edited)
    assert "'uv run --project ~/NN python -m nn.PIA.prose_info.plain_text_masters_export' from an NN worktree" in out["reasons"][0]
    assert "open a PR" in out["reasons"][0] and "if the file is newer" in out["reasons"][0] and out["fixed"] == []


def test_a_failed_masters_check_exits_2_but_keeps_every_other_finding(tmp_path, capsys):
    from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import PlainTextMastersError

    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    (paths.mac_folder / "a__instructions.md").write_text("old\n")

    def masters(repo_root, masters_paths, docs_account, run):
        raise PlainTextMastersError("merge_skill__instructions has pending suggestions")

    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--apply"], capsys, masters_check=masters)
    assert (code, out["output_state"]) == (2, "error")
    assert [(f["kind"], f["machine"]) for f in out["findings"]] == [
        ("content_drift", "ned-box"),
        ("content_drift", "mac"),
    ]
    assert out["fixed"] == [str(paths.ned_box_folder / "a__instructions.md")] and out["checked_agents"] == ["a"]
    assert "--check failed, so the plain-text master files went unchecked: merge_skill__instructions has pending suggestions" in out["reasons"][-1]


def test_the_default_masters_check_reads_the_masters_through_nn_gdocs(tmp_path):
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters
    from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import MastersPaths, PlainTextMastersError

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": []}), stderr="")

    paths = MastersPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "F"}))
    with pytest.raises(PlainTextMastersError, match="no doc titled"):
        check_plain_text_masters(tmp_path / "NN", paths, "claude", run)
    assert calls[0][3:] == ["list-folder", "F"]


def test_the_default_masters_check_never_writes_into_the_main_checkout(tmp_path):
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters
    from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS, MastersPaths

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
    result = check_plain_text_masters(repo, paths, "claude", run)
    assert sorted(result["files"]) == sorted(PLAIN_TEXT_MASTERS.values())
    assert all((repo / relative).read_text() == "file text\n" for relative in PLAIN_TEXT_MASTERS.values())


@pytest.mark.parametrize(
    "title", ["trial_nn-lifecycle-trial__instructions", "Old — nn-lifecycle-trial__instructions", "A — B — nn-lifecycle-trial__instructions"]
)
def test_a_trial_or_labelled_title_maps_to_the_agent(tmp_path, capsys, title):
    paths = _paths(tmp_path)
    copy = paths.ned_box_folder / "nn-lifecycle-trial__instructions.md"
    copy.write_text("old\n")
    files = [{"id": "t", "name": title}]
    code, out = _run(paths, _NnGdocs(files, {"t": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["checked_agents"], out["fixed"], out["unmapped"]) == (1, ["nn-lifecycle-trial"], [str(copy)], [])
    assert copy.read_text() == CLEAN_TEXT


def test_docs_with_no_copy_are_listed_as_unmapped_unless_a_plain_text_master(tmp_path, capsys):
    paths = _paths(tmp_path)
    files = _files("nn-trial") + [{"id": "m", "name": "merge_skill__instructions"}, {"id": "g", "name": "agy__instructions"}]
    files.append({"id": "mcp", "name": "nn_gdocs_MCP__instructions"})  # an nn-gdocs plain-text master
    code, out = _run(paths, _NnGdocs(files, {}), [], capsys)
    assert (code, out["unmapped"]) == (0, ["nn-trial__instructions"])  # the GEMINI.md master is mapped, just not pushed yet


def test_a_copy_with_no_doc_is_an_orphan_on_either_machine(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "gone__instructions.md").write_text("x\n")
    (paths.ned_box_folder / "gone__instructions.md.previous").write_text("x\n")
    (paths.mac_folder / "gone__instructions.md").write_text("x\n")
    (paths.mac_folder / "nn-lifecycle-trial__instructions.md").write_text(CLEAN_TEXT)
    files = [{"id": "t", "name": "trial_nn-lifecycle-trial__instructions"}]
    code, out = _run(paths, _NnGdocs(files, {"t": DOC_TEXT}), ["--apply"], capsys)
    assert code == 1 and [(f["kind"], f["machine"], f["agent"]) for f in out["findings"]] == [
        ("orphan_copy", "ned-box", "gone"),
        ("orphan_copy", "mac", "gone"),
    ]
    assert "gone__instructions.md" in out["reasons"][0] and (paths.ned_box_folder / "gone__instructions.md").exists()


MAIN_CHANGED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _git(cwd, *arguments, when=MAIN_CHANGED - timedelta(days=5)):
    stamp = when.isoformat()
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-C", str(cwd), *arguments], check=True, capture_output=True, env=env)


def _worktrees(tmp_path: Path) -> Path:
    """An origin whose main changed AGENTS.md at MAIN_CHANGED, and worktrees cut before that: detached, a plain branch,
    a branch that edits AGENTS.md itself, and one already synced. Returns the worktrees folder."""
    origin, seed, folder = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "NN-worktrees"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "--quiet", str(origin), str(seed))
    (seed / "AGENTS.md").write_text("rule v1\n")
    (seed / "code.py").write_text("x = 1\n")
    _git(seed, "add", ".")
    _git(seed, "commit", "--quiet", "-m", "v1")
    _git(seed, "push", "--quiet", "origin", "HEAD:main")
    for name in ("detached", "plain", "edits-rules", "synced"):
        _git(tmp_path, "clone", "--quiet", str(origin), str(folder / name))
    _git(folder / "detached", "checkout", "--quiet", "--detach")
    _git(folder / "plain", "checkout", "--quiet", "-b", "plain-agent/task")
    _git(folder / "edits-rules", "checkout", "--quiet", "-b", "rules-agent/task")
    (folder / "edits-rules" / "AGENTS.md").write_text("my rule\n")
    (seed / "AGENTS.md").write_text("rule v2\n")
    (seed / "code.py").write_text("x = 2\n")
    _git(seed, "commit", "--quiet", "-am", "v2", when=MAIN_CHANGED)
    _git(seed, "push", "--quiet", "origin", "HEAD:main")
    _git(folder / "synced", "pull", "--quiet", "origin", "main")
    (folder / "not-a-repo").mkdir()
    return folder


@pytest.mark.parametrize(("hours_after", "flagged"), [(1, ["detached"]), (25, ["detached", "edits-rules", "plain"])])
def test_worktrees_behind_main_wait_a_day_on_a_branch_but_not_when_detached(tmp_path, hours_after, flagged):
    folder = _worktrees(tmp_path)
    findings, unchecked, errors = find_behind_worktrees(folder, subprocess.run, MAIN_CHANGED + timedelta(hours=hours_after))
    assert [Path(f["file"]).name for f in findings] == flagged
    assert all(f["paths"] == ["AGENTS.md"] and f["kind"] == "worktree_behind_main" for f in findings)
    owners = {Path(f["file"]).name: (f["agent"], f["branch"]) for f in findings}
    assert owners["detached"] == ("detached", "HEAD")
    assert len(unchecked) == 1 and "not-a-repo (not a git worktree" in unchecked[0] and errors == []


def _tmux(returncode, stderr="", error=None):
    """A run that answers tmux has-session as given and runs everything else for real."""

    def run(argv, **kwargs):
        if argv[0] != "tmux":
            return subprocess.run(argv, check=False, **kwargs)
        assert argv == ["tmux", "has-session", "-t", "=detached"]
        if error:
            raise error
        return subprocess.CompletedProcess(argv, returncode, stdout="", stderr=stderr)

    return run


PARKED = _tmux(1, "can't find session: detached\n")


def _flagged(folder, run, agents=("detached",)):
    findings, _, errors = find_behind_worktrees(folder, run, MAIN_CHANGED + timedelta(hours=1), agents)
    assert errors == []
    return [Path(f["file"]).name for f in findings]


@pytest.mark.parametrize("run", [PARKED, _tmux(1, "no server running on /tmp/tmux-1000/default\n")])
def test_a_worktree_the_start_refresh_will_move_is_left_out(tmp_path, run):
    folder = _worktrees(tmp_path)
    assert _flagged(folder, run) == []
    assert refresh_named_agent_worktree(folder / "detached") is True  # the real refresh does move it
    assert (folder / "detached" / "AGENTS.md").read_text() == "rule v2\n"


@pytest.mark.parametrize(
    "run",
    [
        _tmux(0),
        _tmux(1, "error connecting to /tmp/tmux-1000/default (Permission denied)\n"),
        _tmux(1, error=FileNotFoundError("tmux")),
        _tmux(1, error=subprocess.TimeoutExpired("tmux", 15)),
    ],
)
def test_a_detached_worktree_is_flagged_unless_tmux_says_its_agent_is_parked(tmp_path, run):
    assert _flagged(_worktrees(tmp_path), run) == ["detached"]


def test_a_detached_worktree_of_no_startable_agent_is_flagged(tmp_path):
    assert _flagged(_worktrees(tmp_path), PARKED, agents=("other",)) == ["detached"]


@pytest.mark.parametrize("change", ["edited", "untracked"])
def test_a_parked_worktree_the_refresh_will_not_move_is_flagged(tmp_path, change):
    folder = _worktrees(tmp_path)
    worktree = folder / "detached"
    (worktree / ("new.py" if change == "untracked" else "code.py")).write_text("x = 3\n")
    assert _flagged(folder, PARKED) == ["detached"]
    assert refresh_named_agent_worktree(worktree) is False


def test_the_check_leaves_out_parked_agents_named_in_nn_agents_json(tmp_path, capsys):
    paths = _paths(tmp_path)
    _worktrees(tmp_path)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "agents": {"detached": {}}}))

    def run(argv, **kwargs):
        return (PARKED if argv[0] == "tmux" else _NnGdocs([], {}))(argv, **kwargs)

    code = run_instructions_export_drift_check_cli(
        [], paths=paths, run=run, hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda: MAIN_CHANGED + timedelta(hours=1)
    )
    assert (code, json.loads(capsys.readouterr().out)["findings"]) == (0, [])


@pytest.mark.parametrize(("failing", "timeout"), [("fetch", False), ("log", False), ("fetch", True)])
def test_git_failure_in_a_real_worktree_ends_in_error_keeping_other_findings(tmp_path, capsys, failing, timeout):
    paths = _paths(tmp_path)
    _worktrees(tmp_path)
    (paths.ned_box_folder / "gone__instructions.md").write_text("x\n")

    def run(argv, **kwargs):
        if argv[0] == "git" and argv[3] == failing:
            if timeout:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return subprocess.CompletedProcess(argv, 128, stdout="", stderr="fatal: unable to access")
        return _NnGdocs([], {})(argv, **kwargs)

    code = run_instructions_export_drift_check_cli(
        [], paths=paths, run=run, hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda: MAIN_CHANGED + timedelta(hours=1)
    )
    out = json.loads(capsys.readouterr().out)
    assert (code, out["output_state"]) == (2, "error")
    assert "orphan_copy" in [f["kind"] for f in out["findings"]]
    expected = f"git {failing}: TimeoutExpired: Command" if timeout else f"git {failing} exited 128: fatal: unable to access"
    assert any(expected in reason and "went unchecked" in reason for reason in out["reasons"])


def test_worktree_findings_reach_the_report_and_are_never_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    _worktrees(tmp_path)
    detached = paths.worktrees_folder / "detached" / "AGENTS.md"
    code = run_instructions_export_drift_check_cli(
        ["--apply"], paths=paths, run=_NnGdocs([], {}), hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda: MAIN_CHANGED + timedelta(hours=1)
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and [f["kind"] for f in out["findings"]] == ["worktree_behind_main"]
    assert "detached: merge origin/main" in out["reasons"][0] and detached.read_text() == "rule v1\n"
    assert any("not-a-repo" in item for item in out["unchecked"])


def _post_paths(tmp_path):
    paths = _paths(tmp_path)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER"}))
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    (paths.mac_folder / "a__instructions.md").write_text("old\n")
    return paths


def _posts(fake):
    return [call for call in fake.calls if call[2] == "nn.agent_systems.named_agents.send_named_agent_message"]


def test_post_new_posts_each_unfixed_finding_once_and_again_after_a_doc_edit(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    (post,) = _posts(fake)
    assert code == 1 and post[3:7] == ["--from", "instructions-drift-check", "--to", "maintenance_manager"]
    assert "Mac copy of a's instructions" in post[-1] and "ned-box copy" not in post[-1]  # the fixed ned-box copy isn't posted
    assert len(out["posted"]) == 1
    fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, _posts(fake), out["posted"]) == (1, [], [])
    fake = _NnGdocs(_files("a"), {"id-a": "new rule\n"})  # the doc changed, so the Mac copy drifted anew
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    assert len(_posts(fake)) == 1


def test_post_new_reposts_after_seven_days(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    for days, posts in ((0, 1), (6, 0), (8, 1)):
        fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
        when = MAIN_CHANGED + timedelta(days=days)
        run_instructions_export_drift_check_cli(
            ["--post-new"], paths=paths, run=fake, hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda w=when: w
        )
        capsys.readouterr()
        assert len(_posts(fake)) == posts, days


def test_failed_post_exits_2_and_the_next_run_retries(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    fake.post_returncode = 1
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, out["output_state"]) == (2, "error") and not paths.seen_file.exists()
    assert "send_named_agent_message exit 1: quota" in out["reasons"][-1] and "the next run retries" in out["reasons"][-1]
    assert out["fixed"] == [str(paths.ned_box_folder / "a__instructions.md")] and len(out["findings"]) == 2  # what the run did is kept
    fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    code, out = _run(paths, fake, ["--post-new"], capsys)
    assert len(_posts(fake)) == 1 and len(out["posted"]) == 1 and (out["dry_run"], out["changed"]) == (False, True)


@pytest.mark.parametrize(("text", "problem"), [("[]", "is not a JSON object"), ('{"half', "is not valid JSON")])
def test_a_corrupt_seen_file_exits_2_naming_it(tmp_path, capsys, text, problem):
    paths = _post_paths(tmp_path)
    paths.seen_file.parent.mkdir(parents=True)
    paths.seen_file.write_text(text)
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--post-new"], capsys)
    assert code == 2 and f"{paths.seen_file} {problem}" in out["reasons"][-1] and len(out["findings"]) == 2


def test_two_titles_for_one_agent_are_a_finding_and_its_copies_are_left_alone(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = paths.ned_box_folder / "x__instructions.md"
    copy.write_text("live\n")
    files = [{"id": "1", "name": "x__instructions"}, {"id": "2", "name": "Old — x__instructions"}]
    fake = _NnGdocs(files, {})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert code == 1 and out["findings"] == [{"kind": "duplicate_agent", "agent": "x", "titles": ["Old — x__instructions", "x__instructions"]}]
    assert "both map to x" in out["reasons"][0] and copy.read_text() == "live\n" and all(call[3] != "export" for call in fake.calls)


def test_post_new_without_apply_is_not_a_dry_run(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--post-new"], capsys)
    assert (code, out["dry_run"], out["changed"], len(out["posted"])) == (1, False, True, 2)
    code, out = _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), [], capsys)
    assert (out["dry_run"], out["changed"]) == (True, False)


def test_a_worktree_whose_git_dir_is_broken_is_an_error_not_unchecked(tmp_path):
    broken = tmp_path / "NN-worktrees" / "broken"
    broken.mkdir(parents=True)
    (broken / ".git").write_text("gitdir: /nowhere/.git/worktrees/broken\n")
    findings, unchecked, errors = find_behind_worktrees(tmp_path / "NN-worktrees", subprocess.run, MAIN_CHANGED)
    assert (findings, unchecked) == ([], []) and len(errors) == 1 and "broken (git rev-parse exited" in errors[0]


def test_post_new_posts_check_errors_once(tmp_path, capsys):
    from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import PlainTextMastersError

    paths = _post_paths(tmp_path)

    def masters(repo_root, masters_paths, docs_account, run):
        raise PlainTextMastersError("pending suggestions")

    for posts in (1, 0):
        fake = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
        code, _out = _run(paths, fake, ["--apply", "--post-new"], capsys, masters_check=masters)
        assert code == 2 and len(_posts(fake)) == posts
    first = _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    paths.seen_file.unlink()
    _run(paths, first, ["--apply", "--post-new"], capsys, masters_check=masters)
    assert "Check error: plain_text_masters_export --check failed" in _posts(first)[0][-1]


def test_an_aborted_check_is_still_posted_under_post_new(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _NnGdocs(_files("a"), {}, fail_export="id-a")
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, out["output_state"], out["findings"]) == (2, "error", [])
    (post,) = _posts(fake)
    error = post[-1].partition("Check error: ")[2]
    assert all(part in error for part in ("nn-gdocs", "export ", "exited 2", "API error 503")) and len(out["posted"]) == 1


def test_the_same_export_failure_is_posted_only_once_in_7_days(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _NnGdocs(_files("a"), {}, fail_export="id-a")
    for _ in range(2):
        code, _out = _run(paths, fake, ["--apply", "--post-new"], capsys)
        assert code == 2
    assert len(_posts(fake)) == 1


def test_a_new_change_on_main_reposts_a_worktree_finding(tmp_path):
    folder = _worktrees(tmp_path)
    now = MAIN_CHANGED + timedelta(hours=1)
    (before,), _, _ = find_behind_worktrees(folder, subprocess.run, now)
    seed = tmp_path / "seed"
    (seed / "AGENTS.md").write_text("rule v3\n")
    _git(seed, "commit", "--quiet", "-am", "v3", when=MAIN_CHANGED)
    _git(seed, "push", "--quiet", "origin", "HEAD:main")
    (after,), _, _ = find_behind_worktrees(folder, subprocess.run, now)
    assert before["main_change"] != after["main_change"] and finding_key(before) != finding_key(after)


def test_a_skill_renamed_on_main_flags_the_worktree_that_still_has_the_old_name(tmp_path):
    folder = _worktrees(tmp_path)
    seed = tmp_path / "seed"
    (seed / ".agents" / "skills" / "a").mkdir(parents=True)
    (seed / ".agents" / "skills" / "a" / "SKILL.md").write_text("skill\n")
    _git(seed, "add", ".")
    _git(seed, "commit", "--quiet", "-m", "add a")
    _git(seed, "push", "--quiet", "origin", "HEAD:main")
    worktree = folder / "synced"
    _git(worktree, "pull", "--quiet", "origin", "main")
    _git(worktree, "checkout", "--quiet", "--detach")
    _git(seed, "mv", ".agents/skills/a", ".agents/skills/b")
    _git(seed, "commit", "--quiet", "-m", "rename a to b", when=MAIN_CHANGED)
    _git(seed, "push", "--quiet", "origin", "HEAD:main")
    findings, _, errors = find_behind_worktrees(folder, subprocess.run, MAIN_CHANGED + timedelta(hours=1))
    synced = [f for f in findings if Path(f["file"]).name == "synced"]
    assert errors == [] and synced[0]["paths"] == [".agents/skills/a/SKILL.md", ".agents/skills/b/SKILL.md"]


def test_any_abort_after_a_rewrite_still_reports_the_rewrite(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    (paths.ned_box_folder / "b__instructions.md").write_bytes(b"\xff\xfe not utf-8")
    code, out = _run(paths, _NnGdocs(_files("a", "b"), {"id-a": DOC_TEXT, "id-b": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["output_state"], out["changed"]) == (2, "error", True)
    assert out["fixed"] == [str(paths.ned_box_folder / "a__instructions.md")] and "UnicodeDecodeError" in out["reasons"][0]


def _mac_run(paths, fake, argv, capsys, masters_check=_clean_masters):
    code = run_instructions_export_drift_check_cli(
        argv, paths=paths, run=fake, hostname=lambda: "Some-MacBook", platform=lambda: "darwin", masters_check=masters_check
    )
    return code, json.loads(capsys.readouterr().out)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_mac_apply_never_crosses_masters(tmp_path, capsys):
    """Both CLAUDE.md masters resolve to ~/.claude/CLAUDE.md; on the Mac only the Mac master may write it."""
    paths = _paths(tmp_path)
    claude = _write(tmp_path / ".claude" / "CLAUDE.md", "mac rules\n")
    files = [{"id": "nb", "name": "ned_box_claude__instructions"}, {"id": "mc", "name": "mac_claude__instructions"}]
    fake = _NnGdocs(files, {"nb": "h\n---\nned-box rules\n", "mc": "h\n---\nmac rules\n"})
    code, out = _mac_run(paths, fake, ["--apply"], capsys)
    assert (code, out["output_state"], out["fixed"]) == (0, "clean", []) and claude.read_text() == "mac rules\n"
    assert [call[4] for call in fake.calls if call[3] == "export"] == ["mc"]  # the ned-box master maps to nothing here
    fake = _NnGdocs(files, {"nb": "h\n---\nned-box rules\n", "mc": "h\n---\nnew mac rules\n"})
    code, out = _mac_run(paths, fake, ["--apply"], capsys)
    assert (code, out["fixed"]) == (1, [str(claude)]) and claude.read_text() == "new mac rules\n"
    assert [(f["kind"], f["machine"], f["file"]) for f in out["findings"]] == [("content_drift", "mac", str(claude))]


def test_mac_apply_rewrites_the_macs_own_copies_and_ignores_mac_state(tmp_path, capsys):
    paths = _paths(tmp_path)
    leader = _write(paths.ned_box_folder / "nn-leader__instructions.md", "old\n")  # ~/.config/nn-agents on the Mac
    gemini = _write(tmp_path / ".gemini" / "config" / "GEMINI.md", "old\n")
    codex = _write(tmp_path / ".codex" / "AGENTS.md", "old\n")
    _write(paths.mac_folder / "nn-leader__instructions.md", "stale\n")  # a mac-state folder isn't the Mac's own
    files = _files("nn-leader", "nn-trial") + [
        {"id": "g", "name": "agy__instructions"},
        {"id": "cx", "name": "codex__instructions"},
        {"id": "mc", "name": "mac_claude__instructions"},
    ]
    ruled = "h\n---\n" + DOC_TEXT
    fake = _NnGdocs(files, {"id-nn-leader": DOC_TEXT, "g": ruled, "cx": ruled})
    code, out = _mac_run(paths, fake, ["--apply"], capsys)
    assert code == 1 and sorted(out["fixed"]) == sorted(map(str, (leader, gemini, codex)))
    assert {(f["machine"], f["file"]) for f in out["findings"]} == {("mac", str(p)) for p in (leader, gemini, codex)}
    assert all(p.read_text() == CLEAN_TEXT for p in (leader, gemini, codex))
    assert all("rewritten from the doc" in reason for reason in out["reasons"])
    assert out["unmapped"] == [] and out["unchecked"] == [str(tmp_path / ".claude" / "CLAUDE.md")]


def test_mac_dry_run_says_to_rerun_with_apply(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = _write(paths.ned_box_folder / "nn-leader__instructions.md", "old\n")
    code, out = _mac_run(paths, _NnGdocs(_files("nn-leader"), {"id-nn-leader": DOC_TEXT}), [], capsys)
    assert (code, out["fixed"]) == (1, []) and copy.read_text() == "old\n"
    assert out["reasons"][0].startswith(f"Mac copy {copy} differs") and "rerun with --apply" in out["reasons"][0]


def test_mac_runs_only_the_copy_comparison(tmp_path, capsys):
    paths = _paths(tmp_path)
    _write(paths.ned_box_folder / "gone__instructions.md", "x\n")  # would be an orphan on ned-box
    _write(tmp_path / "NN-worktrees" / "x" / "AGENTS.md", "x\n")
    called = []

    def masters(*args):
        called.append(args)
        return {"output_state": "clean", "files": []}

    dupes = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "a__instructions"}]
    fake = _NnGdocs(dupes, {})
    code, out = _mac_run(paths, fake, ["--apply"], capsys, masters_check=masters)
    assert code == 1 and called == [] and [f["kind"] for f in out["findings"]] == ["duplicate_title"]
    assert all(call[3] != "export" for call in fake.calls) and out["unchecked"] == []


def test_an_unknown_linux_host_is_refused_even_with_a_mac_like_name(tmp_path, capsys):
    fake = _NnGdocs(_files("a"), {})
    code, out = _run(_paths(tmp_path), fake, ["--apply"], capsys, hostname=lambda: "MacBook-Air.local", platform=lambda: "linux")
    assert (code, out["output_state"], fake.calls) == (2, "error", [])


def test_mac_post_new_exits_2_before_reading_anything(tmp_path, capsys):
    paths = _paths(tmp_path)
    fake = _NnGdocs(_files("nn-leader"), {})
    code, out = _mac_run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, out["output_state"]) == (2, "error") and "--post-new" in out["reasons"][0] and fake.calls == []


def test_mac_reasons_seen_from_ned_box_say_the_mac_job_re_exports(tmp_path, capsys):
    paths = _paths(tmp_path)
    _write(paths.mac_folder / "nn-leader__instructions.md", "old\n")
    code, out = _run(paths, _NnGdocs(_files("nn-leader"), {"id-nn-leader": DOC_TEXT}), [], capsys)
    assert code == 1 and "the Mac's daily drift-check job" in out["reasons"][0] and "instructions-drift-check.log" in out["reasons"][0]


def test_both_machines_map_the_same_tool_level_masters():
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import MACHINE_FILE_COPIES_BY_MACHINE

    ned_box, mac = MACHINE_FILE_COPIES_BY_MACHINE["ned-box"], MACHINE_FILE_COPIES_BY_MACHINE["mac"]
    assert set(ned_box) == set(mac)
    assert all(label == "mac" for copies in mac.values() for label, _ in copies)  # the Mac writes only its own files
    assert all(relative.startswith(".local/state/nn-agents/mac-state/") for copies in ned_box.values() for label, relative in copies if label == "mac")
    targets = [relative for copies in mac.values() for _, relative in copies]
    assert len(targets) == len(set(targets))  # no two masters write one Mac file


def test_launchd_plist_template_runs_apply_without_posting_and_names_no_host():
    import plistlib

    template = Path(__file__).parents[1] / "nn-instructions-drift-check.plist"
    text = template.read_text()
    assert "Users/" not in text and "ned-box" not in text.split("-->")[-1]
    job = plistlib.loads(text.replace("__HOME__", "/home/u").replace("__UV__", "/home/u/.local/bin/uv").encode())
    assert job["Label"] == "com.nedsnodes.nn-instructions-drift-check"
    assert job["ProgramArguments"] == [
        "/home/u/.local/bin/uv", "run", "--frozen", "--project", "/home/u/NN", "python", "-m", "nn.operations.maintenance.instructions_export_drift_check", "--apply",
    ]  # fmt: skip
    assert job["StartCalendarInterval"] == {"Hour": 7, "Minute": 20}  # before ned-box's 07:45 run and the Mac's 10-minute push
    assert job["StandardOutPath"].startswith("/home/u/") and "RunAtLoad" not in job


@pytest.mark.parametrize(
    ("returncode", "stderr", "findings"),
    [
        (1, "error connecting to /tmp/tmux-1000/default (No such file or directory)\n", []),  # no tmux server since the last boot
        (1, "error connecting to /tmp/tmux-1000/default (Permission denied)\n", ["detached"]),
        (1, "error connecting to /tmp/tmux-1000/default (Connection refused)\n", ["detached"]),
        (1, "tmux: error while loading shared libraries: libevent.so: No such file or directory\n", ["detached"]),
    ],
)
def test_a_parked_agents_worktree_is_left_out_when_no_tmux_server_has_run_since_boot(tmp_path, capsys, returncode, stderr, findings):
    paths = _paths(tmp_path)
    _worktrees(tmp_path)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "agents": {"detached": {}}}))
    tmux = _tmux(returncode, stderr)

    def run(argv, **kwargs):
        return (tmux if argv[0] == "tmux" else _NnGdocs([], {}))(argv, **kwargs)

    code = run_instructions_export_drift_check_cli(
        [], paths=paths, run=run, hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda: MAIN_CHANGED + timedelta(hours=1)
    )
    out = json.loads(capsys.readouterr().out)
    assert [(finding["kind"], finding["agent"]) for finding in out["findings"]] == [("worktree_behind_main", name) for name in findings]
    assert code == (1 if findings else 0)


# --- the rest of the drift check's promises ---


def test_code_keeps_its_backslashes(tmp_path, capsys):
    paths = _paths(tmp_path)
    doc = "Run \\~/x and `a\\_b`.\n\n```\ngrep 'a\\.b' c\\_d\n```\n"
    copy = paths.ned_box_folder / "a__instructions.md"
    copy.write_text("Run ~/x and `a\\_b`.\n\n```\ngrep 'a\\.b' c\\_d\n```\n")
    assert _run(paths, _NnGdocs(_files("a"), {"id-a": doc}), [], capsys)[0] == 0


def test_apply_replaces_an_earlier_previous_copy(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = paths.ned_box_folder / "a__instructions.md"
    copy.write_text("newer\n")
    previous = copy.with_name(copy.name + ".previous")
    previous.write_text("oldest\n")
    _run(paths, _NnGdocs(_files("a"), {"id-a": DOC_TEXT}), ["--apply"], capsys)
    assert (copy.read_text(), previous.read_text()) == (CLEAN_TEXT, "newer\n")


def test_two_docs_of_any_type_with_one_title_are_a_finding_and_other_docs_are_still_compared(tmp_path, capsys):
    paths = _paths(tmp_path)
    (paths.ned_box_folder / "a__instructions.md").write_text("old\n")
    files = [*_files("a"), {"id": "1", "name": "NN Goals"}, {"id": "2", "name": "NN Goals"}]
    _, out = _run(paths, _NnGdocs(files, {"id-a": DOC_TEXT}), [], capsys)
    assert sorted(finding["kind"] for finding in out["findings"]) == ["content_drift", "duplicate_title"]


@pytest.mark.parametrize("text", ["[]", "null", "{oops", ""])
def test_a_broken_seen_file_sends_nothing_and_is_named(tmp_path, capsys, text):
    paths, fake = _post_paths(tmp_path), _NnGdocs(_files("a"), {"id-a": DOC_TEXT})
    seen = tmp_path / ".local/state/nn-agents/maintenance_manager/instructions-drift-seen.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_text(text)
    code, out = _run(paths, fake, ["--post-new"], capsys)
    assert (code, _posts(fake), seen.read_text()) == (2, [], text)
    assert any(str(seen) in reason for reason in out["reasons"])


def test_a_refused_run_gives_only_output_state_and_reasons(tmp_path, capsys):
    paths = _paths(tmp_path)
    assert set(_run(paths, _NnGdocs([], {}), [], capsys, hostname=lambda: "elsewhere")[1]) == {"output_state", "reasons"}
    assert set(_mac_run(paths, _NnGdocs([], {}), ["--post-new"], capsys)[1]) == {"output_state", "reasons"}


def _behind(tmp_path, capsys, now, run=None):
    """Run the whole check at a time, and return the names of the worktrees it reports."""
    code = run_instructions_export_drift_check_cli(
        [], paths=DriftPaths(home=tmp_path), run=run or _NnGdocs([], {}), hostname=lambda: "ned-box", masters_check=_clean_masters, now=lambda: now
    )
    out = json.loads(capsys.readouterr().out)
    assert code in (0, 1), out["reasons"]
    return sorted(Path(finding["file"]).name for finding in out["findings"])


def _push_to_main(tmp_path, file, text, when):
    seed = tmp_path / "seed"
    (seed / file).parent.mkdir(parents=True, exist_ok=True)
    (seed / file).write_text(text)
    _git(seed, "add", ".")
    _git(seed, "commit", "--quiet", "-m", "change", when=when)
    _git(seed, "push", "--quiet", "origin", "HEAD:main")


@pytest.mark.parametrize(("hours", "expected"), [(23, ["detached"]), (24, ["detached", "edits-rules", "plain"])])
def test_a_branch_waits_24_hours_from_the_first_change_whatever_comes_later(tmp_path, capsys, hours, expected):
    _paths(tmp_path)
    _worktrees(tmp_path)
    _push_to_main(tmp_path, "AGENTS.md", "rule v3\n", MAIN_CHANGED + timedelta(hours=20))
    (tmp_path / "NN-worktrees" / "synced").rename(tmp_path / "synced")  # behind v3 only, so not part of this
    assert _behind(tmp_path, capsys, MAIN_CHANGED + timedelta(hours=hours)) == expected


def test_a_worktree_whose_file_already_equals_mains_is_not_behind(tmp_path, capsys):
    _paths(tmp_path)
    worktree = _worktrees(tmp_path) / "plain"
    (worktree / "AGENTS.md").write_text("rule v2\n")
    _git(worktree, "commit", "--quiet", "-am", "copy the rule")
    assert "plain" not in _behind(tmp_path, capsys, MAIN_CHANGED + timedelta(days=2))


@pytest.mark.parametrize(
    ("file", "counts"),
    [("CLAUDE.md", True), ("GEMINI.md", True), (".agents/skills/x/SKILL.md", True), (".claude/skills/x/SKILL.md", True), ("README.md", False)],
)
def test_which_files_of_main_count_as_rules(tmp_path, capsys, file, counts):
    _paths(tmp_path)
    folder = _worktrees(tmp_path)
    _git(folder / "synced", "checkout", "--quiet", "--detach")
    _push_to_main(tmp_path, file, "new\n", MAIN_CHANGED)
    assert ("synced" in _behind(tmp_path, capsys, MAIN_CHANGED + timedelta(hours=1))) is counts


# --- worktrees that their agent's next start will update, a day after main's change ---


def _behind_when_parked(tmp_path, capsys, name, *, gh=None, session=False):
    """Run the whole check with this worktree's agent in CONFIG's agents. gh is its answer, or None if it must not be asked.
    Returns whether the worktree is reported. The run must have no error."""
    paths = _paths(tmp_path)
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "agents": {name: {}}}))
    worktree = paths.worktrees_folder / name
    commit = subprocess.run(["git", "-C", str(worktree), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def run(argv, **kwargs):
        if argv[0] == "tmux":
            assert argv == ["tmux", "has-session", "-t", f"={name}"]
            return subprocess.CompletedProcess(argv, 0 if session else 1, stdout="", stderr="" if session else f"can't find session: {name}\n")
        if argv[0] == "gh":
            assert gh is not None, "gh was asked about a commit that origin/main has"
            assert argv == ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{commit}/pulls"]
            assert Path(kwargs["cwd"]) == worktree
            if isinstance(gh, Exception):
                raise gh
            return subprocess.CompletedProcess(argv, gh[0], stdout=gh[1], stderr="gh: HTTP 502" if gh[0] else "")
        return _NnGdocs([], {})(argv, **kwargs)

    names = _behind(tmp_path, capsys, MAIN_CHANGED + timedelta(hours=25), run)
    assert set(names) - {name} == {"detached", "edits-rules", "plain"} - {name}
    return name in names


@pytest.mark.parametrize(("session", "edited", "reported"), [(False, False, False), (True, False, True), (False, True, True)])
def test_a_branch_without_a_commit_of_its_own_is_left_out_if_its_agent_is_parked_and_it_is_clean(tmp_path, capsys, session, edited, reported):
    folder = _worktrees(tmp_path)
    if edited:
        (folder / "plain" / "code.py").write_text("x = 3\n")
    assert _behind_when_parked(tmp_path, capsys, "plain", session=session) is reported


OPEN_PULL = {"number": 7, "merged_at": None, "base": {"ref": "main"}}
MERGED_PULL = {"number": 8, "merged_at": "2026-12-01T09:00:00Z", "base": {"ref": "main"}}


@pytest.mark.parametrize("name", ["plain", "detached"])
@pytest.mark.parametrize(
    ("gh", "reported"),
    [
        ((0, json.dumps([OPEN_PULL, MERGED_PULL])), False),
        ((0, json.dumps([OPEN_PULL])), True),
        ((0, "[]"), True),
        ((1, ""), True),
        (subprocess.TimeoutExpired("gh", 15), True),
    ],
    ids=["merged", "open", "no-pull-request", "fails", "times-out"],
)
def test_a_commit_that_main_lacks_counts_as_merged_only_if_gh_says_so(tmp_path, capsys, name, gh, reported):
    worktree = _worktrees(tmp_path) / name
    (worktree / "code.py").write_text("x = 3\n")
    _git(worktree, "commit", "--quiet", "-am", "local")
    assert _behind_when_parked(tmp_path, capsys, name, gh=gh) is reported


# --- the titles that count, and the old ones that no longer do ---


def _doc(title, doc_id="1"):
    return {"id": doc_id, "name": title}


@pytest.mark.parametrize("title", ["NN a__instructions", "NN Test — NN a__instructions"])
def test_an_agents_doc_with_its_old_title_is_not_its_doc(tmp_path, capsys, title):
    paths = _paths(tmp_path)
    copy = _write(paths.ned_box_folder / "a__instructions.md", "live\n")
    fake = _NnGdocs([_doc(title)], {"1": DOC_TEXT})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, [(f["kind"], f["file"]) for f in out["findings"]], out["fixed"]) == (1, [("orphan_copy", str(copy))], [])
    assert copy.read_text() == "live\n"


@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_every_tool_level_doc_maps_to_its_copies(tmp_path, capsys, machine):
    paths = _paths(tmp_path)
    own = {"codex__instructions": ".codex/AGENTS.md", "ned_box_claude__instructions": ".claude/CLAUDE.md"}
    if machine == "mac":
        own = {"codex__instructions": ".codex/AGENTS.md", "mac_claude__instructions": ".claude/CLAUDE.md", "agy__instructions": ".gemini/config/GEMINI.md"}
    pushed = {"agy__instructions": "gemini-GEMINI.md", "mac_claude__instructions": "claude-CLAUDE.md", "codex__instructions": "codex-AGENTS.md"}
    files = [_doc(title, title) for title in OLD_TOOL_TITLES]
    copies = {_write(tmp_path / file, "old\n"): title for title, file in own.items()}
    macs = [_write(paths.mac_folder / file, "old\n") for file in pushed.values()]
    fake = _NnGdocs(files, {title: f"h\n---\nbody of {title}\n" for title in OLD_TOOL_TITLES})
    code, out = (_mac_run if machine == "mac" else _run)(paths, fake, ["--apply"], capsys)
    assert code == 1 and sorted(out["fixed"]) == sorted(map(str, copies))
    assert all(copy.read_text() == f"body of {title}\n" for copy, title in copies.items())
    expected = [*copies, *(macs if machine == "ned-box" else [])]
    assert sorted((f["kind"], f["file"]) for f in out["findings"]) == sorted(("content_drift", str(copy)) for copy in expected)


@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_a_tool_level_doc_with_its_old_title_never_reaches_a_copy(tmp_path, capsys, machine):
    paths = _paths(tmp_path)
    files = [".codex/AGENTS.md", ".claude/CLAUDE.md", ".gemini/config/GEMINI.md"]
    copies = [_write(tmp_path / file, "live\n") for file in files]
    copies += [_write(paths.mac_folder / file, "live\n") for file in ("gemini-GEMINI.md", "claude-CLAUDE.md", "codex-AGENTS.md")]
    fake = _NnGdocs([_doc(old, title) for title, old in OLD_TOOL_TITLES.items()], dict.fromkeys(OLD_TOOL_TITLES, "h\n---\nnew\n"))
    code, out = (_mac_run if machine == "mac" else _run)(paths, fake, ["--apply"], capsys)
    assert (code, out["findings"], out["fixed"]) == (0, [], [])
    assert all(copy.read_text() == "live\n" for copy in copies)


@pytest.mark.parametrize("order", [1, -1])
def test_a_doc_and_a_trial_doc_for_one_agent_are_a_finding_and_neither_is_compared(tmp_path, capsys, order):
    paths = _paths(tmp_path)
    copy = _write(paths.ned_box_folder / "a__instructions.md", "live\n")
    titles = ["a__instructions", "trial_a__instructions"]
    fake = _NnGdocs([_doc(titles[0], "1"), _doc(titles[1], "2")][::order], {})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, [f["kind"] for f in out["findings"]], out["fixed"]) == (1, ["duplicate_agent"], [])
    assert set(out["findings"][0]["titles"]) == set(titles)
    assert copy.read_text() == "live\n" and all(call[3] != "export" for call in fake.calls)


@pytest.mark.parametrize(
    ("title", "file"),
    [
        ("a__instructions", ".config/nn-agents/a__instructions.md"),
        ("codex__instructions", ".codex/AGENTS.md"),
        ("ned_box_claude__instructions", ".claude/CLAUDE.md"),
    ],
)
@pytest.mark.parametrize("order", [1, -1])
def test_a_doc_with_the_old_title_does_not_keep_the_right_one_from_being_compared(tmp_path, capsys, title, file, order):
    paths = _paths(tmp_path)
    copy = _write(tmp_path / file, "old\n")
    files = [_doc(title, "right"), _doc(OLD_TITLES[title], "old")][::order]
    fake = _NnGdocs(files, {"right": "h\n---\nright\n", "old": "h\n---\nwrong\n"})
    code, out = _run(paths, fake, ["--apply"], capsys)
    assert (code, [f["kind"] for f in out["findings"]], out["fixed"]) == (1, ["content_drift"], [str(copy)])
    assert "right" in copy.read_text() and "wrong" not in copy.read_text()


def test_a_link_that_shows_a_masters_old_title_is_a_finding(tmp_path, capsys):
    files = [_doc(title, f"id-{title}") for title in OLD_TITLES]
    exact = SECTION + " ".join(_link(file) for file in files)
    assert _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=exact), [], capsys)[1]["findings"] == []
    page = SECTION + " ".join(_link(file, OLD_TITLES[file["name"]]) for file in files)
    code, out = _run(DriftPaths(home=tmp_path), _NnGdocs(files, {}, page_text=page), [], capsys)
    assert code == 1
    assert sorted((f["kind"], f["title"]) for f in out["findings"]) == sorted(("master_not_linked", title) for title in OLD_TITLES)


@pytest.mark.parametrize("title", ["trial_a__instructions", "Old — a__instructions"])
def test_a_trial_or_labelled_doc_needs_no_link(tmp_path, capsys, title):
    code, out = _run(_paths(tmp_path), _NnGdocs([_doc(title)], {}, page_text=SECTION), [], capsys)
    assert (code, out["findings"]) == (0, [])


def test_unmapped_has_the_titles_as_they_are(tmp_path, capsys):
    titles = ["a__instructions", "trial_b__instructions", "Old — c__instructions", "NN d__instructions"]
    code, out = _run(_paths(tmp_path), _NnGdocs([_doc(title, str(number)) for number, title in enumerate(titles)], {}), [], capsys)
    assert (code, sorted(out["unmapped"])) == (0, sorted(titles))
