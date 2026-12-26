import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { createContext, runInContext } from 'node:vm';

const script = readFileSync(new URL('./Code.gs', import.meta.url), 'utf8');
const fixture = JSON.parse(readFileSync(new URL('./doc_content.json', import.meta.url)));
const context = createContext({ fixture });
runInContext(script, context);
const data = runInContext('makePublication(fixture)', context);
const testDigest = createHash('sha256').update('0'.repeat(64)).digest('hex');
const bundle = readFileSync(new URL('./_worker.js', import.meta.url), 'utf8')
  .replace(/^const PUBLISH_KEY_HASH = "[0-9a-f]{64}";/, `const PUBLISH_KEY_HASH = "${testDigest}";`);
const worker = await import('data:text/javascript;base64,' + Buffer.from(bundle).toString('base64'));
assert(worker.valid(data));
assert.equal(data.people.length, 9);
assert(!JSON.stringify(data).includes('Read the bibliography, original credits and image sources'));
assert(!JSON.stringify(data).includes('LinkedIn profile photo'));
assert(worker.biographyText(data).includes('NedsNodes'));
assert.equal(worker.block([{text:'Sample claim. '},{text:'[8]', url:'https://www.lerner1.com/sources#source-8'}]).includes('aria-label="Source 8"'), true);
const cards = worker.workCards(data.work);
const withImageParagraphs = data.work.map(([title, ...rest]) => [[{text:'\n'}, ...title], ...rest]);
assert.deepEqual(worker.workWithoutImageParagraphs(withImageParagraphs), data.work);
// An unchanged Doc must keep the page's own cards, which hold links that a rebuilt card loses.
const homepage = readFileSync(new URL('../public/index.html', import.meta.url), 'utf8');
const pageCards = [...homepage.matchAll(/<article class="game-card".*?<\/article>/gs)].map(match => match[0]);
assert.equal(worker.workCards(worker.workWithoutImageParagraphs(data.work)), pageCards.join(''));
// The first title cell as the Doc publishes it: paragraphs for the image, the title and the year.
const title = [{text:'\n'}, {text:'Deep Space: Operation Copernicus', url:'https://www.lerner1.com/sources#game-11416'}, {text:'\n'}, {text:'1987 | Apple II / DOS\n'}];
assert.equal(worker.workCards(worker.workWithoutImageParagraphs([[title, ...data.work[0].slice(1)]])), pageCards[0]);
assert(worker.biographyText(data).startsWith('Edward (Ned) Lerner\n'));
assert.equal((cards.match(/<article class="game-card"/g) || []).length, data.work.length);
const edited = JSON.parse(JSON.stringify(data));
edited.work[0][1] = [{text:'Edited selected-work role'}];
assert(worker.workCards(edited.work).includes('Edited selected-work role'));
assert(worker.workCards(edited.work).includes('assets/game-11416.jpg'));
assert.equal(worker.valid({...data, short:null}), false);

const fallback = 'Static biography fallback';
const storage = new Map();
const env = {
  ASSETS:{async fetch(){return new Response(fallback)}},
  BIOGRAPHY:{
    async get(key){const data = storage.get(key); return data ? JSON.parse(data) : null;},
    async put(key, value){storage.set(key, value);},
  }
};
const request = new Request('https://www.lerner1.com/biography.txt');
const publish = (token, body) => new Request('https://www.lerner1.com/_bio_sync', {
  method:'POST', headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'}, body:JSON.stringify(body),
});
assert.equal(await (await worker.default.fetch(request,env)).text(), fallback);
assert.equal((await worker.default.fetch(publish('1'.repeat(64), data),env)).status, 401);
assert.equal(storage.size, 0);
assert.equal((await worker.default.fetch(publish('0'.repeat(64), {schema:0}),env)).status, 400);
assert.equal((await worker.default.fetch(publish('0'.repeat(64), {...data,short:[[{text:'Newly edited Google Doc text'}]]}),env)).status, 204);
const updated = await worker.default.fetch(request,env);
assert.equal(updated.headers.get('X-Biography-Source'),'google-docs');
assert((await updated.text()).includes('Newly edited Google Doc text'));
assert.equal(await (await worker.default.fetch(new Request('https://www.lerner1.com/sources'),env)).text(), fallback);
assert.equal(await (await worker.default.fetch(request,{ASSETS:env.ASSETS})).text(), fallback);
console.log('Verified document extraction, table edits, authenticated publication, updated download, and fallback.');
