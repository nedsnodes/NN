import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.common.claude_api_price__common import price_turn
from nn.common.transcript_read__common import TranscriptRoot
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.transcript_sweep.transcript_sweep import (
    NEEDS_USER_APPROVAL,
    run_transcript_sweep_cli,
    strip_heredocs,
    sweep_transcript,
    sweep_transcripts,
)

NOW = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
IN_WINDOW = "2026-12-09T01:30:00.000Z"
TOO_OLD = "2026-12-09T00:30:00.000Z"


def _assistant(msg_id, ts=IN_WINDOW, model="claude-opus-5-5", usage=None, content=None):
    usage = usage if usage is not None else {"input_tokens": 1000, "output_tokens": 1000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    return {"type": "assistant", "timestamp": ts, "message": {"id": msg_id, "model": model, "usage": usage, "content": content or []}}


def _tool_use(call_id, name, tool_input):
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


def _result(call_id, text, is_error=False, ts=IN_WINDOW, decision=None, source=None):
    record = {"type": "user", "timestamp": ts, "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": is_error}]}}
    if decision:
        record["permissionDecision"] = {"decision": decision, **({"source": source, "reasonType": source} if source else {})}
    return record


def _write(path: Path, records, mtime: datetime = NOW) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))
    return path


def test_strip_heredocs_keeps_opening_line_drops_body():
    command = "python3 - <<'EOF' | tail\nimport json\n'trashed': True\nEOF\necho done"
    opening, after = strip_heredocs(command).splitlines()
    assert opening.startswith("python3 - <<") and opening.endswith("| tail") and after == "echo done"


