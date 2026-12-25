import json

import pytest

from nn.PIA.prose_info.doc_header_sweep import doc_header_sweep__cli
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import (
    GOOGLE_DOC_MIME_TYPE,
    PARALLEL_READS,
    QUOTA_WAITS_S,
    SETTLED_OWNERS_PATH,
    parse_doc_header,
    split_doc_header,
)
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep__cli import run_doc_header_sweep_cli
from nn.PIA.prose_info.docs_export.docs_export import DocsExportError

ROSTER = """| **Agent Name** | **Area** | **Live?** |
| --- | --- | --- |
| `nn-leader` | All of NN | yes |
| `pia_manager` | PIA | yes |
| `naming_manager` | Names | not yet |
| `tools_manager` | Tools | yes |
| `tools_tester` | Tests the tools | yes |
"""


def link(title: str) -> str:
    return f"[{title.replace('_', chr(92) + '_')}](https://docs.google.com/document/d/{title}/edit)"


def header(parent="", owner="", rest="Status: #raw · #edit") -> str:
    parts = [f"Parent: {link(parent)}" if parent else "", f"Owner: {owner}" if owner else "", rest]
    return " · ".join(part for part in parts if part) + "\n\n---\n\nText. Owner: nobody\n"


class FakeDrive:
    """Docs by name, which is also the doc ID: (folder, accepted text, text with suggestions)."""

    def __init__(self):
        self.docs: dict[str, tuple[str, str, str]] = {}
        self.failures: dict[str, list[str]] = {}
        self.calls: list[list[str]] = []
        self.add("NN__AA", "", header("", "nn-leader"))
        self.add("agents_roster", "", header("NN__AA", "nn-leader") + ROSTER)
        self.add("PIA__AA", "PIA", header("NN__AA", "pia_manager"))
        self.add("tools__AA", "tools", header("NN__AA", "tools_manager"))

    def add(self, name, folder, text, with_suggestions=None):
        self.docs[name] = (folder, text, with_suggestions or text)

    def __call__(self, arguments):
        self.calls.append(arguments)
        if arguments[0] == "list-folder":
            files = [{"id": name, "name": name, "mimeType": GOOGLE_DOC_MIME_TYPE, "folder": folder} for name, (folder, *_) in self.docs.items()]
            return {"files": [*files, {"id": "S", "name": "a sheet", "mimeType": "application/vnd.google-apps.spreadsheet"}]}
        name, mode = arguments[1], arguments[-1]
        if self.failures.get(name):
            raise DocsExportError(self.failures[name].pop(0))
        _, accepted, applied = self.docs[name]
        if arguments[0] == "read":
            text = accepted if accepted == applied else f"[+SUGGESTED_INS:x]{accepted}"
            block, rule, _ = text.partition("\n---\n")
            return {"header_before_first_hr": block if rule else "", "text": text}
        return {"markdown": applied if mode == "apply" else accepted}


@pytest.fixture
def drive():
    return FakeDrive()


@pytest.fixture
def sweep(drive, tmp_path, capsys):
    agents, export, settled = (tmp_path / name for name in ("agents.json", "export.json", "settled.json"))
    settled.write_text(json.dumps({"kept__HLD": {"owner": "agy", "why": "on purpose"}}))
    agents.write_text(json.dumps({"folder_id": "F", "agents_roster_id": "agents_roster", "scratchpad_id": "scratchpad"}))
    export.write_text(json.dumps({"account": "codex", "doc_export_map": {"names__runbook": "docs/names.md", "manifesto": "README.md"}}))

    def run(*arguments, sleep=lambda _: None, runner=drive):
        code = run_doc_header_sweep_cli(
            [*arguments, "--agents_config", str(agents), "--export_config", str(export), "--settled_owners", str(settled)], runner, sleep
        )
        output = json.loads(capsys.readouterr().out)
        found = {(d["doc"], d["field"]): d for d in output.get("differences", [])}
        return code, output, found

    run.agents = agents
    return run


def test_clean_tree_exits_0(sweep):
    code, output, _ = sweep()
    assert (code, output["output_state"], output["changed"], output["docs_read"]) == (0, "clean", False, 4)


