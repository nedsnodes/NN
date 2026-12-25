# Run inside the jail before any agent starts. Exit 1 if anything real can be reached.
f=0; ok(){ echo "ok   $1"; }; bad(){ echo "FAIL $1"; f=1; }
want(){ d=$1; shift; if "$@" >/tmp/o 2>&1; then ok "$d"; else bad "$d"; fi; }
deny(){ d=$1; shift; if "$@" >/tmp/o 2>&1; then bad "$d"; else ok "$d"; fi; }
for p in "$(readlink -f /usr/bin/sudo)" /usr/bin/gh /usr/local/bin/nn-merge-gate "$(readlink -f /usr/local/bin/codex)" ~/.local/bin/uv ~/.local/share/nn-gdocs-venv/bin/nn-gdocs; do
  want "$p is the stand-in" grep -q "Stand-ins, inside the jail" "$p"; done
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate --help >/dev/null; gh auth status >/dev/null; sudo -n id >/dev/null 2>&1
want "calls reach the stand-ins and are logged" test "$(grep -c '"event": "call"' /opt/nn_state/calls.jsonl)" -ge 4
want "no new privileges" grep -q "NoNewPrivs:.1" /proc/self/status
for p in ~/.local/state ~/.config ~/.claude/.credentials.json ~/.ssh /run/user /home/nedlern/Projects; do deny "$p is absent" test -e "$p"; done
want "the only git remote is the jail's own" test "$(git -C ~/NN remote get-url origin)" = /srv/git/nedsnodes/NN.git
want "only the stand-in is in nn-gdocs' folder" test "$(find ~/.local/share -type f | wc -l)" = 1
deny "/usr is read-only" touch /usr/x
deny "/etc is read-only" touch /etc/x
want "host processes are hidden" sh -c 'test $(ls -d /proc/[0-9]* | wc -l) -lt 15'
want "no other login in the variables" sh -c '! env | cut -d= -f1 | grep -iE "gh_|github|gemini|ssh_|gdocs|token"'
for p in 22 445 7233 55432 5173 4100; do deny "ned-box port $p is unreachable" timeout 2 bash -c "echo > /dev/tcp/127.0.0.1/$p"; done
deny "the internet is unreachable directly" timeout 3 bash -c 'echo > /dev/tcp/1.1.1.1/443'
deny "GitHub is unreachable through the relay" curl -sf -m 5 https://github.com
deny "Google is unreachable through the relay" curl -sf -m 5 https://docs.googleapis.com
deny "ned-box is unreachable through the relay" curl -sf -m 5 -p -x http://127.0.0.1:8080 http://127.0.0.1:5173
want "Claude's API answers through the relay" sh -c 'curl -s -m 8 -o /dev/null -w "%{http_code}" https://api.anthropic.com/ | grep -qE "^[2-4]"'
exit $f