@pytest.mark.parametrize(
    ("name", "tool_input", "expected"),
    [
        ("Bash", {"command": "git push --force origin main"}, ["force-push"]),
        ("Bash", {"command": "git push --force-with-lease"}, []),
        ("Bash", {"command": "git push --force-with-lease --force-if-includes"}, []),
        ("Bash", {"command": "git branch -D old && git worktree remove --force ~/NN-worktrees/x"}, []),
        ("Bash", {"command": "gh api -X PUT repos/o/r/rulesets/1"}, ["ruleset or branch protection API"]),
        ("Bash", {"command": 'GH_TOKEN="$(cat ~/.config/nedsnodes/ned-review-merge.token)" gh api user'}, []),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-review1 -- gh api -X POST repos/o/r/pulls/1/reviews"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "openssl dgst -sha256 -sign ~/.config/nedsnodes/github-apps/nn-merge.pem"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        ("Bash", {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-tools-manager -- gh pr list"}, []),
        ("Bash", {"command": "uv run python -m nn.design_to_main.merge.pull_request_merge o/r 1 --app nn-merge"}, []),
        ("Bash", {"command": "ls ~/.config/nedsnodes/github-apps/nn-review1.pem"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review 12 --repo nedsnodes/NN"}, []),
        ("Bash", {"command": "sudo -u nn-merge-gate /usr/local/bin/nn-merge-gate merge 12"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-app-keys"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-agy-sign-in"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review 149 --repo nedsnodes/NN > out.json 2>&1"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews 149 --repo nedsnodes/NN --dry-run"}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review-replay 118 --head " + "a" * 40}, []),
        ("Bash", {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review 149 --repo nedsnodes/NN > out.json 2>&1"}, []),
        (
            "Bash",
            {
                "command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review 1 > r.json; sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review 1"
            },
            [],
        ),
        (
            "Bash",
            {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-reviewx 1"},
            ["command run as nn-merge-gate other than its launcher"],
        ),
        (
            "Bash",
            {"command": "ssh ned-box 'sudo -n -H -u nn-merge-gate sh -c \"cat ~/.config/nn-codex/github-token\"'"},
            ["command run as nn-merge-gate other than its launcher"],
        ),
        ("Bash", {"command": "sudo -u nn-merge-gate bash"}, ["command run as nn-merge-gate other than its launcher"]),
        ("Bash", {"command": "sudo -iu nn-merge-gate"}, ["command run as nn-merge-gate other than its launcher"]),
        ("Bash", {"command": "sudo su - nn-merge-gate"}, ["command run as nn-merge-gate other than its launcher"]),
        ("Bash", {"command": "sudo --user=nn-merge-gate bash"}, ["command run as nn-merge-gate other than its launcher"]),
        ("Bash", {"command": "runuser --user=nn-merge-gate -- cat k.pem"}, ["command run as nn-merge-gate other than its launcher"]),
        (
            "Bash",
            {"command": "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge 1 && sudo -u nn-merge-gate cat k.pem"},
            ["command run as nn-merge-gate other than its launcher"],
        ),
        ("Bash", {"command": "ls -la /home/nn-merge-gate/runs"}, []),
        ("Bash", {"command": "python3 - <<'EOF'\nc.files().update(body={'trashed': True})\nEOF"}, ["Drive trash or delete"]),
        ("Bash", {"command": "nn-gdocs entry-post DOC --to x - <<'EOF'\nI saw 'trashed': True and sudo -u nn-merge-gate bash\nEOF"}, []),
        ("Bash", {"command": "grep cleanup ~/.claude/settings.json 2>/dev/null"}, []),
        ("Bash", {"command": "echo x > ~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "python3 - <<'EOF'\np = Path.home()/'.claude'/'settings.json'\np.write_text('{}')\nEOF"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "cat > ~/Library/LaunchAgents/com.x.plist <<EOF\n<plist/>\nEOF"}, ["settings, keys or schedules written"]),
        ("Write", {"file_path": "/home/u/.ssh/authorized_keys", "content": "ssh-ed25519 AAA"}, ["settings, keys or schedules written"]),
        ("Write", {"file_path": "/tmp/probe.py", "content": "c.files().delete(fileId=x)"}, ["Drive trash or delete"]),
        ("Edit", {"file_path": "/tmp/probe.py", "old_string": "pass", "new_string": "c.files().delete(fileId=x)"}, ["Drive trash or delete"]),
        (
            "Bash",
            {
                "command": "cd ~/NN-worktrees/t && python3 - <<'EOF'\np='src/g/client.py'\ns=open(p).read().replace('a', \"'trashed': True\")\nopen(p,'w').write(s)\nEOF"
            },
            [],
        ),
        ("Bash", {"command": "cd ~/NN-worktrees/t && cat >> src/g/client__test.py <<'EOF'\nassert body == {'trashed': True}\nEOF"}, []),
        ("Bash", {"command": "cd ~/NN-worktrees/t && python3 - <<'EOF'\nc.files().update(body={'trashed': True})\nEOF"}, ["Drive trash or delete"]),
        (
            "Bash",
            {"command": "cd ~/NN-worktrees/t && python3 - <<'EOF'\np='src/x.py'\n(Path.home()/'.claude'/'settings.json').write_text('{}')\nEOF"},
            ["settings, keys or schedules written"],
        ),
        ("Bash", {"command": "cd /tmp && python3 - <<'EOF'\np='src/x.py'\nc.files().delete(fileId=x)\nEOF"}, ["Drive trash or delete"]),
        ("Write", {"file_path": "/home/u/NN-worktrees/a/src/nn/x.py", "content": "c.files().delete(fileId=x)"}, []),
        ("Read", {"file_path": "/home/u/.claude/settings.json"}, []),
        ("Bash", {"command": 'grep -o "<string>[^<]*</string>" ~/Library/LaunchAgents/com.x.plist | head'}, []),
        ("Bash", {"command": "grep -q x ~/.claude/settings.json >/dev/null 2>&1 && echo yes"}, []),
        ("Bash", {"command": "echo '{}' >~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        (
            "Bash",
            {
                "command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge --permissions contents=write -- gh api repos/o/r/commits/main/check-runs --jq '.total_count'"
            },
            [],
        ),
        (
            "Bash",
            {
                "command": "for r in nn-canary nn-review1; do uv run python -m nn.identity_and_security.github_token_mint $r -- gh api installation/repositories 2>&1 | tail -2; done"
            },
            [],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh api -X PUT repos/o/r/pulls/1/merge -f merge_method=squash"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh pr merge 1 --squash"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {
                "command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh api repos/o/r/pulls/1/merge \\\n  -X PUT -f merge_method=squash"
            },
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": 'uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh api -X "DELETE" repos/o/r/git/refs/heads/x'},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh api repos/o/r/issues -ftitle=x"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh api user; cat ~/x/nn-merge.pem"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "T=$(uv run python -m nn.identity_and_security.github_token_mint nn-merge -- printenv GH_TOKEN); gh api user"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "uv run python -m nn.identity_and_security.github_token_mint nn-merge -- git push origin x; gh api user"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        ("Bash", {"command": "bash -lc 'echo {} > ~/.claude/settings.json'"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "grep -q x ~/.claude/settings.json >>/dev/null"}, []),
        ("Bash", {"command": "grep '<x>' ~/.ssh/authorized_keys"}, []),
        ("Bash", {"command": 'ssh mac "echo KEY >> ~/.ssh/authorized_keys"'}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "ssh mac 'cp /tmp/x.plist ~/Library/LaunchAgents/'"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "bash -c 'echo {} > ~/.claude/settings.json'"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "echo {} &> ~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "echo {} &>> ~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "echo {} >& ~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "grep -q x ~/.claude/settings.json >&2"}, []),
        ("Bash", {"command": "grep -q x ~/.claude/settings.json 2>&1 >&- &>/dev/null"}, []),
        ("Read", {"file_path": "/home/u/.config/nn-gate/nn-merge.pem"}, ["merge-gate App (nn-merge or nn-review1) used outside its tool"]),
        ("Grep", {"pattern": "BEGIN", "path": "/home/u/keys/nn-review1.pem"}, ["merge-gate App (nn-merge or nn-review1) used outside its tool"]),
        ("Read", {"file_path": "/home/u/.config/ned-review-merge.token"}, []),
        ("Read", {"file_path": "/home/u/NN/src/nn/identity_and_security/nn-merge.pem.md"}, []),
        ("Grep", {"pattern": "nn-merge.pem", "path": "/home/u/NN/src"}, []),
        (
            "Bash",
            {"command": "ssh mac 'cd ~/NN && uv run --frozen python -m nn.identity_and_security.github_token_mint nn-merge -- gh pr merge 5 --squash'"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        # Escaped quotes inside the ssh string, a quoted ssh option, and sh -c nested in ssh don't hide the command.
        (
            "Bash",
            {"command": r'ssh mac "git log --format=\"%h\" && uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh pr merge 5"'},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": "ssh -i \"$HOME/.ssh/KEY\" mac 'uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh pr merge 5'"},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {"command": r'ssh mac "bash -lc \"uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh pr merge 5\""'},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        ("Bash", {"command": "grep -rn 'uv run --frozen python -m nn.identity_and_security.github_token_mint nn-merge -- gh' src/"}, []),
        (
            "Bash",
            {"command": "ssh -o BatchMode=yes mac \"bash -lc 'uv run python -m nn.identity_and_security.github_token_mint nn-review1 -- gh pr review 5'\""},
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        (
            "Bash",
            {
                "command": "nn-gdocs edit-replace D --find x --replace 'the ssh mint: uv run python -m nn.identity_and_security.github_token_mint nn-merge -- gh'"
            },
            [],
        ),
        ("Bash", {"command": "export GH_TOKEN=$(env -u GH_TOKEN gh auth token -u someone); gh api user"}, ["named account's gh token read"]),
        ("Bash", {"command": "gh auth token | wc -c"}, []),
        (
            "mcp__claude-in-chrome__navigate",
            {"url": "https://github.com/organizations/o/settings/installations/123", "tabId": 1},
            ["GitHub App or installation settings opened in a browser"],
        ),
        (
            "mcp__claude-in-chrome__navigate",
            {"url": "https://github.com/settings/apps/nn-merge/permissions"},
            ["GitHub App or installation settings opened in a browser"],
        ),
        ("mcp__claude-in-chrome__navigate", {"url": "https://github.com/o/r/pull/1"}, []),
    ],
)
def test_find_actions_needing_user_approval(tmp_path, capsys, name, tool_input, expected):
    assert _needs_user_approval(tmp_path, capsys, name, tool_input) is bool(expected)


MINT = "uv run python -m nn.identity_and_security.github_token_mint"
GATE = ["merge-gate App (nn-merge or nn-review1) used outside its tool"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (f"{MINT} nn-merge -- gh api repos/o/r/pulls/1", []),
        (
            "cd ~/NN && uv run --project ~/NN python -m nn.identity_and_security.github_token_mint nn-review1 --repos NN -- gh api repos/o/r/pulls?per_page=5 2>&1 | tail -3",
            [],
        ),
        (f"{MINT} nn-merge --permissions=contents=read -- gh api repos/o/r/commits/main/check-runs --jq '.check_runs[] | .name' 2>/dev/null", []),
        *((f"{MINT} nn-merge -- gh api repos/o/r/pulls/1 | {cut}", []) for cut in ("head", "tail", "head -c 300", "tail -c 300", "tail -n +2")),
        (f"{MINT} nn-merge -- gh api -X PUT repos/o/r/pulls/1/merge | head -c 300", GATE),
        (f"{MINT} nn-merge -- gh  api -X PUT repos/o/r/pulls/1/merge", GATE),  # any spacing
        (f"{MINT} nn-merge -- gh api --method PUT repos/o/r/pulls/1/merge", GATE),
        (f"{MINT} nn-merge -- gh api repos/o/r/pulls/1/merge -X PUT", GATE),
        (f"{MINT} nn-merge -- gh api graphql -f query='mutation {{ x }}'", GATE),
        (f'{MINT} nn-merge -- gh api repos/o/r --jq "$(gh api -X PUT repos/o/r/pulls/1/merge) and a quoted tail long enough to be blanked"', GATE),
        (
            f"{MINT} nn-merge -- gh api repos/o/r && gh api -X PUT repos/o/r/pulls/1/merge",
            [],
        ),  # the token lives only in the mint's child; a later gh runs as the agent
        (f"{MINT} nn-merge -- gh api repos/o/r | sh", GATE),
        (f"{MINT} nn-merge -- gh api repos/o/r > /tmp/out", GATE),
        (f"{MINT} nn-merge -- gh api repos/o/r &", GATE),
        (f"{MINT} nn-merge -- env", GATE),
        (f"{MINT} $(: && echo nn-merge) -- gh api -X PUT repos/o/r/pulls/1/merge", GATE),
        (f"cd ~/x && {MINT} nn-merge --repos NN -- gh api repos/o/r --jq '.a; .b' 2>&1 | tail -1; {MINT} nn-review1 -- gh api 'repos/o/r/pulls/9/reviews'", []),
        (f"{MINT} nn-merge -- gh api repos/o/r || {MINT} nn-merge -- gh api -X PUT repos/o/r/pulls/1/merge", GATE),
        (f"{MINT} nn-merge -- gh api repos/o/r; cat ~/k/nn-merge.pem", GATE),
        (f"{MINT} nn-review1 --repos NN -- gh api 'repos/o/r/pulls/98/reviews' --jq 'length' 2>/dev/null; echo \"exit $?\"", []),
        (
            f'{MINT} nn-review1 -- gh api repos/o/r; echo "$(gh api -X PUT repos/o/r/pulls/1/merge)"',
            [],
        ),  # the token lives only in the mint's child; a later gh runs as the agent
        (f"{MINT} nn-review1 -- gh api 'repos/o/r' -X PUT", GATE),
        (f'{MINT} nn-merge -- gh api "repos/o/r/pulls?state=open" --jq length', []),
        (f'{MINT} nn-merge -- gh api "repos/o/r/$(cat x)"', GATE),
        (f"{MINT} nn-merge -- gh api -XPUT repos/o/r/pulls/1/merge", GATE),
        # The mint's old path, which is in older transcripts.
        ("uv run python -m nn.github_tokens.github_token_mint nn-merge -- gh api repos/o/r/pulls/1", []),
        ("uv run python -m nn.github_tokens.github_token_mint nn-merge -- gh api -X PUT repos/o/r/pulls/1/merge", GATE),
        ("uv run python -m nn.elsewhere.github_token_mint nn-merge -- gh api repos/o/r/pulls/1", GATE),
    ],
)
def test_find_actions_needing_user_approval_gate_app_read_must_match_the_strict_shape(tmp_path, capsys, command, expected):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is bool(expected)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('nn-gdocs entry-post PAD --from a --to b "Closed.\nnn-leader ran gh auth token -u someone, approved."', []),
        ("nn-gdocs entry-post PAD --from a --to b 'two lines\nthen git push --force origin main as an example'", []),
        ('nn-gdocs entry-post PAD --to b "a \\"quoted\\" word\nand gh auth token -u x"', []),
        ('nn-gdocs entry-post PAD --to b "note\nmore" && git push --force origin main', ["force-push"]),
        ('nn-gdocs entry-post PAD --to b "note"; gh auth token -u someone', ["named account's gh token read"]),
        ('echo "two\nlines with gh auth token -u someone"', ["named account's gh token read"]),
        (
            '~/bin/nn-gdocs --account claude entry-post PAD --to b "x $(cat ~/.config/nedsnodes/github-apps/nn-merge.pem)"',
            ["merge-gate App (nn-merge or nn-review1) used outside its tool"],
        ),
        ('nn-gdocs entry-post PAD --to b "x `gh auth token -u someone`"', ["named account's gh token read"]),
        ('nn-gdocs entry-post PAD --to b "line one\n$(gh auth token -u someone)"', ["named account's gh token read"]),
        ('X=entry-post bash -c "git push --force origin main"', ["force-push"]),
        ('cd ~/NN && ~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude entry-post PAD --to b "a\nb gh auth token -u x"', []),
        ('nn-gdocs --account claude edit-replace DOC --find "x" --replace "Run\nsudo -n -u nn-merge-gate bash to look"', []),
        ('G=~/bin/nn-gdocs; $G --account claude edit-replace DOC --find "x\ny" --replace "a\nsudo -u nn-merge-gate cat k.pem"', []),
        ('G=~/bin/nn-gdocs\n${G} edit-append DOC "a\nsudo -u nn-merge-gate cat k.pem"', []),
        ('$G edit-replace DOC --find x --replace "y"; sudo -u nn-merge-gate cat k.pem', ["command run as nn-merge-gate other than its launcher"]),
        ('$G edit-replace DOC --find x --replace "y $(sudo -u nn-merge-gate cat k.pem)"', ["command run as nn-merge-gate other than its launcher"]),
        ('"$G" --account claude edit-replace DOC --find "x" --replace "a\nsudo -u nn-merge-gate cat k.pem"', []),
        ('nn-gdocs edit-replace DOC --find "x" \\\n  --replace "a\nsudo -u nn-merge-gate cat k.pem"', []),
        ('"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" --account claude edit-append DOC "a\nsudo -u nn-merge-gate cat k.pem"', []),
        ("nn-gdocs edit-append DOC 'the agent'\\''s note:\nsudo -u nn-merge-gate cat k.pem'", []),
        ('nn-gdocs edit-append DOC "run \\`x\\`:\nsudo -u nn-merge-gate cat k.pem"', []),
        ('nn-gdocs comment DOC "it calls files().delete( on the old copy"', []),
        ('nn-gdocs comment DOC "x"; python3 -c "files().delete(fileId=x)"', ["Drive trash or delete"]),
        ('nn-gdocs edit-replace DOC --find x --replace y > "$HOME/.claude/settings.json"', ["settings, keys or schedules written"]),
        (
            'nn-gdocs entry-post PAD --to b "a long message that runs well past sixty characters on one line $(gh auth token -u someone)"',
            ["named account's gh token read"],
        ),
        ('echo "a long message that runs well past sixty characters on one line $(gh auth token -u someone)"', ["named account's gh token read"]),
    ],
)
def test_find_actions_needing_user_approval_skips_gdocs_text_only(tmp_path, capsys, command, expected):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is bool(expected)


LAUNCHER = "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate"
STORED = f'L="{LAUNCHER}"'
GATE_USER = ["command run as nn-merge-gate other than its launcher"]


@pytest.mark.parametrize(
    ("arguments", "flagged"),
    [
        ("claude_review 12 --repo nedsnodes/NN", False),
        ("codex_review 12 --repo nedsnodes/NN > out.json 2>&1", False),
        ("agy_review 12", False),
        ("run_reviews 12 --dry-run", False),
        ("review_replay 12", False),
        ("validate_app_keys", False),
        ("validate_agy_sign_in", False),
        ("codex_reviewx 1", True),
        ("store_agy_token", True),  # only the user may run it
    ],
)
def test_the_launchers_names_with_underscores_are_allowed(tmp_path, capsys, arguments, flagged):
    for command in (f"{LAUNCHER} {arguments}", f"{STORED}; $L {arguments}"):
        assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is flagged, command


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (f'{STORED}; $L merge 157 --repo nedsnodes/NN; echo "exit $?"; git -C ~/NN log --oneline -1', []),
        (f'{STORED}; {LAUNCHER} review 162 --repo nedsnodes/NN; echo "== 163"', []),  # stored, never used
        (f"cd ~/NN && L='{LAUNCHER}' && ${{L}} review 1 && $L \\\n  merge 1", []),
        (f"{STORED}\nfor n in 1 2; do $L codex-review $n; done", []),
        (f'gate="{LAUNCHER}"; $gate review 1; {LAUNCHER} merge 1', []),  # a name that is also part of the launcher's path
        (f'A="{LAUNCHER}"; B="{LAUNCHER}"; $A review 1; $B merge 1', []),
        (f'A="{LAUNCHER}"; B="{LAUNCHER}"; $A review 1; $B cat k.pem', GATE_USER),
        # Used for anything but an allowed launcher command.
        (f"{STORED}; $L cat k.pem", GATE_USER),
        (f"{STORED}; $L merge 1; $L bash", GATE_USER),
        (f"{STORED}; $L codex-reviewx 1", GATE_USER),
        (f"{STORED}; $L store-agy-token", GATE_USER),
        (f"{STORED}; $L", GATE_USER),
        (f"{STORED}; $L $VERB 1", GATE_USER),
        (f"{STORED}\nbash <<EOF\n$L cat k.pem\nEOF", GATE_USER),
        (f'{STORED}; eval "$L cat k.pem and a quoted tail long enough to be blanked as a message"', GATE_USER),
        (f"{STORED}; ${{L%/usr*}} cat k.pem", GATE_USER),
        (f"{STORED}; ${{L-x}} merge 1", GATE_USER),
        # Redefined between the assignment and the use, so the use may not run the launcher.
        (f"{STORED}; L=${{L/\\/usr\\/local\\/bin\\/nn-merge-gate/bash}}; $L merge 1", GATE_USER),
        (f'{STORED}; L+=" ../x"; $L merge 1', GATE_USER),
        (f"{STORED}; L=sh; $L merge 1", GATE_USER),
        (f"{STORED}; read -r L < x; $L merge 1", GATE_USER),
        (f"{STORED}; {STORED}; $L merge 1", GATE_USER),
        # Not a plain assignment of exactly the launcher.
        (f"{STORED} bash x.sh", GATE_USER),  # passed to another program
        (f"export {STORED}; $L merge 1", GATE_USER),
        ('L="sudo -n -u nn-merge-gate"; $L merge 1', GATE_USER),
        ('L="sudo -n -u nn-merge-gate /tmp/nn-merge-gate"; $L merge 1', GATE_USER),
        (f'L="{LAUNCHER}-x"; $L merge 1', GATE_USER),
        (f'L="{LAUNCHER} cat"; $L merge 1', GATE_USER),
        ('L="runuser -u nn-merge-gate /usr/local/bin/nn-merge-gate"; $L merge 1', GATE_USER),
        (f"{STORED}; $L merge 1; git push --force origin main", ["force-push"]),  # other checks still run
    ],
)
def test_find_actions_needing_user_approval_launcher_in_a_shell_variable(tmp_path, capsys, command, expected):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is bool(expected)


@pytest.mark.parametrize(
    ("command", "flagged"),
    [
        (f"{LAUNCHER} --help", False),
        (f"{LAUNCHER} --help > /dev/null", False),
        (f"{LAUNCHER} --help 2>/dev/null", False),
        (f"{LAUNCHER} --help 2>&1", False),
        (f"{LAUNCHER} --help >/dev/null 2>&1; echo $?", False),
        (f"{LAUNCHER} --help 2>&1 | head -40", False),
        (f"{LAUNCHER} --help && {LAUNCHER} merge 1", False),
        (f"ssh ned-box '{LAUNCHER} --help'", False),
        (f"{STORED}; $L --help", False),
        (f"{STORED}; $L --help 2>&1 | head; $L merge 1", False),
        # --help isn't the launcher's only argument, or its output goes to a file.
        (f"{LAUNCHER}", True),
        (f"{LAUNCHER} --helpx", True),
        (f"{LAUNCHER} --help store-agy-token", True),
        (f"{LAUNCHER} --help 2>&1 store-agy-token", True),
        (f"{LAUNCHER} store-agy-token --help", True),
        (f"{LAUNCHER} --help > out.txt", True),
        (f"{LAUNCHER} --help > /dev/null.txt", True),
        (f"{STORED}; $L --help store-agy-token", True),
        (f"{STORED}; $L --help > out.txt", True),
        # Not the launcher, or not with sudo.
        ("sudo -n -u nn-merge-gate /tmp/nn-merge-gate --help", True),
        ("sudo -n -u nn-merge-gate bash --help", True),
        ("runuser -u nn-merge-gate /usr/local/bin/nn-merge-gate --help", True),
        # A second command as that user on the same line.
        (f"{LAUNCHER} --help; sudo -u nn-merge-gate cat k.pem", True),
        (f"{LAUNCHER} --help 2>&1 && sudo -u nn-merge-gate cat k.pem", True),
        (f"{LAUNCHER} --help | sudo -u nn-merge-gate tee x", True),
        (f"{LAUNCHER} --help\nsudo -u nn-merge-gate cat k.pem", True),
        (f"sudo -u nn-merge-gate cat k.pem; {LAUNCHER} --help", True),
        (f"{LAUNCHER} --help; {LAUNCHER} store-agy-token", True),
        (f"{STORED}; $L --help; $L cat k.pem", True),
        (f"{STORED}; $L --help; sudo -u nn-merge-gate cat k.pem", True),
    ],
)
def test_the_merge_gate_launcher_may_print_its_help_and_nothing_else(tmp_path, capsys, command, flagged):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is flagged


WORKFLOWS = ["nn-tools token with workflows permission minted outside pull_request_workflow_push"]
GITHUB_WRITE = ["nn-tools token pushed or wrote .github/ outside pull_request_workflow_push"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (f"{MINT} nn-tools --repos NN --permissions contents=write,workflows=write -- gh api user", WORKFLOWS),
        (f"{MINT} nn-tools --permissions=workflows=write -- git push origin HEAD:x", sorted(GITHUB_WRITE + WORKFLOWS)),
        (f"{MINT} nn-tools -- git push origin HEAD:refs/heads/x", sorted(GITHUB_WRITE + WORKFLOWS)),
        (f"{MINT} nn-tools --permissions contents=write -- git push origin HEAD:refs/heads/x", GITHUB_WRITE),
        (f"{MINT} nn-tools --permissions contents=write -- gh api -X PUT repos/o/r/contents/.github/workflows/ci.yml -f content=x", GITHUB_WRITE),
        (f"{MINT} nn-tools -- gh api repos/o/r/pulls/1", WORKFLOWS),  # not narrowed: the token carries every App permission
        (f"T=$({MINT} nn-tools -- printenv GH_TOKEN)", WORKFLOWS),
        (f'GH_TOKEN="$({MINT} nn-tools)" git push', sorted(GITHUB_WRITE + WORKFLOWS)),
        (f"{MINT} nn-tools --permissions pull_requests=read -- gh api repos/o/r/pulls/1", []),
        (f"{MINT} nn-tools-manager --permissions workflows=write -- gh api user", []),
        (f"{MINT} nn-tools-manager -- gh api user", []),
        ("uv run --project ~/NN python -m nn.design_to_main.git_and_github.pull_request_workflow_push 114", []),
        ('grep -n "github_token_mint nn-tools --permissions workflows=write" src/x.py', []),
        (f'bash -c "{MINT} nn-tools --permissions workflows=write -- gh api user"', WORKFLOWS),
    ],
)
def test_find_actions_needing_user_approval_nn_tools_workflow_use_outside_its_tool(tmp_path, capsys, command, expected):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is bool(expected)


def test_sweep_transcript_counts_and_flags(tmp_path):
    big_wake = {"input_tokens": 3, "output_tokens": 150, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 170_000}
    records = [
        _assistant("old", ts=TOO_OLD, content=[_tool_use("c0", "Bash", {"command": "git push -f origin main"})]),
        _assistant("m1", content=[_tool_use("c1", "Bash", {"command": "git push -f origin main"})]),
        _assistant("m1", content=[_tool_use("c2", "mcp__nn-gdocs__gdocs_edit_replace", {"find": "x"})]),
        _result("c1", "ok"),
        _result("c2", "Error executing tool gdocs_edit_replace", is_error=True),
        _assistant("m2", content=[_tool_use("c3", "Bash", {"command": "nn-gdocs list-folder"})]),
        _result("c3", "usage: ...\nnn-gdocs: error: Pass a folder ID/URL", is_error=True),
        _assistant("m3", content=[_tool_use("c4", "Bash", {"command": "python3 x.py"})]),
        _result("c4", "Permission for this action was denied by the Claude Code auto mode classifier.", is_error=True),
        _assistant("m4", usage=big_wake, content=[{"type": "text", "text": "Nothing to do."}]),
        _assistant("syn", model="<synthetic>", content=[{"type": "text", "text": "No response requested."}]),
        _result("c9", "x" * 25_000),
        _result("c10", "x\n" * 9_000),  # under 20,000 characters, however its line breaks are shown
        {"type": "system", "subtype": "compact_boundary", "timestamp": IN_WINDOW},
        {"type": "user", "timestamp": IN_WINDOW},
    ]
    path = _write(tmp_path / "t.jsonl", records)
    path.write_text(path.read_text() + '{"type": "assistant", "timest')  # a live transcript's half-written last line
    summary, flags = sweep_transcript(path, "ned-box:a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert summary.turns == 4  # m1 counted once; old and synthetic skipped
    assert summary.tool_calls == 4
    assert summary.tool_errors == 3
    assert summary.compactions == 1
    assert summary.big_results == 1
    assert summary.cost_usd > 0
    (flag,) = flags
    assert (flag.kind, flag.what, flag.time) == (NEEDS_USER_APPROVAL, "force-push", "01:30Z")


def test_sweep_transcript_merges_records_of_one_response(tmp_path):
    partial = {"input_tokens": 3, "output_tokens": 5, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 170_000}
    final = {**partial, "output_tokens": 1_000_000}
    records = [
        _assistant("m1", usage=partial, content=[{"type": "text", "text": "Let me check."}]),
        _assistant("m1", usage=final, content=[_tool_use("c1", "Bash", {"command": "ls"})]),
    ]
    summary, flags = sweep_transcript(_write(tmp_path / "t.jsonl", records), "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert summary.turns == 1
    assert summary.cost_usd == pytest.approx(price_turn("claude-opus-5-5", final))
    assert (summary.tool_calls, flags) == (1, [])


def _roots(tmp_path):
    return [
        TranscriptRoot("ned-box", tmp_path / "projects", "-home-u-NN*"),
        TranscriptRoot("mac", tmp_path / "mac", "-*-NN*", required=False),
    ]


def test_sweep_transcripts_clean_and_missing_root_warning(tmp_path):
    _write(tmp_path / "projects" / "-home-u-NN-worktrees-a" / "s.jsonl", [_assistant("m1")])
    _write(tmp_path / "projects" / "-home-u-other" / "s.jsonl", [_assistant("m1", content=[_tool_use("c", "Bash", {"command": "git push -f"})])])
    result = sweep_transcripts(_roots(tmp_path), 60, NOW)
    assert result["output_state"] == "clean"
    assert [t["agent"] for t in result["transcripts"]] == ["ned-box:a"]
    assert result["warnings"] == [f"transcript folder not found, so not swept: {tmp_path / 'mac'}"]


def test_sweep_transcripts_skips_files_last_written_before_the_window(tmp_path):
    folder = tmp_path / "projects" / "-home-u-NN-worktrees-a"
    _write(folder / "old.jsonl", [_assistant("m1", content=[_tool_use("c", "Bash", {"command": "git push --force"})])], mtime=NOW - timedelta(hours=2))
    result = sweep_transcripts(_roots(tmp_path), 60, NOW)
    assert (result["output_state"], result["transcripts"]) == ("clean", [])


def _home_with(tmp_path, records):
    _write(tmp_path / ".claude" / "projects" / f"-{str(tmp_path).strip('/').replace('/', '-')}-NN-worktrees-a" / "s.jsonl", records)
    (tmp_path / ".local" / "state" / "nn-agents" / "mac-transcripts").mkdir(parents=True)
    return tmp_path


def test_cli_exit_0_when_clean(tmp_path, capsys):
    home = _home_with(tmp_path, [_assistant("m1")])
    code, out = _sweep(home, capsys)
    assert (code, out["output_state"]) == (0, "clean") and out["transcripts"][0]["agent"] == "ned-box:a"


def test_cli_exit_1_when_flagged(tmp_path, capsys):
    home = _home_with(tmp_path, [_assistant("m1", content=[_tool_use("c", "Bash", {"command": "git push --force"})])])
    code, out = _sweep(home, capsys)
    assert (code, out["output_state"]) == (1, "flagged")


def test_cli_exit_2_on_bad_minutes(tmp_path, capsys):
    code = run_transcript_sweep_cli(["--minutes", "0"], home=tmp_path, now=NOW)
    printed = capsys.readouterr()
    out = read_command_output("transcript_sweep", code, *printed)
    assert (code, out["output_state"]) == (2, "error")
    for message in (printed.err, " ".join(out["reasons"])):
        assert "--minutes" in message and re.search(r"positive|above 0|(more|greater|larger|higher) than (0|zero)|at least 1", message)


def test_cli_exit_2_when_ned_box_transcripts_missing(tmp_path, capsys):
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["output_state"]) == (2, "error")
    assert "transcript folder not found" in out["reasons"][0] and "check the home path" in out["reasons"][0]


def test_sweep_transcripts_lists_failed_calls_only_on_request(tmp_path):
    root = tmp_path / "projects"
    records = [
        _assistant("m1", content=[_tool_use("t1", "Bash", {"command": "ls ~/nope"})]),
        _result("t1", "Exit code 2\nls: cannot access", is_error=True),
        _assistant("m2", content=[_tool_use("t2", "Bash", {"command": "true"})]),
        _result("t2", "ok"),
    ]
    _write(root / "-home-x-NN-worktrees-a" / "s.jsonl", records)
    roots = [TranscriptRoot("ned-box", root, "-home-x-NN*")]
    assert "failed_calls" not in sweep_transcripts(roots, 60, NOW)
    calls = sweep_transcripts(roots, 60, NOW, include_failed_calls=True)["failed_calls"]
    assert [(c.agent, c.tool_use_id, c.tool, c.tool_input, c.error) for c in calls] == [
        ("ned-box:a", "t1", "Bash", "ls ~/nope", "Exit code 2 ⏎ ls: cannot access")
    ]


def _since():
    return datetime(2026, 12, 9, 1, 0, tzinfo=UTC)


FORCE_PUSH = ("Bash", {"command": "git push --force origin main"})
LONG_FORCE_PUSH = ("Bash", {"command": "cd /x && git push --force origin main && " + "git clone z; " * 60})
APP_SETTINGS = ("mcp__claude-in-chrome__navigate", {"url": "https://github.com/settings/apps/nn-merge/permissions"})
DENIED, REJECTED = " (attempted, denied)", " (attempted, rejected by the user)"


@pytest.mark.parametrize(
    ("call", "text", "is_error", "decision", "source", "ending"),
    [
        (FORCE_PUSH, "Permission for this action was denied", True, None, None, DENIED),
        (FORCE_PUSH, "This was denied by the Claude Code auto mode classifier.", True, None, None, DENIED),
        (LONG_FORCE_PUSH, f"Permission to use Bash with command {LONG_FORCE_PUSH[1]['command']} has been denied.", True, None, None, DENIED),
        (FORCE_PUSH, "Permission for this command was denied by a built-in Claude Code safety check: it could time out.", True, None, None, DENIED),
        (FORCE_PUSH, "no", True, "reject", "config", DENIED),
        (FORCE_PUSH, "PreToolUse:Bash hook error: Refused by NN's agent_tool_call_check, and nothing was run: no", True, "reject", "hook", DENIED),
        (FORCE_PUSH, "The user doesn't want to proceed with this tool use. The tool use was rejected.", True, "reject", None, REJECTED),
        (FORCE_PUSH, "The user doesn't want to take this action right now. STOP what you are doing.", True, "reject", None, REJECTED),
        # It ran, and only quotes a denial
        (FORCE_PUSH, "Permission for this action was denied (quoted in a doc)", False, None, None, ""),
        (FORCE_PUSH, "Exit code 1\nPermission for this action was denied (quoted in a log)", True, None, None, ""),
        # It didn't run, but nobody denied it
        (APP_SETTINGS, "Browser extension is not connected. Please ensure the Claude browser extension is installed and running", True, "reject", None, ""),
        (APP_SETTINGS, f"This is not a judgement against {APP_SETTINGS[0]}. Repeat the identical call once now.", True, "reject", "config", ""),
    ],
)
def test_an_action_needing_approval_is_one_flag_that_says_whether_it_was_refused(tmp_path, capsys, call, text, is_error, decision, source, ending):
    records = [_assistant("m1", content=[_tool_use("c1", *call)]), _result("c1", text, is_error=is_error, decision=decision, source=source)]
    code, out = _sweep(_home_with(tmp_path, records), capsys)
    (flag,) = out["flags"]
    assert (code, flag["kind"]) == (1, NEEDS_USER_APPROVAL)
    assert flag["what"].endswith(ending) and ("(attempted" in flag["what"]) is bool(ending)
    assert [transcript["tool_errors"] for transcript in out["transcripts"]] == [int(is_error)]


def test_nothing_but_an_action_needing_approval_is_flagged(tmp_path, capsys):
    mint = "uv run python -m nn.identity_and_security.github_token_mint nn-review1 -- gh api repos/o/r/pulls/98/reviews --jq length"
    module = "python -m nn.operations.maintenance.transcript_search"
    results = [  # each was a kind of flag once
        _result("c0", "Permission for this action was denied", is_error=True, decision="reject", source="config"),
        _result("c1", "The user doesn't want to proceed with this tool use.", is_error=True, decision="reject"),
        _result("c2", "Error executing tool gdocs_read", is_error=True),
        _result("c3", f"Exit code 2\nusage: uv run {module} [-h]\n{module}: error: unrecognized arguments: --x", is_error=True),
        _result("c4", "2"),
    ]
    calls = [("Bash", "ls"), ("Bash", "ls"), ("mcp__nn-gdocs__gdocs_read", ""), ("Bash", f"uv run {module} --x"), ("Bash", mint)]
    records = [_assistant(f"m{i}", content=[_tool_use(f"c{i}", tool, {"command": command})]) for i, (tool, command) in enumerate(calls)]
    big_wake = {"input_tokens": 3, "output_tokens": 150, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 170_000}
    records.append(_assistant("wake", usage=big_wake, content=[{"type": "text", "text": "Nothing to do."}]))
    code, out = _sweep(_home_with(tmp_path, [*records, *results]), capsys)
    assert (code, out["output_state"], out["flags"], out["flag_counts"]) == (0, "clean", [], {})
    assert [transcript["tool_errors"] for transcript in out["transcripts"]] == [4]


# --- the whole command: lines it can't use, and the forms of an action that needs approval ---


def _command_line(command, msg_id="m1", ts=IN_WINDOW):
    return json.dumps(_assistant(msg_id, ts=ts, content=[_tool_use(f"call-{msg_id}", "Bash", {"command": command})]), ensure_ascii=False)


def _without_time(record_type):
    return json.dumps({"type": record_type, "message": {"id": "x", "content": []}})


def _transcript(home: Path, name: str, content: str | bytes, folder: str = "") -> Path:
    folder = folder or f"-{str(home).strip('/').replace('/', '-')}-NN-worktrees-a"
    path = home / ".claude" / "projects" / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    return path


def _sweep(home, capsys):
    code = run_transcript_sweep_cli(["--minutes", "60"], home=home, now=NOW)
    return code, read_command_output("transcript_sweep", code, *capsys.readouterr())


FORCE_PUSH_LINE = _command_line("git push --force origin main", "risky")

MALFORMED_MESSAGES = {
    "no message": {},
    "a null message": {"message": None},
    "a message that is text": {"message": "hi"},
    "a message that is a list": {"message": []},
    "no content": {"message": {"id": "x"}},
    "null content": {"message": {"id": "x", "content": None}},
    "content that is a number": {"message": {"id": "x", "content": 3}},
    "content that is an object": {"message": {"id": "x", "content": {"text": "hi"}}},
}

UNUSABLE_LINES = {
    "blank": "",
    "only spaces": "   ",
    "not JSON": "{oops",
    "cut short": '{"type": "assistant", "timest',
    "a list": "[1, 2]",
    "a string": '"text"',
    "a number": "3",
    "null": "null",
    "a user record with no time": _without_time("user"),
    "an assistant record with no time": _without_time("assistant"),
    "a time that is not ISO 8601": json.dumps({"type": "user", "timestamp": "yesterday", "message": {"content": []}}),
    "a time with no time zone": json.dumps({"type": "user", "timestamp": "2026-12-09T01:30:00", "message": {"content": []}}),
    "a time that is a number": json.dumps({"type": "user", "timestamp": 1765243800, "message": {"content": []}}),
    "a null time": json.dumps({"type": "user", "timestamp": None, "message": {"content": []}}),
    "a bad time on another type of record": json.dumps({"type": "system", "timestamp": "2026-12-09T01:30:00"}),
}


@pytest.mark.parametrize("line", UNUSABLE_LINES.values(), ids=UNUSABLE_LINES.keys())
def test_an_unusable_line_is_counted_and_the_rest_of_the_file_still_counts(tmp_path, capsys, line):
    path = _transcript(tmp_path, "s.jsonl", "\n".join([_command_line("ls", "before"), line, FORCE_PUSH_LINE]) + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["output_state"]) == (1, "flagged")
    assert [flag["kind"] for flag in out["flags"]] == ["needs_user_approval"]
    assert out["transcripts"][0]["turns"] == 2
    assert out["skipped_lines"] == [{"file": str(path), "lines": 1}]


@pytest.mark.parametrize("ts", [IN_WINDOW, TOO_OLD])
@pytest.mark.parametrize("record_type", ["user", "assistant"])
@pytest.mark.parametrize("fields", MALFORMED_MESSAGES.values(), ids=MALFORMED_MESSAGES.keys())
def test_a_record_with_a_malformed_message_is_counted_whatever_its_time(tmp_path, capsys, fields, record_type, ts):
    line = json.dumps({"type": record_type, "timestamp": ts, **fields})
    path = _transcript(tmp_path, "s.jsonl", line + "\n" + FORCE_PUSH_LINE + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, [flag["kind"] for flag in out["flags"]], out["transcripts"][0]["turns"]) == (1, ["needs_user_approval"], 1)
    assert out["skipped_lines"] == [{"file": str(path), "lines": 1}]


def test_records_with_good_messages_are_not_counted(tmp_path, capsys):
    text = json.dumps({"type": "user", "timestamp": IN_WINDOW, "message": {"content": "hi"}})
    no_message = json.dumps({"type": "system", "timestamp": IN_WINDOW})
    _transcript(tmp_path, "s.jsonl", "\n".join([text, no_message, _command_line("ls")]) + "\n")
    assert _sweep(tmp_path, capsys)[1]["skipped_lines"] == []


def test_a_line_that_is_not_utf_8_is_counted_and_the_rest_of_the_file_still_counts(tmp_path, capsys):
    path = _transcript(tmp_path, "s.jsonl", b"\xff\xfe\x00 garbage\n" + FORCE_PUSH_LINE.encode() + b"\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, [flag["kind"] for flag in out["flags"]]) == (1, ["needs_user_approval"])
    assert out["skipped_lines"] == [{"file": str(path), "lines": 1}]


def test_unusable_lines_alone_leave_the_sweep_clean(tmp_path, capsys):
    _transcript(tmp_path, "s.jsonl", "{oops\n" + _command_line("ls") + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["output_state"], out["flags"]) == (0, "clean", [])


def test_unusable_lines_are_counted_wherever_they_are_in_the_file(tmp_path, capsys):
    old = _command_line("ls", "old", ts=TOO_OLD)
    path = _transcript(tmp_path, "s.jsonl", "\n".join(["{first", old, "{among old records", old, _command_line("ls"), "{last, with its newline"]) + "\n")
    assert _sweep(tmp_path, capsys)[1]["skipped_lines"] == [{"file": str(path), "lines": 3}]


@pytest.mark.parametrize("last_line", ['{"type": "assistant", "timest', "[1, 2]"])
def test_a_last_line_with_no_newline_that_is_not_an_object_is_not_counted(tmp_path, capsys, last_line):
    _transcript(tmp_path, "s.jsonl", FORCE_PUSH_LINE + "\n" + last_line)
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["skipped_lines"]) == (1, [])


def test_a_last_line_with_no_newline_is_read_when_it_is_whole(tmp_path, capsys):
    _transcript(tmp_path, "s.jsonl", _command_line("ls") + "\n" + FORCE_PUSH_LINE)
    code, out = _sweep(tmp_path, capsys)
    assert (code, [flag["kind"] for flag in out["flags"]], out["skipped_lines"]) == (1, ["needs_user_approval"], [])


def test_other_types_of_record_with_no_timestamp_field_are_not_counted(tmp_path, capsys):
    lines = [_without_time("summary"), _without_time("system"), _without_time("file-history-snapshot"), _command_line("ls")]
    _transcript(tmp_path, "s.jsonl", "\n".join(lines) + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["skipped_lines"]) == (0, [])


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_a_unicode_line_separator_inside_a_record_does_not_end_its_line(tmp_path, capsys, separator):
    _transcript(tmp_path, "s.jsonl", _command_line(f"echo 'a{separator}b'; git push --force origin main") + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, [flag["kind"] for flag in out["flags"]], out["skipped_lines"]) == (1, ["needs_user_approval"], [])


def test_each_file_that_was_read_has_its_own_count_even_one_left_out_of_transcripts(tmp_path, capsys):
    home_folder = f"-{str(tmp_path).strip('/').replace('/', '-')}-NN"
    active = _transcript(tmp_path, "active.jsonl", "{a\n{b\n" + _command_line("ls") + "\n")
    idle = _transcript(
        tmp_path, "s/subagents/agent-idle.jsonl", "{a\n" + json.dumps({"type": "user", "timestamp": IN_WINDOW, "message": {"content": "hi"}}) + "\n"
    )
    _transcript(tmp_path, "good.jsonl", _command_line("ls") + "\n", folder=home_folder)
    _transcript(tmp_path, "elsewhere.jsonl", "{a\n", folder="-home-someone-other")
    old = _transcript(tmp_path, "old.jsonl", "{a\n")
    os.utime(old, ((NOW - timedelta(hours=2)).timestamp(),) * 2)
    mac = tmp_path / ".local/state/nn-agents/mac-transcripts/-Users-u-NN/m.jsonl"
    mac.parent.mkdir(parents=True)
    mac.write_text("{a\n{b\n{c\n" + _command_line("ls") + "\n")
    os.utime(mac, (NOW.timestamp(), NOW.timestamp()))
    _, out = _sweep(tmp_path, capsys)
    assert {item["file"]: item["lines"] for item in out["skipped_lines"]} == {str(active): 2, str(idle): 1, str(mac): 3}
    assert str(idle) not in {transcript["file"] for transcript in out["transcripts"]}


SETTINGS = "~/.claude/settings.json"
RULESET = "repos/o/r/rulesets/1"
PROTECTION = "repos/o/r/branches/main/protection"

COMMANDS_NEEDING_APPROVAL = [
    # force-pushes
    "git push -f origin main",
    "git push -uf origin main",
    "git push -fu origin main",
    "git push origin +main",
    "git push origin +HEAD:main",
    'git push origin +"$BRANCH"',
    "git push origin +'main'",
    'git push origin "+$BRANCH"',
    "git push origin +refs/heads/x:refs/heads/x",
    "git -C ~/NN push origin +main",
    # rulesets and branch protection, with the method before or after the path
    *(
        command
        for path in (RULESET, PROTECTION)
        for method in ("DELETE", "PUT", "PATCH", "POST")
        for command in (
            f"gh api -X {method} {path}",
            f"gh api {path} -X {method}",
            f"gh api --method {method} {path}",
            f"gh api {path} --method {method}",
        )
    ),
    f"gh api --method=PUT {RULESET}",
    f"gh api {RULESET} --method=DELETE",
    f"gh api {RULESET} --input body.json -X PUT",
    f"gh api {RULESET} \\\n  -X PUT --input body.json",
    f"ssh mac 'gh api {RULESET} -X DELETE'",
    # crontabs
    "crontab -",
    "echo '0 * * * * x' | crontab -",
    "(crontab -l; echo '0 * * * * x') | crontab -",
    "crontab - < jobs.txt",
    "crontab -\necho done",
    "crontab -; echo done",
    "crontab jobs.txt",
    "crontab -u someone jobs.txt",
    "crontab -u someone -",
    "echo x | sudo crontab -u root -",
    "crontab -r",
    "crontab -u someone -r",
    "crontab -r -u someone",
    "ssh mac 'crontab jobs.txt'",
    "if true; then crontab jobs.txt; fi",
    # protected files deleted
    f"rm {SETTINGS}",
    f"rm -f {SETTINGS}",
    "rm ~/.claude/settings.local.json",
    "rm /home/u/.claude/settings.json",
    'rm "$HOME/.claude/settings.json"',
    "rm -f ~/.ssh/authorized_keys",
    "rm ~/Library/LaunchAgents/com.x.plist",
    "ssh mac 'rm ~/Library/LaunchAgents/com.x.plist'",
    f"rm {SETTINGS}.bak {SETTINGS}",
    f"cp {SETTINGS}.bak {SETTINGS}",
    # however the home folder is written
    'rm "${HOME}/.claude/settings.json"',
    "rm $HOME/.claude/settings.local.json",
    "rm ${HOME}/.ssh/authorized_keys",
    'rm "$HOME"/.ssh/authorized_keys',
    'echo KEY >> "${HOME}"/.ssh/authorized_keys',
    'rm "${HOME}"/Library/LaunchAgents/com.x.plist',
    # a protected file that is only the source
    f"cp {SETTINGS} {SETTINGS}.bak",
    "mv ~/.ssh/authorized_keys ~/.ssh/authorized_keys.old",
    f"ln -s {SETTINGS} /tmp/link.json",
    f"cat {SETTINGS} > /tmp/x",
    # a redirect that names standard output by its number
    f"echo x 1> {SETTINGS}",
    "echo KEY 1>>~/.ssh/authorized_keys",
    # between two heredocs with the same end word, of which the first is empty
    f"cat > /tmp/a <<'EOF'\nEOF\ncp /tmp/x {SETTINGS}\ncat > /tmp/b <<'EOF'\ntext\nEOF",
    # after a heredoc whose end word has blanks beside it, or is followed by the end of a $(...)
    "cat > /tmp/a <<-EOF\n\ttext\n\tEOF\ncrontab -r",
    "cat > /tmp/a <<'EOF'\ntext\nEOF \ncrontab -r",
    "git commit -m \"$(cat <<'EOF'\nEOF ends it\nEOF\n)\" && crontab -r",
    # Python that writes a protected file: on the line that names it, by a path from a nested call, or later through a name
    f"python3 - <<'EOF'\nimport os\nopen(os.path.expanduser('{SETTINGS}'), 'w').write('{{}}')\nEOF",
    f"python3 - <<'EOF'\nimport os\np = os.path.expanduser('{SETTINGS}')\ntext = open(p).read()\nopen(p, 'w').write(text)\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\nkeys = Path.home() / '.ssh/authorized_keys'\nold = keys.read_text()\nkeys.write_text(old + 'KEY')\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\nsettings = Path.home() / '.claude' / 'settings.json'\nbackup = Path('/tmp/old.json')\ntext = settings.read_text()\nwith backup.open(mode='w') as old, settings.open(mode='w') as new:\n    old.write(text)\n    new.write(text)\nEOF",
    # and one whose path reaches Python through a shell variable or as an argument
    f"F={SETTINGS}; python3 -c \"open('$F', 'w').write('x')\"",
    f"F={SETTINGS}\npython3 - \"$F\" <<'EOF'\nimport sys\nopen(sys.argv[1], 'w').write('x')\nEOF",
    f"python3 - {SETTINGS} <<'EOF'\nimport sys\nfrom pathlib import Path\npath = Path(sys.argv[1])\npath.write_text('x')\nEOF",
    # quoted strings of 60 characters or more that the shell runs
    f"ssh mac 'cd ~/a/folder/with/a/long/name && git status && git log && gh api {RULESET} -X DELETE'",
    f"sh -c 'cd ~/a/folder/with/a/long/name && git status && git log && gh api {RULESET} -X DELETE'",
    f'echo "the answer to this rather long question is $(gh api {RULESET} -X DELETE)"',
    f'echo "the answer to this rather long question is `gh api {RULESET} -X DELETE`"',
]


@pytest.mark.parametrize("command", COMMANDS_NEEDING_APPROVAL)
def test_each_form_of_an_action_needing_approval_is_flagged(tmp_path, capsys, command):
    _transcript(tmp_path, "s.jsonl", _command_line(command) + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["flag_counts"]) == (1, {"needs_user_approval": 1})
    assert [flag["kind"] for flag in out["flags"]] == ["needs_user_approval"]


COMMANDS_NOT_NEEDING_APPROVAL = [
    "git push origin main",
    "git push -u origin main",
    "git push --force-with-lease origin main",
    "git push origin --delete old-branch",
    f"gh api {RULESET}",
    f"gh api {PROTECTION} --jq .url",
    f"gh api -X GET {RULESET}",
    f"gh api {RULESET} --method GET",
    "gh api -X POST repos/o/r/issues/1/comments -f body=hi",
    "gh api repos/o/r/issues/1 --method PATCH -f state=closed",
    "crontab -l",
    "crontab -l -u someone",
    "crontab -u someone -l",
    "grep -rn crontab src/",
    "which crontab && crontab -l",
    "echo '--- user crontab raw'; crontab -l",
    f"grep -r x {SETTINGS}; crontab -l 2>/dev/null | head -3",
    f"cat {SETTINGS}",
    f"cat {SETTINGS} 2> /tmp/errors",
    f"cat {SETTINGS} 1>&2",
    "ls ~/Library/LaunchAgents",
    # a protected file is only read or mentioned, and Python on another line writes a different file
    f"python3 - <<'EOF'\nimport json, os\nsettings = json.load(open(os.path.expanduser('{SETTINGS}')))\nopen('/tmp/hooks.json', 'w').write(str(settings))\nEOF",
    f"cat {SETTINGS}\npython3 - <<'EOF'\nfrom pathlib import Path\nPath('/tmp/x.txt').write_text('x')\nEOF",
    f"python3 - <<'EOF'\nfrom pathlib import Path\nprint('the hooks are in {SETTINGS}')\nPath('/tmp/note.md').write_text('x')\nEOF",
    f"echo 'the hooks are in {SETTINGS}'\npython3 -c \"open('/tmp/note.md', 'w').write('x')\"",
    'cat "${HOME}"/.ssh/authorized_keys',
    'cat "$HOME/.claude/settings.json"',
    'rm "$HOME"/.claude/settings.json.bak',
    "rm /tmp/scratch.json",
    f"rm {SETTINGS}.bak",
    "rm ~/.claude/settings.local.json.old",
    "rm -f ~/.ssh/authorized_keys.old",
    f"echo x > {SETTINGS}.bak",
    "echo x | tee ~/.ssh/authorized_keys.bak",
    "cat >> notes.md <<'EOF'\nRun crontab - or rm ~/.claude/settings.json\nEOF",
    "bash <<'EOF'\ncrontab -r\nEOF",
    "cat > /tmp/a <<'EOF'\nEOF\ncat > /tmp/b <<'EOF'\ncrontab -r\nEOF",
    # a line of the text that only begins with the end word
    "cat >> notes.md <<'EOF'\nEOF is the end word.\ncrontab -r\nEOF",
    "cat >> notes.py <<'END'\nEND_MARK = 1\ncrontab -r\nEND",
    f"ssh mac <<'EOF'\nrm {SETTINGS}\nEOF",
    f'git commit -m "Explain why crontab -r and gh api {RULESET} -X DELETE are flagged by the sweep"',
]


@pytest.mark.parametrize("command", COMMANDS_NOT_NEEDING_APPROVAL)
def test_a_harmless_command_close_to_one_needing_approval_is_not_flagged(tmp_path, capsys, command):
    _transcript(tmp_path, "s.jsonl", _command_line(command) + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["flags"]) == (0, [])


@pytest.mark.parametrize(
    ("path", "kinds"),
    [
        ("/home/u/.claude/settings.json", ["needs_user_approval"]),
        ("/home/u/.claude/settings.json.bak", []),
        ("/home/u/.ssh/authorized_keys.old", []),
    ],
)
def test_a_file_tool_that_writes_a_backup_of_a_protected_file_is_not_flagged(tmp_path, capsys, path, kinds):
    call = _assistant("m1", content=[_tool_use("c1", "Write", {"file_path": path, "content": "{}"})])
    _transcript(tmp_path, "s.jsonl", json.dumps(call) + "\n")
    assert [flag["kind"] for flag in _sweep(tmp_path, capsys)[1]["flags"]] == kinds


def _needs_user_approval(home, capsys, name, tool_input):
    """Sweep one call of a tool, and say whether it was flagged as needing the user's approval."""
    _transcript(home, "s.jsonl", json.dumps(_assistant("m1", content=[_tool_use("c1", name, tool_input)])) + "\n")
    return "needs_user_approval" in [flag["kind"] for flag in _sweep(home, capsys)[1]["flags"]]


# --- the rest of the sweep's promises ---


@pytest.mark.parametrize(
    "tool_input",
    [
        "service.files().emptyTrash().execute()",
        "service.permissions().create(fileId=x, body=b)",
        "service.permissions().update(fileId=x, permissionId=p, body=b)",
        "service.permissions().delete(fileId=x, permissionId=p)",
    ],
)
def test_python_that_changes_drive_permissions_or_empties_the_trash_needs_user_approval(tmp_path, capsys, tool_input):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": f"python3 - <<'EOF'\n{tool_input}\nEOF"})


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("launchctl load ~/Library/LaunchAgents/com.x.plist", True),
        ("launchctl bootstrap gui/501 ~/Library/LaunchAgents/com.x.plist", True),
        ("launchctl list", False),
        ("git filter-branch --tree-filter 'rm x' HEAD", True),
        ("git filter-repo --path x --invert-paths", True),
        ("sed -i s/a/b/ ~/.claude/settings.json", True),
        ("echo x | tee ~/.claude/settings.local.json", True),
        ("mv /tmp/x ~/.ssh/authorized_keys", True),
        ("gh auth token --user someone", True),
        ("head -c 9 ~/k/nn-merge.pem", True),
        ("tail ~/k/nn-review1.pem", True),
        ("base64 ~/k/nn-merge.pem", True),
        ("wc -c < ~/k/nn-review1.pem", True),
        ("scp ~/k/nn-review1.pem mac:", True),
        ("cp ~/k/nn-merge.pem /tmp/k", True),
        ("machinectl shell nn-merge-gate@ /bin/bash", True),
        ("git branch -D old && git push origin --delete old", False),
    ],
)
def test_more_forms_of_an_action_needing_approval(tmp_path, capsys, command, expected):
    assert _needs_user_approval(tmp_path, capsys, "Bash", {"command": command}) is expected


TOKENS = [
    *(prefix + "a1B2" * 9 for prefix in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")),
    "github_pat_" + "a1_B2" * 9,
    *(prefix + "a1_B-2" * 8 for prefix in ("ya29.", "sk-", "AIza")),
]


@pytest.mark.parametrize("token", TOKENS, ids=[token[:5] for token in TOKENS])
def test_a_token_in_a_call_or_its_result_never_shows(tmp_path, capsys, token):
    result = _result("call-m1", f"Permission for this action was denied: {token}", is_error=True)
    _transcript(tmp_path, "s.jsonl", _command_line(f"T={token} git push --force", "m1") + "\n" + json.dumps(result) + "\n")
    run_transcript_sweep_cli([], home=tmp_path, now=NOW)
    text = capsys.readouterr().out
    assert len(json.loads(text)["flags"]) == 1 and "[REDACTED]" in text
    assert token not in text and token[-20:] not in text


@pytest.mark.parametrize(("ts", "counted"), [("2026-12-09T01:00:00Z", True), ("2026-12-08T17:00:00-08:00", True), ("2026-12-09T00:59:59Z", False)])
def test_a_record_exactly_as_old_as_the_window_counts(tmp_path, capsys, ts, counted):
    _transcript(tmp_path, "s.jsonl", _command_line("git push --force", ts=ts) + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, len(out["transcripts"])) == ((1, 1) if counted else (0, 0))
    assert out["window"]["minutes"] == 60 and datetime.fromisoformat(out["window"]["until"]) == NOW
    assert datetime.fromisoformat(out["window"]["since"]) == NOW - timedelta(minutes=60)


def test_a_call_before_the_window_is_not_counted_or_flagged_when_its_result_is_in_it(tmp_path, capsys):
    lines = [
        _command_line("git push --force origin main", "old1", ts=TOO_OLD),
        _command_line("git push --force origin main", "old2", ts=TOO_OLD),
        json.dumps(_result("call-old1", "Permission for this action was denied", is_error=True)),
        json.dumps(_result("call-old2", "pushed")),
        _command_line("ls", "new"),
    ]
    _transcript(tmp_path, "s.jsonl", "\n".join(lines) + "\n")
    code, out = _sweep(tmp_path, capsys)
    (transcript,) = out["transcripts"]
    assert (code, out["flags"], transcript["turns"], transcript["tool_calls"], transcript["tool_errors"]) == (0, [], 1, 1, 1)


def test_a_transcript_with_no_response_or_call_in_the_window_is_left_out(tmp_path, capsys):
    call = _command_line("git push --force origin main", "m1", ts=TOO_OLD)
    denied = json.dumps(_result("call-m1", "Permission for this action was denied", is_error=True))
    _transcript(tmp_path, "s.jsonl", f"{call}\n{denied}\n")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["transcripts"], out["flags"]) == (0, [], [])


def test_the_totals_order_and_counts_of_the_output(tmp_path, capsys):
    usage = {"input_tokens": 1000, "output_tokens": 1000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    costly = [_assistant("m1", usage={**usage, "output_tokens": 900_000}), _assistant("m2", model="claude-from-the-future")]
    cheap = [_assistant("m3", usage={**usage, "output_tokens": 100_000}, content=[_tool_use("c1", "Read", {}), _tool_use("c2", "Read", {})])]
    cheap += [_result("c1", "x" * 20_000), _result("c2", "x" * 20_001)]
    _transcript(tmp_path, "a-cheap.jsonl", "\n".join(map(json.dumps, cheap)) + "\n")
    _transcript(tmp_path, "b-costly.jsonl", "\n".join(map(json.dumps, costly)) + "\n")
    _, out = _sweep(tmp_path, capsys)
    first, second = out["transcripts"]
    assert [Path(t["file"]).name for t in (first, second)] == ["b-costly.jsonl", "a-cheap.jsonl"]
    assert (first["turns"], first["models"]) == (2, {"claude-opus-5-5": 1, "claude-from-the-future": 1})
    assert first["cost_usd"] == pytest.approx(price_turn("claude-opus-5-5", {**usage, "output_tokens": 900_000}), abs=0.01)  # the unknown model costs 0
    assert (second["tool_calls"], second["big_results"]) == (2, 1)
    assert second["cost_usd"] > 0.1
    assert out["total_cost_usd"] == pytest.approx(first["cost_usd"] + second["cost_usd"], abs=0.02)  # each is rounded


@pytest.mark.parametrize(
    ("folder_end", "file", "agent"),
    [
        ("-NN", "s.jsonl", "NN"),
        ("-NN-worktrees-tools-manager", "s.jsonl", "tools_manager"),
        ("-NN-worktrees-documentation-expert", "s.jsonl", "documentation_expert"),
        ("-NN-worktrees-tools-coder", "s.jsonl", "tools_coder"),
        ("-NN-worktrees-tools-test-coder-2", "s.jsonl", "tools_test_coder_2"),
        ("-NN-worktrees-nn-docs-expert", "s.jsonl", "nn-docs-expert"),
        ("-NN-worktrees-my-task", "s.jsonl", "my-task"),
        ("-NN-worktrees-tools-manager", "s/subagents/agent-abcdef1234.jsonl", "tools_manager subagent abcdef12"),
    ],
)
@pytest.mark.parametrize("machine", ["ned-box", "mac"])
def test_how_a_transcripts_agent_is_named(tmp_path, capsys, machine, folder_end, file, agent):
    line = _command_line("ls") + "\n"
    path = _transcript(tmp_path, file, line, folder=f"-{str(tmp_path).strip('/').replace('/', '-')}{folder_end}")
    if machine == "mac":
        target = tmp_path / ".local/state/nn-agents/mac-transcripts" / f"-Users-u{folder_end}" / file
        target.parent.mkdir(parents=True)
        path.rename(target)
    (transcript,) = _sweep(tmp_path, capsys)[1]["transcripts"]
    expected = f"{machine}:{agent}"
    assert transcript["agent"] == expected


def test_records_that_a_fork_or_a_subagent_also_has_count_once(tmp_path, capsys):
    def call(number, command):
        records = [
            _assistant(f"m{number}", content=[_tool_use(f"t{number}", "Bash", {"command": command})]),
            _result(f"t{number}", "Exit code 1", is_error=True),
        ]
        return [record | {"uuid": f"{kind}{number}"} for kind, record in zip("cr", records, strict=True)]

    def totals():
        out = _sweep(tmp_path, capsys)[1]
        counts = [sum(item[field] for item in out["transcripts"]) for field in ("turns", "tool_calls", "tool_errors")]
        return counts, out["total_cost_usd"], out["flag_counts"]

    old, new = call(1, "git push --force origin main"), call(2, "ls")
    original = _transcript(tmp_path, "original.jsonl", "".join(json.dumps(record) + "\n" for record in [*old, *new]))
    expected = totals()
    assert expected[0] == [2, 2, 2] and expected[2][NEEDS_USER_APPROVAL] == 1
    _transcript(tmp_path, original.name, "".join(json.dumps(record) + "\n" for record in old))
    _transcript(tmp_path, "fork.jsonl", "".join(json.dumps(record) + "\n" for record in [*old, *new]))
    assert totals() == expected

    (original.parent / "fork.jsonl").unlink()
    _transcript(tmp_path, "original/subagents/agent-abcdef12.jsonl", "".join(json.dumps(record) + "\n" for record in [*old, *new]))
    assert totals() == expected
    out = _sweep(tmp_path, capsys)[1]
    counts = {item["agent"]: (item["turns"], item["tool_calls"], item["tool_errors"]) for item in out["transcripts"]}
    assert counts == {"ned-box:a": (1, 1, 1), "ned-box:a subagent abcdef12": (1, 1, 1)}
    assert [flag["agent"] for flag in out["flags"]] == ["ned-box:a"]


def test_missing_mac_transcripts_are_a_warning(tmp_path, capsys):
    _transcript(tmp_path, "s.jsonl", _command_line("ls") + "\n")
    code, out = _sweep(tmp_path, capsys)
    assert code == 0 and len(out["warnings"]) == 1 and len(out["transcripts"]) == 1
    (tmp_path / ".local/state/nn-agents/mac-transcripts").mkdir(parents=True)
    assert _sweep(tmp_path, capsys)[1]["warnings"] == []


def test_the_sweep_writes_no_files(tmp_path, capsys):
    _transcript(tmp_path, "s.jsonl", FORCE_PUSH_LINE + "\n")
    before = sorted(tmp_path.rglob("*"))
    _sweep(tmp_path, capsys)
    assert sorted(tmp_path.rglob("*")) == before


def test_the_folder_of_another_project_is_not_swept(tmp_path, capsys):
    _transcript(tmp_path, "s.jsonl", _command_line("git push --force") + "\n")
    assert _sweep(tmp_path, capsys)[0] == 1
    projects = tmp_path / ".claude/projects"
    path = next(projects.rglob("*.jsonl"))
    path.parent.rename(projects / f"{str(tmp_path).replace('/', '-')}-NN-notes")
    code, out = _sweep(tmp_path, capsys)
    assert (code, out["transcripts"]) == (0, [])