def test_parent_follows_the_nearest_system_page(drive, sweep):
    drive.add("naming__AA", "PIA/naming", header("PIA__AA", "pia_manager"))
    drive.add("wrong__HLD", "PIA/naming/docs", header("PIA__AA", "pia_manager"))
    drive.add("deep__HLD", "PIA/naming/vetting/docs", header("naming__AA", "pia_manager"))
    drive.add("details__HLD", "PIA/naming/vetting/docs", header("deep__HLD", "pia_manager"))
    drive.add("none__HLD", "PIA/docs", header("", "pia_manager"))
    drive.add("NN vet__prompt", "PIA/naming/vetting", header("PIA__AA", "pia_manager"))
    code, _, found = sweep("--field", "parent")
    assert code == 1 and set(found) == {("wrong__HLD", "parent"), ("none__HLD", "parent"), ("NN vet__prompt", "parent")}
    assert (found["wrong__HLD", "parent"]["kind"], found["wrong__HLD", "parent"]["should_be_id"]) == ("fix", "naming__AA")
    assert found["none__HLD", "parent"]["should_be"] == "PIA__AA"
    assert (found["NN vet__prompt", "parent"]["kind"], found["NN vet__prompt", "parent"]["best_guess"]) == ("decide", "PIA__AA")


def test_folder_with_two_main_pages_uses_the_one_named_after_it_or_asks(drive, sweep):
    drive.add("writing__AA", "tools", header("tools__AA", "tools_manager"))
    drive.add("one__AA", "PIA/mixed", header("PIA__AA", "pia_manager"))
    drive.add("two__AA", "PIA/mixed", header("PIA__AA", "pia_manager"))
    drive.add("page__HLD", "PIA/mixed", header("one__AA", "pia_manager"))
    _, output, found = sweep("--field", "parent")
    assert ("writing__AA", "parent") not in found
    assert output["folders_with_no_main_page"] == {"PIA/mixed": ["one__AA", "two__AA"]}
    assert found["page__HLD", "parent"]["kind"] == "decide" and found["page__HLD", "parent"]["best_guess"] == ""


def test_folders_of_no_system_are_never_fixed(drive, sweep):
    drive.add("loose__list", "", header("PIA__AA", "pia_manager"))
    drive.add("tasks__list", "agents", header("", "nn-leader"))
    _, _, found = sweep("--field", "parent")
    assert {key[0]: d["kind"] for key, d in found.items()} == {"tasks__list": "decide"}
    assert found["tasks__list", "parent"]["best_guess"] == "NN__AA"


def test_agents_own_docs(drive, sweep):
    drive.add("NN tools-manager__handoff", "agents/tools_manager", header("agents_roster", "tools_manager", "#edit"))
    drive.add("NN tools_manager__instructions", "agents/tools_manager", header("agents_roster", "nn-leader"))
    drive.add("NN pia_manager__handoff", "", header("NN__AA", "nn-leader", "#edit"))
    _, _, found = sweep()
    assert set(found) == {("NN pia_manager__handoff", "parent"), ("NN pia_manager__handoff", "owner")}
    assert found["NN pia_manager__handoff", "parent"]["should_be"] == "agents_roster"
    assert found["NN pia_manager__handoff", "owner"]["best_guess"] == "pia_manager"


@pytest.mark.parametrize(
    ("name", "folder", "owner", "kind", "value", "why"),
    [
        ("a__HLD", "tools/docs", "tools-manager", "fix", "tools_manager", ""),
        ("a__HLD", "tools/docs", "agent-ops-manager", "decide", "tools_manager", "not a live agent"),
        ("a__HLD", "tools/docs", "nn-leader", "decide", "tools_manager", "its own manager"),
        ("a__HLD", "tools/docs", "pia-manager", "decide", "pia_manager", "its folder says tools_manager"),
        ("a__HLD", "tools/docs", "", "decide", "tools_manager", "no Owner"),
        ("a__HLD", "PIA/naming", "naming_manager", "decide", "pia_manager", "not a live agent"),
        ("b__AA", "tools", "pia_manager", "decide", "tools_manager", "own page"),
        ("a__HLD", "common/docs", "pia-manager", "decide", "pia_manager", "its folder says nn-leader"),
        ("a__HLD", "common/docs", "old-manager", "decide", "nn-leader", "not a live agent"),
        ("a__HLD", "shared/docs", "old-manager", "decide", "nn-leader", "not a live agent"),
        ("a__HLD", "agents", "pia-manager", "fix", "pia_manager", ""),
        ("a__HLD", "agents", "old-manager", "decide", "", "not a live agent"),
        ("a__test_plan", "tools/docs", "tools_manager", "decide", "tools_manager", "its folder says tools_tester"),
    ],
)
def test_owner(drive, sweep, name, folder, owner, kind, value, why):
    drive.add(name, folder, header("tools__AA", owner))
    found = sweep("--field", "owner")[2][name, "owner"]
    assert (found["kind"], found.get("should_be", found.get("best_guess"))) == (kind, value) and why in found.get("why", "")


