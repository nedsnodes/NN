"""atomic_file_write__common: a file is replaced whole or not at all, and a failed write leaves nothing behind."""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

import pytest

from nn.common.atomic_file_write__common import write_file_atomically

WRITE_ON_A_FULL_DISK = """
import resource, sys
from pathlib import Path
from nn.common.atomic_file_write__common import write_file_atomically
resource.setrlimit(resource.RLIMIT_FSIZE, (50_000, 50_000))  # a longer file fails partway, as on a full disk
try:
    write_file_atomically(Path(sys.argv[1]), "new" * 100_000, 0o600)
except OSError:
    sys.exit(7)
"""


def get_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_the_file_is_replaced_whole_and_gets_its_mode(tmp_path: Path) -> None:
    path = tmp_path / "new" / "folder" / "file.txt"
    write_file_atomically(path, "old é\n", 0o600)
    assert [get_mode(path.parent), get_mode(path)] == [0o700, 0o600]
    path.parent.chmod(0o755)  # a folder that is there already keeps its mode
    with path.open(encoding="utf-8") as reader:  # it opened the file before the change, and reads it after
        write_file_atomically(path, "new 😀\n", 0o666)
        assert reader.read() == "old é\n"
    assert path.read_bytes() == "new 😀\n".encode()
    assert [get_mode(path.parent), get_mode(path)] == [0o755, 0o666]
    assert list(path.parent.iterdir()) == [path]


def test_a_write_that_fails_leaves_the_old_file_and_no_other(tmp_path: Path) -> None:
    path = tmp_path / "file.txt"
    path.write_text("old")
    path.chmod(0o640)
    with pytest.raises(UnicodeEncodeError):
        write_file_atomically(path, "new" * 100_000 + "\udcff", 0o600)
    assert subprocess.run([sys.executable, "-c", WRITE_ON_A_FULL_DISK, str(path)], check=False).returncode == 7
    assert (path.read_text(), get_mode(path)) == ("old", 0o640)
    folder = tmp_path / "a_folder"
    folder.mkdir()
    with pytest.raises(OSError):
        write_file_atomically(folder, "new", 0o600)
    assert sorted(tmp_path.iterdir()) == [folder, path]
