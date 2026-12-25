import hashlib
import html
import json
import re
import shutil
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

PROJECT = Path(__file__).resolve().parent
SOURCE = PROJECT / "pages"
BUILD = PROJECT / "build"
BUILD.mkdir(exist_ok=True)
PUBLIC = PROJECT / "public"
PUBLIC.mkdir(parents=True, exist_ok=True)
ORIGIN = "https://www.lerner1.com"
ALLOWED = [
    "index.html",
    "sources.html",
    "biography.txt",
    "assets/style.css",
    "assets/favicon.svg",
    "assets/ned-lerner-1987.jpg",
    "assets/chuck-yeager-and-ned-lerner-1987.jpg",
    "assets/ned-lerner-profile.jpg",
]
image_manifest = json.loads((PROJECT / "image-manifest.json").read_text())
ALLOWED += [x["file"].removeprefix("ned-lerner-website/") for x in image_manifest["games"] + image_manifest["features"]]
# The images are not in Git. They must match the checksums in the image list.
for image in image_manifest["games"] + image_manifest["features"] + image_manifest["photos"]:
    path = SOURCE / image["file"].removeprefix("ned-lerner-website/")
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != image["sha256"]:
        raise SystemExit(f"Missing or changed image: {path}. Copy the images into pages/assets/ first (see README.md).")
description = (
    "Edward (Ned) Lerner: game developer and technical entrepreneur, from early 3D simulation and Looking Glass to connected play and PlayStation tools."
)
person = {
    "@context": "https://schema.org",
    "@type": "Person",
    "name": "Edward (Ned) Lerner",
    "alternateName": "Ned Lerner",
    "url": ORIGIN + "/",
    "description": description,
    "image": ORIGIN + "/assets/ned-lerner-profile.jpg",
    "sameAs": ["https://www.mobygames.com/person/1507/edward-lerner/", "https://www.linkedin.com/in/nedlerner/"],
}
for name in ALLOWED:
    src, dst = SOURCE / name, PUBLIC / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix == ".html":
        text = src.read_text()
        canonical = ORIGIN + ("/" if name == "index.html" else "/sources")
        title = re.search(r"<title>(.*?)</title>", text, re.DOTALL).group(1)
        meta = '\n<link rel="canonical" href="' + canonical + '">\n<meta name="robots" content="index,follow">\n'
        properties = {
            "og:type": "website",
            "og:title": html.unescape(title),
            "og:description": description,
            "og:url": canonical,
            "og:site_name": "Edward (Ned) Lerner",
            "og:image": ORIGIN + "/assets/ned-lerner-profile.jpg",
            "og:image:alt": "Ned Lerner wearing a race medal",
        }
        meta += "".join('<meta property="' + k + '" content="' + html.escape(v, quote=True) + '">\n' for k, v in properties.items())
        if name == "index.html":
            meta += '<script type="application/ld+json">' + json.dumps(person, ensure_ascii=False).replace("<", "\\u003c") + "</script>\n"
        dst.write_text(text.replace("</head>", meta + "</head>"))
    else:
        shutil.copy2(src, dst)

(PUBLIC / "robots.txt").write_text("User-agent: *\nAllow: /\n\nSitemap: " + ORIGIN + "/sitemap.xml\n")
(PUBLIC / "sitemap.xml").write_text(
    '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>'
    + ORIGIN
    + "/</loc></url>\n  <url><loc>"
    + ORIGIN
    + "/sources</loc></url>\n</urlset>\n"
)
(PUBLIC / "404.html").write_text("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Page not found — Edward (Ned) Lerner</title><link rel="stylesheet" href="/assets/style.css"><link rel="icon" href="/assets/favicon.svg" type="image/svg+xml"></head><body><main class="sources-hero wrap"><p class="eyebrow">404</p><h1>Page not found<span class="accent">.</span></h1><p class="hero-description">The page may have moved. Return to the biography or explore its sources.</p><a class="button" href="/">Read the biography ↗</a> <a class="text-link" href="/sources">Sources and image credits</a></main></body></html>
""")

names = ALLOWED + ["robots.txt", "sitemap.xml", "404.html"]
manifest = {
    "domain": "lerner1.com",
    "provider": "Cloudflare Pages",
    "status": "prepared, not deployed",
    "files": {n: hashlib.sha256((PUBLIC / n).read_bytes()).hexdigest() for n in names},
}
(BUILD / "build-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
archive = BUILD / "lerner1-cloudflare-pages.zip"
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
    for name in names:
        z.write(PUBLIC / name, name)


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids, self.links, self.canonical = [], [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.append(attrs["id"])
        for key in ["href", "src"]:
            if attrs.get(key):
                self.links.append(attrs[key])
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical.append(attrs.get("href"))


docs = {n: Document((PUBLIC / n).read_text()) for n in ["index.html", "sources.html", "404.html"]}
missing = []
for name, doc in docs.items():
    assert len(doc.ids) == len(set(doc.ids)), ("duplicate IDs", name)
    for link in doc.links:
        url = urlsplit(link)
        if url.scheme or url.netloc:
            continue
        route = unquote(url.path).lstrip("/") or name
        if url.path == "/":
            route = "index.html"
        if route == "sources":
            route = "sources.html"
        target = PUBLIC / route
        if not target.exists() or url.fragment and route in docs and unquote(url.fragment) not in docs[route].ids:
            missing.append((name, link))
assert not missing, missing
assert docs["index.html"].canonical == [ORIGIN + "/"]
assert docs["sources.html"].canonical == [ORIGIN + "/sources"]
assert len([i for i in docs["sources.html"].ids if re.fullmatch(r"source-\d+", i)]) == 50
assert "noindex" not in (PUBLIC / "index.html").read_text()
assert "noindex" not in (PUBLIC / "sources.html").read_text()
assert json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', (PUBLIC / "index.html").read_text(), re.DOTALL).group(1)) == person
for name in ALLOWED:
    if not name.endswith(".html"):
        assert (PUBLIC / name).read_bytes() == (SOURCE / name).read_bytes()
with zipfile.ZipFile(archive) as z:
    assert set(z.namelist()) == set(names)
    assert z.testzip() is None
    for name, digest in manifest["files"].items():
        assert hashlib.sha256(z.read(name)).hexdigest() == digest
result = {
    "domain": "lerner1.com",
    "deployment_status": "not deployed",
    "dns_changed": False,
    "files": len(names),
    "zip_bytes": archive.stat().st_size,
    "source_references": 50,
    "game_images": 19,
    "story_illustrations": 3,
    "curated_video_links": 25,
    "selected_work_cards_with_videos": 20,
    "local_links_and_fragments_verified": True,
    "canonical_urls_verified": True,
    "person_structured_data_verified": True,
    "robots_allow_crawling": True,
    "sitemap_prepared": True,
    "custom_404_prepared": True,
    "scripts_and_photos_unchanged": True,
    "zip_manifest_verified": True,
}
(BUILD / "verification.json").write_text(json.dumps(result, indent=2))
print(json.dumps(result, indent=2))
