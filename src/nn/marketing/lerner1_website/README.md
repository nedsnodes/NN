# Lerner1.com

The layout and sync code for the biography at https://www.lerner1.com/. How to release it: website_publishing__runbook in the NN Drive folder.

- `pages/`: the page source. The live biography text comes from a Google Doc; the text here is the fallback, copied from the live site on December 24, 2026.
- `image_manifest.json`: every image, with its checksum, and the origin and credit of the game art. The images are kept out of Git because much of the art is copyrighted: copy them into `pages/assets/` before you build. marketing_manager has the set.
- `build_lerner1_website.py`: builds `public/` and `build/lerner1-cloudflare-pages.zip`, without the sync Worker.
- `doc_sync/`: the Google Apps Script, the Cloudflare Worker and their local test. The test data, `doc_content.json`, holds only text that was live on that date: never put unpublished text in it. The Worker build also uses it as the baseline, so when you add or remove a game in `pages/index.html`, change its work table too. See `doc_sync/README.md`.

Run these in this directory, for a local rehearsal:

```sh
uv run python build_lerner1_website.py
node doc_sync/build_doc_sync_worker.mjs
node doc_sync/check_doc_sync.mjs
```

On a machine whose `_worker.js` is from a production build, pass `--reuse-verifier` to `build_doc_sync_worker.mjs` in a rehearsal too: a build without a key overwrites the hash that the next release reuses.

Never commit the publish key. A Worker built without it is for testing only, and `doc_sync/package_doc_sync_site.py` refuses it.
