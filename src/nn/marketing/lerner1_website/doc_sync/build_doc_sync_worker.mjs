import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { createContext, runInContext } from 'node:vm';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const folder = dirname(fileURLToPath(import.meta.url));
const read = path => readFileSync(path, 'utf8');
const output = resolve(folder, '_worker.js');
const argument = process.argv[2];
const reuseVerifier = argument === '--reuse-verifier';
const keyFile = reuseVerifier ? null : argument;
const key = keyFile ? read(keyFile).trim() : '0'.repeat(64);
if (!/^[0-9a-f]{64}$/.test(key)) throw Error('Expected a 32-byte hex publish key');
const keyDigest = createHash('sha256').update(key).digest('hex');
const oldDigest = existsSync(output) ? read(output).match(/^const PUBLISH_KEY_HASH = "([0-9a-f]{64})";/)?.[1] : null;
const digest = reuseVerifier ? oldDigest : keyDigest;
if (!digest || (reuseVerifier && digest === keyDigest)) {
  throw Error('No configured publish-key verifier to reuse');
}
if (!argument && oldDigest && oldDigest !== keyDigest) {
  throw Error('_worker.js holds the hash of the production publish key, which this test build would overwrite. Add --reuse-verifier');
}
const fixture = JSON.parse(read(resolve(folder, 'doc_content.json')));
const context = createContext({ fixture });
runInContext(read(resolve(folder, 'Code.gs')), context);
const baseline = runInContext('makePublication(fixture)', context);
const cards = {};
const homepage = read(resolve(folder, '../public/index.html'));
for (const [html, id] of homepage.matchAll(/<article class="game-card" data-era="[^"]+" id="work-([\w-]+)">.*?<\/article>/gs)) {
  cards[id] = html;
}
if (Object.keys(cards).length !== baseline.work.length) throw Error('Baseline gallery and Docs table disagree');
const bundle = read(resolve(folder, 'worker.mjs'))
  .replace('__BIO_PUBLISH_KEY_HASH__', () => JSON.stringify(digest))
  .replace('__DOC_SYNC_BASELINE__', () => JSON.stringify(baseline))
  .replace('__DOC_SYNC_CARDS__', () => JSON.stringify(cards));
writeFileSync(output, bundle);
console.log(keyFile || reuseVerifier ? 'Prepared worker with publish-key verifier.' : 'Prepared local test worker.');
