"""Sessions that listen on a real messaging socket, for the tests of what send_named_agent_message writes to it."""

import json
import os
import socket
import tempfile
import threading
import uuid
from pathlib import Path

LAST_CONNECTION = b"the test's own last connection"


class ListeningSession:
    """A live session of this agent: Claude Code's file in the sessions folder, and a socket that goes on accepting until the session ends."""

    def __init__(self, sessions_folder: Path, name: str, **fields) -> None:
        self._folder = tempfile.TemporaryDirectory()  # a socket's path must be short, and pytest's tmp_path may not be
        self.path = str(Path(self._folder.name) / "socket")
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(self.path)
        self._listener.listen(64)
        self.lines: list[bytes] = []  # what each connection with data brought
        self.got_a_line, self._is_done = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()
        sessions_folder.mkdir(parents=True, exist_ok=True)
        self.file = sessions_folder / f"{name}.json"
        record = {"name": name, "sessionId": str(uuid.uuid4()), "status": "idle", "entrypoint": "cli", "messagingSocketPath": self.path, **fields}
        half_written = self.file.with_suffix(".new")
        half_written.write_text(json.dumps(record))
        os.replace(half_written, self.file)

    def _accept(self) -> None:
        while not self._is_done.is_set():
            connection, _ = self._listener.accept()
            with connection:
                connection.settimeout(10)
                data = b""
                try:
                    while part := connection.recv(65_536):
                        data += part
                except OSError as error:
                    data += f" [the connection broke: {error!r}]".encode()
            if data == LAST_CONNECTION:
                self._is_done.set()
            elif data:
                self.lines.append(data)
                self.got_a_line.set()

    def end(self) -> list[bytes]:
        """Ends the session. Returns what each connection with data brought, after all the connections before this moment were read."""
        if not self._is_done.is_set():
            with socket.socket(socket.AF_UNIX) as last:
                last.connect(self.path)
                last.sendall(LAST_CONNECTION)
            assert self._is_done.wait(20), "a connection stayed open"
        self._thread.join(5)
        self._listener.close()
        self.file.unlink(missing_ok=True)
        self._folder.cleanup()
        return self.lines

    def end_after_one_line(self) -> dict:
        """Ends the session, which got exactly one line. Returns the JSON object in it."""
        [line] = self.end()
        assert line.endswith(b"\n") and line.count(b"\n") == 1
        return json.loads(line.decode("utf-8"))
