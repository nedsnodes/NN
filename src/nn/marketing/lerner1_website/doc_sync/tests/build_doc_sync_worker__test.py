"""A test build must not overwrite the production key's hash, which the next release reuses."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parent.parent.parent
TEST_HASH = hashlib.sha256(b"0" * 64).hexdigest()
PRODUCTION_HASH = hashlib.sha256(b"1" * 64).hexdigest()
NEW_KEY_HASH = hashlib.sha256(b"2" * 64).hexdigest()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize(
    ("old_hash", "arguments", "succeeds", "new_hash"),
    [
        (None, [], True, TEST_HASH),
        (TEST_HASH, [], True, TEST_HASH),
        (PRODUCTION_HASH, [], False, PRODUCTION_HASH),
        (PRODUCTION_HASH, ["--reuse-verifier"], True, PRODUCTION_HASH),
        (TEST_HASH, ["--reuse-verifier"], False, TEST_HASH),
        (None, ["--reuse-verifier"], False, None),
        (PRODUCTION_HASH, ["key.txt"], True, NEW_KEY_HASH),
    ],
)
def test_production_hash_is_kept(tmp_path, old_hash, arguments, succeeds, new_hash):
    doc_sync, public = tmp_path / "doc_sync", tmp_path / "public"
    doc_sync.mkdir()
    public.mkdir()
    for name in ("build_doc_sync_worker.mjs", "worker.mjs", "Code.gs", "doc_content.json"):
        shutil.copy(SITE / "doc_sync" / name, doc_sync)
    shutil.copy(SITE / "pages/index.html", public)
    (tmp_path / "key.txt").write_text("2" * 64)
    worker = doc_sync / "_worker.js"
    old_worker = f'const PUBLISH_KEY_HASH = "{old_hash}";'
    if old_hash:
        worker.write_text(old_worker)
    run = subprocess.run(["node", doc_sync / "build_doc_sync_worker.mjs", *arguments], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert (run.returncode == 0) == succeeds, run.stderr
    if succeeds:
        assert worker.read_text().startswith(f'const PUBLISH_KEY_HASH = "{new_hash}";')
        assert "export default" in worker.read_text()
    else:
        assert (worker.read_text() if worker.exists() else None) == (old_worker if old_hash else None)
    if old_hash == PRODUCTION_HASH and not arguments:
        assert "Add --reuse-verifier" in run.stderr
