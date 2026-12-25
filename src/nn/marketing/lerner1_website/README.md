# Lerner1.com

The layout and sync code for the biography at https://www.lerner1.com/. How to release it: website_publishing__HLD in the NN Drive folder.

- `pages/`: the page source. The live biography text comes from a Google Doc; the text here is the fallback, copied from the live site on December 24, 2026.
- `image-manifest.json`: every image, with its checksum, and the origin and credit of the game art. The images are kept out of Git because much of the art is copyrighted: copy them into `pages/assets/` before you build.
- `prepare.py`: builds `public/` and `build/lerner1-cloudflare-pages.zip`, without the sync Worker.
- `doc-sync/`: the Google Apps Script, the Cloudflare Worker and their local test. The test data, `doc-content.json`, holds only text that was live on that date: never put unpublished text in it. See `doc-sync/README.md`.

Run these in this directory, for a local rehearsal:

```sh
python3 prepare.py
node doc-sync/prepare.mjs
node doc-sync/check.mjs
python3 doc-sync/package.py
```

Never commit the publish key. A Worker built without it is for testing only.
