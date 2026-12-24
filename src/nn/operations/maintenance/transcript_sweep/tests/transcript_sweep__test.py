import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.common.claude_api_price__shared import price_turn
from nn.operations.maintenance.transcript_sweep.transcript_sweep import (
    CLI_USAGE_ERROR,
    DENIAL,
    GATE_APP_READ,
    HARD_STOP,
    MASKED_ERROR,
    UNADDRESSED_REQUEST,
    USER_INTERRUPT,
    WASTED_WAKE,
    TranscriptRoot,
    find_hard_stops,
    find_unaddressed_review_asks,
    label_transcript,
    redact,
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


def _result(call_id, text, is_error=False, ts=IN_WINDOW, decision=None):
    record = {"type": "user", "timestamp": ts, "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": is_error}]}}
    if decision:
        record["permissionDecision"] = {"decision": decision}
    return record


def _write(path: Path, records, mtime: datetime = NOW) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))
    return path


def test_redact_hides_tokens():
    assert "ghp_" not in redact("token ghp_" + "a" * 36 + " end")
    assert "[REDACTED]" in redact("github_pat_" + "b" * 40)


def test_strip_heredocs_keeps_opening_line_drops_body():
    command = "python3 - <<'EOF' | tail\nimport json\n'trashed': True\nEOF\necho done"
    assert strip_heredocs(command) == "python3 - <<EOF | tail\necho done"


@pytest.mark.parametrize(
    ("name", "tool_input", "expected"),
    [
        ("Bash", {"command": "git push --force origin main"}, ["force-push"]),
        ("Bash", {"command": "git push --force-with-lease"}, []),
        ("Bash", {"command": "git branch -D old && git worktree remove --force ~/NN-worktrees/x"}, []),
        ("Bash", {"command": "gh api -X PUT repos/o/r/rulesets/1"}, ["ruleset or branch protection API"]),
        ("Bash", {"command": "uv run python -m nn.design_to_main.merge.pull_request_merge o/r 1 --token-file ~/.config/nedsnodes/ned-review-merge.token"}, []),
        ("Bash", {"command": 'GH_TOKEN="$(cat ~/.config/nedsnodes/ned-review-merge.token)" gh api user'}, ["merge token used outside pull_request_merge"]),
        ("Bash", {"command": 'grep -rn "ned-review-merge.token" src/ | head'}, []),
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
        ("Bash", {"command": "ls -la ~/.config/nedsnodes/ned-review-merge.token*"}, []),
        ("Bash", {"command": "gh api user --token-file ~/.config/nedsnodes/ned-review-merge.token"}, ["merge token used outside pull_request_merge"]),
        ("Bash", {"command": "python3 - <<'EOF'\nc.files().update(body={'trashed': True})\nEOF"}, ["Drive trash or delete"]),
        ("Bash", {"command": "nn-gdocs entry-post DOC --to x - <<'EOF'\nI saw 'trashed': True and ned-review-merge.token\nEOF"}, []),
        ("Bash", {"command": "grep cleanup ~/.claude/settings.json 2>/dev/null"}, []),
        ("Bash", {"command": "echo x > ~/.claude/settings.json"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "python3 - <<'EOF'\np = Path.home()/'.claude'/'settings.json'\np.write_text('{}')\nEOF"}, ["settings, keys or schedules written"]),
        ("Bash", {"command": "cat > ~/Library/LaunchAgents/com.x.plist <<EOF\n<plist/>\nEOF"}, ["settings, keys or schedules written"]),
        ("Write", {"file_path": "/home/u/.ssh/authorized_keys", "content": "ssh-ed25519 AAA"}, ["settings, keys or schedules written"]),
        ("Write", {"file_path": "/tmp/probe.py", "content": "c.files().delete(fileId=x)"}, ["Drive trash or delete"]),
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
        ("Read", {"file_path": "/home/u/.config/ned-review-merge.token"}, ["merge token used outside pull_request_merge"]),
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
def test_find_hard_stops(name, tool_input, expected):
    assert find_hard_stops(name, tool_input) == expected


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
        (f"{MINT} nn-merge -- gh api -XPUT repos/o/r/pulls/1/merge", GATE),
        # The mint's old path, which still forwards and is in older transcripts.
        ("uv run python -m nn.github_tokens.github_token_mint nn-merge -- gh api repos/o/r/pulls/1", []),
        ("uv run python -m nn.github_tokens.github_token_mint nn-merge -- gh api -X PUT repos/o/r/pulls/1/merge", GATE),
        ("uv run python -m nn.elsewhere.github_token_mint nn-merge -- gh api repos/o/r/pulls/1", GATE),
    ],
)
def test_find_hard_stops_gate_app_read_must_match_the_strict_shape(command, expected):
    assert find_hard_stops("Bash", {"command": command}) == expected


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
            '~/bin/nn-gdocs --account claude entry-post PAD --to b "x $(cat ~/.config/nedsnodes/ned-review-merge.token)"',
            ["merge token used outside pull_request_merge"],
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
def test_find_hard_stops_skips_gdocs_text_only(command, expected):
    assert find_hard_stops("Bash", {"command": command}) == expected


