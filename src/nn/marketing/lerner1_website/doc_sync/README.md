# Google Doc to lerner1.com

The script is bound to the biography document. It reads the first tab using its current-document permission, sends the biography content to the site's authenticated write endpoint, and runs daily between 8 and 9 a.m. Pacific. It skips the request when the text and links are unchanged. The worker saves the last valid version in a dedicated Cloudflare KV namespace and serves it with the existing website design.

The synced content includes the introduction, six chapter headings and their text, the two tables, the short biography and the downloadable bio. Retain the six main heading styles and the four section headings after them. Doc photos, research notes, comments and additional tabs are outside the sync. If a required heading, section or table is missing, the previous version stays live. If the tab holds something the site can't show, such as a bulleted or numbered list or a link, date or person chip, the run fails with an error that names it, and the previous version stays live. Pictures, drawings, horizontal lines and page breaks are skipped. Editing a game's row changes the text on its card and keeps the card's picture and extra video links. A new or reworded photo caption is published as body text, unless `DISPLAY_ONLY` in `Code.gs` is updated first.

Never put unapproved text in the first tab, even as a suggestion: the tab is published daily, with no approval step.

## Setup

1. Open the biography in Google Docs and select Extensions, Apps Script. Paste `Code.gs` into the bound project. In settings, show the manifest and replace it with `appsscript.json`.
2. Create a dedicated Workers KV namespace in the Cloudflare account for lerner1. In the Pages project's Production bindings, bind it as `BIOGRAPHY`. There is no Google web app deployment.
3. Generate a random 32-byte hex key in a private temporary file. Copy the images into `pages/assets/`, then run `uv run python build_lerner1_website.py`, `node doc_sync/build_doc_sync_worker.mjs /path/to/private-key-file` and `uv run python doc_sync/package_doc_sync_site.py`. For a later release, `node doc_sync/build_doc_sync_worker.mjs --reuse-verifier` takes the key's hash from the `_worker.js` of the last production build, so the key file isn't needed. The artifact includes only the hash of the key. Upload `build/lerner1-doc-sync-pages.zip` to the lerner1 Pages project.
4. Save the matching key as `LERNER1_PUBLISH_KEY` in the bound script's Script Properties. If you made a new KV namespace, delete the `LAST_PUBLISHED_SHA` property too, or an unchanged Doc isn't sent. Run `enableBiographySync` once and authorize the service permissions for this Doc and the outbound website request. The first good publication should return HTTP 204 and the live GET should carry `X-Biography-Source: google-docs`. Check the recurring trigger in Apps Script.
5. If Apps Script has a failed export, review its execution log. The last good publication remains in KV. To stop automatic updates, remove the Apps Script trigger. The preserved static upload is a rollback option.

## Local checks

Copy the images into `pages/assets/` and run `uv run python build_lerner1_website.py`. Then run `node doc_sync/build_doc_sync_worker.mjs` with no key, then `node doc_sync/check_doc_sync.mjs`. The no-argument bundle is for testing only. Build again using a real random key before deploying. On a machine whose `_worker.js` is from a production build, pass `--reuse-verifier` to `build_doc_sync_worker.mjs` in a rehearsal too: a build without a key overwrites the hash that the next release reuses.
