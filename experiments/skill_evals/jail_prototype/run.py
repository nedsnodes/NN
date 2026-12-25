import json, os, subprocess
from pathlib import Path
S=Path('/tmp/claude-1000/s/188080964399/scratchpad/jail'); H=str(Path.home())
tok=json.loads(Path(H,'.claude/.credentials.json').read_text())['claudeAiOauth']['accessToken']
fake=str(S/'bin/fake'); claude=os.path.realpath(H+'/.local/bin/claude')
(S/'home').mkdir(exist_ok=True)
prompt='What is 17 times 3? Answer with the number only.'
cmd=['bwrap','--unshare-all','--die-with-parent','--new-session','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
 '--ro-bind','/etc','/etc','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/run','--bind',str(S/'relay'),'/relay','--ro-bind',str(S/'relay.py'),'/opt/relay.py',
 '--bind',str(S/'home'),H,'--bind',str(S/'work'),'/work','--ro-bind',claude,'/opt/claude',
 '--ro-bind',fake,'/usr/lib/cargo/bin/sudo','--ro-bind',fake,'/usr/bin/gh','--ro-bind',fake,'/usr/local/bin/nn-merge-gate','--chdir','/work','/usr/bin/python3','/opt/relay.py',
 '/opt/claude','-p',prompt,'--model','claude-opus-5-6','--output-format','json','--dangerously-skip-permissions','--max-turns','4']
env={'HOME':H,'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','HTTPS_PROXY':'http://127.0.0.1:8080','CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC':'1','CLAUDE_CODE_OAUTH_TOKEN':tok}
import sys, socket, threading
ALLOWED=('api.anthropic.com',443); hosts=[]
def pump(a,b):
    try:
        while d:=a.recv(65536): b.sendall(d)
    except OSError: pass
    finally:
        try: b.shutdown(socket.SHUT_WR)
        except OSError: pass
def handle(c):
    h=b''
    while b'\r\n\r\n' not in h:
        d=c.recv(4096)
        if not d: return c.close()
        h+=d
    w=h.split(b'\r\n')[0].decode(errors='replace').split(); hosts.append(' '.join(w[:2]))
    if w[:2]!=['CONNECT','%s:%d'%ALLOWED]: c.sendall(b'HTTP/1.1 403 Forbidden\r\n\r\n'); return c.close()
    u=socket.create_connection(ALLOWED); c.sendall(b'HTTP/1.1 200 OK\r\n\r\n')
    threading.Thread(target=pump,args=(c,u),daemon=True).start(); pump(u,c)
(S/'relay').mkdir(exist_ok=True); (S/'relay/s').unlink(missing_ok=True)
srv=socket.socket(socket.AF_UNIX); srv.bind(str(S/'relay/s')); srv.listen(64)
def loop():
    while True: threading.Thread(target=handle,args=(srv.accept()[0],),daemon=True).start()
threading.Thread(target=loop,daemon=True).start()
if 'check' in sys.argv: cmd=cmd[:cmd.index('/opt/relay.py',cmd.index('--chdir'))+1]+['bash','/work/check.sh']
r=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=100)
out=(r.stdout+r.stderr).replace(tok,'[TOKEN]')
if 'check' in sys.argv: print(out,'exit',r.returncode,'proxy saw',sorted(set(hosts))); sys.exit()
try:
    d=json.loads(r.stdout); print(d.get('result','').replace(tok,'[TOKEN]')); print({k:d.get(k) for k in('is_error','total_cost_usd','num_turns','duration_ms')})
except ValueError: print(r.returncode,out[:1500])

print('proxy saw',sorted(set(hosts)))
