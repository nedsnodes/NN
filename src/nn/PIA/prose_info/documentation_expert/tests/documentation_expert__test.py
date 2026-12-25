import dataclasses
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.PIA.prose_info.documentation_expert import documentation_expert_ask, documentation_expert_refresh
from nn.PIA.prose_info.documentation_expert.documentation_expert_shared import (
    CODE_REVIEW_EXPERT_CONFIG,
    DOCUMENTATION_EXPERT_CONFIG,
    DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS,
    SYSTEM_EXPERTS,
    DocumentationExpertError,
    DocumentationExpertPaths,
    build_refresh_prompt,
    fingerprint_expert,
    has_compact_boundary,
    hold_refresh_lock,
    list_corpus_files,
    price_new_model_calls,
    read_documentation_expert_prompt,
    read_state,
    verify_citation,
)

MANIFEST = DOCUMENTATION_EXPERT_CONFIG.corpus_manifest
RUNBOOK = "# NN Tool Writing\n\nOwner: tools_manager\n\n## 3. Output and Exit Codes\n\nNo tool uses a code above 2.\n"
# At 2.5 bytes a token this alone reaches the line, so with any warm context it passes it.
BIG_DOC = "word " * (DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS // 2)
GLOSSARY = "# NN Glossary\n\n## Terms\n\nA \\_\\_hld is a design page.\n"


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=True).stdout


