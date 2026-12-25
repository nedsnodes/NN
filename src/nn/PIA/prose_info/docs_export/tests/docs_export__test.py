"""Unit tests for ``nn.PIA.prose_info.docs_export`` (export, manifest diffing, link rewriting, error paths, and export gate)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.docs_export import docs_export as mod
from nn.PIA.prose_info.docs_export.docs_export import (
    MANIFEST_REL_PATH,
    DocsExportError,
    ExportConfig,
    diff_manifests,
    export_docs,
    load_export_config,
    load_manifest,
    make_subprocess_runner,
    resolve_nn_gdocs_bin,
    rewrite_links,
    run_docs_export_cli,
    verify_export_gate,
)


def write_manifest(repo: Path, text: str) -> None:
    path = repo / MANIFEST_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sample_config() -> ExportConfig:
    return ExportConfig(
        account="agy",
        doc_export_map={
            "DOC_HOME_1234567890": "docs/README.md",
            "DOC_GOALS_123456789": "docs/goals.md",
            "DOC_AGENTS_12345678": "AGENTS.md",
            "DOC_MANIFEST_123456": "README.md",
        },
        redirect_map={"DOC_OLD_REDIRECT_123": "docs/goals.md"},
        drive_only_ids=frozenset({"DOC_SCRATCHPAD_12345"}),
        retired_files=("docs/old-retired.md",),
        forbidden_substrings=("DOC_SECRET_PREFIX",),
    )


def test_rewrite_links_rewrites_drive_urls_unwraps_redirects_and_strips_drive_only() -> None:
    cfg = _sample_config()
    raw = (
        "See [NN Goals](https://www.google.com/url?q=https://docs.google.com/document/d/DOC_GOALS_123456789/edit) "
        "and [Scratchpad](https://docs.google.com/document/d/DOC_SCRATCHPAD_12345/edit) "
        "and [Old Link](https://docs.google.com/document/d/DOC_OLD_REDIRECT_123/edit) "
        "and [RefOnly][r1].\n\n"
        "[r1]: https://docs.google.com/document/d/DOC_SCRATCHPAD_12345/edit\n"
    )
    unlisted: set[str] = set()
    out = rewrite_links(
        raw,
        from_repo_rel="docs/README.md",
        doc_export_map=cfg.doc_export_map,
        redirect_map=cfg.redirect_map,
        drive_only_ids=cfg.drive_only_ids,
        unlisted_ids_out=unlisted,
    )
    assert unlisted == set()
    assert "[NN Goals](./goals.md)" in out
    assert "[Old Link](./goals.md)" in out
    assert "and Scratchpad (Drive only) and" in out
    assert "and RefOnly (Drive only)." in out
    assert "docs.google.com" not in out


def test_rewrite_links_marks_unexported_docs_drive_only_and_keeps_exported_links() -> None:
    cfg = _sample_config()
    raw = (
        "Masters: [NN Goals](https://docs.google.com/document/d/DOC_GOALS_123456789/edit), "
        "[NN AGENTS.md](https://docs.google.com/document/d/DOC_AGENTS_12345678/edit), "
        "[NN tools-manager__instructions](https://docs.google.com/document/d/DOC_UNLISTED_1234567/edit) "
        "and [Ref Master][m1].\n\n"
        "[m1]: https://www.google.com/url?q=https://docs.google.com/document/d/DOC_UNLISTED_7654321/edit\n"
    )
    unlisted: set[str] = set()
    out = rewrite_links(
        raw,
        from_repo_rel="docs/agent-instructions.md",
        doc_export_map=cfg.doc_export_map,
        redirect_map=cfg.redirect_map,
        drive_only_ids=cfg.drive_only_ids,
        unlisted_ids_out=unlisted,
    )
    assert unlisted == {"DOC_UNLISTED_1234567", "DOC_UNLISTED_7654321"}
    assert "[NN Goals](./goals.md)" in out
    assert "[NN AGENTS.md](../AGENTS.md)" in out
    assert "NN tools-manager__instructions (Drive only) and" in out
    assert "and Ref Master (Drive only)." in out
    assert "DOC_UNLISTED" not in out
    assert "[m1]" not in out


def test_rewrite_links_drive_only_ids_win_over_export_map_and_bare_unexported_urls_stay_for_the_gate() -> None:
    raw = (
        "[Listed Both](https://docs.google.com/document/d/DOC_BOTH_123456789/edit) and "
        "https://docs.google.com/document/d/DOC_BOTH_123456789/edit and "
        "https://docs.google.com/document/d/DOC_UNLISTED_1234567/edit\n"
    )
    unlisted: set[str] = set()
    out = rewrite_links(
        raw,
        from_repo_rel="docs/README.md",
        doc_export_map={"DOC_BOTH_123456789": "docs/both.md"},
        drive_only_ids=frozenset({"DOC_BOTH_123456789"}),
        unlisted_ids_out=unlisted,
    )
    assert unlisted == set()  # a bare unlisted URL is left for the gate, not warned about
    assert out.startswith("Listed Both (Drive only) and https://docs.google.com/document/d/DOC_BOTH_123456789/edit and ")
    assert "docs.google.com/document/d/DOC_UNLISTED_1234567/edit" in out


DRIVE_ITEM_URLS = [
    "https://drive.google.com/file/d/FILE_ID_1234567890/view?pli=1",
    "https://drive.google.com/open?id=FILE_ID_1234567890",
    "https://drive.google.com/uc?export=download&id=FILE_ID_1234567890",
    "https://drive.google.com/drive/folders/FILE_ID_1234567890",
    "https://drive.google.com/drive/u/0/folders/FILE_ID_1234567890",
    "https://docs.google.com/spreadsheets/d/FILE_ID_1234567890/edit",
    "https://docs.google.com/spreadsheets/u/1/d/FILE_ID_1234567890/edit",
    "https://docs.google.com/document/u/1/d/FILE_ID_1234567890/edit",
    "https://docs.google.com/a/example.com/document/d/FILE_ID_1234567890/edit",
    "https://docs.google.com/document/d/e/FILE_ID_1234567890/pub",
]


@pytest.mark.parametrize("prefix", ["document/u/1/d", "a/example.com/document/d"])
def test_rewrite_links_links_an_exported_doc_whatever_its_address_form(prefix: str) -> None:
    raw = f"[NN Goals](https://docs.google.com/{prefix}/DOC_GOALS_123456789/edit#heading=h.1)\n"
    assert rewrite_links(raw, from_repo_rel="docs/README.md", doc_export_map={"DOC_GOALS_123456789": "docs/goals.md"}) == "[NN Goals](./goals.md)\n"


@pytest.mark.parametrize("url", DRIVE_ITEM_URLS)
def test_rewrite_links_turns_other_drive_items_into_drive_only_text(url: str) -> None:
    raw = f"Icon [Balloons.PNG]({url}) and [Ref Icon][r1].\n\n[r1]: {url}\n"
    out = rewrite_links(raw, from_repo_rel="docs/README.md", doc_export_map={})
    assert out == "Icon Balloons.PNG (Drive only) and Ref Icon (Drive only).\n"


@pytest.mark.parametrize("url", DRIVE_ITEM_URLS)
def test_verify_export_gate_rejects_other_drive_item_urls(tmp_path: Path, url: str) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text(f"See {url}\n", encoding="utf-8")
    errors = verify_export_gate(repo_root=tmp_path)["errors"]
    assert "REAL DRIVE URL in docs/README.md:1" in errors
    assert "FILE_ID_1234567890" not in str(errors)


def test_export_docs_writes_manifest_diffs_rejections_and_removes_retired_files(tmp_path: Path) -> None:
    cfg = _sample_config()
    (tmp_path / "README.md").write_text("# Manifesto\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    retired = tmp_path / "docs" / "old-retired.md"
    retired.parent.mkdir(parents=True)
    retired.write_text("stale\n", encoding="utf-8")

    write_manifest(
        tmp_path,
        json.dumps(
            {
                "version": 1,
                "files": {
                    "docs/README.md": {"applied_suggestion_ids": []},
                    "docs/goals.md": {"applied_suggestion_ids": ["suggest.old_rejected", "suggest.kept"]},
                },
            }
        ),
    )

    def fake_runner(args: list[str]) -> dict[str, Any]:
        assert args[0] == "export"
        doc_id = args[1]
        if doc_id == "DOC_HOME_1234567890":
            return {
                "export_mode": "docs_suggestions_applied",
                "applied_suggestion_ids": [],
                "markdown": "# NN Home\n\nSee [Goals](https://docs.google.com/document/d/DOC_GOALS_123456789/edit).\n",
            }
        if doc_id == "DOC_GOALS_123456789":
            return {
                "export_mode": "docs_suggestions_applied",
                "applied_suggestion_ids": ["suggest.kept", "suggest.new1"],
                "markdown": "# NN Goals\n\nBack to [NN Home](https://docs.google.com/document/d/DOC_HOME_1234567890/edit).\n",
            }
        raise AssertionError(f"Unexpected doc_id exported: {doc_id}")

    summary = export_docs(repo_root=tmp_path, config=cfg, runner=fake_runner)
    assert summary["exported_count"] == 2
    assert summary["removed_retired_files"] == ["docs/old-retired.md"]
    assert not retired.exists()
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "# Manifesto\n"
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "# Agents\n"

    mdiff = summary["manifest_diff"]
    assert mdiff["added_suggestion_ids"] == {"docs/goals.md": ["suggest.new1"]}
    assert mdiff["removed_suggestion_ids"] == {"docs/goals.md": ["suggest.old_rejected"]}

    manifest = load_manifest(tmp_path / MANIFEST_REL_PATH)
    assert manifest == {
        "docs/README.md": [],
        "docs/goals.md": ["suggest.kept", "suggest.new1"],
    }
    manifest_raw = (tmp_path / MANIFEST_REL_PATH).read_text(encoding="utf-8")
    assert "DOC_GOALS" not in manifest_raw
    assert "DOC_HOME" not in manifest_raw

    gate = verify_export_gate(repo_root=tmp_path, config=cfg)
    assert gate["ok"] is True
    assert gate["errors"] == []


def test_export_docs_error_paths_preserve_retired_files(tmp_path: Path) -> None:
    cfg = _sample_config()
    retired = tmp_path / "docs" / "old-retired.md"
    retired.parent.mkdir(parents=True)
    retired.write_text("keep me if export fails\n", encoding="utf-8")

    # Wrong export_mode fails closed BEFORE touching disk or deleting retired files.
    with pytest.raises(DocsExportError, match="docs_suggestions_applied"):
        export_docs(
            repo_root=tmp_path,
            config=cfg,
            runner=lambda _args: {"export_mode": "docs_accepted_only", "markdown": "# X\n"},
        )
    assert retired.exists()

    # Missing markdown fails closed BEFORE deleting retired files.
    with pytest.raises(DocsExportError, match="Missing markdown string"):
        export_docs(
            repo_root=tmp_path,
            config=cfg,
            runner=lambda _args: {"export_mode": "docs_suggestions_applied", "markdown": None},
        )
    assert retired.exists()


def test_verify_export_gate_catches_all_failure_modes_including_corrupt_manifest_and_both_mash_orders(tmp_path: Path) -> None:
    cfg = _sample_config()
    (tmp_path / "AGENTS.md").write_text("# Agents\n\nLeaked pending insertion that must not appear here.\n", encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "README.md").write_text(
        "# Home\n"
        "https://docs.google.com/document/d/1234567890abcdef/edit\n"
        "/Users/alice/secret.txt\n"
        "DOC_SECRET_PREFIX\n"
        "[+SUGGESTED_INS:foo]\n"
        "- ## Bulleted Heading\n"
        "Bad [Placeholder](url) link\n"
        "Broken [Missing](./does-not-exist.md) link\n"
        "old textnew text mashed\n"
        "inserted_firstdeleted_second\n",
        encoding="utf-8",
    )
    (docs / "goals.md").write_text("# Goals\n", encoding="utf-8")
    write_manifest(
        tmp_path, json.dumps({"version": 1, "files": {"docs/README.md": {"applied_suggestion_ids": []}, "docs/orphan.md": {"applied_suggestion_ids": []}}})
    )

    def fake_runner(args: list[str]) -> dict[str, Any]:
        if args[0] == "read" and args[1] == "DOC_HOME_1234567890":
            return {
                "suggestions": [
                    {"type": "deletion", "text": "old text", "ids": ["suggest.mash1"]},
                    {"type": "insertion", "text": "new text", "ids": ["suggest.mash1"]},
                    {"type": "insertion", "text": "inserted_first", "ids": ["suggest.mash2"]},
                    {"type": "deletion", "text": "deleted_second", "ids": ["suggest.mash2"]},
                ]
            }
        if args[0] == "read" and args[1] == "DOC_AGENTS_12345678":
            return {
                "suggestions": [
                    {"type": "insertion", "text": "Leaked pending insertion that must not appear here.", "ids": ["suggest.leak1"]},
                ]
            }
        if args[0] == "export" and args[1] == "DOC_AGENTS_12345678":
            return {"markdown": "# Agents\n"}
        return {"suggestions": []}

    gate = verify_export_gate(repo_root=tmp_path, config=cfg, runner=fake_runner, check_drive_suggestions=True)
    assert gate["ok"] is False
    joined = "\n".join(gate["errors"])
    for expected in [
        "REAL DRIVE URL",
        "PRIVACY LEAK",
        "FORBIDDEN SUBSTRING",
        "SUGGESTION MARKER",
        "BULLETED HEADING",
        "UNBACKTICKED PLACEHOLDER LINK",
        "BROKEN RELATIVE LINK",
        "MANIFEST ORPHAN ENTRY",
        "DOC MISSING FROM MANIFEST",
        "MASHED SUGGESTION (suggest.mash1)",
        "MASHED SUGGESTION (suggest.mash2)",
        "LEAKED PENDING INSERTION (suggest.leak1)",
    ]:
        assert expected in joined, f"Expected {expected!r} in errors:\n{joined}"

    # Corrupt JSON manifest is reported cleanly as INVALID MANIFEST in the gate (never crashes).
    write_manifest(tmp_path, "{corrupt json")
    gate_corrupt = verify_export_gate(repo_root=tmp_path, config=cfg)
    assert gate_corrupt["ok"] is False
    assert any("INVALID MANIFEST" in e for e in gate_corrupt["errors"])

    # --check-drive-suggestions without config/runner raises DocsExportError.
    with pytest.raises(DocsExportError, match="--check-drive-suggestions"):
        verify_export_gate(repo_root=tmp_path, check_drive_suggestions=True)


def test_resolve_nn_gdocs_bin_and_subprocess_runner_error_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("NN_GDOCS_BIN", raising=False)
    monkeypatch.setattr(mod.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda _name: None)
    with pytest.raises(DocsExportError, match="Could not find nn-gdocs"):
        resolve_nn_gdocs_bin()
    assert resolve_nn_gdocs_bin("/custom/nn-gdocs") == "/custom/nn-gdocs"

    runner = make_subprocess_runner("/fake/nn-gdocs", "agy")

    # TimeoutExpired -> DocsExportError
    def _timeout(*_a: Any, **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="nn-gdocs", timeout=1)

    monkeypatch.setattr(mod.subprocess, "run", _timeout)
    with pytest.raises(DocsExportError, match="Failed to run"):
        runner(["read", "DOC_1"])

    # Non-zero exit -> DocsExportError
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=2, stdout="", stderr="auth failed"))
    with pytest.raises(DocsExportError, match="exited 2"):
        runner(["read", "DOC_1"])

    # A refusal says why only at the end of its JSON, far past the 400 characters an error keeps
    refusal = json.dumps({"output_state": "refused", "mode_reason": "x" * 500, "reasons": ["change 0: overlaps_pending_suggestion", "Nothing was written."]})
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=1, stdout=refusal, stderr=""))
    with pytest.raises(DocsExportError, match="exited 1 .*: change 0: overlaps_pending_suggestion; Nothing was written."):
        runner(["change-list-apply", "DOC_1"])

    # Output that isn't such JSON is passed on as it is
    for output in ("plain words", "[1]", '{"reasons": null}'):
        monkeypatch.setattr(mod.subprocess, "run", lambda *_a, _out=output, **_kw: subprocess.CompletedProcess(args=[], returncode=1, stdout=_out, stderr=""))
        with pytest.raises(DocsExportError) as raised:
            runner(["read", "DOC_1"])
        assert str(raised.value).endswith(output)

    # Invalid JSON -> DocsExportError
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=0, stdout="{bad", stderr=""))
    with pytest.raises(DocsExportError, match="invalid JSON"):
        runner(["read", "DOC_1"])

    # Non-object JSON -> DocsExportError
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=0, stdout="[1, 2]", stderr=""))
    with pytest.raises(DocsExportError, match="non-object JSON"):
        runner(["read", "DOC_1"])

    # Valid object JSON -> parsed dict
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=0, stdout='{"ok": true}', stderr=""))
    assert runner(["read", "DOC_1"]) == {"ok": True}


def test_load_export_config_and_load_manifest_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(DocsExportError, match="Cannot read"):
        load_export_config(tmp_path / "missing.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(DocsExportError, match="not valid JSON"):
        load_export_config(bad)

    for payload, match in [
        (["not", "a", "dict"], "JSON object"),
        ({"account": "", "doc_export_map": {"D": "src/nn/a.md"}}, "account"),
        ({"account": "agy", "doc_export_map": {}}, "doc_export_map"),
        ({"account": "agy", "doc_export_map": {"": "src/nn/a.md"}}, "Every entry"),
        ({"account": "agy", "doc_export_map": {"D": "docs/a.md"}}, "out of date.*docs/a.md.*docs_export_manifest.json"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "redirect_map": "bad"}, "redirect_map"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "drive_only_ids": "bad"}, "drive_only_ids"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "retired_files": "bad"}, "retired_files"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "accepted_only_files": "bad"}, "accepted_only_files"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "never_overwrite_files": "bad"}, "never_overwrite_files"),
        ({"account": "agy", "doc_export_map": {"D": "src/nn/a.md"}, "forbidden_substrings": "bad"}, "forbidden_substrings"),
    ]:
        bad.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(DocsExportError, match=match):
            load_export_config(bad)

    # Corrupt / malformed manifest raises DocsExportError (never raw json.JSONDecodeError).
    mpath = tmp_path / "manifest.json"
    mpath.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(DocsExportError, match="not valid JSON"):
        load_manifest(mpath)

    mpath.write_text(json.dumps(["list"]), encoding="utf-8")
    with pytest.raises(DocsExportError, match="JSON object"):
        load_manifest(mpath)

    mpath.write_text(json.dumps({"version": 1}), encoding="utf-8")
    with pytest.raises(DocsExportError, match="missing 'files'"):
        load_manifest(mpath)


def test_cli_export_verify_gate_and_exit_2_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. Neither --export nor --verify-gate -> exit 2
    rc_usage = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "none.json")])
    assert rc_usage == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"

    # 2. Missing config on --export -> exit 2 with JSON error + stderr prefix
    rc_missing_cfg = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "missing.json"), "--export"])
    cap_missing = capsys.readouterr()
    assert rc_missing_cfg == 2
    assert json.loads(cap_missing.out)["output_state"] == "error"
    assert cap_missing.err.startswith("docs_export: ")

    # 3. --verify-gate on repo missing manifest -> exit 1 (gate_failed)
    (tmp_path / "NN__AA.md").write_text("# Clean\n", encoding="utf-8")
    rc_fail = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "none.json"), "--verify-gate"])
    assert rc_fail == 1
    assert json.loads(capsys.readouterr().out)["output_state"] == "gate_failed"

    # 4. --export happy path via mocked runner + clean gate -> exit 0
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(
        json.dumps(
            {
                "account": "agy",
                "doc_export_map": {"DOC_HOME_1234567890": "NN__AA.md"},
            }
        ),
        encoding="utf-8",
    )

    def _fake_runner(args: list[str]) -> dict[str, Any]:
        if args[0] == "export":
            return {
                "export_mode": "docs_suggestions_applied",
                "applied_suggestion_ids": ["suggest.a1"],
                "markdown": "# Home\n\nSee [New HLD](https://docs.google.com/document/d/DOC_NEW_HLD_12345678/edit).\n",
            }
        if args[0] == "read":
            return {"suggestions": []}
        raise AssertionError(args)

    monkeypatch.setattr(mod, "make_subprocess_runner", lambda _bin, _acct: _fake_runner)
    rc_exp = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(cfg_file), "--nn-gdocs-bin", "/fake/nn-gdocs", "--export"])
    cap_exp = capsys.readouterr()
    assert rc_exp == 0
    out_exp = json.loads(cap_exp.out)
    assert out_exp["output_state"] == "ok"
    assert out_exp["export"]["exported_count"] == 1
    assert out_exp["gate"]["ok"] is True
    assert out_exp["export"]["unlisted_drive_only_links"] == {"DOC_NEW_HLD_12345678": ["NN__AA.md"]}
    assert out_exp["warnings"][0].startswith("Linked doc DOC_NEW_HLD_12345678 (from NN__AA.md) is in neither")
    assert "docs_export: warning: 1 linked doc(s)" in cap_exp.err
    assert "New HLD (Drive only)" in (tmp_path / "NN__AA.md").read_text(encoding="utf-8")

    # 5. Corrupt manifest on --export -> caught cleanly as DocsExportError (exit 2, no traceback!)
    write_manifest(tmp_path, "{corrupt")
    rc_corrupt = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(cfg_file), "--nn-gdocs-bin", "/fake/nn-gdocs", "--export"])
    cap_corrupt = capsys.readouterr()
    assert rc_corrupt == 2
    assert json.loads(cap_corrupt.out)["output_state"] == "error"
    assert "not valid JSON" in cap_corrupt.err


def test_diff_manifests_handles_added_removed_files_and_ids() -> None:
    diff = diff_manifests(
        {"docs/a.md": ["s1", "s2"], "docs/old.md": ["s9"]},
        {"docs/a.md": ["s2", "s3"], "docs/new.md": ["s4"]},
    )
    assert diff == {
        "added_files": ["docs/new.md"],
        "removed_files": ["docs/old.md"],
        "added_suggestion_ids": {"docs/a.md": ["s3"], "docs/new.md": ["s4"]},
        "removed_suggestion_ids": {"docs/a.md": ["s1"], "docs/old.md": ["s9"]},
    }


def test_privacy_gate_reports_locations_without_repeating_matches(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"account": "codex", "doc_export_map": {"D": "src/nn/a.md"}, "forbidden_substrings": ["marker"]}), encoding="utf-8")
    (tmp_path / "src/nn").mkdir(parents=True)
    (tmp_path / "src/nn/a.md").write_text(
        "# Header\n/HOME/sample/file\n/Volumes/sample/file\nContact name+tag@example.test\n`NOREPLY@ANTHROPIC.COM`\nMARKER\nnoreply@example.test\n",
        encoding="utf-8",
    )
    write_manifest(tmp_path, '{\n"files":{"src/nn/a.md":{}},\n"note":"Marker"\n}\n')

    assert run_docs_export_cli(["--verify-gate", "--repo-root", str(tmp_path), "--config", str(config)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["output_state"] == "gate_failed"
    assert result["reasons"] == [
        "PRIVACY LEAK in src/nn/a.md:2 (local path)",
        "PRIVACY LEAK in src/nn/a.md:3 (local path)",
        "PRIVACY LEAK in src/nn/a.md:4 (email address)",
        "PRIVACY LEAK in src/nn/a.md:7 (email address)",
        "FORBIDDEN SUBSTRING in src/nn/a.md:6",
        f"FORBIDDEN SUBSTRING in {MANIFEST_REL_PATH}:3",
    ]


@pytest.mark.parametrize("forbidden", [None, {}, [""], [123]])
def test_privacy_config_rejects_invalid_substrings(tmp_path, forbidden):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"account": "codex", "doc_export_map": {"D": "src/nn/a.md"}, "forbidden_substrings": forbidden}), encoding="utf-8")
    with pytest.raises(DocsExportError, match="forbidden_substrings"):
        load_export_config(path)


def test_privacy_gate_allows_path_placeholders(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"account": "codex", "doc_export_map": {"D": "src/nn/a.md"}}), encoding="utf-8")
    (tmp_path / "src/nn").mkdir(parents=True)
    (tmp_path / "src/nn/a.md").write_text('# Header\nNever paste paths (`/Users/...`, `/home/...`).\nSearch with -S "/Users/".\n', encoding="utf-8")

    run_docs_export_cli(["--verify-gate", "--repo-root", str(tmp_path), "--config", str(config)])
    errors = json.loads(capsys.readouterr().out)["gate"]["errors"]
    assert not [e for e in errors if "PRIVACY" in e]


def test_privacy_gate_flags_dash_form_transcript_paths(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"account": "codex", "doc_export_map": {"D": "src/nn/a.md"}}), encoding="utf-8")
    (tmp_path / "src/nn").mkdir(parents=True)
    (tmp_path / "src/nn/a.md").write_text(
        "# Header\n"
        "Mac: ~/.claude/projects/-Users-USER-NN-worktrees-NAME/ is fine.\n"
        "Leak: ~/.claude/projects/-Users-alice-NN-worktrees-nn-leader/x.jsonl\n"
        "Leak: -home-bob.smith-NN and -Volumes-disk-x\n"
        "Not a path: agy-print-prompt and re-home-ed.\n",
        encoding="utf-8",
    )

    run_docs_export_cli(["--verify-gate", "--repo-root", str(tmp_path), "--config", str(config)])
    errors = json.loads(capsys.readouterr().out)["gate"]["errors"]
    assert [e for e in errors if "PRIVACY" in e] == [
        "PRIVACY LEAK in src/nn/a.md:3 (local path)",
        "PRIVACY LEAK in src/nn/a.md:4 (local path)",
    ]


def test_gate_checks_exports_anywhere_in_the_tree_and_skips_other_markdown(tmp_path):
    clean = {
        "NN__AA.md": "[Naming](src/nn/PIA/naming/naming__AA.md)\n",
        "src/nn/PIA/naming/naming__AA.md": "[Tags](./docs/tags__glossary.md) and [Home](../../../../NN__AA.md)\n",
        "src/nn/PIA/naming/docs/tags__glossary.md": "# Tags\n",
    }
    not_exports = ["README.md", "src/nn/a/a__prompt.md", "src/nn/a/a__instructions.md", "src/nn/a/README.md", "src/nn/a/.venv/docs/b.md"]
    for rel, text in {**clean, **dict.fromkeys(not_exports, "Mail me@example.test\n")}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    write_manifest(tmp_path, json.dumps({"files": {rel: {} for rel in clean}}))
    gate = verify_export_gate(repo_root=tmp_path)
    assert gate["errors"] == [] and gate["files_checked"] == 3 and gate["relative_links_checked"] == 3

    # Exports the manifest lacks are reported and still checked; a listed export that is gone is reported.
    unlisted = ("loose.md", "docs/x__prompt.md", "src/nn/tools/tools__list.md", "src/nn/tools/docs/README.md")
    for rel in unlisted:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("[Gone](./gone.md)\n", encoding="utf-8")
    (tmp_path / "src/nn/PIA/naming/docs/tags__glossary.md").unlink()
    errors = verify_export_gate(repo_root=tmp_path)["errors"]
    for rel in unlisted:
        assert f"DOC MISSING FROM MANIFEST: {rel}" in errors and f"BROKEN RELATIVE LINK in {rel}: ./gone.md" in errors
    assert "MANIFEST ORPHAN ENTRY (file missing on disk): src/nn/PIA/naming/docs/tags__glossary.md" in errors
    assert "BROKEN RELATIVE LINK in src/nn/PIA/naming/naming__AA.md: ./docs/tags__glossary.md" in errors


# The command as a caller runs it: a real process, with a fake nn-gdocs program.

FAKE_NN_GDOCS = """#!{python}
import json, sys
command, doc_id = sys.argv[3:5]  # after -a NAME
if command == "read" and "CLOSED" in doc_id:
    sys.exit("no access")
