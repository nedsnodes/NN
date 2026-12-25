"""Add the configured sync Worker to the regular Pages direct-upload package."""

import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

folder = Path(__file__).resolve().parent
outputs = folder.parent / "build"
archive = outputs / "lerner1-doc-sync-pages.zip"
static_archive = outputs / "lerner1-cloudflare-pages.zip"
for path, command in ((static_archive, "uv run python prepare.py"), (folder / "_worker.js", "node doc_sync/prepare.mjs KEY_FILE")):
    if not path.exists():
        print(json.dumps({"output_state": "error", "reasons": [f"{path.name} is missing. Run {command} first."]}))
        sys.exit(2)
worker = (folder / "_worker.js").read_bytes()
if not worker.startswith(b"const PUBLISH_KEY_HASH"):
    print(json.dumps({"output_state": "error", "reasons": ["Build the biography Worker first."]}))
    sys.exit(2)
# prepare.mjs uses this key when it is given none. Anyone can read it here, so its Worker must never be deployed.
TEST_KEY_HASH = hashlib.sha256(b"0" * 64).hexdigest()
if TEST_KEY_HASH.encode() in worker:
    print(json.dumps({"output_state": "error", "reasons": ["This Worker holds the public test key. Build it again with the private key file."]}))
    sys.exit(2)
with ZipFile(static_archive) as static, ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
    for name in static.namelist():
        bundle.writestr(name, static.read(name))
    bundle.writestr("_worker.js", worker)
    bundle.write(folder / "_routes.json", "_routes.json")
print(json.dumps({"output_state": "ok", "archive": str(archive)}))
