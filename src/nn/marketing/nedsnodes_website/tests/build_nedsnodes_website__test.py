"""A new Google Docs export must keep the two link fixes, or stop the build."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "build_nedsnodes_website.py"
INDEX = '<p>Index: <a href="https://docs.google.com/document/d/ID/edit">NN Home</a></p>'
TITLE = '<p class="c1 title">What is NedsNodes</p>'


def build(folder, body):
    shutil.copy(SCRIPT, folder)
    (folder / "layout.css").write_text("main{}")
    (folder / "google_docs_export.html").write_text(f'<style>.c1{{}}</style><body class="c5 doc-content">{body}</body>')
    run = subprocess.run([sys.executable, folder / SCRIPT.name], capture_output=True, text=True, check=False)
    page = folder / "index.html"
    return run, page.read_text() if page.exists() else None


def google_link(url, label="a link"):
    return f'<p><a href="https://www.google.com/url?q={url}&amp;sa=D">{label}</a></p>'


def test_links_are_rewritten(tmp_path):
    run, page = build(tmp_path, INDEX + TITLE + google_link("https://example.com/a") + '<a href="mailto:a@example.com">mail</a><a href="#h.1">section</a>')
    assert run.returncode == 0, run.stderr
    assert '<a href="https://github.com/nedsnodes/NN/blob/main/NN__AA.md">NN Home</a>' in page
    assert 'href="https://example.com/a"' in page
    assert 'href="mailto:a@example.com"' in page
    assert 'href="#h.1"' in page
    assert "google.com" not in page


@pytest.mark.parametrize(("url", "label"), [("http://x.py", "<span>blah.py</span>"), ("https://blah.py", "run blah.py")])
def test_blah_py_link_stops_the_build(tmp_path, url, label):
    run, page = build(tmp_path, INDEX + TITLE + google_link(url, label))
    assert run.returncode != 0
    assert "Remove the link on blah.py" in run.stderr
    assert page is None


def test_missing_title_or_index_link_stops_the_build(tmp_path):
    for number, body in enumerate((INDEX, "<p>Index</p>" + TITLE)):
        folder = tmp_path / str(number)
        folder.mkdir()
        run, page = build(folder, body)
        assert run.returncode != 0
        assert "Expected the" in run.stderr
        assert page is None
