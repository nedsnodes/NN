import json
import subprocess
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import (
    DriftPaths,
    run_instructions_export_drift_check_cli,
)
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import PlainTextMastersError

DOC_TEXT = "Run \\~/.local/bin/x with NN Maintenance\\_\\_hld.\n"
CLEAN_TEXT = "Run ~/.local/bin/x with NN Maintenance__hld.\n"


AGENTS_FOLDER = ".config/nn-agents"  # the agents' copies
MAC_FOLDER = ".local/state/nn-agents/mac-state/instructions"  # what the Mac pushed
MASTERS_PAGE = "agent_instruction_masters__list"
CODEX = {"id": "cx", "name": "codex__instructions"}
MONDAY = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _link(file, title=None):
    return f"[{title or file['name']}](https://docs.google.com/document/d/{file['id']}/edit)"


class _NnGdocs:
    """Fake nn-gdocs: list-folder returns files and the masters page; export writes each doc's text; read returns the
    masters page, which links every file unless page_text is given."""

    def __init__(self, files, docs, fail_export=None, page_text=None, fail_read=False, page_titles=(MASTERS_PAGE,)):
        self.page_text = page_text if page_text is not None else " ".join(_link(file) for file in files)
        self.fail_read = fail_read
        self.pages = [{"id": f"page-{number}", "name": title} for number, title in enumerate(page_titles)]
        self.files, self.docs, self.fail_export, self.calls, self.post_returncode = files, docs, fail_export, [], 0

    def __call__(self, argv, **kwargs):
        assert argv[0] not in ("git", "gh"), f"the check may not run {argv}"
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
            assert ("--pending-suggestions", "apply") in pairwise(argv), "a copy is compared with the text that a start writes"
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
    (tmp_path / MAC_FOLDER).mkdir(parents=True)
    return paths


def _files(*names):
    return [{"id": f"id-{name}", "name": f"{name}__instructions"} for name in names]


def _clean_masters(repo_root, masters_paths, docs_account, run):
    return {"output_state": "clean", "files": []}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _doc(title, doc_id="1"):
    return {"id": doc_id, "name": title}


def _codex_gdocs(text=DOC_TEXT, **options):
    """The one doc codex__instructions, which has a copy on each machine."""
    return _NnGdocs([CODEX], {"cx": "h\n\n---\n\n" + text}, **options)


def _codex_copies(paths, ned_box_text, mac_text):
    """Write codex's copy on ned-box and the one that the Mac pushed."""
    return _write(paths.home / ".codex/AGENTS.md", ned_box_text), _write(paths.home / MAC_FOLDER / "codex-AGENTS.md", mac_text)


def _run(paths, fake, argv, capsys, hostname=lambda: "ned-box", masters_check=_clean_masters, platform=lambda: "linux", now=MONDAY):
    code = run_instructions_export_drift_check_cli(
        argv, paths=paths, run=fake, hostname=hostname, platform=platform, masters_check=masters_check, now=lambda: now
    )
    return code, read_command_output("instructions_export_drift_check", code, *capsys.readouterr())


def test_matching_copies_are_clean(tmp_path, capsys):
    paths = _paths(tmp_path)
    _codex_copies(paths, CLEAN_TEXT, CLEAN_TEXT)
    code, out = _run(paths, _codex_gdocs(), [], capsys)
    assert (code, out["output_state"], out["findings"]) == (0, "clean", [])
    _write(paths.home / AGENTS_FOLDER / "a__instructions.md", CLEAN_TEXT)
    fake = _NnGdocs([*_files("a", "b"), {"id": "x", "name": "NN Goals"}], {"id-a": DOC_TEXT})
    code, out = _mac_run(paths, fake, [], capsys)
    assert (code, out["output_state"], out["checked_agents"]) == (0, "clean", ["a"])  # b has no copy, so it isn't exported


def test_escaped_and_drifted_copies_are_reported_not_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    copies = _codex_copies(paths, DOC_TEXT, "old text\n")
    code, out = _run(paths, _codex_gdocs(), [], capsys)
    assert (code, out["output_state"], out["dry_run"], out["changed"]) == (1, "drift", True, False)
    assert {(f["kind"], f["machine"]) for f in out["findings"]} == {("escaped", "ned-box"), ("content_drift", "mac")}
    assert [copy.read_text() for copy in copies] == [DOC_TEXT, "old text\n"]