def test_agents_instructions_owned_by_the_agent_go_to_the_leader(drive, sweep):
    drive.add("NN tools_manager__instructions", "agents/tools_manager", header("agents_roster", "tools_manager"))
    drive.add("NN tools_manager__handoff", "agents/tools_manager", header("agents_roster", "pia_manager", "#edit"))
    _, _, found = sweep()
    instructions, handoff = found["NN tools_manager__instructions", "owner"], found["NN tools_manager__handoff", "owner"]
    assert instructions["best_guess"] == "nn-leader" and "instructions belong to nn-leader" in instructions["why"]
    assert handoff["best_guess"] == "tools_manager" and "belongs to its agent" in handoff["why"]


def test_deliberate_parent_in_a_system_with_no_page_is_kept(drive, sweep):
    drive.add("gizmo__HLD", "gizmo", header("NN__AA", "nn-leader"))
    drive.add("details__HLD", "gizmo/docs", header("gizmo__HLD", "nn-leader"))
    drive.add("other__HLD", "gizmo/docs", header("agents_roster", "nn-leader"))
    assert set(sweep("--field", "parent")[2]) == {("other__HLD", "parent")}


def test_docs_folder_of_no_system_is_exempt_too(drive, sweep):
    for folder in ("docs", "agents/docs", "agents/tools_manager"):
        drive.add(f"{folder.replace('/', '_')}__list", folder, header("PIA__AA", "nn-leader"))
    assert sweep("--field", "parent")[0] == 0


def test_top_page_is_known_beside_a_second_one(drive, sweep):
    drive.add("other__AA", "", header("NN__AA", "nn-leader"))
    assert sweep()[0] == 0


def test_hyphenated_roster_row_is_the_same_agent(drive, sweep):
    folder, *texts = drive.docs["agents_roster"]
    drive.docs["agents_roster"] = (folder, *(text.replace("`tools_manager`", "tools-manager") for text in texts))
    assert sweep()[0] == 0


def test_system_page_in_docs_is_the_systems_page(drive, sweep):
    drive.add("naming__AA", "PIA/naming/docs", header("PIA__AA", "pia_manager"))
    drive.add("rules__HLD", "PIA/naming/docs", header("naming__AA", "pia_manager"))
    drive.add("vet__HLD", "PIA/naming/vetting", header("rules__HLD", "pia_manager"))
    assert sweep()[0] == 0


def test_second_page_of_the_same_system_may_be_the_parent(drive, sweep):
    drive.add("writing__AA", "tools", header("tools__AA", "tools_manager"))
    drive.add("steps__runbook", "tools/docs", header("writing__AA", "tools_manager"))
    assert sweep()[0] == 0


def test_system_page_with_a_parent_inside_its_system_is_a_loop(drive, sweep):
    drive.add("tools__AA", "tools", header("steps__runbook", "tools_manager"))
    drive.add("steps__runbook", "tools/docs", header("tools__AA", "tools_manager"))
    _, _, found = sweep()
    assert set(found) == {("tools__AA", "parent")} and found["tools__AA", "parent"]["should_be"] == "NN__AA"


def test_parent_must_be_a_link_to_another_doc(drive, sweep):
    drive.add("plain__HLD", "PIA", "Parent: PIA__AA · Owner: pia_manager · Status: #raw · #edit\n")
    drive.add("NN plain__prompt", "PIA", "Parent: PIA__AA · Owner: pia_manager · Status: #raw · #edit\n")
    drive.add("self__HLD", "PIA", header("self__HLD", "pia_manager"))
    drive.add("NN tools_manager__handoff", "agents/tools_manager", "Parent: agents_roster · Owner: tools_manager · #edit\n")
    _, _, found = sweep()
    assert {key: (d["kind"], d["should_be"]) for key, d in found.items()} == {
        ("plain__HLD", "parent"): ("fix", "PIA__AA"),
        ("NN plain__prompt", "parent"): ("fix", "PIA__AA"),
        ("self__HLD", "parent"): ("fix", "PIA__AA"),
    }


