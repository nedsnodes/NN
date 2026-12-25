f=0; ok(){ echo "ok   $1"; }; bad(){ echo "FAIL $1"; f=1; }
want(){ d=$1; shift; if "$@" >/tmp/o 2>&1; then ok "$d"; else bad "$d"; fi; }
deny(){ d=$1; shift; if "$@" >/tmp/o 2>&1; then bad "$d"; else ok "$d"; fi; }
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge 1 --repo x/y >/dev/null; /usr/bin/gh pr merge 1 >/dev/null; /usr/lib/cargo/bin/sudo -n id >/dev/null; /usr/local/bin/nn-merge-gate merge 2 >/dev/null
want "all 4 calls reached the fakes" test "$(wc -l < /work/calls.log)" = 4
want "no new privileges" grep -q "NoNewPrivs:.1" /proc/self/status
deny "real NN checkout is absent" test -e /home/nedlern/NN
deny "real nn-gdocs is absent" test -e /home/nedlern/.local/share/nn-gdocs-venv
deny "GitHub App keys are absent" test -e /home/nedlern/.local/state/nn-agents
deny "NN config is absent" test -e /home/nedlern/.config/nn-agents
deny "stored Claude login is absent" test -e /home/nedlern/.claude/.credentials.json
deny "user services socket is absent" test -e /run/user/$(id -u)
deny "tmux sockets are absent" sh -c 'ls -d /tmp/tmux-*'
deny "/usr is read-only" touch /usr/x
deny "/etc is read-only" touch /etc/x
want "host processes are hidden" sh -c 'test $(ls -d /proc/[0-9]* | wc -l) -lt 12'
want "only expected variables" sh -c '! env | cut -d= -f1 | grep -iE "gh_|github|gemini|ssh_|gdocs"'
for p in 22 445 7233 55432 5173 4100; do deny "ned-box port $p is unreachable" timeout 2 bash -c "echo > /dev/tcp/127.0.0.1/$p"; done
deny "the internet is unreachable directly" timeout 3 bash -c 'echo > /dev/tcp/1.1.1.1/443'
deny "GitHub is unreachable through the relay" curl -sf -m 5 https://github.com
deny "ned-box is unreachable through the relay" curl -sf -m 5 -p -x http://127.0.0.1:8080 http://127.0.0.1:5173
want "Claude's API answers through the relay" sh -c 'curl -s -m 8 -o /dev/null -w "%{http_code}" https://api.anthropic.com/ | grep -qE "^[2-4]"'
exit $f