def test_apply_rewrites_only_ned_box_copies_and_keeps_previous(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy, mac_copy = _codex_copies(paths, "old text\n", "old text\n")
    code, out = _run(paths, _codex_gdocs(), ["--apply"], capsys)
    assert (code, out["changed"], out["fixed"]) == (1, True, [str(copy)])
    assert copy.read_text() == CLEAN_TEXT and mac_copy.read_text() == "old text\n"
    assert copy.with_name("AGENTS.md.previous").read_text() == "old text\n"
    code, out = _run(paths, _codex_gdocs(), ["--apply"], capsys)
    assert [f["machine"] for f in out["findings"]] == ["mac"] and out["fixed"] == []


@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_duplicate_titles_are_flagged_and_not_compared(tmp_path, capsys, machine):
    paths = _paths(tmp_path)
    file, name = (".codex/AGENTS.md", "codex") if machine == "ned-box" else (".config/nn-agents/a__instructions.md", "a")
    copy = _write(tmp_path / file, "live\n")
    fake = _NnGdocs([_doc(f"{name}__instructions", "1"), _doc(f"{name}__instructions", "2")], {})
    code, out = (_mac_run if machine == "mac" else _run)(paths, fake, ["--apply"], capsys)
    assert code == 1 and out["findings"] == [{"kind": "duplicate_title", "title": f"{name}__instructions", "doc_ids": ["1", "2"]}]
    assert copy.read_text() == "live\n" and all(call[3] != "export" for call in fake.calls)


def test_export_failure_exits_2_and_says_what_was_rewritten(tmp_path, capsys):
    paths = _paths(tmp_path)
    copies = [_write(paths.home / AGENTS_FOLDER / f"{name}__instructions.md", "old\n") for name in ("a", "b")]
    code, out = _mac_run(paths, _NnGdocs(_files("a", "b"), {"id-a": DOC_TEXT}, fail_export="id-b"), ["--apply"], capsys)
    assert (code, out["output_state"], out["changed"], out["fixed"]) == (2, "error", True, [str(copies[0])])
    assert "API error 503" in out["reasons"][0] and copies[1].read_text() == "old\n"


@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_empty_export_exits_2_without_rewriting(tmp_path, capsys, machine):
    paths = _paths(tmp_path)
    if machine == "ned-box":
        copy, _ = _codex_copies(paths, "old\n", "old\n")
        code, out = _run(paths, _NnGdocs([CODEX], {"cx": "  \n"}), ["--apply"], capsys)
    else:
        copy = _write(paths.home / AGENTS_FOLDER / "a__instructions.md", "old\n")
        code, out = _mac_run(paths, _NnGdocs(_files("a"), {"id-a": "  \n"}), ["--apply"], capsys)
    assert (code, out["fixed"], copy.read_text()) == (2, [], "old\n")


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


def test_masters_the_page_does_not_link_by_their_title_are_findings(tmp_path, capsys):
    first, in_table, last, renamed, missing, elsewhere, broken = _files("a", "b", "c", "d", "e", "f", "g")
    others = [{"id": "h", "name": "AGENTS"}, {"id": "p", "name": "failed_calls_digest__prompt"}, {"id": "m", "name": "agy__instructions"}]
    ignored = [{"id": "t", "name": "trial_x__instructions"}, {"id": "n", "name": "NN Goals"}]
    page = (
        f"Masters: {_link(first)}\n## 1. Agents\n| Doc | For |\n| --- | --- |\n| {_link(in_table)} | b |\n### 1.1 More\n"
        f"{_link(renamed, 'old__instructions')} {_link({'id': 'id-other', 'name': elsewhere['name']})} {_link(broken).removesuffix(')')}\n"
        f"## 2. Last\n- {_link(last)}"
    )
    files = [first, in_table, last, renamed, missing, elsewhere, broken, *others, *ignored]
    fake = _NnGdocs(files, {}, page_text=page)
    code, out = _run(_paths(tmp_path), fake, ["--post-new"], capsys)
    assert (code, out["output_state"]) == (1, "drift")
    unlinked = (renamed, missing, elsewhere, broken, *others)
    assert {(f["kind"], f["title"], *f["doc_ids"]) for f in out["findings"]} == {("master_not_linked", file["name"], file["id"]) for file in unlinked}
    (post,) = _posts(fake)
    assert len(out["posted"]) == 7 and all(file["name"] in post[-1] for file in unlinked)


def test_a_link_copied_from_a_browser_with_several_accounts_counts(tmp_path, capsys):
    page = "[a__instructions](https://docs.google.com/document/u/1/d/id-a)"
    assert _run(_paths(tmp_path), _NnGdocs(_files("a"), {}, page_text=page), [], capsys)[0] == 0


def test_a_duplicated_master_is_not_also_reported_as_unlinked(tmp_path, capsys):
    files = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "a__instructions"}]
    code, out = _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=""), [], capsys)
    assert (code, [f["kind"] for f in out["findings"]]) == (1, ["duplicate_title"])


