const PUBLISH_KEY_HASH = __BIO_PUBLISH_KEY_HASH__;
const CONTENT_KEY = "biography-v1";
const BASELINE = __DOC_SYNC_BASELINE__;
const CARDS = __DOC_SYNC_CARDS__;
const CHAPTERS = ['simulation', 'worlds', 'studio', 'connected-play', 'tools', 'shared-experience'];
const DISPLAY_NAME = 'Edward (Ned) Lerner';

const escape = value => value.replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);
const plain = runs => runs.map(run => run.text).join('').trim();
const point = runs => runs.find(run => run.url)?.url;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const displayName = text => text.replace(/^Edward “Ned” Lerner\b/, DISPLAY_NAME);
const displayNameRuns = runs => runs.map((run, index) =>
  index === 0 ? {...run, text: displayName(run.text)} : run
);
function workWithoutImageParagraphs(rows) {
  return rows.map(([title, ...rest]) => [
    title[0]?.text === '\n' && !title[0]?.url ? title.slice(1) : title,
    ...rest,
  ]);
}
function link(url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.username || parsed.password) return '';
    return parsed.origin === 'https://www.lerner1.com' ? parsed.pathname + parsed.search + parsed.hash : parsed.href;
  } catch {
    return '';
  }
}
function inline(runs) {
  return runs.map(run => {
    let label = escape(run.text);
    const target = link(run.url);
    if (!target) return label;
    const source = target.match(/^\/sources(?:\.html)?#source-(\d+)$/);
    if (source && run.text.trim() === '[' + source[1] + ']') {
      return '<sup class="citations"><a href="' + target + '" aria-label="Source ' + source[1] + '">' + source[1] + '</a></sup>';
    }
    return '<a href="' + escape(target) + '">' + label + '</a>';
  }).join('').trim();
}
function block(runs) {
  return '<p>' + inline(runs) + '</p>';
}
function valid(data) {
  const runs = value => Array.isArray(value) && value.length <= 500 && value.every(
    r => r && typeof r.text === 'string' && (r.url === undefined || typeof r.url === 'string')
  );
  const paragraphs = value => Array.isArray(value) && value.length > 0 && value.length <= 100 && value.every(runs);
  const table = (value, count) => Array.isArray(value) && value.length <= 100 && value.every(
    row => Array.isArray(row) && row.length === count && row.every(runs)
  );
  return data?.schema === 1 && paragraphs(data.intro) && paragraphs(data.short) &&
    CHAPTERS.every(id => typeof data.chapters?.[id]?.title === 'string' &&
      data.chapters[id].title.trim() && paragraphs(data.chapters[id].paragraphs)) &&
    table(data.work, 3) && table(data.people, 2);
}
function workId(row) {
  const match = link(point(row[0])).match(/^\/sources(?:\.html)?#(?:game-(\d+)|(work-hearo))$/);
  return match ? (match[1] || 'hearo') : '';
}
// Put a changed row's text into the page's own card, which holds more than the Doc does.
function editedCard(html, index, fields, videos) {
  const set = (pattern, value) => { html = html.replace(pattern, (_, before, after) => before + value + after); };
  set(/(<span class="game-index">)[^<]*(<)/, index);
  if (!fields) return html;
  set(/(<span class="game-year">)[^<]*(<)/, fields.year);
  set(/(<h3>)[^<]*(<)/, fields.title);
  set(/(<p class="platform">)[^<]*(<)/, fields.edition);
  set(/(<p class="game-role">)[^<]*(<)/, fields.role);
  if (videos !== undefined) set(/(<div class="game-video-links"[^>]*>).*?(<\/div>)/s, videos);
  return html;
}
function workCards(rows) {
  const baseline = new Map(BASELINE.work.map(row => [workId(row), row]));
  const seen = new Set();
  return rows.map((row, index) => {
    const key = workId(row);
    const previous = key && !seen.has(key) && CARDS[key];
    if (key) seen.add(key);
    const id = 'doc-' + (index + 1);
    const [title, platform = ''] = plain(row[0]).split('\n', 2);
    const [year = '', edition = ''] = platform.split(/\s+\|\s+/, 2);
    const era = /PlayStation|PS[1-5]/i.test(edition) ? 'playstation' : 'early';
    const number = String(index + 1).padStart(2, '0');
    const old = baseline.get(key);
    if (previous && same(row, old)) return editedCard(previous, number);
    const target = link(point(row[0]));
    const videos = row[2].filter(run => link(run.url) && run.text.trim()).map(run =>
      '<a class="game-watch" target="_blank" rel="noopener noreferrer" href="' +
      escape(link(run.url)) + '">' + escape(run.text.trim()) + ' ↗</a>'
    ).join('');
    if (previous) {
      const fields = {year: escape(year), title: escape(title), edition: escape(edition), role: escape(plain(row[1]))};
      return editedCard(previous, number, fields, same(row[2], old?.[2]) ? undefined : videos);
    }
    return '<article class="game-card" data-era="' + era + '" id="work-' + id + '">' +
      '<div class="game-card-copy"><div class="card-top"><span class="game-year">' + escape(year) +
      '</span><span class="game-index">' + number + '</span></div><h3>' + escape(title) + '</h3><p class="platform">' + escape(edition) +
      '</p><p class="game-role">' + escape(plain(row[1])) + '</p><div class="game-card-actions">' +
      (target ? '<a href="' + escape(target) + '">Credits &amp; sources ↗</a>' : '') +
      (videos ? '<div class="game-video-links">' + videos + '</div>' : '') +
      '</div></div></article>';
  }).join('');
}
function peopleCards(rows) {
  return rows.map(([name, detail], i) => {
    const target = link(point(name));
    return '<article class="person"><span class="person-index">' + String(i + 1).padStart(2, '0') +
      '</span><div><h3>' + escape(plain(name)) + '</h3>' +
      block(detail).replaceAll('\n', '<br>') +
      (target ? '<a href="' + escape(target) + '">Read more ↗</a>' : '') + '</div></article>';
  }).join('');
}
function biographyText(doc) {
  // The source markers mean nothing in a text file.
  const plainText = runs => plain(runs).replace(/ ?\[\d+\](?:, ?\[\d+\])*/g, '');
  return [DISPLAY_NAME, 'Game developer and technical entrepreneur', '',
    ...doc.short.map(plainText).map(displayName), '', 'FULL BIOGRAPHY', '', ...doc.intro.map(plainText).map(displayName), '',
    ...CHAPTERS.flatMap(id => [
      doc.chapters[id].title, '',
      ...doc.chapters[id].paragraphs.flatMap(p => [plainText(p), ''])
    ]),
    'References and credit scope: https://www.lerner1.com/sources', ''
  ].join('\n');
}
function page(response, doc) {
  const app = new HTMLRewriter();
  const replace = (selector, content) => app.on(selector, {
    element(el) { el.setInnerContent(content, {html:true}); }
  });
  replace('#story .intro-prose', doc.intro.map(displayNameRuns).map(block).join(''));
  for (const id of CHAPTERS) {
    replace('#' + id + ' .chapter-body h2', escape(doc.chapters[id].title));
    replace('#' + id + ' .chapter-body .prose', doc.chapters[id].paragraphs.map(block).join(''));
  }
  // Keep the Download biography link in the short biography disclosure.
  replace('.closing details p', doc.short.map(displayNameRuns).map(inline).join('<br><br>'));
  const work = workWithoutImageParagraphs(doc.work);
  if (!same(work, BASELINE.work)) replace('.game-grid', workCards(work));
  if (!same(doc.people, BASELINE.people)) replace('.people-grid', peopleCards(doc.people));
  const headers = new Headers(response.headers);
  ['content-length','etag','last-modified','content-encoding'].forEach(key => headers.delete(key));
  headers.set('Cache-Control','public, max-age=60');
  headers.set('X-Biography-Source','google-docs');
  return app.transform(new Response(response.body,{headers,status:response.status}));
}
async function authorized(request) {
  const token = request.headers.get('Authorization')?.match(/^Bearer ([0-9a-f]{64})$/)?.[1];
  if (!token) return false;
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token)));
  let different = 0;
  for (let i = 0; i < hash.length; ++i) {
    different |= hash[i] ^ parseInt(PUBLISH_KEY_HASH.slice(2 * i, 2 * (i + 1)), 16);
  }
  return different === 0;
}
async function update(request, env) {
  const headers = {'Cache-Control':'no-store'};
  const result = status => new Response(null, {status, headers});
  if (request.method !== 'POST') return result(405);
  if (!await authorized(request)) return result(401);
  if (!env.BIOGRAPHY) return result(503);
  if (!request.headers.get('Content-Type')?.startsWith('application/json')) return result(415);
  const body = await request.text();
  if (new TextEncoder().encode(body).length > 100000) return result(413);
  let parsed;
  try { parsed = JSON.parse(body); } catch { return result(400); }
  if (!valid(parsed)) return result(400);
  await env.BIOGRAPHY.put(CONTENT_KEY, body);
  return result(204);
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/_bio_sync') {
      if (url.hostname !== 'www.lerner1.com') return new Response(null,{status:404});
      return update(request, env);
    }
    if (!['GET','HEAD'].includes(request.method)) return env.ASSETS.fetch(request);
    if (!['/','/index.html','/biography.txt'].includes(url.pathname)) return env.ASSETS.fetch(request);
    const asset = await env.ASSETS.fetch(request);
    if (!asset.ok || !env.BIOGRAPHY) return asset;
    let doc;
    try { doc = await env.BIOGRAPHY.get(CONTENT_KEY, {type:'json',cacheTtl:60}); } catch {}
    if (!valid(doc)) return asset;
    if (url.pathname === '/biography.txt') return new Response(request.method === 'HEAD' ? null : biographyText(doc), {
      headers:{'Content-Type':'text/plain; charset=utf-8','Cache-Control':'public, max-age=60','X-Biography-Source':'google-docs'}
    });
    if (request.method === 'HEAD') return asset;
    return page(asset, doc);
  }
};
export { valid, block, workCards, workWithoutImageParagraphs, biographyText };