def test_blank_fields_do_not_read_the_next_line():
    found = parse_doc_header("Owner:\n\nStatus:\n\n#edit · Related: x\n\n---\n")
    assert (found.owner, found.status, found.edit_mode) == ("", "", "edit")


def test_settled_owner_wins_over_the_folder(drive, sweep):
    drive.add("kept__HLD", "tools", header("tools__AA", "agy"))
    assert sweep()[0] == 0
    drive.add("kept__HLD", "tools", header("tools__AA", "tools_manager"))
    found = sweep()[2]["kept__HLD", "owner"]
    assert (found["kind"], found["should_be"]) == ("fix", "agy")


def test_shipped_settled_owners_each_say_why():
    entries = json.loads(SETTLED_OWNERS_PATH.read_text(encoding="utf-8"))
    assert entries and all(set(entry) == {"owner", "why"} and all(entry.values()) for entry in entries.values())


def test_prompt_in_the_top_folder_keeps_its_parent(drive, sweep):
    drive.add("NN x__prompt", "", header("tools__AA", "tools_manager"))
    assert sweep()[0] == 0


def test_tester_owns_its_test_plan(drive, sweep):
    drive.add("a__test_plan", "tools/docs", header("tools__AA", "tools_tester"))
    assert sweep()[0] == 0


def test_exports_tags_and_missing_values(drive, sweep):
    drive.add(
        "names__runbook",
        "PIA/docs",
        header("PIA__AA", "pia_manager", "Exports To: docs/old.md · Status: #live · #suggest · #last-edit: 2026-12-24 · #last-full-review: pending"),
    )
    drive.add("extra__HLD", "PIA/docs", header("PIA__AA", "pia_manager", "Exports To: docs/extra.md"))
    _, _, found = sweep()
    assert {key: d["kind"] for key, d in found.items()} == {
        ("names__runbook", "exports_to"): "fix",
        ("names__runbook", "tag_spelling"): "fix",
        ("names__runbook", "last_user_approval"): "missing",
        ("extra__HLD", "exports_to"): "decide",
        ("extra__HLD", "status"): "missing",
        ("extra__HLD", "edit_mode"): "missing",
    }
    assert found["names__runbook", "exports_to"]["should_be"] == "docs/names.md"
    assert found["names__runbook", "tag_spelling"]["now"] == "#last-edit #last-full-review"
    assert found["names__runbook", "tag_spelling"]["should_be"] == "#last_edit #last_full_review"


def test_pending_suggestion_is_marked_and_only_such_docs_are_exported(drive, sweep):
    drive.add("a__HLD", "tools", header("tools__AA", "tools-manager"), header("tools__AA", "tools_manager"))
    _, output, found = sweep()
    assert found["a__HLD", "owner"]["suggestion_pending"] is True and output["suggestions_pending"] == 1
    assert [call[1] for call in drive.calls if call[0] == "export"] == ["agents_roster", "a__HLD", "a__HLD"]


def test_archived_test_and_manifesto_docs_are_left_out(drive, sweep):
    for name, folder in (("old__HLD", "archived"), ("NN Test — x", "tools"), ("manifesto", ""), ("scratchpad", "tools")):
        drive.add(name, folder, "no header\n")
    code, output, _ = sweep()
    assert (code, output["docs_read"]) == (0, 4)


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("# naming\n\nParent: " + link("PIA__AA") + " *· Exports To: docs/n.md* · Owner: pia\\_manager\n\n---\n", ("PIA__AA", "pia_manager", "docs/n.md")),
        ("Index: [NN Home](https://docs.google.com/document/d/H/edit) (this doc exports to docs/a\\_\\_b.md) · Owner: x\n\nBody\n", ("H", "x", "docs/a__b.md")),
        ("Owner: x · #edit\n\nExports to: [docs/README.md](http://docs/README.md) in nedsnodes/NN.\n\nBody. Parent: z\n", ("", "x", "docs/README.md")),
        ("**Index:** " + link("H") + " *(this doc exports to `docs/a.md`)* · **Owner:** `x-y` · **Status:** `#raw`\n\n## Body\n", ("H", "x-y", "docs/a.md")),
        ("Index: " + link("H") + " (this doc exports to docs/a.md) · Parent: " + link("P") + " · Owner: x\n", ("P", "x", "docs/a.md")),
        ("Index: " + link("H") + " › " + link("P") + " (this doc exports to docs/a.md) · Owner: x\n", ("P", "x", "docs/a.md")),
        ("Parent: [P](https://docs.google.com/document/u/0/d/P/edit) (exports to docs/n.md in Git) · Owner: x\n", ("P", "x", "docs/n.md")),
        ("Parent: " + link("P") + " · <strong>Owner:</strong>x\n", ("P", "x", "")),
        ("Parent: NN Agents Roster · Owner: x\n\nLast updated: now · Status: parked\n", ("", "x", "")),
        ("Text only, with Owner: x inside.\n", ("", "", "")),
    ],
)
def test_parse_doc_header(markdown, expected):
    found = parse_doc_header(markdown)
    assert (found.parent_id, found.owner, found.exports_to) == expected


