"""The default place of codex's GitHub token. The rest is in code_review/tests/pull_request_second_family_review__common__test.py."""

from __future__ import annotations

import os
import subprocess
import sys

TOKEN = "github_pat_of_nn_codex"


def test_the_token_comes_from_the_users_config_folder_by_default(tmp_path):
    file = tmp_path / ".config" / "nn-codex" / "github-token"
    file.parent.mkdir(parents=True)
    file.write_text(f"{TOKEN}\n")
    program = f"""
from pathlib import Path
from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import run_pull_request_codex_review_cli as run

def build_gh(token):
    Path({str(tmp_path / "seen")!r}).write_text(token)
    raise SystemExit(0)

run(["7"], build_gh=build_gh)
"""
    subprocess.run([sys.executable, "-c", program], check=False, capture_output=True, timeout=60, env={**os.environ, "HOME": str(tmp_path)})
    assert (tmp_path / "seen").read_text() == TOKEN
