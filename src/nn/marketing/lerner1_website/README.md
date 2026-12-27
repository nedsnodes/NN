# Lerner1.com

The layout and sync code for the biography at https://www.lerner1.com/. website_publishing__runbook, in the NN Drive folder, says how to release it.

- `pages/`: the page source. The live biography text comes from the Google Doc ned_lerner_biography; the text here is the fallback, shown if the live text can't be read. Update it when the Doc changes and you make a release.
- `image_manifest.json`: every image, with its checksum, and the origin and credit of the game art. The images are kept out of Git because much of the art is copyrighted: copy them into `pages/assets/` before you build. The runbook says where marketing_manager keeps them. The build stops if one is missing or its checksum differs.
- `build_lerner1_website.py`: builds `public/` and `build/lerner1-cloudflare-pages.zip`, without the sync Worker. Never upload that ZIP: `doc_sync/package_doc_sync_site.py` adds the Worker to it and writes the one to release, `build/lerner1-doc-sync-pages.zip`.
- `doc_sync/`: the Google Apps Script, the Cloudflare Worker and their local test. The test data, `doc_content.json`, holds only text that the user has approved for the site: never put a draft in it. The Worker build also compares its games table with the game cards in `pages/index.html`, so when you add or remove a game there, once the new text is live, change the games table in `doc_content.json` too. See `doc_sync/README.md`.

Run these in this directory, for a local rehearsal:

```sh
uv run python build_lerner1_website.py &&
node doc_sync/build_doc_sync_worker.mjs &&
node doc_sync/check_doc_sync.mjs
```

The publish key is the secret that the Apps Script sends to prove that an update is genuine; the Worker holds only its hash. If the second command says that `doc_sync/_worker.js` holds the production key's hash, add `--reuse-verifier` to it, which keeps that hash.

Never commit the publish key. A Worker built without it is for testing only, and `package_doc_sync_site.py` refuses it.
