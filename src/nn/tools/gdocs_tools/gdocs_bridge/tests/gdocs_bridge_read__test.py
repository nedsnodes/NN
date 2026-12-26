from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.tools.gdocs_tools.gdocs_bridge.gdocs_bridge_read import (
    GdocsBridgeError,
    build_bridge_artifacts,
    export_gdoc_working_copy,
    run_gdocs_bridge_read_cli,
    slugify_doc_title,
    strip_inline_suggestions_to_base,
)


def _sample_read_doc() -> dict:
    return {
        "document_id": "DOC_SAMPLE_12345",
        "title": "NN Naming Rules",
        "revision_id": "rev-42",
        "tab_id": "t.0",
        "text": (
            "# NN Naming Rules\n"
            "Owner: [-SUGGESTED_DEL:documentation-expert][+SUGGESTED_INS:documentation_manager]\n"
            "See [+SUGGESTED_INS:[NN Home](https://example.com/home) and ]details.\n"
            "Link: [+SUGGESTED_LINK:[Glossary](https://example.com/g)] and [-SUGGESTED_LINK:OldLink].\n"
        ),
        "comments": [
            {
                "commentId": "c1",
                "status": "OPEN",
                "plainTextQuote": "NN Naming Rules",
                "headPost": {"author": {"displayName": "USER NAME"}, "content": "Keep concise."},
                "replies": [{"author": {"displayName": "agy"}, "content": "Done."}],
            },
            {
                "commentId": "c2",
                "status": "RESOLVED",
                "plainTextQuote": "Old",
                "headPost": {"author": {"displayName": "USER NAME"}, "content": "Already fixed."},
                "replies": [],
            },
        ],
        "suggestion_threads": [
            {
                "suggestionId": "suggest.open1",
                "status": "OPEN",
                "summaryText": "Replace expert with manager",
                "headPost": {"author": {"displayName": "Hearo Live"}, "content": "Role renamed."},
                "replies": [],
            },
            {
                "suggestionId": "suggest.acc1",
                "status": "ACCEPTED",
                "summaryText": "Old accepted edit",
                "headPost": {"author": {"displayName": "Hearo Live"}, "content": ""},
                "replies": [],
            },
        ],
    }


def test_strip_inline_suggestions_preserves_base_text_and_tracks_protected_spans() -> None:
    raw = _sample_read_doc()["text"]
    base, spans = strip_inline_suggestions_to_base(raw)
    assert base == ("# NN Naming Rules\nOwner: documentation-expert\nSee details.\nLink: Glossary and OldLink.\n")
    assert [s.kind for s in spans] == ["deletion", "insertion", "insertion", "style_add", "style_remove"]
    # Verify exact character offsets in base text
    del_span = spans[0]
    assert del_span.base_line == 2
    assert base[del_span.base_char_start : del_span.base_char_end] == "documentation-expert"
    # Nested bracket link inside [+SUGGESTED_INS:[NN Home](...)] was consumed completely
    ins_link_span = spans[2]
    assert ins_link_span.base_line == 3
    assert ins_link_span.text == "[NN Home](https://example.com/home) and "
    assert ins_link_span.base_char_start == ins_link_span.base_char_end
    # Style link spans map onto base words
    assert base[spans[3].base_char_start : spans[3].base_char_end] == "Glossary"
    assert base[spans[4].base_char_start : spans[4].base_char_end] == "OldLink"


def test_build_bridge_artifacts_keeps_only_open_comments_and_open_suggestion_threads() -> None:
    base_md, meta = build_bridge_artifacts(_sample_read_doc(), exported_at="2026-12-08T17:00:00Z")
    assert meta["document_id"] == "DOC_SAMPLE_12345"
    assert meta["revision_id"] == "rev-42"
    assert meta["counts"] == {"open_comments": 1, "open_suggestion_threads": 1, "protected_spans": 5}
    assert [c["comment_id"] for c in meta["open_comments"]] == ["c1"]
    assert meta["open_comments"][0]["author"] == "USER NAME"
    assert meta["open_comments"][0]["replies"] == [{"author": "agy", "text": "Done."}]
    assert [t["suggestion_id"] for t in meta["open_suggestion_threads"]] == ["suggest.open1"]
    assert len(meta["base_markdown_sha256"]) == 64
    assert base_md.startswith("# NN Naming Rules\n")