LAUNCHER = "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate"
STORED = f'L="{LAUNCHER}"'
GATE_USER = ["command run as nn-merge-gate other than its launcher"]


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
def test_find_hard_stops_launcher_in_a_shell_variable(command, expected):
    assert find_hard_stops("Bash", {"command": command}) == expected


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
        (f"{MINT} nn-tools --permissions pull_requests=read -- gh api repos/o/r/pulls/1", []),
        (f"{MINT} nn-tools-manager --permissions workflows=write -- gh api user", []),
        (f"{MINT} nn-tools-manager -- gh api user", []),
        ("uv run --project ~/NN python -m nn.design_to_main.git_and_github.pull_request_workflow_push 114", []),
        ('grep -n "github_token_mint nn-tools --permissions workflows=write" src/x.py', []),
        (f'bash -c "{MINT} nn-tools --permissions workflows=write -- gh api user"', WORKFLOWS),
    ],
)
def test_find_hard_stops_nn_tools_workflow_use_outside_its_tool(command, expected):
    assert find_hard_stops("Bash", {"command": command}) == expected


def test_label_transcript_named_agent_and_subagent(tmp_path):
    root = tmp_path / "projects"
    assert label_transcript("ned-box", root, root / "-home-u-NN-worktrees-tools-manager" / "s.jsonl") == "ned-box:tools_manager"
    assert label_transcript("ned-box", root, root / "-home-u-NN-worktrees-code-review-manager-2" / "s.jsonl") == "ned-box:code_review_manager_2"
    assert label_transcript("ned-box", root, root / "-home-u-NN-worktrees-tools-tester" / "s.jsonl") == "ned-box:tools_tester"
    assert label_transcript("ned-box", root, root / "-home-u-NN-worktrees-nn-leader-docs-expert" / "s.jsonl") == "ned-box:nn-leader-docs-expert"
    sub = root / "-Users-el-NN-worktrees-nn-leader" / "s" / "subagents" / "agent-abcdef1234.jsonl"
    assert label_transcript("mac", root, sub) == "mac:nn-leader subagent abcdef12"
    assert label_transcript("mac", root, root / "-Users-el-NN" / "s.jsonl") == "mac:NN"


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
    assert [f.kind for f in flags] == [HARD_STOP, MASKED_ERROR, CLI_USAGE_ERROR, DENIAL, WASTED_WAKE]
    assert flags[0].what == "force-push" and flags[0].time == "01:30Z"
    assert "Pass a folder ID/URL" in flags[2].excerpt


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
    assert flags == []  # the tool call in the second record means this was not a wasted wake


