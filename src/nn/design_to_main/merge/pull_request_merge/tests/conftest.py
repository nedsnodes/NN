import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import MAIN


@pytest.fixture
def combined_tests(monkeypatch, tmp_path):
    """Every combined test, a group's too, passes at once, under its own home; a test can queue other results. Holds each call."""
    calls = []
    calls_and_results = {"calls": calls, "results": [], "group_calls": [], "group_results": []}

    def run(repo, number, head, base, limit_s):
        calls.append((repo, number, head, base))
        return calls_and_results["results"].pop(0) if calls_and_results["results"] else CombinedTestResult("passed", MAIN)

    def run_group(repo, heads, base, limit_s):
        calls_and_results["group_calls"].append((repo, list(heads.items()), base, limit_s))
        return calls_and_results["group_results"].pop(0) if calls_and_results["group_results"] else CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", run)
    monkeypatch.setattr(node, "run_pull_request_group_combined_test", run_group)
    monkeypatch.setenv("HOME", str(tmp_path))
    return calls_and_results