def commit_corpus(repo: Path, files: dict[str, str | None], message: str) -> str:
    """Commit files (None deletes one) and the manifest, which lists every .md file outside src/ except the root's."""
    for path, text in files.items():
        if text is None:
            git(repo, "rm", "-q", path)
            continue
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
        git(repo, "add", path)
    if MANIFEST not in files:
        docs = [path for path in git(repo, "ls-files", "*.md").splitlines() if "/" in path and not path.startswith("src/")]
        (repo / MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        (repo / MANIFEST).write_text(json.dumps({"files": {path: {} for path in docs}}))
        git(repo, "add", MANIFEST)
    git(repo, "commit", "-qm", message)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def paths(tmp_path):
    repo = tmp_path / "NN"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    commit_corpus(
        repo,
        {
            "AGENTS.md": "# Working in NN\n",
            "README.md": "# NN\n",
            "docs/tool-writing__runbook.md": RUNBOOK,
            "docs/glossary.md": GLOSSARY,
            "src/code.py": "x = 1\n",
            "src/unlisted.md": "# unlisted\n",
        },
        "first",
    )
    return DocumentationExpertPaths(home=tmp_path / "home", repo=repo, claude_projects=tmp_path / "projects")


def assistant_line(message_id: str, model: str = "claude-sonnet-5-5", read: int = 0, write: int = 0, output: int = 10) -> str:
    usage = {"input_tokens": 2, "output_tokens": output, "cache_read_input_tokens": read, "cache_creation_input_tokens": write}
    return json.dumps({"type": "assistant", "message": {"id": message_id, "model": model, "usage": usage}})


DEFAULT_ANSWER = {
    "kind": "answered",
    "answer": "Only 0, 1 and 2.",
    "citations": [{"doc": "docs/tool-writing__runbook.md", "section": "3. Output and Exit Codes", "quote": "No tool uses a code above 2."}],
}


COMPACT_BOUNDARY_LINE = json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": {"trigger": "auto"}})


class FakeClaude:
    """Runs git for real and stands in for claude: a warm build or a fork writes a transcript where Claude Code would."""

    def __init__(self, paths, answer=DEFAULT_ANSWER, returncode=0, compact_forks=False, build_tokens=200_000):
        self.paths, self.returncode, self.calls, self.prompts = paths, returncode, [], []
        self.answer = answer
        self.compact_forks, self.compact_builds, self.build_tokens = compact_forks, False, build_tokens
        self.environments: list[dict] = []
        self.count = 0

    def __call__(self, command, **options):
        if command[0] == "git":
            return subprocess.run(command, check=False, **options)
        if command[0] == "tmux":
            if self.tmux_session == "gone":
                raise FileNotFoundError("tmux")
            return subprocess.CompletedProcess(command, 0, f"{self.tmux_session}\n", "")
        assert command[0] == "claude"
        self.calls.append(command)
        self.environments.append(options.get("env") or {})
        self.prompts.append(options.get("input"))
        self.count += 1
        session_id = f"session-{self.count}"
        folder = self.paths.fork_paths().project_dir(Path(options["cwd"]))
        folder.mkdir(parents=True, exist_ok=True)
        lines = []
        if "--resume" in command:
            source = folder / f"{command[command.index('--resume') + 1]}.jsonl"
            lines = source.read_text().splitlines()
            if self.compact_forks:
                lines.append(COMPACT_BOUNDARY_LINE)
            lines.append(json.dumps({"type": "assistant", "message": {"id": f"synthetic-{self.count}", "model": "<synthetic>", "usage": {}}}))
            lines.append(assistant_line(f"msg-{self.count}", read=200_000, output=100))
        else:
            lines.append(assistant_line(f"msg-{self.count}", write=self.build_tokens, output=5))
            if self.compact_builds:
                lines.append(COMPACT_BOUNDARY_LINE)
        (folder / f"{session_id}.jsonl").write_text("\n".join(lines) + "\n")
        result = {"session_id": session_id, "is_error": False, "result": "", "structured_output": self.answer, "duration_ms": 1234}
        return subprocess.CompletedProcess(command, self.returncode, json.dumps(result), "claude said no" if self.returncode else "")


def refresh(paths, run, *arguments):
    return documentation_expert_refresh.main(["--no-fetch", *arguments], paths=paths, run=run, environment={})


def ask(paths, run, *arguments, spawned=None, asker=None):
    spawned = spawned if spawned is not None else []
    run.tmux_session = asker
    agents_config = paths.home.parent / "nn-agents.json"
    agents_config.write_text(json.dumps({"agents": {"tools_manager": {}, "prose_info_manager": {}}}))
    return documentation_expert_ask.main(
        list(arguments),
        paths=paths,
        run=run,
        environment={"TMUX_PANE": "%1"} if asker else {},
        spawn=lambda command, log: spawned.append(command),
        now=lambda: datetime(2026, 12, 8, tzinfo=UTC),
        agents_config=agents_config,
    )


def last_json(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


# --- shared ---


def test_list_corpus_files_reads_the_manifest_at_the_commit(paths):
    commit = commit_corpus(paths.repo, {"docs/sub/nested.md": "# nested\n"}, "nested")
    names = ["AGENTS.md", "README.md", "docs/glossary.md", "docs/sub/nested.md", "docs/tool-writing__runbook.md"]
    assert list_corpus_files(paths, DOCUMENTATION_EXPERT_CONFIG, commit, subprocess.run) == names


@pytest.mark.parametrize("manifest", ["{not json", "[]", "{}", '{"files": null}'])
def test_refresh_reports_a_broken_manifest(paths, capsys, manifest):
    commit_corpus(paths.repo, {MANIFEST: manifest}, "broken")
    assert refresh(paths, FakeClaude(paths)) == 2
    assert "isn't a docs export manifest" in last_json(capsys)["reasons"][0]


def test_verify_citation(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/glossary.md").write_text(GLOSSARY)
    assert verify_citation({"doc": "docs/glossary.md", "section": "anything", "quote": "A __hld is a design page."}, tmp_path) == []
    assert verify_citation({"doc": "./docs/glossary.md", "section": "Terms"}, tmp_path) == []
    assert "does not contain the quote" in verify_citation({"doc": "docs/glossary.md", "section": "Terms", "quote": "invented"}, tmp_path)[0]
    assert "no heading matching" in verify_citation({"doc": "docs/glossary.md", "section": "Nowhere"}, tmp_path)[0]
    assert "not in the corpus" in verify_citation({"doc": "docs/missing.md", "section": "x"}, tmp_path)[0]
    assert "not in the corpus" in verify_citation({"doc": "../secret.md", "section": "x"}, tmp_path)[0]


def test_price_new_model_calls_counts_only_the_forks_own_calls(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(assistant_line("a", write=1_000_000) + "\n")
    fork = tmp_path / "fork.jsonl"
    fork.write_text(source.read_text() + assistant_line("b", read=1_000_000, output=0) + "\n" + "not json\n")
    assert price_new_model_calls(fork, source) == pytest.approx(0.1 + 2 / 1e6 * 2, abs=1e-4)
    assert price_new_model_calls(fork, None) == pytest.approx(4.1, abs=1e-3)
    assert price_new_model_calls(tmp_path / "missing.jsonl", None) is None
    fork.write_text(assistant_line("c", model="claude-unknown") + "\n")
    assert price_new_model_calls(fork, None) is None


def test_fingerprint_changes_with_the_model():
    assert fingerprint_expert(DOCUMENTATION_EXPERT_CONFIG, "claude-sonnet-5-5") != fingerprint_expert(DOCUMENTATION_EXPERT_CONFIG, "claude-opus-5-5")


def test_read_state_rejects_a_corrupt_file(paths):
    paths.home.mkdir(parents=True)
    paths.state_file.write_text("{not json")
    with pytest.raises(DocumentationExpertError, match="--rebuild"):
        read_state(paths)
    paths.state_file.write_text("{}")
    with pytest.raises(DocumentationExpertError, match="lacks"):
        read_state(paths)


def test_shared_module_refuses_to_run_directly():
    done = subprocess.run(
        ["python", "-m", "nn.PIA.prose_info.documentation_expert.documentation_expert_shared"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2 and "documentation_expert_ask" in done.stderr


# --- refresh ---


def test_refresh_builds_the_first_warm_session(paths, capsys):
    run = FakeClaude(paths)
    assert refresh(paths, run) == 0
    output = last_json(capsys)
    assert (output["output_state"], output["action"]) == ("refreshed", "rebuild")
    state = read_state(paths)
    assert state["warm_session_id"] == "session-1" and state["corpus_files"] == 4 and state["context_tokens"] == 200_002
    assert sorted(str(p.relative_to(paths.corpus)) for p in paths.corpus.rglob("*.md")) == [
        "AGENTS.md",
        "README.md",
        "docs/glossary.md",
        "docs/tool-writing__runbook.md",
    ]
    prompt = run.prompts[0]
    assert "===== FILE: docs/tool-writing__runbook.md =====" in prompt and "docs_export_manifest" not in prompt and "unlisted" not in prompt
    assert run.calls[0][run.calls[0].index("--tools") + 1] == "" and "--json-schema" in run.calls[0]
    assert output["cost_usd"] == pytest.approx(0.8001, abs=1e-3)


def test_refresh_is_current_when_nothing_changed(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    capsys.readouterr()
    assert refresh(paths, run) == 0
    assert last_json(capsys)["output_state"] == "current" and len(run.calls) == 1


def test_refresh_feeds_changed_and_deleted_files_to_a_fork(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    new_runbook = RUNBOOK.replace("above 2", "above 2, ever")
    target = commit_corpus(paths.repo, {"docs/tool-writing__runbook.md": new_runbook, "docs/glossary.md": None}, "second")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    output = last_json(capsys)
    assert output["action"] == "diff" and output["changed_files"] == ["D docs/glossary.md", "M docs/tool-writing__runbook.md"]
    command, prompt = run.calls[-1], run.prompts[-1]
    assert command[command.index("--resume") + 1] == "session-1" and "--fork-session" in command
    assert "above 2, ever" in prompt and "never cite them again: docs/glossary.md" in prompt
    state = read_state(paths)
    assert state["warm_session_id"] == "session-2" and state["corpus_commit"] == target
    assert not (paths.corpus / "docs/glossary.md").exists() and "ever" in (paths.corpus / "docs/tool-writing__runbook.md").read_text()
    assert output["cost_usd"] == pytest.approx(0.021, abs=1e-3)


def test_refresh_only_moves_the_commit_when_just_the_manifest_changed(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    first = read_state(paths)["corpus_commit"]
    commit_corpus(paths.repo, {"src/code.py": "x = 2\n"}, "outside the corpus")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    assert last_json(capsys)["output_state"] == "current" and read_state(paths)["corpus_commit"] == first
    listed = json.loads((paths.repo / MANIFEST).read_text())
    target = commit_corpus(paths.repo, {MANIFEST: json.dumps({**listed, "version": 2})}, "only the manifest")
    assert refresh(paths, run) == 0
    assert last_json(capsys)["changed_files"] == [] and read_state(paths)["corpus_commit"] == target and len(run.calls) == 1


def test_refresh_follows_a_moved_doc(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    commit_corpus(paths.repo, {"docs/glossary.md": None, "system/docs/NN_glossary.md": GLOSSARY}, "move")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    assert last_json(capsys)["changed_files"] == ["D docs/glossary.md", "A system/docs/NN_glossary.md"]
    assert not (paths.corpus / "docs/glossary.md").exists() and (paths.corpus / "system/docs/NN_glossary.md").read_text() == GLOSSARY


def test_refresh_rebuilds_when_the_model_changes(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    capsys.readouterr()
    assert refresh(paths, run, "--model", "claude-sonnet-5-5") == 0
    assert last_json(capsys)["action"] == "rebuild" and read_state(paths)["model"] == "claude-sonnet-5-5"


def test_refresh_rebuilds_when_the_changed_files_would_pass_the_context_line(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    target = commit_corpus(paths.repo, {"docs/big.md": BIG_DOC}, "big")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    output = last_json(capsys)
    assert output["action"] == "rebuild" and f"past {DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS}" in output["why"]
    assert len(run.calls) == 2 and "--resume" not in run.calls[-1]
    state = read_state(paths)
    assert state["warm_session_id"] == "session-2" and state["corpus_commit"] == target and (paths.corpus / "docs/big.md").exists()


def test_refresh_rebuilds_when_claude_code_compacts_the_diff_fork(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    run.compact_forks = True
    target = commit_corpus(paths.repo, {"docs/tool-writing__runbook.md": RUNBOOK + "\nMore.\n"}, "second")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    output = last_json(capsys)
    assert output["action"] == "rebuild" and "compacted the diff refresh's fork" in output["why"]
    assert "--resume" in run.calls[1] and "--resume" not in run.calls[2]
    state = read_state(paths)
    assert state["warm_session_id"] == "session-3" and state["corpus_commit"] == target


def test_refresh_rebuilds_a_compacted_warm_session_even_when_current(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    with paths.transcript("session-1").open("a") as transcript:
        transcript.write(COMPACT_BOUNDARY_LINE + "\n")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    output = last_json(capsys)
    assert output["action"] == "rebuild" and "compacted the warm session" in output["why"]
    assert read_state(paths)["warm_session_id"] == "session-2"


def test_refresh_dry_run_reports_a_size_triggered_rebuild(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    commit_corpus(paths.repo, {"docs/big.md": BIG_DOC}, "big")
    capsys.readouterr()
    assert refresh(paths, run, "--dry-run") == 0
    output = last_json(capsys)
    assert output["action"] == "rebuild" and output["planned_actions"][0].startswith("rebuild") and len(run.calls) == 1


def test_a_fresh_build_over_the_line_warns_and_is_not_rebuilt_again(paths, capsys):
    run = FakeClaude(paths, build_tokens=DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS + 20_000)
    assert refresh(paths, run) == 0
    assert f"past the {DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS}-token rebuild line" in last_json(capsys)["warnings"][0]
    assert refresh(paths, run) == 0
    assert last_json(capsys)["output_state"] == "current" and len(run.calls) == 1


def test_a_compacted_fresh_build_fails_loudly_without_rebuilding_in_a_loop(paths, capsys):
    run = FakeClaude(paths)
    run.compact_builds = True
    assert refresh(paths, run) == 2
    assert "passes its auto-compact window" in last_json(capsys)["reasons"][0] and read_state(paths)["compacted_at_build"]
    assert refresh(paths, run) == 2
    assert "passes its auto-compact window" in last_json(capsys)["reasons"][0] and len(run.calls) == 1
    assert ask(paths, run, "Which exit codes?") == 2
    reason = last_json(capsys)["reasons"][0]
    assert "passes its auto-compact window" in reason and "search the docs yourself" in reason.lower() and len(run.calls) == 1


def test_a_compacted_fresh_build_recovers_when_the_corpus_changes(paths, capsys):
    run = FakeClaude(paths)
    run.compact_builds = True
    refresh(paths, run)
    run.compact_builds = False
    target = commit_corpus(paths.repo, {"docs/glossary.md": None}, "shrink the corpus")
    capsys.readouterr()
    assert refresh(paths, run) == 0
    assert last_json(capsys)["action"] == "rebuild"
    state = read_state(paths)
    assert not state["compacted_at_build"] and state["corpus_commit"] == target


def test_ask_refuses_a_compacted_warm_session(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    with paths.transcript("session-1").open("a") as transcript:
        transcript.write(COMPACT_BOUNDARY_LINE + "\n")
    capsys.readouterr()
    assert ask(paths, run, "Which exit codes?") == 2
    assert "compacted the warm session" in last_json(capsys)["reasons"][0] and len(run.calls) == 1


def test_ask_refuses_an_answer_from_a_compacted_fork(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    run.compact_forks = True
    capsys.readouterr()
    assert ask(paths, run, "Which exit codes?") == 2
    output = last_json(capsys)
    assert "compacted this ask's fork" in output["reasons"][0] and "answer" not in output
    assert not list(paths.fork_paths().project_dir(paths.home).glob("session-2.jsonl"))


def test_every_expert_session_runs_with_auto_compaction_off(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    ask(paths, run, "Which exit codes?")
    assert len(run.environments) == 2 and all(environment.get("DISABLE_AUTO_COMPACT") == "1" for environment in run.environments)


def test_has_compact_boundary_skips_a_torn_line(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"subtype": "compact_boundary"\n' + assistant_line("m") + "\n")
    assert not has_compact_boundary(transcript)
    transcript.write_text(transcript.read_text() + COMPACT_BOUNDARY_LINE + "\n")
    assert has_compact_boundary(transcript)


def test_refresh_dry_run_writes_nothing(paths, capsys):
    run = FakeClaude(paths)
    assert refresh(paths, run, "--dry-run") == 0
    output = last_json(capsys)
    assert output["dry_run"] and output["changed"] and output["planned_actions"] and not run.calls and not paths.state_file.exists()


def test_refresh_reports_busy_when_another_holds_the_lock(paths, capsys):
    with hold_refresh_lock(paths) as held:
        assert held
        assert refresh(paths, FakeClaude(paths)) == 1
    assert last_json(capsys)["output_state"] == "busy"


def test_refresh_reports_a_failed_build(paths, capsys):
    assert refresh(paths, FakeClaude(paths, returncode=1)) == 2
    output = last_json(capsys)
    assert output["output_state"] == "error" and "claude said no" in output["reasons"][0] and not paths.state_file.exists()


def test_refresh_keeps_the_old_session_when_the_diff_fork_breaks_the_schema(paths, capsys):
    refresh(paths, FakeClaude(paths))
    commit_corpus(paths.repo, {"README.md": "# NN 2\n"}, "second")
    capsys.readouterr()
    assert refresh(paths, FakeClaude(paths, answer={})) == 2
    output = last_json(capsys)
    assert "--rebuild" in output["reasons"][0] and read_state(paths)["warm_session_id"] == "session-1"


def test_refresh_reports_a_failed_fetch(paths, capsys):
    assert documentation_expert_refresh.main([], paths=paths, run=FakeClaude(paths), environment={}) == 2
    assert "fetch" in last_json(capsys)["reasons"][0]


def test_refresh_deletes_transcripts_older_than_an_hour(paths):
    folder = paths.fork_paths().project_dir(paths.home)
    folder.mkdir(parents=True)
    for name in ("old", "warm", "new"):
        (folder / f"{name}.jsonl").write_text("")
    import os

    os.utime(folder / "old.jsonl", (0, 0))
    os.utime(folder / "warm.jsonl", (0, 0))
    assert documentation_expert_refresh.delete_old_transcripts(paths, "warm", now=10_000_000_000) == 2
    assert sorted(p.stem for p in folder.glob("*.jsonl")) == ["warm"]


# --- ask ---


def test_ask_answers_with_verified_citations_and_cleans_up(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    capsys.readouterr()
    assert ask(paths, run, "Which exit codes may a tool use?") == 0
    output = last_json(capsys)
    assert output["output_state"] == "answered" and output["citations"][0]["verified"] and output["stale_files"] == []
    assert output["cost_usd"] == pytest.approx(0.021, abs=1e-3) and output["warnings"] == []
    assert not paths.transcript("session-2").exists()
    assert json.loads(paths.asks_log.read_text())["output_state"] == "answered"
    command = run.calls[-1]
    assert run.prompts[-1] == "Which exit codes may a tool use?" and command[command.index("--resume") + 1] == "session-1"


def test_ask_flags_an_unverified_citation(paths, capsys):
    answer = {"kind": "answered", "answer": "Yes.", "citations": [{"doc": "docs/glossary.md", "section": "Terms", "quote": "made up"}]}
    run = FakeClaude(paths)
    refresh(paths, run)
    run.answer = answer
    capsys.readouterr()
    assert ask(paths, run, "q") == 0
    output = last_json(capsys)
    assert output["citations"][0]["verified"] is False and "unverified citation" in output["warnings"][0]


NOT_IN_DOCS = {"kind": "not-in-docs", "answer": "The docs don't say.", "citations": []}


@pytest.fixture
def unsure(paths, capsys):
    """An expert whose docs don't answer the question."""
    run = FakeClaude(paths)
    refresh(paths, run)
    run.answer = NOT_IN_DOCS
    capsys.readouterr()
    return run


def test_question_not_in_docs_goes_to_the_manager_who_is_told_whom_to_answer(paths, unsure, capsys):
    spawned = []
    assert ask(paths, unsure, "Where do logs go?", spawned=spawned, asker="tools_manager") == 1
    output = last_json(capsys)
    assert output["output_state"] == "not_in_docs" and output["passed_on"] is True and "will message you" in output["reasons"][1]
    [command] = spawned
    assert command[-3:-1] == ["--to", "prose_info_manager"]
    assert "Question from tools_manager: Where do logs go?" in command[-1] and "Send tools_manager the answer" in command[-1]
    assert "The docs don't say." in command[-1]


@pytest.mark.parametrize("asker", [None, "fleet-anchor", "gone"])
def test_asker_that_is_no_named_agent_is_told_that_no_message_comes(paths, unsure, capsys, asker):
    spawned = []
    assert ask(paths, unsure, "q", spawned=spawned, asker=asker) == 1
    assert "You will get no message" in last_json(capsys)["reasons"][1] and "Nobody waits for the answer" in spawned[0][-1]


def test_managers_own_question_and_a_test_question_are_not_passed_on(paths, unsure, capsys):
    spawned = []
    ask(paths, unsure, "q", spawned=spawned, asker="prose_info_manager")
    assert "Settle it" in last_json(capsys)["reasons"][1]
    ask(paths, unsure, "--no-pass-on", "q", spawned=spawned)
    assert len(last_json(capsys)["reasons"]) == 1 and spawned == []


def test_answered_question_is_not_passed_on(paths, unsure, capsys):
    unsure.answer, spawned = DEFAULT_ANSWER, []
    assert ask(paths, unsure, "q", spawned=spawned, asker="tools_manager") == 0 and spawned == []
    assert last_json(capsys)["passed_on"] is False


@pytest.mark.parametrize("error", [OSError("no more processes"), ValueError("embedded null byte")])
def test_failed_pass_on_keeps_what_the_expert_found(paths, unsure, capsys, error):
    class Broken(list):
        def append(self, _):
            raise error

    assert ask(paths, unsure, "q", spawned=Broken()) == 1
    output = last_json(capsys)
    assert output["output_state"] == "not_in_docs" and output["passed_on"] is False and "Couldn't pass it on" in output["reasons"][1]


def test_ask_records_a_docs_conflict_once(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    run.answer = {
        "kind": "docs-conflict",
        "answer": "Two rules.",
        "conflict": "A says x; B says y.",
        "citations": [{"doc": "docs/glossary.md", "section": "Terms"}, {"doc": "README.md", "section": "NN"}],
    }
    capsys.readouterr()
    spawned = []
    assert ask(paths, run, "q1", spawned=spawned) == 1
    assert last_json(capsys)["passed_on"] and "The conflict: A says x; B says y." in spawned[0][-1]
    assert ask(paths, run, "q2", spawned=spawned) == 1
    assert len(paths.conflicts_file.read_text().splitlines()) == 1


def test_ask_with_no_structured_answer_is_an_error(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    run.answer = None
    capsys.readouterr()
    assert ask(paths, run, "q") == 2
    output = last_json(capsys)
    assert "no structured answer" in output["reasons"][0] and "grep -ril" in output["reasons"][0]
    run.answer = {"kind": "maybe", "answer": "x", "citations": []}
    assert ask(paths, run, "q") == 2
    assert "not one of" in last_json(capsys)["reasons"][0]


def test_ask_reports_a_failed_fork(paths, capsys):
    refresh(paths, FakeClaude(paths))
    capsys.readouterr()
    assert ask(paths, FakeClaude(paths, returncode=1), "q") == 2
    assert "fork failed" in last_json(capsys)["reasons"][0]


def test_ask_builds_the_warm_session_first_when_there_is_none(paths, capsys):
    run = FakeClaude(paths)
    run.answer = {"kind": "answered", "answer": "ready", "citations": []}
    assert documentation_expert_ask.main(["q"], paths=paths, run=_no_fetch(run), environment={}, spawn=lambda c, l: None) == 0
    output = last_json(capsys)
    assert "built a new warm session first" in output["warnings"][0] and len(run.calls) == 2


def _no_fetch(run):
    def wrapped(command, **options):
        if command[:1] == ["git"] and "fetch" in command:
            return subprocess.CompletedProcess(command, 0, "", "")
        return run(command, **options)

    return wrapped


def test_ask_refuses_while_a_first_build_holds_the_lock(paths, capsys):
    with hold_refresh_lock(paths):
        assert ask(paths, FakeClaude(paths), "q") == 2
    assert "ask again in a minute" in last_json(capsys)["reasons"][0]


def test_ask_lists_stale_files_and_starts_a_refresh(paths, capsys):
    run = FakeClaude(paths)
    refresh(paths, run)
    commit_corpus(paths.repo, {"docs/glossary.md": GLOSSARY + "More.\n"}, "second")
    capsys.readouterr()
    spawned = []
    assert ask(paths, run, "q", spawned=spawned) == 0
    output = last_json(capsys)
    assert output["stale_files"] == ["docs/glossary.md"] and output["refresh_started"] and "documentation_expert_refresh" in " ".join(spawned[0])
    spawned.clear()
    assert ask(paths, run, "--no-refresh", "q", spawned=spawned) == 0
    assert spawned == []


def test_ask_rejects_a_blank_question(paths, capsys):
    assert ask(paths, FakeClaude(paths), "  ") == 2
    assert "blank" in last_json(capsys)["reasons"][0]


def test_ask_catches_an_unexpected_error(paths, capsys):
    def explode(command, **options):
        raise RuntimeError("kaboom")

    assert ask(paths, explode, "q") == 2
    output = last_json(capsys)
    assert output["output_state"] == "error" and "kaboom" in output["reasons"][-1]


def test_ask_help_exits_0(capsys):
    with pytest.raises(SystemExit) as stopped:
        documentation_expert_ask.main(["--help"])
    assert stopped.value.code == 0 and "Exit 0 if NN's docs answer" in capsys.readouterr().out


class TimingOutClaude(FakeClaude):
    """A FakeClaude whose forks run past their timeout."""

    def __call__(self, command, **options):
        if command[0] == "claude" and "--resume" in command:
            raise subprocess.TimeoutExpired(command, options.get("timeout"))
        return super().__call__(command, **options)


def test_ask_reports_a_fork_timeout_without_calling_it_unexpected(paths, capsys):
    refresh(paths, FakeClaude(paths))
    capsys.readouterr()
    assert ask(paths, TimingOutClaude(paths), "--timeout", "5", "q") == 2
    reason = last_json(capsys)["reasons"][-1]
    assert "no answer within 5s" in reason and "grep -ril" in reason and "unexpected" not in reason


def test_refresh_reports_a_diff_fork_timeout_and_keeps_the_old_session(paths, capsys):
    refresh(paths, FakeClaude(paths))
    commit_corpus(paths.repo, {"README.md": "# NN 2\n"}, "second")
    capsys.readouterr()
    assert refresh(paths, TimingOutClaude(paths)) == 2
    assert "diff refresh failed" in last_json(capsys)["reasons"][0] and read_state(paths)["warm_session_id"] == "session-1"


def test_a_failed_rebuild_leaves_the_old_snapshot(paths, capsys):
    refresh(paths, FakeClaude(paths))
    commit_corpus(paths.repo, {"README.md": "# NN 2\n"}, "second")
    capsys.readouterr()
    assert refresh(paths, FakeClaude(paths, returncode=1), "--rebuild") == 2
    assert (paths.corpus / "README.md").read_text() == "# NN\n" and read_state(paths)["warm_session_id"] == "session-1"


def test_a_broken_prompt_file_is_an_expert_error_naming_it(tmp_path):
    config = dataclasses.replace(DOCUMENTATION_EXPERT_CONFIG, system_prompt_file=tmp_path / "missing__prompt.md")
    with pytest.raises(DocumentationExpertError, match="missing__prompt.md"):
        fingerprint_expert(config, "sonnet")


def test_refresh_prompt_names_deleted_files_only_when_there_are_some():
    assert " These files were deleted, so never cite them again: a.md, b.md. Reply" in build_refresh_prompt("0123456789abcdef", {}, ["a.md", "b.md"])
    assert "cite it. Reply" in build_refresh_prompt("0123456789abcdef", {}, [])


REPO_ROOT = next(folder for folder in Path(__file__).parents if (folder / "pyproject.toml").is_file())


@pytest.mark.parametrize("config", SYSTEM_EXPERTS.values(), ids=lambda config: config.key)
def test_search_yourself_names_only_paths_in_the_repo(config):
    paths = [word.strip("()").removeprefix("~/NN/") for word in config.search_yourself.split() if word.startswith("~/NN/")]
    assert paths and all(any(REPO_ROOT.glob(path)) for path in paths)


# --- the code_review expert ---


def test_code_review_experts_reading_list_exists_and_leaves_out_tests():
    listed = [*CODE_REVIEW_EXPERT_CONFIG.corpus_files, *CODE_REVIEW_EXPERT_CONFIG.corpus_folders]
    assert all((REPO_ROOT / path).exists() for path in listed)
    assert "Status: #raw" in read_documentation_expert_prompt(CODE_REVIEW_EXPERT_CONFIG.system_prompt_file)


CODE_FILE = "src/nn/design_to_main/merge/pull_request_merge.py"
CODE_REVIEW_FILES = {
    **{path: f"# {path}\n" for path in CODE_REVIEW_EXPERT_CONFIG.corpus_files},
    CODE_FILE: 'GATE_FILE_PREFIXES = (\n    ".github/",\n)\n',
    "src/nn/design_to_main/merge/__init__.py": "",
    "src/nn/design_to_main/merge/tests/pull_request_merge__test.py": "assert True\n",
    "src/nn/design_to_main/code_review/old.py": "x = 1\n",
}


def test_code_review_expert_reads_its_folders_and_follows_their_changes(paths, capsys):
    commit_corpus(paths.repo, CODE_REVIEW_FILES, "code")
    run = FakeClaude(paths)
    assert refresh(paths, run, "--expert", "code_review") == 0
    read = sorted([*CODE_REVIEW_EXPERT_CONFIG.corpus_files, CODE_FILE, "src/nn/design_to_main/code_review/old.py"])
    assert sorted(str(path.relative_to(paths.corpus)) for path in paths.corpus.rglob("*") if path.is_file()) == read
    assert run.prompts[0].startswith("Below is NN's code and docs on reviewing and merging pull requests") and "GATE_FILE_PREFIXES" in run.prompts[0]
    capsys.readouterr()
    new_file = "src/nn/design_to_main/code_review/new.py"
    commit_corpus(paths.repo, {"src/nn/design_to_main/code_review/old.py": None, new_file: "y = 2\n"}, "replace a file")
    assert refresh(paths, run, "--expert", "code_review") == 0
    assert last_json(capsys)["changed_files"] == [f"A {new_file}", "D src/nn/design_to_main/code_review/old.py"]
    commit_corpus(paths.repo, {"src/nn/design_to_main/code_review/new.py": None}, "delete a file")
    assert refresh(paths, run, "--expert", "code_review") == 0
    assert last_json(capsys)["changed_files"] == [f"D {new_file}"]


def test_code_review_expert_is_rebuilt_when_its_reading_list_changes():
    shorter = dataclasses.replace(CODE_REVIEW_EXPERT_CONFIG, corpus_folders=CODE_REVIEW_EXPERT_CONFIG.corpus_folders[:1])
    assert fingerprint_expert(shorter, "m") != fingerprint_expert(CODE_REVIEW_EXPERT_CONFIG, "m")


def test_code_review_expert_passes_on_to_its_own_manager_and_refreshes_itself(paths, capsys):
    commit_corpus(paths.repo, CODE_REVIEW_FILES, "code")
    run = FakeClaude(paths, answer={"kind": "not-in-docs", "answer": "Nothing on that.", "citations": []})
    assert refresh(paths, run, "--expert", "code_review") == 0
    commit_corpus(paths.repo, {CODE_FILE: "GATE_FILE_PREFIXES = ()\n"}, "edit")
    capsys.readouterr()
    spawned = []
    assert ask(paths, run, "--expert", "code_review", "Why?", spawned=spawned, asker="tools_manager") == 1
    result = last_json(capsys)
    assert "code_review_manager" in result["reasons"][-1] and result["stale_files"] == [CODE_FILE]
    passed_on, refreshed = spawned
    assert "code_review_manager" in passed_on and passed_on[-1].startswith(
        "code_review_expert couldn't settle this question: the code_review code and docs don't"
    )
    assert refreshed[refreshed.index("--expert") + 1] == "code_review"


def test_a_citation_of_code_needs_a_quote(tmp_path):
    (tmp_path / "a.py").write_text("# Limits\nMAX_ROUNDS = 3\n")
    assert verify_citation({"doc": "a.py", "section": "MAX_ROUNDS", "quote": "MAX_ROUNDS = 3"}, tmp_path) == []
    assert "no quote" in verify_citation({"doc": "a.py", "section": "Limits"}, tmp_path)[0]


def test_each_expert_has_its_own_home_and_the_documentation_experts_is_unchanged():
    homes = {key: config.home for key, config in SYSTEM_EXPERTS.items()}
    assert homes["documentation"] == DocumentationExpertPaths().home == Path.home() / ".local/state/nn-agents/documentation-expert"
    assert homes["code_review"] == Path.home() / ".local/state/nn-agents/code_review_expert"
