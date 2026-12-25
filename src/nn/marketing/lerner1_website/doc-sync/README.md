# Google Doc to lerner1.com

The script is bound to the biography document. It reads the first tab using its current-document permission, sends the biography content to the site's authenticated write endpoint, and runs daily between 8 and 9 a.m. Pacific. It skips the request when the text and links are unchanged. The worker saves the last valid version in a dedicated Cloudflare KV namespace and serves it with the existing website design.

The synced content includes the introduction, six chapter headings and their text, the two tables, the short biography and the downloadable bio. Retain the six main heading styles and the four section headings after them. Doc photos, research notes, comments, suggested edits and additional tabs are outside the sync. A changed or malformed layout leaves the previous version available.

## Setup

1. Open the biography in Google Docs and select Extensions, Apps Script. Paste `Code.gs` into the bound project. In settings, show the manifest and replace it with `appsscript.json`.
2. Create a dedicated Workers KV namespace in the Cloudflare account for lerner1. In the Pages project's Production bindings, bind it as `BIOGRAPHY`. There is no Google web app deployment.
3. Generate a random 32-byte hex key in a private temporary file. Run `node doc-sync/prepare.mjs /path/to/private-key-file`, followed by `python3 doc-sync/package.py`. The artifact includes only the hash of the key. Upload `build/lerner1-doc-sync-pages.zip` to the lerner1 Pages project.
4. Save the matching key as `LERNER1_PUBLISH_KEY` in the bound script's Script Properties. Run `enableBiographySync` once and authorize the service permissions for this Doc and the outbound website request. The first good publication should return HTTP 204 and the live GET should carry `X-Biography-Source: google-docs`. Check the recurring trigger in Apps Script.
5. If Apps Script has a failed export, review its execution log. The last good publication remains in KV. To stop automatic updates, remove the Apps Script trigger. The preserved static upload is a rollback option.

## Local checks

Run `node doc-sync/prepare.mjs` with no key, then `node doc-sync/check.mjs`. The no-argument bundle is for testing only. Build again using a real random key before deploying.
