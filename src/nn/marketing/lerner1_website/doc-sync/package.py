"""Add the configured sync Worker to the regular Pages direct-upload package."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

folder = Path(__file__).resolve().parent
outputs = folder.parent / "build"
archive = outputs / "lerner1-doc-sync-pages.zip"
worker = (folder / "_worker.js").read_bytes()
if not worker.startswith(b"const PUBLISH_KEY_HASH"):
    raise ValueError("Build the biography Worker first")
with ZipFile(outputs / "lerner1-cloudflare-pages.zip") as static, ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
    for name in static.namelist():
        bundle.writestr(name, static.read(name))
    bundle.writestr("_worker.js", worker)
    bundle.write(folder / "_routes.json", "_routes.json")
with ZipFile(archive) as bundle:
    assert bundle.testzip() is None
print(archive)
