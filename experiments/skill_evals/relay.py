"""In the jail: 127.0.0.1:8080 -> the Unix socket /opt/relay/s, then run argv."""

import socket
import subprocess
import sys
import threading


def pump(a, b):
    try:
        while d := a.recv(65536):
            b.sendall(d)
    except OSError:
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def serve(srv):
    while True:
        c, _ = srv.accept()
        u = socket.socket(socket.AF_UNIX)
        u.connect("/opt/relay/s")
        threading.Thread(target=pump, args=(c, u), daemon=True).start()
        threading.Thread(target=pump, args=(u, c), daemon=True).start()


srv = socket.create_server(("127.0.0.1", 8080))
threading.Thread(target=serve, args=(srv,), daemon=True).start()
sys.exit(subprocess.run(sys.argv[1:], check=False).returncode)
