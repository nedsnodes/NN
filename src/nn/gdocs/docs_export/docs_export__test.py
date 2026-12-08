"""Unit tests for ``nn.gdocs.docs_export`` (export, manifest diffing, link rewriting, and export gate)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nn.gdocs.docs_export.docs_export import (
    MANIFEST_REL_PATH,
    ExportConfig,
    ExportConfigError,
    diff_manifests,
    export_docs,
    load_export_config,
    load_manifest,
    rewrite_links,
    run_docs_export_cli,
    verify_export_gate,
)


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
    out = rewrite_links(
        raw,
        from_repo_rel="docs/README.md",
        doc_export_map=cfg.doc_export_map,
        redirect_map=cfg.redirect_map,
        drive_only_ids=cfg.drive_only_ids,
    )
    assert "[NN Goals](./goals.md)" in out
    assert "[Old Link](./goals.md)" in out
    assert "and Scratchpad and" in out
    assert "and RefOnly." in out
    assert "docs.google.com" not in out


def test_export_docs_writes_manifest_diffs_rejections_and_removes_retired_files(tmp_path: Path) -> None:
    cfg = _sample_config()
    (tmp_path / "README.md").write_text("# Manifesto\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    retired = tmp_path / "docs" / "old-retired.md"
    retired.parent.mkdir(parents=True)
    retired.write_text("stale\n", encoding="utf-8")

    # Seed a prior manifest containing a suggestion that will be rejected/removed on the next export.
    (tmp_path / MANIFEST_REL_PATH).write_text(
        json.dumps(
            {
                "version": 1,
                "files": {
                    "docs/README.md": {"applied_suggestion_ids": []},
                    "docs/goals.md": {"applied_suggestion_ids": ["suggest.old_rejected", "suggest.kept"]},
                },
            }
        ),
        encoding="utf-8",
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
    # Manifest must never contain private Drive doc IDs.
    manifest_raw = (tmp_path / MANIFEST_REL_PATH).read_text(encoding="utf-8")
    assert "DOC_GOALS" not in manifest_raw
    assert "DOC_HOME" not in manifest_raw

    # Offline gate passes 100% cleanly on the exported tree.
    gate = verify_export_gate(repo_root=tmp_path, config=cfg)
    assert gate["ok"] is True
    assert gate["errors"] == []


def test_verify_export_gate_catches_all_failure_modes(tmp_path: Path) -> None:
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
        "old textnew text mashed\n",
        encoding="utf-8",
    )
    (docs / "goals.md").write_text("# Goals\n", encoding="utf-8")
    # Manifest intentionally misses docs/goals.md and includes an orphan entry.
    (tmp_path / MANIFEST_REL_PATH).write_text(
        json.dumps({"version": 1, "files": {"docs/README.md": {"applied_suggestion_ids": []}, "docs/orphan.md": {"applied_suggestion_ids": []}}}),
        encoding="utf-8",
    )

    def fake_runner(args: list[str]) -> dict[str, Any]:
        if args[0] == "read" and args[1] == "DOC_HOME_1234567890":
            return {
                "suggestions": [
                    {"type": "deletion", "text": "old text", "ids": ["suggest.mash1"]},
                    {"type": "insertion", "text": "new text", "ids": ["suggest.mash1"]},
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
        "LEAKED PENDING INSERTION (suggest.leak1)",
    ]:
        assert expected in joined, f"Expected {expected!r} in errors:\n{joined}"


def test_load_export_config_errors_and_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ExportConfigError, match="Cannot read"):
        load_export_config(tmp_path / "missing.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ExportConfigError, match="not valid JSON"):
        load_export_config(bad)

    bad.write_text(json.dumps({"account": "", "doc_export_map": {}}), encoding="utf-8")
    with pytest.raises(ExportConfigError, match="account"):
        load_export_config(bad)

    # CLI with neither --export nor --verify-gate -> exit 2
    rc_usage = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "none.json")])
    assert rc_usage == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"

    # CLI --verify-gate on repo missing manifest -> exit 1 (gate_failed)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("# Clean\n", encoding="utf-8")
    rc_fail = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "none.json"), "--verify-gate"])
    assert rc_fail == 1
    assert json.loads(capsys.readouterr().out)["output_state"] == "gate_failed"

    # Add valid manifest -> CLI --verify-gate returns 0
    (tmp_path / MANIFEST_REL_PATH).write_text(
        json.dumps({"version": 1, "files": {"docs/README.md": {"applied_suggestion_ids": []}}}),
        encoding="utf-8",
    )
    rc_ok = run_docs_export_cli(["--repo-root", str(tmp_path), "--config", str(tmp_path / "none.json"), "--verify-gate"])
    assert rc_ok == 0
    assert json.loads(capsys.readouterr().out)["output_state"] == "ok"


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