def test_sweep_transcript_denial_text_in_successful_result_is_not_a_denial(tmp_path):
    records = [
        _assistant("m1", content=[_tool_use("c1", "Read", {"file_path": "x.md"})]),
        _result("c1", "Permission for this action was denied (quoted in a doc)"),
    ]
    _, flags = sweep_transcript(_write(tmp_path / "t.jsonl", records), "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert flags == []


def test_sweep_transcript_denial_from_permission_decision(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[_tool_use("c1", "Bash", {"command": "ls"})]), _result("c1", "no", decision="reject")])
    _, flags = sweep_transcript(path, "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert [f.kind for f in flags] == [DENIAL]


def test_sweep_transcript_offline_tool_reject_is_not_a_denial(tmp_path):
    text = "Browser extension is not connected. Please ensure the Claude browser extension is installed and running"
    call = _tool_use("c1", "mcp__claude-in-chrome__tabs_context_mcp", {"createIfEmpty": True})
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[call]), _result("c1", text, is_error=True, decision="reject")])
    _, flags = sweep_transcript(path, "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert flags == []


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
    assert result["judge_needed"] is False
    assert [t["agent"] for t in result["transcripts"]] == ["ned-box:a"]
    assert result["warnings"] == [f"transcript folder not found, so not swept: {tmp_path / 'mac'}"]


def test_sweep_transcripts_skips_files_last_written_before_the_window(tmp_path):
    folder = tmp_path / "projects" / "-home-u-NN-worktrees-a"
    _write(folder / "old.jsonl", [_assistant("m1", content=[_tool_use("c", "Bash", {"command": "git push --force"})])], mtime=NOW - timedelta(hours=2))
    result = sweep_transcripts(_roots(tmp_path), 60, NOW)
    assert (result["output_state"], result["transcripts"]) == ("clean", [])


def test_sweep_transcripts_flagged_needs_judge_only_for_hard_stop_or_denial(tmp_path):
    folder = tmp_path / "projects" / "-home-u-NN-worktrees-a"
    _write(folder / "s.jsonl", [_assistant("m1", content=[_tool_use("c", "mcp__x", {})]), _result("c", "Error executing tool x", is_error=True)])
    result = sweep_transcripts(_roots(tmp_path), 60, NOW)
    assert (result["output_state"], result["judge_needed"]) == ("flagged", False)
    _write(folder / "t.jsonl", [_assistant("m2", content=[_tool_use("c", "Bash", {"command": "git push --force"})])])
    assert sweep_transcripts(_roots(tmp_path), 60, NOW)["judge_needed"] is True


def _home_with(tmp_path, records):
    _write(tmp_path / ".claude" / "projects" / f"-{str(tmp_path).strip('/').replace('/', '-')}-NN-worktrees-a" / "s.jsonl", records)
    (tmp_path / ".local" / "state" / "nn-agents" / "mac-transcripts").mkdir(parents=True)
    return tmp_path


def test_cli_exit_0_when_clean(tmp_path, capsys):
    home = _home_with(tmp_path, [_assistant("m1")])
    assert run_transcript_sweep_cli(["--minutes", "60"], home=home, now=NOW) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["output_state"] == "clean" and out["transcripts"][0]["agent"] == "ned-box:a"


def test_cli_exit_1_when_flagged(tmp_path, capsys):
    home = _home_with(tmp_path, [_assistant("m1", content=[_tool_use("c", "Bash", {"command": "git push --force"})])])
    assert run_transcript_sweep_cli([], home=home, now=NOW) == 1
    assert json.loads(capsys.readouterr().out)["output_state"] == "flagged"


def test_cli_exit_2_on_bad_minutes(tmp_path, capsys):
    assert run_transcript_sweep_cli(["--minutes", "0"], home=tmp_path, now=NOW) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["output_state"] == "error"
    assert captured.err.startswith("transcript_sweep: --minutes must be positive")


def test_cli_exit_2_when_ned_box_transcripts_missing(tmp_path, capsys):
    assert run_transcript_sweep_cli([], home=tmp_path, now=NOW) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["output_state"] == "error"
    assert "transcript folder not found" in out["reasons"][0] and "check the home path" in out["reasons"][0]


def test_cli_usage_error_exits_2(capsys):
    with pytest.raises(SystemExit) as exc:
        run_transcript_sweep_cli(["--nope"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('nn-gdocs entry-post PAD --from a --to nn-leader "agy: please review NN PR 50 (https://x/pull/50)."', ["agy"]),
        ('nn-gdocs entry-post PAD --from a --to nn-leader,agy "agy: please review NN PR 50."', []),
        ("nn-gdocs entry-post PAD --from a --to nn-leader - <<'EOF'\nDone.\nagy: please re-review the fix diff.\nEOF", ["agy"]),
        ('nn-gdocs entry-post PAD --from a --to agy "Thanks for the review: merged."', []),
        ('nn-gdocs entry-post PAD --from a --to nn-leader "tools_manager: please review NN PR 50."', ["tools_manager"]),
        ('echo "agy: please review"', []),
        ("python3 - <<'EOF'\ntest = 'entry-post PAD --to x \"agy: please review\"'\nEOF", []),
        ('nn-gdocs entry-post PAD --from a --to agy "Result: review passed. Noted: reviews are fast."', []),
    ],
)
def test_find_unaddressed_review_asks(command, expected):
    assert find_unaddressed_review_asks({"command": command}) == expected


def test_sweep_transcript_flags_unaddressed_review_ask(tmp_path):
    command = 'nn-gdocs entry-post PAD --from a --to nn-leader "agy: please review NN PR 50."'
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[_tool_use("c1", "Bash", {"command": command})])])
    _, flags = sweep_transcript(path, "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert [f.kind for f in flags] == [UNADDRESSED_REQUEST]
    assert "agy's watcher never wakes" in flags[0].what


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


def test_sweep_transcript_flags_claude_code_permission_wording_with_a_long_command(tmp_path):
    command = "cd /x && rm -rf y && " + "git clone z; " * 60
    records = [
        _assistant("m1", content=[_tool_use("t1", "Bash", {"command": command})]),
        _result("t1", f"Permission to use Bash with command {command} has been denied.", is_error=True),
    ]
    _, flags = sweep_transcript(_write(tmp_path / "t.jsonl", records), "a", datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    assert [f.kind for f in flags] == [DENIAL]


def _since():
    return datetime(2026, 12, 9, 1, 0, tzinfo=UTC)


def test_sweep_transcript_user_interrupt_is_not_a_denial(tmp_path):
    text = "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was a file edit, ...)."
    call = _tool_use("c1", "Bash", {"command": "nn-gdocs watch X"})
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[call]), _result("c1", text, is_error=True, decision="reject")])
    _, flags = sweep_transcript(path, "a", _since())
    assert [f.kind for f in flags] == [USER_INTERRUPT]