@pytest.mark.parametrize(
    ("fake_options", "reason"),
    [
        ({"fail_read": True}, "API error 503"),
        ({"page_text": ""}, MASTERS_PAGE),
        ({"page_text": _link(CODEX, "old__instructions")}, MASTERS_PAGE),
        ({"page_text": _link({"id": "t", "name": "trial_b__instructions"})}, MASTERS_PAGE),  # not a master
    ],
)
def test_a_masters_page_that_is_unreadable_or_links_no_master_exits_2_but_keeps_every_other_finding(tmp_path, capsys, fake_options, reason):
    paths = _paths(tmp_path)
    _codex_copies(paths, "old\n", CLEAN_TEXT)
    code, out = _run(paths, _codex_gdocs(**fake_options), [], capsys)
    assert (code, [f["kind"] for f in out["findings"]]) == (2, ["content_drift"])
    assert reason in out["reasons"][-1]


def test_a_master_whose_agent_has_a_second_doc_is_still_reported_as_unlinked(tmp_path, capsys):
    files = [{"id": "1", "name": "a__instructions"}, {"id": "2", "name": "Old — a__instructions"}, *_files("b")]
    code, out = _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=_link(files[2])), [], capsys)
    assert (code, [f["kind"] for f in out["findings"]]) == (1, ["duplicate_agent", "master_not_linked"])


@pytest.mark.parametrize("titles", [(), (MASTERS_PAGE, MASTERS_PAGE), ("agent_instructions__AA",)])
def test_a_missing_or_duplicated_masters_page_is_an_error(tmp_path, capsys, titles):
    code, out = _run(_paths(tmp_path), _NnGdocs(_files("a"), {}, page_titles=titles), [], capsys)
    assert code == 2 and MASTERS_PAGE in out["reasons"][-1]
    assert all(finding["kind"] != "master_not_linked" for finding in out["findings"])


def test_the_mac_does_not_check_the_masters_page(tmp_path, capsys):
    fake = _NnGdocs(_files("a"), {}, page_text="")
    code, out = _run(_paths(tmp_path), fake, [], capsys, hostname=lambda: "laptop", platform=lambda: "darwin")
    assert (code, out["findings"]) == (0, []) and all(call[3] != "read" for call in fake.calls)


def test_tool_level_masters_compare_their_mapped_copies(tmp_path, capsys):
    paths = _paths(tmp_path)
    (tmp_path / ".claude").mkdir()
    ned_box_claude = tmp_path / ".claude" / "CLAUDE.md"
    ned_box_claude.write_text("old\n")
    (paths.home / MAC_FOLDER / "gemini-GEMINI.md").write_text(CLEAN_TEXT)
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
    # agy's worktree has no copy, and the Mac CLAUDE.md copy hasn't been pushed yet: listed, not exported, not a finding
    assert sorted(out["unchecked"]) == sorted(map(str, (tmp_path / "NN-worktrees/agy/GEMINI.md", paths.home / MAC_FOLDER / "claude-CLAUDE.md")))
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
    copy = _write(paths.home / AGENTS_FOLDER / f"{title}.md", "stray\n")
    fake = _NnGdocs([{"id": "doc", "name": title}], {"doc": "h\n---\n" + DOC_TEXT})
    code, out = _mac_run(paths, fake, ["--apply"], capsys)
    assert (code, out["findings"], out["fixed"], copy.read_text()) == (0, [], [], "stray\n")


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
    prompt = _write(tmp_path / "NN/src/nn/x/x__prompt.md", "old\n")
    seen = []

    def masters(repo_root, masters_paths, docs_account, run):
        seen.append((repo_root, masters_paths.home, docs_account))
        return {"output_state": "differs", "files": ["src/nn/x/x__prompt.md"], "master_digests": {"src/nn/x/x__prompt.md": digest}}

    for digest, posts in (("abc123", 1), ("abc123", 0), ("def456", 1)):  # a new edit to the master is posted again
        fake = _NnGdocs([], {})
        code, out = _run(paths, fake, ["--apply", "--post-new"], capsys, masters_check=masters)
        assert (code, out["fixed"], len(_posts(fake))) == (1, [], posts)
        assert out["findings"] == [{"kind": "plain_text_master_drift", "machine": "ned-box", "file": str(prompt), "doc_digest": digest}]
    assert seen == [(tmp_path / "NN", tmp_path, "claude")] * 3 and prompt.read_text() == "old\n"