print(json.dumps({{
    "export": {{"export_mode": "docs_suggestions_applied", "markdown": "# Fresh\\n", "applied_suggestion_ids": []}},
    "read": {{"title": "A", "text": "# Fresh\\n", "suggestions": [], "links": []}},
}}[command]))
"""


def run_command(tmp_path: Path, repo: Path, doc_export_map: dict[str, str], *arguments: str, **more_config: Any) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "nn-gdocs"
    fake.write_text(FAKE_NN_GDOCS.format(python=sys.executable), encoding="utf-8")
    fake.chmod(0o755)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"account": "claude", "doc_export_map": doc_export_map, **more_config}), encoding="utf-8")
    command = [sys.executable, "-m", "nn.PIA.prose_info.docs_export"]
    options = ["--repo-root", str(repo), "--config", str(config), "--nn-gdocs-bin", str(fake)]
    return subprocess.run([*command, *options, *arguments], check=False, capture_output=True, text=True, timeout=60)


def assert_error_without_traceback(done: subprocess.CompletedProcess[str]) -> None:
    has_traceback = "Traceback" in done.stderr
    assert (done.returncode, has_traceback, bool(done.stderr.strip())) == (2, False, True)
    output = json.loads(done.stdout)
    assert output["output_state"] == "error"
    assert output["reasons"]


def test_command_exports_a_doc_through_the_fake_program(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    done = run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--export")
    assert done.returncode == 0
    assert json.loads(done.stdout)["output_state"] == "ok"
    assert (repo / "src/nn/a.md").read_text(encoding="utf-8") == "# Fresh\n"


def test_two_docs_with_the_same_path_are_refused_and_nothing_is_written(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src/nn").mkdir(parents=True)
    (repo / "src/nn/a.md").write_text("# Old\n", encoding="utf-8")
    same_path = {"DOC_A_1234567890123": "src/nn/a.md", "DOC_B_1234567890123": "src/nn/a.md"}
    assert_error_without_traceback(run_command(tmp_path, repo, same_path, "--export"))
    assert [path.relative_to(repo).as_posix() for path in repo.rglob("*") if path.is_file()] == ["src/nn/a.md"]
    assert (repo / "src/nn/a.md").read_text(encoding="utf-8") == "# Old\n"
    with pytest.raises(DocsExportError):
        load_export_config(tmp_path / "config.json")


@pytest.mark.parametrize("problem", ["not UTF-8", "a folder"])
def test_gate_stops_with_an_error_at_a_file_it_cannot_read(tmp_path: Path, problem: str) -> None:
    repo = tmp_path / "repo"
    path = repo / "src/nn/a.md"
    path.parent.mkdir(parents=True)
    if problem == "not UTF-8":
        path.write_bytes(b"# Caf\xe9\n")
    else:
        (repo / "AGENTS.md").mkdir()
        path.write_text("# A\n", encoding="utf-8")
    write_manifest(repo, json.dumps({"files": {"src/nn/a.md": {"applied_suggestion_ids": []}}}))
    assert_error_without_traceback(run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--verify-gate"))


@pytest.mark.parametrize("problem", ["target is a folder", "parent is a file"])
def test_export_stops_with_an_error_at_a_file_it_cannot_write(tmp_path: Path, problem: str) -> None:
    repo = tmp_path / "repo"
    if problem == "target is a folder":
        (repo / "src/nn/sub/a.md").mkdir(parents=True)
    else:
        (repo / "src/nn").mkdir(parents=True)
        (repo / "src/nn/sub").write_text("a file\n", encoding="utf-8")
    assert_error_without_traceback(run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/sub/a.md"}, "--export"))


def test_export_stops_with_an_error_at_a_retired_file_it_cannot_delete(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src/nn/old.md").mkdir(parents=True)
    done = run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--export", retired_files=["src/nn/old.md"])
    assert_error_without_traceback(done)


def test_config_that_is_not_utf8_is_an_error_and_nothing_is_written(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    config = tmp_path / "latin1.json"
    config.write_bytes(b'{"account": "caf\xe9", "doc_export_map": {"DOC_A_1234567890123": "src/nn/a.md"}}')
    # The last --config given is the one used
    done = run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--export", "--config", str(config))
    assert_error_without_traceback(done)
    assert list(repo.iterdir()) == []


@pytest.mark.parametrize("problem", ["not UTF-8", "a folder"])
def test_manifest_that_cannot_be_read_fails_the_gate_and_stops_an_export(tmp_path: Path, problem: str) -> None:
    repo = tmp_path / "repo"
    (repo / "src/nn").mkdir(parents=True)
    (repo / "src/nn/a.md").write_text("# A\n", encoding="utf-8")
    if problem == "not UTF-8":
        write_manifest(repo, "")
        (repo / MANIFEST_REL_PATH).write_bytes(b'{"files": {"caf\xe9.md": {}}}')
    else:
        (repo / MANIFEST_REL_PATH).mkdir(parents=True)
    done = run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--verify-gate")
    has_traceback = "Traceback" in done.stderr
    assert (done.returncode, has_traceback) == (1, False)
    assert json.loads(done.stdout)["output_state"] == "gate_failed"
    assert_error_without_traceback(run_command(tmp_path, repo, {"DOC_A_1234567890123": "src/nn/a.md"}, "--export"))
    assert (repo / "src/nn/a.md").read_text(encoding="utf-8") == "# A\n"


@pytest.mark.parametrize("later_failure", ["the check against Drive", "a file the gate can't read"])
def test_an_error_after_everything_was_written_still_reports_the_export(tmp_path: Path, later_failure: str) -> None:
    repo = tmp_path / "repo"
    (repo / "src/nn").mkdir(parents=True)
    doc_id = "DOC_A_1234567890123"
    if later_failure == "the check against Drive":
        doc_id = "DOC_CLOSED_1234567890"
    else:
        (repo / "src/nn/other.md").write_bytes(b"# Caf\xe9\n")
    done = run_command(tmp_path, repo, {doc_id: "src/nn/a.md"}, "--export")
    assert_error_without_traceback(done)
    assert (repo / "src/nn/a.md").read_text(encoding="utf-8") == "# Fresh\n"
    export = json.loads(done.stdout)["export"]
    assert export["exported_count"] == 1
    assert export["manifest_diff"]["added_files"] == ["src/nn/a.md"]
