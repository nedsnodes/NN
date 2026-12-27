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
// An unchanged Doc must keep the page's own cards, which hold more than the Doc does.
const homepage = readFileSync(new URL('../public/index.html', import.meta.url), 'utf8');
const pageCards = [...homepage.matchAll(/<article class="game-card".*?<\/article>/gs)].map(match => match[0]);
assert.equal(worker.workCards(worker.workWithoutImageParagraphs(data.work)), pageCards.join(''));
// The first title cell as the Doc publishes it: paragraphs for the image, the title and the year.
const title = [{text:'\n'}, {text:'Deep Space: Operation Copernicus', url:'https://www.lerner1.com/sources#game-11416'}, {text:'\n'}, {text:'1987 | Apple II / Commodore 64 / DOS\n'}];
assert.equal(worker.workCards(worker.workWithoutImageParagraphs([[title, ...data.work[0].slice(1)]])), pageCards[0]);
assert(worker.biographyText(data).startsWith('Edward (Ned) Lerner\n'));
assert.equal((cards.match(/<article class="game-card"/g) || []).length, data.work.length);
const edited = JSON.parse(JSON.stringify(data));
edited.work[0][1] = [{text:'Edited selected-work role'}];
assert(worker.workCards(edited.work).includes('Edited selected-work role'));
assert(worker.workCards(edited.work).includes('assets/game-11416.jpg'));
assert.equal(worker.valid({...data, short:null}), false);

// Editing a game's row keeps the card's number and extra video links.
const cardOf = (html, title) => html.match(/<article class="game-card".*?<\/article>/gs).find(card => card.includes('<h3>' + title + '</h3>'));
for (const title of ['Car and Driver', 'System Shock']) {
  const rows = JSON.parse(JSON.stringify(data.work));
  const row = rows.find(([cell]) => cell.some(run => run.text === title));
  row[1] = [{text:'New <role> $1'}];
  const before = cardOf(pageCards.join(''), title);
  const role = /<p class="game-role">.*?<\/p>/;
  assert.equal(cardOf(worker.workCards(rows), title), before.replace(role, () => '<p class="game-role">New &lt;role&gt; $1</p>'));
  row[2] = [{text:'New video', url:'https://www.youtube.com/watch?v=new'}];
  const changed = cardOf(worker.workCards(rows), title);
  assert(changed.includes('>New video ↗</a>') && changed.includes(before.match(/<div class="game-video-moments">.*?<\/div>/s)[0]));
}
const newGame = [[{text:'New Game'}, {text:'\n2027 | PlayStation 5\n'}], [{text:'Design'}], []];
assert(worker.workCards([...data.work, newGame]).includes('<span class="game-index">' + (data.work.length + 1) + '</span></div><h3>New Game</h3>'));
assert(!/\[\d+\]/.test(worker.biographyText(data)));

// Run the script's own entry point on a stand-in for the Google Doc.
const types = Object.fromEntries(['TEXT','PARAGRAPH','TABLE','LIST_ITEM','INLINE_IMAGE','INLINE_DRAWING','HORIZONTAL_RULE','PAGE_BREAK','RICH_LINK','DATE','PERSON'].map(name => [name, name]));
const element = (type, more = {}) => ({getType: () => types[type], ...more});
const textOf = run => element('TEXT', {asText: () => ({getText: () => run.content, getTextAttributeIndices: () => [0], getLinkUrl: () => run.textStyle?.link?.url || null})});
const paragraphOf = ({paragraphStyle, elements}, extra = [], type = 'PARAGRAPH') => {
  const runs = elements.map(part => part.textRun);
  // A Google Docs paragraph's own line break isn't part of its text.
  const children = [...runs.map((run, i) => i === runs.length - 1 ? {...run, content: run.content.replace(/\n$/, '')} : run).filter(run => run.content).map(textOf), ...extra];
  const paragraph = element(type, {
    getNumChildren: () => children.length, getChild: n => children[n], getHeading: () => (paragraphStyle?.namedStyleType || 'NORMAL_TEXT').replace('HEADING_', 'HEADING'),
    getText: () => runs.map(run => run.content).join('').trim(),
  });
  paragraph.asParagraph = () => paragraph;
  return paragraph;
};
const container = blocks => ({getNumChildren: () => blocks.length, getChild: n => blocks[n]});
const cellOf = (cell, extra = []) => container([...cell.content.map(block => paragraphOf(block.paragraph)), ...extra]);
const tableOf = ({tableRows}, extra = []) => {
  const table = element('TABLE', {
    getNumRows: () => tableRows.length,
    getRow: r => ({getNumCells: () => tableRows[r].tableCells.length, getCell: c => cellOf(tableRows[r].tableCells[c], r === 1 && c === 0 ? extra : [])}),
  });
  table.asTable = () => table;
  return table;
};
const source = fixture.tabs[0].documentTab.body.content.filter(block => block.paragraph || block.table);
const published = ({after = [], inParagraph = [], inCell = []} = {}) => {
  const blocks = source.flatMap((block, i) => [block.table ? tableOf(block.table, inCell) : paragraphOf(block.paragraph, i === 5 ? inParagraph : []), ...(i === 5 ? after : [])]);
  context.DocumentApp = {ElementType: types, getActiveDocument: () => ({getId: () => runInContext('BIO_DOC', context), getTab: () => ({asDocumentTab: () => ({getBody: () => container(blocks)})})})};
  return JSON.parse(JSON.stringify(runInContext('boundPublication()', context)));
};
const joined = publication => JSON.stringify(publication, (key, value) => Array.isArray(value) && value[0]?.text ? value.map(run => run.text + (run.url || '')).join('').trim() : value);
assert.equal(joined(published({inParagraph: ['INLINE_IMAGE', 'INLINE_DRAWING', 'HORIZONTAL_RULE', 'PAGE_BREAK'].map(name => element(name))})), joined(data));
const bullet = paragraphOf({elements: [{textRun: {content: 'A bullet\n'}}]}, [], 'LIST_ITEM');
assert.throws(() => published({after: [bullet]}), /nothing was published: LIST_ITEM near "A bullet"/);
assert.throws(() => published({inCell: [bullet]}), /nothing was published: LIST_ITEM/);
for (const chip of ['RICH_LINK', 'DATE', 'PERSON']) {
  assert.throws(() => published({inParagraph: [element(chip)]}), new RegExp('nothing was published: ' + chip));
}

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
