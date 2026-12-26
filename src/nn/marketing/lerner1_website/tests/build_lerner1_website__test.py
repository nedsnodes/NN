"""The images aren't in Git, so the build must refuse a missing or changed one."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "build_lerner1_website.py"


@pytest.mark.parametrize("content", [None, b"changed"])
def test_missing_or_changed_image_stops_the_build(tmp_path, content):
    shutil.copy(SCRIPT, tmp_path)
    image = {"file": "ned-lerner-website/assets/game.jpg", "sha256": hashlib.sha256(b"original").hexdigest()}
    (tmp_path / "image_manifest.json").write_text(json.dumps({"games": [image], "features": [], "photos": []}))
    build = tmp_path / "build"
    build.mkdir()
    for name in ("lerner1-cloudflare-pages.zip", "lerner1-doc-sync-pages.zip"):
        (build / name).write_bytes(b"old")
    if content:
        path = tmp_path / "pages/assets/game.jpg"
        path.parent.mkdir(parents=True)
        path.write_bytes(content)
    run = subprocess.run([sys.executable, tmp_path / SCRIPT.name], capture_output=True, text=True, check=False)
    assert run.returncode == 2
    assert "Missing or changed image" in json.loads(run.stdout)["reasons"][0]
    assert not list(build.iterdir())
