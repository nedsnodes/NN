import shutil
from types import SimpleNamespace

import pytest


@pytest.fixture
def combined_tests(monkeypatch, tmp_path):
    """Every combined test, a group's too, passes at once, under its own home; a test can queue other results. Holds each call."""
    from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
    from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
    from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import MAIN

    calls = []
    calls_and_results = {"calls": calls, "results": [], "group_calls": [], "group_results": [], "tokens": []}

    def run(repo, number, head, base, limit_s, token):
        calls_and_results["tokens"].append(token)
        calls.append((repo, number, head, base))
        return calls_and_results["results"].pop(0) if calls_and_results["results"] else CombinedTestResult("passed", MAIN)

    def run_group(repo, heads, base, limit_s, token):
        calls_and_results["tokens"].append(token)
        calls_and_results["group_calls"].append((repo, list(heads.items()), base, limit_s))
        return calls_and_results["group_results"].pop(0) if calls_and_results["group_results"] else CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", run)
    monkeypatch.setattr(node, "run_pull_request_group_combined_test", run_group)
    monkeypatch.setenv("HOME", str(tmp_path))
    return calls_and_results


@pytest.fixture(scope="session")
def origin_template(tmp_path_factory):
    """The repository that origin copies, because building it is slow. No test may change it."""
    from nn.design_to_main.merge.pull_request_merge.tests.pull_request_combined_test_fakes__common import PYTEST, SETTINGS_FILE, git, settings

    folder = tmp_path_factory.mktemp("origin_template")
    git(folder, "init", "--quiet", "-b", "main")
    (folder / "shared.txt").write_text("base\n")
    (folder / SETTINGS_FILE).write_text(settings([["", PYTEST]]))
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "base")
    git(folder, "switch", "--quiet", "-c", "topic")
    (folder / "from_pr.txt").write_text("pr\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "pr")
    head = git(folder, "rev-parse", "HEAD")
    git(folder, "update-ref", "refs/pull/7/head", head)
    git(folder, "switch", "--quiet", "main")
    (folder / "from_main.txt").write_text("main\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "main moves")
    return SimpleNamespace(folder=folder, head=head, main=git(folder, "rev-parse", "main"))


@pytest.fixture
def origin(tmp_path, origin_template):
    """A repo whose main moved on after PR 7's branch was cut from it."""
    folder = shutil.copytree(origin_template.folder, tmp_path / "origin", symlinks=True)
    return SimpleNamespace(folder=folder, head=origin_template.head, main=origin_template.main)
