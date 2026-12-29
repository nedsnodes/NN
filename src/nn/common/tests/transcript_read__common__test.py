"""How transcripts are labelled and tokens are hidden, where the tests of the commands that read transcripts don't show it."""

from pathlib import Path

import pytest

from nn.common.transcript_read__common import label_transcript, redact


@pytest.mark.parametrize(
    "token",
    [
        "ghs_123_" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20,  # a GitHub App's token, with dots
        "ghp_" + "a" * 20,  # a part of a token, too short for the pre-push hook
        "ya29.a0" + "b" * 10 + "." + "c" * 20,
        "1//0" + "d" * 40,
        "AQ." + "e" * 50,
        "GOCSPX-" + "f" * 28,
        "sk-ant-oat01-" + "g" * 40,
        "sk-" + "h" * 24 + "_" + "i" * 20,
    ],
)
def test_redact_hides_the_whole_of_each_token_shape(token):
    assert redact(f"run --token={token} now") == "run --token=[REDACTED] now"


@pytest.mark.parametrize(
    ("kind", "line_break"),
    [("PRIVATE KEY", "\n"), ("RSA PRIVATE KEY", "\\n"), ("OPENSSH PRIVATE KEY", "\n"), ("ED25519 PRIVATE KEY", "\n"), ("PGP PRIVATE KEY BLOCK", "\n")],
    ids=["plain", "RSA in a JSON string", "OPENSSH", "digits in its name", "PGP"],
)
def test_redact_hides_a_whole_private_key(kind: str, line_break: str) -> None:
    lines = [f"-----BEGIN {kind}-----", "MIIabc+/", "defg==", f"-----END {kind}-----"]
    assert redact(f"before {line_break.join(lines)} after") == "before [REDACTED] after"
    cut_off = redact(f"before {line_break.join(lines[:3])}")
    assert cut_off.startswith("before [REDACTED]") and "abc" not in cut_off and "defg" not in cut_off


def test_redact_leaves_ordinary_words():
    text = "task-abcdefghijklmnopqrstuvwxyz é " + "0" * 40
    assert redact(text) == text


@pytest.mark.parametrize(
    ("folder", "agent"),
    [("code-review-manager-2", "code_review_manager_2"), ("tools-tester", "tools_tester"), ("nn-leader-docs-expert", "nn-leader-docs-expert")],
)
def test_a_transcript_is_labelled_with_its_agents_name(tmp_path: Path, folder: str, agent: str) -> None:
    assert label_transcript("ned-box", tmp_path, tmp_path / f"-home-u-NN-worktrees-{folder}" / "s.jsonl") == f"ned-box:{agent}"