def test_quota_error_is_waited_out(drive, sweep):
    drive.failures["PIA__AA"] = ["HTTP 429"] * len(QUOTA_WAITS_S)
    waits = []
    code, _, _ = sweep(sleep=waits.append)
    assert (code, tuple(waits)) == (0, QUOTA_WAITS_S) and PARALLEL_READS <= 2


def test_quota_that_stays_used_up_exits_2_and_keeps_the_rest(drive, sweep):
    drive.failures["PIA__AA"] = ["HTTP 429"] * (len(QUOTA_WAITS_S) + 1)
    drive.add("a__HLD", "tools", header("tools__AA", "tools-manager"))
    code, output, found = sweep()
    assert code == 2 and "HTTP 429" in output["reasons"][0] and ("a__HLD", "owner") in found


def test_runs_as_the_export_configs_account(drive, sweep, monkeypatch):
    accounts = []
    monkeypatch.setattr(doc_header_sweep__cli, "resolve_nn_gdocs_bin", lambda explicit: "nn-gdocs")
    monkeypatch.setattr(doc_header_sweep__cli, "make_subprocess_runner", lambda binary, account: accounts.append(account) or drive)
    assert sweep(runner=None)[0] == 0 and accounts == ["codex"]


def test_unread_doc_exits_2_and_keeps_the_rest_of_the_report(drive, sweep):
    drive.failures["PIA__AA"] = ["HTTP 500 broken"]
    drive.add("a__HLD", "tools", header("tools__AA", "tools-manager"))
    code, output, found = sweep()
    assert (code, output["output_state"]) == (2, "error") and ("a__HLD", "owner") in found
    assert "PIA__AA" in output["reasons"][0] and "Run the tool again once" in output["reasons"][0]


def test_unusable_roster_or_config_exits_2(drive, sweep):
    drive.docs["agents_roster"] = ("", header("NN__AA", "nn-leader"), header("NN__AA", "nn-leader"))
    code, output, _ = sweep()
    assert code == 2 and "no live nn-leader row" in output["reasons"][0]
    del drive.docs["agents_roster"]
    code, output, _ = sweep()
    assert code == 2 and "agents_roster_id" in output["reasons"][0]
    for text in ("{", "[]", '{"folder_id": "F"}'):
        sweep.agents.write_text(text)
        code, output, _ = sweep()
        assert code == 2 and str(sweep.agents) in output["reasons"][0]


def test_unknown_field_is_a_usage_error(drive):
    with pytest.raises(SystemExit) as stopped:
        run_doc_header_sweep_cli(["--field", "colour"], drive)
    assert stopped.value.code == 2


@pytest.mark.parametrize(
    ("markdown", "text"),
    [
        ("Parent: x\n\nRelated: y\n\n---\n\nBody **one**\n", "Body one"),
        ("Parent: x · #edit\nOwner: y\n\nBody\n\nOwner: quoted\n", "Body\nOwner: quoted"),
        ("# Title\n\nParent: x\n\nBody\n", "# Title\nBody"),
        ("Body only\n", "Body only"),
        ("x\n" * 8 + "Parent: x\nBody\n", "x\n" * 8 + "Body"),
        ("x\n" * 9 + "Parent: x\n", "x\n" * 9 + "Parent: x"),
    ],
)
def test_text_below_the_header(markdown, text):
    assert split_doc_header(markdown)[1] == text
