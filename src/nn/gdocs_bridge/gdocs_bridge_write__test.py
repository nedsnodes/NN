from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.gdocs_bridge.gdocs_bridge_read import GdocsBridgeError, export_gdoc_working_copy
from nn.gdocs_bridge.gdocs_bridge_write import (
    apply_bridge_write,
    plan_bridge_write,
    run_gdocs_bridge_write_cli,
)


def _export_sample(tmp_path: Path, raw_text: str, *, revision_id: str = "rev-10") -> tuple[Path, Path, Path]:
    payload = {
        "document_id": "DOC_WRITE_TEST_1",
        "title": "Bridge Write Test",
        "revision_id": revision_id,
        "tab_id": "t.0",
        "text": raw_text,
        "comments": [],
        "suggestion_threads": [],
    }
    exported = export_gdoc_working_copy(payload, output_dir=tmp_path, allow_tracked_git_dir=True)
    return exported.meta_path, exported.markdown_path, exported.base_path


def _ok_proc(stdout: str = "{}") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["nn-gdocs"], returncode=0, stdout=stdout, stderr="")


def test_word_level_typo_diff_is_minimal_and_preserves_mid_paragraph_link(tmp_path: Path) -> None:
    raw = (
        "## Overview\n"
        "Read [NN Home](https://example.com/home) before making teh small change here.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw)
    md.write_text(
        "## Overview\n"
        "Read [NN Home](https://example.com/home) before making the small change here.\n",
        encoding="utf-8",
    )

    plan = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan.output_state == "ready"
    assert len(plan.operations) == 1
    op = plan.operations[0]
    assert op.kind == "replace"
    assert op.find == "teh"
    assert op.replace == "the"
    assert op.occurrence == 1


def test_heading_text_edit_strips_markdown_prefix_and_keeps_heading(tmp_path: Path) -> None:
    meta, md, _ = _export_sample(tmp_path, "## 2. Desgin\nBody line.\n")
    md.write_text("## 2. Design\nBody line.\n", encoding="utf-8")

    plan = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan.output_state == "ready"
    assert len(plan.operations) == 1
    assert plan.operations[0].find == "Desgin"
    assert plan.operations[0].replace == "Design"
    assert "#" not in (plan.operations[0].find or "")


def test_multiple_edits_ordered_bottom_to_top_with_exact_occurrence(tmp_path: Path) -> None:
    raw = (
        "Alpha foo beta.\n"
        "Gamma foo delta.\n"
        "Epsilon foo zeta.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw)
    md.write_text(
        "Alpha bar beta.\n"
        "Gamma foo delta.\n"
        "Epsilon baz zeta.\n",
        encoding="utf-8",
    )

    plan = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan.output_state == "ready"
    assert len(plan.operations) == 2
    # Bottom edit runs first (occurrence 3), top edit runs second (occurrence 1).
    assert plan.operations[0].find == "foo"
    assert plan.operations[0].replace == "baz"
    assert plan.operations[0].occurrence == 3
    assert plan.operations[1].find == "foo"
    assert plan.operations[1].replace == "bar"
    assert plan.operations[1].occurrence == 1


def test_occurrence_accounts_for_earlier_pending_suggestions_by_mode(tmp_path: Path) -> None:
    raw = (
        "Earlier [-SUGGESTED_DEL:token][+SUGGESTED_INS:token] stays pending.\n"
        "Target token gets edited.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw)
    # Base exported text has "Earlier token stays pending.\nTarget token gets edited.\n"
    md.write_text(
        "Earlier token stays pending.\n"
        "Target value gets edited.\n",
        encoding="utf-8",
    )

    # In suggest mode, nn-gdocs skips suggested deletion and includes suggested insertion -> occurrence 2.
    plan_suggest = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan_suggest.output_state == "ready"
    assert len(plan_suggest.operations) == 1
    assert plan_suggest.operations[0].find == "token"
    assert plan_suggest.operations[0].occurrence == 2

    # In edit mode, nn-gdocs skips BOTH suggested deletion and suggested insertion -> occurrence 1.
    plan_edit = plan_bridge_write(meta_path=meta, write_mode="edit")
    assert plan_edit.output_state == "ready"
    assert len(plan_edit.operations) == 1
    assert plan_edit.operations[0].find == "token"
    assert plan_edit.operations[0].occurrence == 1


def test_inline_word_insertion_uses_clean_insert_after(tmp_path: Path) -> None:
    meta, md, _ = _export_sample(tmp_path, "This is good.\n")
    md.write_text("This is very good.\n", encoding="utf-8")

    plan = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan.output_state == "ready"
    assert len(plan.operations) == 1
    op = plan.operations[0]
    assert op.kind == "insert_after"
    assert op.after == "This is "
    assert op.text == "very "
    assert op.occurrence == 1


def test_pure_paragraph_insert_mid_doc_and_append_and_delete(tmp_path: Path) -> None:
    raw = (
        "First paragraph.\n"
        "Obsolete paragraph.\n"
        "Last paragraph.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw)
    md.write_text(
        "First paragraph.\n"
        "Inserted middle paragraph.\n"
        "Last paragraph.\n"
        "Appended tail paragraph.\n",
        encoding="utf-8",
    )

    # Note: SequenceMatcher sees Obsolete -> Inserted middle as a 1-to-1 replace,
    # and Appended tail as a pure append at end of doc!
    plan = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert plan.output_state == "ready"
    assert plan.operations[0].kind == "append"
    assert plan.operations[0].text == "\nAppended tail paragraph."

    # Pure mid-doc insertion + pure deletion on separate lines.
    meta2, md2, _ = _export_sample(
        tmp_path / "case2",
        "Keep one.\nKeep two.\nDrop me.\nKeep three.\n",
    )
    md2.write_text(
        "Keep one.\nAdded after one.\nKeep two.\nKeep three.\n",
        encoding="utf-8",
    )
    plan2 = plan_bridge_write(meta_path=meta2, write_mode="suggest")
    assert plan2.output_state == "ready"
    assert len(plan2.operations) == 2
    # Reverse order: deleting line 3 runs before inserting after line 1.
    assert plan2.operations[0].kind == "replace"
    assert plan2.operations[0].find == "Drop me."
    assert plan2.operations[0].replace == ""
    assert plan2.operations[1].kind == "insert_after"
    assert plan2.operations[1].after == "Keep one."
    assert plan2.operations[1].text == "\nAdded after one."


def test_blocked_when_edit_overlaps_deletion_or_zero_width_insertion_span(tmp_path: Path) -> None:
    raw = (
        "Owner: [-SUGGESTED_DEL:old-role][+SUGGESTED_INS:new-role]\n"
        "Check [+SUGGESTED_INS:extra ]details here.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw)
    # Touch the deleted span on line 1.
    md.write_text(
        "Owner: another-role\n"
        "Check details here.\n",
        encoding="utf-8",
    )
    calls: list[list[str]] = []
    res = apply_bridge_write(
        meta_path=meta,
        write_mode="suggest",
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=lambda cmd: (calls.append(cmd), _ok_proc())[1],
    )
    assert res.output_state == "blocked"
    assert calls == []
    assert any("deletion" in r and "base line 1" in r for r in res.reasons)

    # Touch the zero-width insertion point on line 2 (inserting right at "Check |details").
    md.write_text(
        "Owner: old-role\n"
        "Check more details here.\n",
        encoding="utf-8",
    )
    res2 = apply_bridge_write(
        meta_path=meta,
        write_mode="suggest",
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=lambda cmd: (calls.append(cmd), _ok_proc())[1],
    )
    assert res2.output_state == "blocked"
    assert calls == []
    assert any("insertion" in r and "base line 2" in r for r in res2.reasons)

    # Editing a disjoint word further right on the same line succeeds cleanly.
    md.write_text(
        "Owner: old-role\n"
        "Check details there.\n",
        encoding="utf-8",
    )
    disjoint = plan_bridge_write(meta_path=meta, write_mode="suggest")
    assert disjoint.output_state == "ready"
    assert len(disjoint.operations) == 1
    assert disjoint.operations[0].find == "here."
    assert disjoint.operations[0].replace == "there."


def test_needs_human_on_table_edit_moved_paragraph_and_link_url_change(tmp_path: Path) -> None:
    # Table edit
    meta_t, md_t, _ = _export_sample(
        tmp_path / "table",
        "| Col A | Col B |\n| --- | --- |\n| one | two |\n",
    )
    md_t.write_text("| Col A | Col B |\n| --- | --- |\n| one | THREE |\n", encoding="utf-8")
    plan_t = plan_bridge_write(meta_path=meta_t)
    assert plan_t.output_state == "needs_human"
    assert any("table" in r.lower() for r in plan_t.reasons)

    # Moved paragraph
    meta_m, md_m, _ = _export_sample(
        tmp_path / "moved",
        "Intro paragraph.\nMove this exact sentence.\nMiddle stays here.\nClosing line.\n",
    )
    md_m.write_text(
        "Intro paragraph.\nMiddle stays here.\nClosing line.\nMove this exact sentence.\n",
        encoding="utf-8",
    )
    plan_m = plan_bridge_write(meta_path=meta_m)
    assert plan_m.output_state == "needs_human"
    assert any("moved paragraph" in r.lower() for r in plan_m.reasons)

    # Inline link URL change
    meta_l, md_l, _ = _export_sample(
        tmp_path / "link",
        "See [Doc](https://example.com/old) now.\n",
    )
    md_l.write_text("See [Doc](https://example.com/new) now.\n", encoding="utf-8")
    plan_l = plan_bridge_write(meta_path=meta_l)
    assert plan_l.output_state == "needs_human"
    assert any("link url" in r.lower() for r in plan_l.reasons)


def test_needs_human_on_live_revision_mismatch(tmp_path: Path) -> None:
    meta, md, _ = _export_sample(tmp_path, "Alpha beta.\n", revision_id="rev-10")
    md.write_text("Alpha gamma.\n", encoding="utf-8")

    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if "read" in cmd:
            return _ok_proc(json.dumps({"document_id": "DOC_WRITE_TEST_1", "revision_id": "rev-11"}))
        return _ok_proc()

    res = apply_bridge_write(
        meta_path=meta,
        write_mode="suggest",
        account="agy",
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=fake_runner,
    )
    assert res.output_state == "needs_human"
    assert res.live_revision_id == "rev-11"
    assert res.applied_operations == 0
    assert len(calls) == 1
    assert calls[0][:4] == ["/fake/nn-gdocs", "--account", "agy", "read"]


def test_replace_all_fast_path_passes_expected_revision_id_and_from_md(tmp_path: Path) -> None:
    meta, md, _ = _export_sample(tmp_path, "## Current State\nOld summary.\n", revision_id="rev-77")
    md.write_text("## Current State\nFresh summary.\n", encoding="utf-8")

    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return _ok_proc()

    res = apply_bridge_write(
        meta_path=meta,
        write_mode="replace_all",
        account="agy",
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=fake_runner,
    )
    assert res.output_state == "applied"
    assert res.applied_operations == 1
    assert calls == [
        [
            "/fake/nn-gdocs",
            "--account",
            "agy",
            "edit-replace-all",
            "DOC_WRITE_TEST_1",
            "--from-md",
            str(md),
            "--expected-revision-id",
            "rev-77",
            "--tab",
            "t.0",
        ]
    ]


def test_sidecar_actions_comment_and_reply_run_before_text_edits_and_block_deleted_quote(
    tmp_path: Path,
) -> None:
    raw = (
        "Keep this anchor text.\n"
        "Pending [-SUGGESTED_DEL:gone phrase] here.\n"
        "Fix teh typo.\n"
    )
    meta, md, _ = _export_sample(tmp_path, raw, revision_id="rev-20")
    md.write_text(
        "Keep this anchor text.\n"
        "Pending gone phrase here.\n"
        "Fix the typo.\n",
        encoding="utf-8",
    )

    actions_path = tmp_path / "bridge-write-test.actions.json"
    # First test blocking when a comment quotes text inside a pending deletion.
    actions_path.write_text(
        json.dumps([{"action": "comment", "quote": "gone phrase", "text": "Why remove?"}]),
        encoding="utf-8",
    )
    blocked_plan = plan_bridge_write(meta_path=meta)
    assert blocked_plan.output_state == "blocked"
    assert any("suggested deletion" in r.lower() for r in blocked_plan.reasons)

    # Now valid comment + reply + text edit -> executes reply, comment, then suggest-replace.
    actions_path.write_text(
        json.dumps(
            {
                "actions": [
                    {"action": "comment", "quote": "Keep this anchor", "text": "Looks solid."},
                    {"action": "reply", "comment_id": "c-9", "text": "Addressed.", "resolve": True},
                ]
            }
        ),
        encoding="utf-8",
    )
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if "read" in cmd:
            return _ok_proc(json.dumps({"document_id": "DOC_WRITE_TEST_1", "revision_id": "rev-20"}))
        return _ok_proc()

    res = apply_bridge_write(
        meta_path=meta,
        write_mode="suggest",
        account="claude",
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=fake_runner,
    )
    assert res.output_state == "applied"
    assert res.applied_operations == 3
    # calls[0] = revision check read; calls[1] = reply; calls[2] = comment; calls[3] = suggest-replace
    assert [c[3] for c in calls] == ["read", "reply", "comment", "suggest-replace"]
    assert "--resolve" in calls[1]
    assert "--quote" in calls[2] and "Keep this anchor" in calls[2]
    assert "--find" in calls[3] and "teh" in calls[3]


def test_dry_run_no_changes_base_sha_mismatch_and_timeout(tmp_path: Path) -> None:
    meta, md, base = _export_sample(tmp_path, "Clean line.\n", revision_id="rev-1")

    # No changes
    rc_noop = run_gdocs_bridge_write_cli(["--meta", str(meta), "--dry-run"])
    assert rc_noop == 0

    # Dry run with edit -> exit 0, zero runner calls
    md.write_text("Cleaner line.\n", encoding="utf-8")
    calls: list[list[str]] = []
    dry = apply_bridge_write(
        meta_path=meta,
        dry_run=True,
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=lambda cmd: (calls.append(cmd), _ok_proc())[1],
    )
    assert dry.output_state == "dry_run"
    assert dry.planned_operations == 1
    assert dry.applied_operations == 0
    assert calls == []

    # Timeout maps cleanly to error with applied_operations=0
    def timeout_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=60.0)

    timed_out = apply_bridge_write(
        meta_path=meta,
        nn_gdocs_bin="/fake/nn-gdocs",
        runner=timeout_runner,
    )
    assert timed_out.output_state == "error"
    assert timed_out.applied_operations == 0
    assert any("timed out" in r for r in timed_out.reasons)

    # Corrupted .base.md fails SHA-256 verification
    base.write_text("Tampered base.\n", encoding="utf-8")
    with pytest.raises(GdocsBridgeError, match="SHA-256 mismatch"):
        plan_bridge_write(meta_path=meta)
