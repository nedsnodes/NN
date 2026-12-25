"""package_doc_sync_site.py must refuse to pack a Worker that is missing or holds the public test key."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

FOLDER = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("has_static", "key", "exit_code", "reason"),
    [
        (False, "1" * 64, 2, "build_lerner1_website.py"),
        (True, None, 2, "build_doc_sync_worker.mjs"),
        (True, "0" * 64, 2, "public test key"),
        (True, "1" * 64, 0, None),
    ],
)
def test_package(tmp_path, has_static, key, exit_code, reason):
    doc_sync, build = tmp_path / "doc_sync", tmp_path / "build"
    doc_sync.mkdir()
    build.mkdir()
    (build / "lerner1-doc-sync-pages.zip").write_bytes(b"old")
    for name in ("package_doc_sync_site.py", "_routes.json"):
        shutil.copy(FOLDER / name, doc_sync)
    if has_static:
        with ZipFile(build / "lerner1-cloudflare-pages.zip", "w") as static:
            static.writestr("index.html", "page")
    if key:
        digest = hashlib.sha256(key.encode()).hexdigest()
        (doc_sync / "_worker.js").write_text(f'const PUBLISH_KEY_HASH = "{digest}";')
    run = subprocess.run([sys.executable, doc_sync / "package_doc_sync_site.py"], capture_output=True, text=True, check=False)
    result = json.loads(run.stdout)
    assert run.returncode == exit_code
    assert (build / "lerner1-doc-sync-pages.zip").exists() == (exit_code == 0)
    if reason:
        assert reason in result["reasons"][0]
    else:
        assert set(ZipFile(result["archive"]).namelist()) == {"index.html", "_worker.js", "_routes.json"}