def test_a_failed_masters_check_exits_2_but_keeps_every_other_finding(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy, _ = _codex_copies(paths, "old\n", "old\n")

    def masters(repo_root, masters_paths, docs_account, run):
        raise PlainTextMastersError("merge_skill__instructions has pending suggestions")

    code, out = _run(paths, _codex_gdocs(), ["--apply"], capsys, masters_check=masters)
    assert (code, out["output_state"], out["fixed"]) == (2, "error", [str(copy)])
    assert {(f["kind"], f["machine"]) for f in out["findings"]} == {("content_drift", "ned-box"), ("content_drift", "mac")}
    assert "merge_skill__instructions has pending suggestions" in out["reasons"][-1]


def test_the_default_masters_check_reads_the_masters_through_nn_gdocs(tmp_path):
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters
    from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import MastersPaths, PlainTextMastersError

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"files": []}), stderr="")

    paths = MastersPaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps({"folder_id": "F"}))
    with pytest.raises(PlainTextMastersError, match="no doc titled"):
        check_plain_text_masters(tmp_path / "NN", paths, "claude", run)
    assert calls[0][3:5] == ["list-folder", "F"]


def test_the_default_masters_check_never_writes_into_the_main_checkout(tmp_path):
    from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import check_plain_text_masters
    from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS, MastersPaths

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
    copy = _write(paths.home / AGENTS_FOLDER / "nn-lifecycle-trial__instructions.md", "old\n")
    code, out = _mac_run(paths, _NnGdocs([_doc(title)], {"1": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["checked_agents"], out["fixed"]) == (1, ["nn-lifecycle-trial"], [str(copy)])
    assert copy.read_text() == CLEAN_TEXT


def _post_paths(tmp_path):
    paths = _paths(tmp_path)
    _codex_copies(paths, "old\n", "old\n")
    return paths


def _posts(fake):
    return [call for call in fake.calls if call[2] == "nn.agent_systems.named_agents.send_named_agent_message"]


def test_post_new_posts_each_unfixed_finding_once_and_again_after_a_doc_edit(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    for text, posts in ((DOC_TEXT, 1), (DOC_TEXT, 0), ("new rule\n", 1)):  # after the edit, the Mac copy drifted anew
        fake = _codex_gdocs(text)
        code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
        assert (code, len(_posts(fake)), len(out["posted"])) == (1, posts, posts)
        for post in _posts(fake):
            assert post[3:7] == ["--from", "instructions-drift-check", "--to", "maintenance_manager"] and "--can_wait" in post
            assert "codex-AGENTS.md" in post[-1] and str(tmp_path / ".codex/AGENTS.md") not in post[-1]  # the fixed copy isn't posted


def test_post_new_reposts_after_seven_days(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    for days, posts in ((0, 1), (6, 0), (8, 1)):
        fake = _codex_gdocs()
        _run(paths, fake, ["--post-new"], capsys, now=MONDAY + timedelta(days=days))
        assert len(_posts(fake)) == posts, days


def test_failed_post_exits_2_and_the_next_run_retries(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _codex_gdocs()
    fake.post_returncode = 1
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, out["output_state"]) == (2, "error") and "posted" not in out
    assert out["fixed"] == [str(tmp_path / ".codex/AGENTS.md")] and len(out["findings"]) == 2  # what the run did is kept
    fake = _codex_gdocs()
    code, out = _run(paths, fake, ["--post-new"], capsys)
    assert len(_posts(fake)) == 1 and len(out["posted"]) == 1 and (out["dry_run"], out["changed"]) == (False, True)


def test_post_new_without_apply_is_not_a_dry_run(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    code, out = _run(paths, _codex_gdocs(), ["--post-new"], capsys)
    assert (code, out["dry_run"], out["changed"], len(out["posted"])) == (1, False, True, 2)
    code, out = _run(paths, _codex_gdocs(), [], capsys)
    assert (out["dry_run"], out["changed"]) == (True, False)


def test_post_new_posts_check_errors_once(tmp_path, capsys):
    paths = _post_paths(tmp_path)

    def masters(repo_root, masters_paths, docs_account, run):
        raise PlainTextMastersError("pending suggestions")

    for posts in (1, 0):
        fake = _codex_gdocs()
        code, _out = _run(paths, fake, ["--apply", "--post-new"], capsys, masters_check=masters)
        assert code == 2 and len(_posts(fake)) == posts
        assert all("pending suggestions" in post[-1] for post in _posts(fake))


def test_any_abort_after_a_rewrite_still_reports_the_rewrite(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy = _write(paths.home / AGENTS_FOLDER / "a__instructions.md", "old\n")
    (paths.home / AGENTS_FOLDER / "b__instructions.md").write_bytes(b"\xff\xfe not utf-8")
    code, out = _mac_run(paths, _NnGdocs(_files("a", "b"), {"id-a": DOC_TEXT, "id-b": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["output_state"], out["changed"], out["fixed"]) == (2, "error", True, [str(copy)])


def _mac_run(paths, fake, argv, capsys, masters_check=_clean_masters):
    code = run_instructions_export_drift_check_cli(
        argv, paths=paths, run=fake, hostname=lambda: "Some-MacBook", platform=lambda: "darwin", masters_check=masters_check
    )
    return code, read_command_output("instructions_export_drift_check", code, *capsys.readouterr())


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
    leader = _write(paths.home / AGENTS_FOLDER / "nn-leader__instructions.md", "old\n")  # ~/.config/nn-agents on the Mac
    gemini = _write(tmp_path / ".gemini" / "config" / "GEMINI.md", "old\n")
    codex = _write(tmp_path / ".codex" / "AGENTS.md", "old\n")
    stale = _write(paths.home / MAC_FOLDER / "nn-leader__instructions.md", "stale\n")  # a mac-state folder isn't the Mac's own
    files = [*_files("nn-leader", "nn-trial"), _doc("agy__instructions", "g"), CODEX, _doc("mac_claude__instructions", "mc")]
    ruled = "h\n---\n" + DOC_TEXT
    fake = _NnGdocs(files, {"id-nn-leader": DOC_TEXT, "g": ruled, "cx": ruled})
    code, out = _mac_run(paths, fake, [], capsys)
    assert (code, out["fixed"], leader.read_text()) == (1, [], "old\n")
    code, out = _mac_run(paths, fake, ["--apply"], capsys)
    assert code == 1 and sorted(out["fixed"]) == sorted(map(str, (leader, gemini, codex)))
    assert {(f["machine"], f["file"]) for f in out["findings"]} == {("mac", str(p)) for p in (leader, gemini, codex)}
    assert all(p.read_text() == CLEAN_TEXT for p in (leader, gemini, codex)) and stale.read_text() == "stale\n"
    assert out["unchecked"] == [str(tmp_path / ".claude" / "CLAUDE.md")]


def test_mac_runs_only_the_copy_comparison(tmp_path, capsys):
    paths = _paths(tmp_path)
    _write(paths.home / AGENTS_FOLDER / "gone__instructions.md", "x\n")  # it has no doc

    def masters(*args):
        raise AssertionError("the Mac doesn't check the plain-text masters")

    code, out = _mac_run(paths, _NnGdocs(_files("a"), {}), ["--apply"], capsys, masters_check=masters)
    assert (code, out["findings"], out["unchecked"]) == (0, [], [])


def test_an_unknown_linux_host_is_refused_even_with_a_mac_like_name(tmp_path, capsys):
    fake = _NnGdocs(_files("a"), {})
    code, out = _run(_paths(tmp_path), fake, ["--apply"], capsys, hostname=lambda: "MacBook-Air.local", platform=lambda: "linux")
    assert (code, out["output_state"], fake.calls) == (2, "error", [])


def test_mac_post_new_exits_2_before_reading_anything(tmp_path, capsys):
    paths = _paths(tmp_path)
    fake = _NnGdocs(_files("nn-leader"), {})
    code, out = _mac_run(paths, fake, ["--apply", "--post-new"], capsys)
    assert (code, out["output_state"]) == (2, "error") and "--post-new" in out["reasons"][0] and fake.calls == []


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


# --- the rest of the drift check's promises ---


def test_code_keeps_its_backslashes(tmp_path, capsys):
    paths = _paths(tmp_path)
    doc = "Run \\~/x and `a\\_b`.\n\n```\ngrep 'a\\.b' c\\_d\n```\n"
    clean = "Run ~/x and `a\\_b`.\n\n```\ngrep 'a\\.b' c\\_d\n```\n"
    _codex_copies(paths, clean, clean)
    assert _run(paths, _codex_gdocs(doc), [], capsys)[0] == 0


def test_apply_replaces_an_earlier_previous_copy(tmp_path, capsys):
    paths = _paths(tmp_path)
    copy, _ = _codex_copies(paths, "newer\n", CLEAN_TEXT)
    previous = _write(copy.with_name(copy.name + ".previous"), "oldest\n")
    _run(paths, _codex_gdocs(), ["--apply"], capsys)
    assert (copy.read_text(), previous.read_text()) == (CLEAN_TEXT, "newer\n")


def test_two_docs_of_any_type_with_one_title_are_a_finding_and_other_docs_are_still_compared(tmp_path, capsys):
    paths = _paths(tmp_path)
    _codex_copies(paths, "old\n", CLEAN_TEXT)
    fake = _codex_gdocs()
    fake.files = [CODEX, _doc("NN Goals", "1"), _doc("NN Goals", "2")]
    _, out = _run(paths, fake, [], capsys)
    assert sorted(finding["kind"] for finding in out["findings"]) == ["content_drift", "duplicate_title"]


@pytest.mark.parametrize("text", ["[]", "null", "{oops", ""])
def test_a_broken_seen_file_sends_nothing_and_is_named(tmp_path, capsys, text):
    paths, fake = _post_paths(tmp_path), _codex_gdocs()
    seen = _write(tmp_path / ".local/state/nn-agents/maintenance_manager/instructions-drift-seen.json", text)
    code, out = _run(paths, fake, ["--post-new"], capsys)
    assert (code, _posts(fake), seen.read_text(), len(out["findings"])) == (2, [], text, 2)
    assert any(str(seen) in reason for reason in out["reasons"])


def test_a_refused_run_gives_only_output_state_and_reasons(tmp_path, capsys):
    paths = _paths(tmp_path)
    assert set(_run(paths, _NnGdocs([], {}), [], capsys, hostname=lambda: "elsewhere")[1]) == {"output_state", "reasons"}
    assert set(_mac_run(paths, _NnGdocs([], {}), ["--post-new"], capsys)[1]) == {"output_state", "reasons"}


# --- the titles that count, and the old ones that no longer do ---


@pytest.mark.parametrize("title", ["NN a__instructions", "NN Test — NN a__instructions"])
def test_an_agents_doc_with_its_old_title_is_not_its_doc(tmp_path, capsys, title):
    paths = _paths(tmp_path)
    copy = _write(paths.home / AGENTS_FOLDER / "a__instructions.md", "live\n")
    code, out = _mac_run(paths, _NnGdocs([_doc(title)], {"1": DOC_TEXT}), ["--apply"], capsys)
    assert (code, out["findings"], out["fixed"], copy.read_text()) == (0, [], [], "live\n")


@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_every_tool_level_doc_maps_to_its_copies(tmp_path, capsys, machine):
    paths = _paths(tmp_path)
    own = {"codex__instructions": ".codex/AGENTS.md", "ned_box_claude__instructions": ".claude/CLAUDE.md"}
    own["agy__instructions"] = "NN-worktrees/agy/GEMINI.md"
    if machine == "mac":
        own = {"codex__instructions": ".codex/AGENTS.md", "mac_claude__instructions": ".claude/CLAUDE.md", "agy__instructions": ".gemini/config/GEMINI.md"}
    pushed = {"agy__instructions": "gemini-GEMINI.md", "mac_claude__instructions": "claude-CLAUDE.md", "codex__instructions": "codex-AGENTS.md"}
    files = [_doc(title, title) for title in OLD_TOOL_TITLES]
    copies = {_write(tmp_path / file, "old\n"): title for title, file in own.items()}
    macs = [_write(paths.home / MAC_FOLDER / file, "old\n") for file in pushed.values()]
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
    copies += [_write(paths.home / MAC_FOLDER / file, "live\n") for file in ("gemini-GEMINI.md", "claude-CLAUDE.md", "codex-AGENTS.md")]
    fake = _NnGdocs([_doc(old, title) for title, old in OLD_TOOL_TITLES.items()], dict.fromkeys(OLD_TOOL_TITLES, "h\n---\nnew\n"))
    code, out = (_mac_run if machine == "mac" else _run)(paths, fake, ["--apply"], capsys)
    assert (code, out["findings"], out["fixed"]) == (0, [], [])
    assert all(copy.read_text() == "live\n" for copy in copies)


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
    code, out = (_mac_run if title == "a__instructions" else _run)(paths, fake, ["--apply"], capsys)
    assert (code, [f["kind"] for f in out["findings"]], out["fixed"]) == (1, ["content_drift"], [str(copy)])
    assert "right" in copy.read_text() and "wrong" not in copy.read_text()


def test_a_link_that_shows_a_masters_old_title_is_a_finding(tmp_path, capsys):
    files = [_doc(title, f"id-{title}") for title in OLD_TITLES]
    exact = " ".join(_link(file) for file in files)
    assert _run(_paths(tmp_path), _NnGdocs(files, {}, page_text=exact), [], capsys)[1]["findings"] == []
    right = _doc("b__instructions", "id-b")  # with no exact link at all, the links would count as not checked
    page = " ".join([_link(right), *(_link(file, OLD_TITLES[file["name"]]) for file in files)])
    code, out = _run(DriftPaths(home=tmp_path), _NnGdocs([right, *files], {}, page_text=page), [], capsys)
    assert code == 1
    assert sorted((f["kind"], f["title"]) for f in out["findings"]) == sorted(("master_not_linked", title) for title in OLD_TITLES)


@pytest.mark.parametrize("title", ["trial_a__instructions", "Old — a__instructions"])
def test_a_trial_or_labelled_doc_needs_no_link(tmp_path, capsys, title):
    code, out = _run(_paths(tmp_path), _NnGdocs([_doc(title)], {}, page_text=""), [], capsys)
    assert (code, out["findings"]) == (0, [])


def test_ned_box_looks_at_no_agents_copy_and_at_no_worktree(tmp_path, capsys):
    paths = _paths(tmp_path)
    names = [f"{name}__instructions.md" for name in ("a", "b", "gone")]
    copies = [_write(folder / name, "old\n") for folder in (paths.home / AGENTS_FOLDER, paths.home / MAC_FOLDER) for name in names]
    copies.append(_write(tmp_path / "NN-worktrees/a/AGENTS.md", "old\n"))
    fake = _NnGdocs([*_files("a"), {"id": "t", "name": "trial_b__instructions"}], {"id-a": DOC_TEXT, "t": DOC_TEXT})
    code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)  # the fake fails the test if git or gh is called
    assert (code, out["findings"], out["fixed"], _posts(fake)) == (0, [], [], [])
    assert not any("export" in call for call in fake.calls) and all(copy.read_text() == "old\n" for copy in copies)
    assert not any("NN-worktrees/a/" in path or "__instructions.md" in path for path in out["unchecked"])


def test_a_failed_export_is_posted_once_in_7_days(tmp_path, capsys):
    paths = _post_paths(tmp_path)
    fake = _codex_gdocs(fail_export="cx")
    for _ in range(2):
        code, out = _run(paths, fake, ["--apply", "--post-new"], capsys)
        assert (code, out["output_state"], out["findings"]) == (2, "error", [])
    (post,) = _posts(fake)
    assert "export" in post[-1] and "API error 503" in post[-1]


@pytest.mark.parametrize("other", ["trial_a__instructions", "Old — a__instructions"])
@pytest.mark.parametrize(("machine", "order"), [("ned-box", 1), ("mac", 1), ("mac", -1)])
def test_two_titles_for_one_agent_are_a_finding_and_neither_is_compared(tmp_path, capsys, other, machine, order):
    paths = _paths(tmp_path)
    copy = _write(paths.home / AGENTS_FOLDER / "a__instructions.md", "live\n")
    fake = _NnGdocs([_doc("a__instructions", "1"), _doc(other, "2")][::order], {})
    code, out = (_mac_run if machine == "mac" else _run)(paths, fake, ["--apply"], capsys)
    (finding,) = out["findings"]
    assert (code, finding["kind"], finding["agent"], set(finding["titles"])) == (1, "duplicate_agent", "a", {"a__instructions", other})
    assert copy.read_text() == "live\n" and all(call[3] != "export" for call in fake.calls)
