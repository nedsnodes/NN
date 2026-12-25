"""Publish the Google Docs HTML export with a pageless layout."""

import re
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
REPOSITORY = "https://github.com/nedsnodes/NN"
DOCS_INDEX = f"{REPOSITORY}/blob/main/NN__AA.md"

source = (ROOT / "google_docs_export.html").read_text()
stylesheet = re.search(r"<style\b[^>]*>(.*?)</style>", source, re.DOTALL)
article = re.search(r'<body\b[^>]*\bclass="([^"]+)"[^>]*>(.*?)</body>', source, re.DOTALL)
if not stylesheet or not article:
    raise ValueError("Expected a Google Docs HTML export with a stylesheet and article")

body_class, body = article.groups()
title_paragraph = re.search(r'<p\b[^>]*\bclass="[^"]*\btitle\b[^"]*"[^>]*>(.*?)</p>', body, re.DOTALL)
index_paragraph = re.match(r"\s*<p\b[^>]*>(.*?)</p>", body, re.DOTALL)


def visible_text(markup):
    return " ".join(unescape(re.sub(r"<[^>]+>", "", markup)).split())


if not title_paragraph or not index_paragraph:
    raise ValueError("Expected the document title and the index paragraph")
index_anchor = re.search(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>(.*?)</a>', index_paragraph[1], re.DOTALL)
if not index_anchor or visible_text(index_anchor[2]) != "NN Home":
    raise ValueError("Expected the NN Home link in the index paragraph")
title = visible_text(title_paragraph[1])
index_href = index_anchor[1]


def public_href(attribute):
    original = attribute[1]
    href = unescape(original)
    if original == index_href:
        href = DOCS_INDEX
    else:
        parsed = urlsplit(href)
        if parsed.hostname == "www.google.com" and parsed.path == "/url":
            href = parse_qs(parsed.query)["q"][0]
    # Google Docs made this link by itself, and it doesn't open.
    if urlsplit(href).hostname == "x.py":
        raise ValueError("Remove the link on blah.py in the Google Doc, then save a new export")
    if urlsplit(href).scheme not in ("https", "http"):
        raise ValueError("Expected an HTTP or HTTPS link in the Google Docs export")
    return f'href="{escape(href, quote=True)}"'


body = re.sub(r'href="([^"]+)"', public_href, body).strip()
# Prefer installed copies of the fonts named by the document.
css = re.sub(r"@import\s+url\([^)]*\);", "", stylesheet[1])
css = re.sub(r'font-family:("(?:Arial|Helvetica Neue)")', r"font-family:\1, Arial, sans-serif", css)
css += "\n\n" + (ROOT / "layout.css").read_text()

github_link = f'<a class="repo-link" href="{REPOSITORY}">GitHub repository</a>'
page = f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="canonical" href="https://nedsnodes.com/">
  <title>{escape(title)}</title>
  <link rel="stylesheet" href="/style.css">
</head>
<body class="{escape(body_class, quote=True)}">
  <header class="repo-link-row">{github_link}</header>
  <main>
    <article aria-label="{escape(title, quote=True)}">
{body}
    </article>
  </main>
  <footer class="repo-link-row">{github_link}</footer>
</body>
</html>
'''
(ROOT / "index.html").write_text(page)
(ROOT / "public").mkdir(exist_ok=True)
(ROOT / "public/style.css").write_text(css.strip() + "\n")
