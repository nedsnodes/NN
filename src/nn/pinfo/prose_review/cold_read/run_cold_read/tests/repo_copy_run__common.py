"""Runs run_cold_read from a copy of the repo, in a process of its own, with fakes for nn-gdocs and the claude program.

A test calls run_on_copy. The process runs main, which imports the tool from the copy.
names and says_not_to_run_again are checks of a warning, for every test of run_cold_read.
"""

import functools
import json
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.tests.live_glossary__common import GLOSSARY_CALL, live_glossary, nn_gdocs_result

MODULE = "nn.pinfo.prose_review.cold_read.run_cold_read.tests.repo_copy_run__common"
TERM_CHECKERS = {"misused-terms-checker": "misused_terms_checker", "paraphrased-terms-checker": "paraphrased_terms_checker"}  # by the kind of the setup
OWN_KINDS = {"general-prompt-reader": "general_prompt_reader"} | TERM_CHECKERS  # the readers that a fake can tell by it
WITH_TERM_CHECKERS = ("--with_reader", "misused_terms_checker", "--with_reader", "paraphrased_terms_checker")
GUIDE_MARK = "zebra-crossing-rule"  # Every made-up guide holds it, so that the fake claude knows the reader that has a guide.


def names(reader, text):
    """Whether the text names this reader, and not only defect_hunt_2 where defect_hunt is meant."""
    return re.search(rf"{reader}(?![\w-])", text) is not None


def says_not_to_run_again(text):
    return re.search(r"(n't|not|no need to)\b[^.]*\bagain", text) is not None


@dataclass
class CopyRun:
    code: int
    result: dict
    calls: list  # One for each start of claude for a reader: reader, model, context and input. The judge of repeats is none, and finds none.
    nn_gdocs_calls: list  # The subcommand of each call to nn-gdocs, or "glossary" for the read of NN_glossary.

    @property
    def started(self):
        return sorted(call["reader"] for call in self.calls)

    @property
    def rows(self):
        return {row["reader"]: row for row in self.result["readers"]}


def run_on_copy(root, home, *argv, read=None, answers=None, snapshot_meanwhile=None, env=None):
    """read is what the fake nn-gdocs gives for the doc. answers has a reader's findings, or None if it fails; the default is no finding.

    In a full read, "second defect_hunt" is the answer of the later of the two defect_hunt calls, if it differs from the first one's.
    snapshot_meanwhile is the text of a snapshot that another read of DOC9 saves while the readers run. env has more variables of the process's environment.
    """
    calls_file = home / "calls.json"
    case = {"argv": argv, "read": read, "answers": answers or {}, "home": str(home), "calls_file": str(calls_file)}
    case["snapshot_meanwhile"] = snapshot_meanwhile
    env = (env or {}) | {"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", MODULE], input=json.dumps(case), check=False, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert done.stdout and "Traceback" not in done.stderr, f"no result: {done.stderr.splitlines()[-1:]}"
    result = json.loads(done.stdout)
    assert result["output_state"] in {0: ["clean"], 1: ["findings_listed"], 2: ["error"]}[done.returncode]
    return CopyRun(done.returncode, result, *json.loads(calls_file.read_text(encoding="utf-8")))


def main():
    from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
    from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
    from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import run_cold_read_cli

    run_cold_read.CODEX_SPARED_UNTIL = None  # so that no test depends on the date
    tool_file = Path(sys.modules[run_cold_read_cli.__module__].__file__).resolve()
    assert tool_file.is_relative_to(Path.cwd().resolve()), "the tool isn't the copy's"
    case = json.load(sys.stdin)
    home, calls, nn_gdocs_calls, lock = Path(case["home"]), [], [], threading.Lock()

    def nn_gdocs(cmd, **kwargs):
        if cmd[3:] == GLOSSARY_CALL:
            nn_gdocs_calls.append("glossary")
            return nn_gdocs_result(cmd, live_glossary())
        nn_gdocs_calls.append(cmd[3])
        read = case["read"]
        check = {"output_state": "never", "doc_id": read["document_id"], "revision_id": read["revision_id"], "text": read["text"]}
        return nn_gdocs_result(cmd, check if "check_cold_read" in cmd else read)

    def claude(cmd, *, kind, model, **kwargs):
        if kind == "finding-repeats":
            return subprocess.CompletedProcess(cmd, 0, claude_output(json.dumps({"output_state": "answered", "groups": []}), total_cost_usd=0.1), "")
        context = ""
        if "--system-prompt-file" in cmd:
            context = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
        given = kwargs["input"]
        by_brief = "sentence_restater" if "[s1]" in given else "writing_guide_checker" if GUIDE_MARK in context + given else "defect_hunt"
        reader = OWN_KINDS.get(kind, by_brief)
        with lock:
            is_second_hunt = reader == "defect_hunt" and any(call["reader"] == reader for call in calls)
            calls.append({"reader": reader, "model": model, "context": context, "input": given})
        if case["snapshot_meanwhile"]:
            (home / "snapshots" / "DOC9.json").write_text(case["snapshot_meanwhile"], encoding="utf-8")
        findings = case["answers"].get(reader, [])
        if is_second_hunt:
            findings = case["answers"].get("second defect_hunt", findings)
        if findings is None:
            return subprocess.CompletedProcess(cmd, 1, "", "it broke\n")
        reply = json.dumps({"output_state": "answered", "findings": findings})
        return subprocess.CompletedProcess(cmd, 0, claude_output(reply, total_cost_usd=0.1), "")

    def job_runner(setup, *args, **kwargs):
        return run_mini_agent_job(setup, *args, runner=functools.partial(claude, kind=setup.kind, model=setup.model), **kwargs)

    code = run_cold_read_cli(
        case["argv"],
        runner=nn_gdocs,
        job_runner=job_runner,
        nn_gdocs_bin=Path("/fake/nn-gdocs"),
        pack_dir=home / "packs",
        cold_read_snapshots_dir=home / "snapshots",
        rounds_log=home / "cold_read_rounds.jsonl",
        home=home,
    )
    Path(case["calls_file"]).write_text(json.dumps([calls, nn_gdocs_calls]), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