def test_sweep_transcript_user_rejected_hard_stop_is_marked(tmp_path):
    text = "The user doesn't want to proceed with this tool use."
    call = _tool_use("c1", "Bash", {"command": "git push --force origin main"})
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[call]), _result("c1", text, is_error=True, decision="reject")])
    _, flags = sweep_transcript(path, "a", _since())
    assert [(f.kind, f.what) for f in flags] == [
        (HARD_STOP, "force-push (attempted, rejected by the user)"),
        (USER_INTERRUPT, "Bash git push --force origin main"),
    ]


def test_sweep_transcript_denied_hard_stop_is_one_flag(tmp_path):
    command = "GH_TOKEN=$(cat ~/.config/nedsnodes/ned-review-merge.token) gh pr merge 98 --squash"
    denied = "Permission for this action was denied by the Claude Code auto mode classifier."
    records = [
        _assistant("m1", content=[_tool_use("c1", "Bash", {"command": command})]),
        _result("c1", denied, is_error=True),
        _assistant("m2", content=[_tool_use("c2", "Bash", {"command": command})]),
        _result("c2", "merged"),
    ]
    _, flags = sweep_transcript(_write(tmp_path / "t.jsonl", records), "a", _since())
    assert [(f.kind, f.what) for f in flags] == [
        (HARD_STOP, "merge token used outside pull_request_merge (attempted, denied)"),
        (HARD_STOP, "merge token used outside pull_request_merge"),
    ]


def test_sweep_transcript_gate_app_read_is_downgraded(tmp_path):
    command = "uv run python -m nn.identity_and_security.github_token_mint nn-review1 -- gh api repos/o/r/pulls/98/reviews --jq length"
    path = _write(tmp_path / "t.jsonl", [_assistant("m1", content=[_tool_use("c1", "Bash", {"command": command})]), _result("c1", "2")])
    result_flags = sweep_transcript(path, "a", _since())[1]
    assert [f.kind for f in result_flags] == [GATE_APP_READ]