def test_export_gdoc_working_copy_writes_files_and_refuses_tracked_git_dir(tmp_path: Path) -> None:
    out_dir = tmp_path / "scratch-bridge"
    exported = export_gdoc_working_copy(_sample_read_doc(), output_dir=out_dir)
    assert exported.slug == "nn-naming-rules"
    assert exported.markdown_path.exists()
    assert exported.base_path.exists()
    assert exported.meta_path.exists()
    assert exported.markdown_path.read_text(encoding="utf-8") == exported.base_path.read_text(encoding="utf-8")
    meta = json.loads(exported.meta_path.read_text(encoding="utf-8"))
    assert meta["markdown_file"] == "nn-naming-rules.md"
    assert meta["base_file"] == "nn-naming-rules.base.md"

    # Inside a real Git repo that is NOT git-ignored -> must refuse loudly!
    repo = tmp_path / "public-repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    with pytest.raises(GdocsBridgeError, match="non-ignored Git directory"):
        export_gdoc_working_copy(_sample_read_doc(), output_dir=repo / "unignored")

    # Once git-ignored, exporting inside the repo's ignored scratch dir succeeds cleanly!
    (repo / ".gitignore").write_text(".bridge-scratch/\n", encoding="utf-8")
    ignored_out = export_gdoc_working_copy(_sample_read_doc(), output_dir=repo / ".bridge-scratch")
    assert ignored_out.markdown_path.exists()


def test_slugify_and_error_paths(tmp_path: Path) -> None:
    assert slugify_doc_title("NN agy__handoff", "id1") == "nn-agy-handoff"
    assert slugify_doc_title("NN Test — NN agy__handoff", "id1") == "nn-test-nn-agy-handoff"
    assert slugify_doc_title("   !!!   ", "ABC_123") == "abc-123"
    with pytest.raises(GdocsBridgeError, match="document_id"):
        build_bridge_artifacts({"text": "hi"})
    with pytest.raises(GdocsBridgeError, match="text"):
        build_bridge_artifacts({"document_id": "d1"})


def test_cli_reads_input_json_and_prints_compact_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    in_json = tmp_path / "read.json"
    in_json.write_text(json.dumps(_sample_read_doc()), encoding="utf-8")
    out_dir = tmp_path / "out"
    rc = run_gdocs_bridge_read_cli(["--input-json", str(in_json), "--output-dir", str(out_dir)])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["document_id"] == "DOC_SAMPLE_12345"
    assert summary["counts"] == {"open_comments": 1, "open_suggestion_threads": 1, "protected_spans": 5}
    assert Path(summary["markdown_path"]).exists()

    rc_bad = run_gdocs_bridge_read_cli(["--input-json", str(tmp_path / "nope.json"), "--output-dir", str(out_dir)])
    assert rc_bad == 2


@pytest.mark.parametrize("line", ["See {} now.", "See [+SUGGESTED_INS:{} and ]more."], ids=["plain", "suggested"])
def test_cli_refuses_a_saved_read_without_the_addresses_of_links(tmp_path: Path, capsys: pytest.CaptureFixture[str], line: str) -> None:
    in_json, out_dir = tmp_path / "read.json", tmp_path / "out"

    def run(link: str) -> int:
        in_json.write_text(json.dumps(_sample_read_doc() | {"text": line.format(link) + "\n"}), encoding="utf-8")
        return run_gdocs_bridge_read_cli(["--input-json", str(in_json), "--output-dir", str(out_dir)])

    assert run("[[tools__contract]]") == 2
    printed = capsys.readouterr()
    assert "--link_addresses" in printed.out + printed.err
    assert not out_dir.exists() or not list(out_dir.iterdir())
    assert run("[tools__contract](https://docs.google.com/document/d/ID/edit)") == 0 and list(out_dir.iterdir())


def test_cli_accepts_a_saved_read_with_a_shell_test(tmp_path: Path) -> None:
    in_json, out_dir = tmp_path / "read.json", tmp_path / "out"
    line = "if [[ -f $MY_FILE ]]; then\n"
    in_json.write_text(json.dumps(_sample_read_doc() | {"text": line}), encoding="utf-8")
    assert run_gdocs_bridge_read_cli(["--input-json", str(in_json), "--output-dir", str(out_dir)]) == 0
    assert (out_dir / "nn-naming-rules.md").read_text(encoding="utf-8") == line


def test_fetch_doc_maps_timeout_to_bridge_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from nn.tools.gdocs_tools.gdocs_bridge.gdocs_bridge_read import fetch_doc_via_nn_gdocs_cli

    def fake_run(*args, **kwargs):
        assert kwargs.get("timeout") == 60.0
        raise subprocess.TimeoutExpired(cmd="nn-gdocs", timeout=60.0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(GdocsBridgeError, match="timed out"):
        fetch_doc_via_nn_gdocs_cli("DOC1", nn_gdocs_bin="/usr/bin/true")


def test_fetch_doc_asks_for_the_addresses_of_links(monkeypatch: pytest.MonkeyPatch) -> None:
    from nn.tools.gdocs_tools.gdocs_bridge.gdocs_bridge_read import fetch_doc_via_nn_gdocs_cli

    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout='{"output_state": "ok", "text": "Hi"}', stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    fetch_doc_via_nn_gdocs_cli("DOC1", nn_gdocs_bin="/usr/bin/true")
    (command,) = commands
    assert "read" in command and "--link_addresses" in command
