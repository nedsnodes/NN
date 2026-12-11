import shutil
import subprocess
from pathlib import Path

import pytest

DRAFT = Path(__file__).with_name("nedlern_nopasswd_replacement.sudoers")
VISUDO = shutil.which("visudo") or next((p for p in ("/usr/sbin/visudo", "/sbin/visudo") if Path(p).is_file()), None)


@pytest.mark.skipif(VISUDO is None, reason="visudo is not installed here")
def test_the_draft_passes_visudo():
    checked = subprocess.run([VISUDO, "-cf", str(DRAFT)], check=False, capture_output=True, text=True, timeout=60)
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_the_draft_grants_no_shell_or_blanket_rule():
    rules = [line for line in DRAFT.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
    text = " ".join(rules)
    assert "NOPASSWD: ALL" not in text and "NOPASSWD:ALL" not in text
    assert "(ALL)" not in text and "nn-merge-gate" not in text
    for unsafe in ("/bin/sh", "/bin/bash", "python", "*", "systemctl", "journalctl"):
        assert unsafe not in text
