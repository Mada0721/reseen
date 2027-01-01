const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');

const settle = () => new Promise(resolve => setTimeout(resolve, 5));
const result = (id, extra = {}) => ({ id, timestamp: 1, app_name: 'chrome', window_title: `Page ${id}`, ocr_text: '', tags: [], source: 'screen', ...extra });
const answer = (extra = {}) => ({ associative: true, fallback: false, message: '', words: [], elapsed_ms: 4, results: [result(1)],
  understood: [{ type: 'kind', label: 'Site web' }, { type: 'anchor', label: 'juste après une vidéo' }], ...extra });

function open(recall, search = async () => ({ results: [result(9)], elapsed_ms: 2 }), visual = async () => null, globals = {}) {
  const calls = [];
  const API = {
    recall: async (query, options) => { calls.push(['recall', query, [...options.ignore]]); return recall(query, options); },
    search: async (query, mode) => { calls.push(['search', query, mode]); return search(query, mode); },
    visual,
    request: async (method, path, body) => { calls.push([path, body]); return page.why || null; },
    getCaptureThumbnailUrl: id => `thumb/${id}`,
  };
  const page = load('search.js', 'Search', { API, Detail: { show() {} }, Onboarding: new Proxy({}, { get: () => () => {} }), ...globals });
  const box = page.$('recall-context');
  const find = (node, name) => [...(node.classes.has(name) ? [node] : []), ...node.children.flatMap(child => find(child, name))];
  return Object.assign(page, { calls, box, find: name => find(box, name) });
}

test('pasting a picture queries local similarity, allows clearing, and never saves it to history', async () => {
  const history = [], requests = [];
  const page = open(async () => null, undefined, undefined, {
    localStorage: { getItem() { return null; }, setItem(k, v) { history.push(v); } },
    API: { getCaptureThumbnailUrl: id => 'thumb/' + id, async similar(...args) {
      requests.push(args);
      return { results: [result(13, { has_image: true })] };
    } },
  });
  page.module.init();
  const input = page.$('search-input');
  input.dispatch('paste', { clipboardData: { files: [{ type: 'image/png', size: 400 }] } });
  await settle();
  assert.equal(requests[0][0], 'TESTIMAGE');
  assert.match(page.$('results-grid').innerHTML, /thumb\/13/);
  input.dispatch('keydown', { key: 'Enter' });
  assert.equal(history.some(value => value.includes('TESTIMAGE')), false);
  page.$('remove-image').dispatch('click');
  assert.equal(page.module.selection(), null);
  assert.equal(page.$('image-example').src, undefined);
  assert.equal(page.$('words-only').disabled, false);
});

test('image and words work in either order and removing the image keeps the words', async () => {
  const calls = [], history = [];
  const page = open(async () => null, undefined, undefined, {
    localStorage: { getItem() { return null; }, setItem(k, v) { history.push(v); } },
    API: {
      async similar(...args) {
        calls.push(args);
        return { results: [result(13, { matched: ['venus', 'artmis'], approximate: ['artmis'] }), result(14)] };
      },
      async recall(q) { calls.push(q); return answer(); },
      async visual() { return null; },
    },
  });
  page.module.init();
  const input = page.$('search-input');
  input.value = 'venus';
  input.dispatch('paste', { clipboardData: { files: [{ type: 'image/png', size: 400 }] } });
  await settle();
  assert.equal(calls[0][3], 'venus');
  input.value = 'venus artmis';
  input.dispatch('input');
  input.dispatch('keydown', { key: 'Enter' });
  await settle();
  assert.equal(calls[1][0], 'TESTIMAGE');
  assert.equal(calls[1][3], input.value);
  const html = page.$('results-grid').innerHTML;
  assert.match(html, /Found venus/);
  assert.match(html, /Close spelling for artmis/);
  assert.match(html, /Visual similarity only/);
  assert.equal(history.some(value => value.includes('venus')), false);
  page.$('remove-image').dispatch('click');
  await settle();
  assert.equal(calls[2], 'venus artmis');
  assert.equal(page.$('image-query').hidden, true);
});

test('clearing an image before decoding completes cancels the lookup', async () => {
  let resolve;
  const page = open(async () => null, undefined, undefined, {
    createImageBitmap: () => new Promise(done => { resolve = done; }),
    API: { similar() { assert.fail('stale image submitted'); } },
  });
  page.module.init();
  const file = page.$('image-file');
  file.files = [{ type: 'image/webp', size: 100 }];
  file.dispatch('change');
  page.module.clear();
  resolve({ width: 200, height: 100, close() {} });
  await settle();
  assert.equal(page.$('image-query').hidden, true);
});

test('a saved recommendation uses the local image endpoint without loading the external page', async () => {
  const page = open(async () => answer({ results: [result(13, { source: 'browser', tags: ['recommendation'],
    image_path: 'private.webp', url: 'https://www.youtube.com/watch?v=12345678901' })] }));
  await page.module.runSearch('motor');
  const html = page.$('results-grid').innerHTML;
  assert.match(html, /src="thumb\/13"/);
  assert.doesNotMatch(html, /src="https:|private\.webp/);
});

test('what was understood is shown with the reason of each result, as text', async () => {
  const bad = '<img src=x onerror=alert(1)>';
  const page = open(async () => answer({ understood: [{ type: 'anchor', label: bad }], results: [result(1, { reason: `2 min après « ${bad} »` })] }));
  await page.module.runSearch('le site juste après');
  assert.equal(page.box.hidden, false);
  assert.equal(page.find('recall-chip')[0].own, bad);
  assert.equal(page.box.html, '');
  const grid = page.$('results-grid').innerHTML;
  assert.match(grid, /class="result-reason">2 min après « &lt;img/);
  assert.doesNotMatch(grid, /<img src=x/);
  assert.match(page.$('results-meta').textContent, /1 result by context/);
  assert.deepEqual(page.calls.map(call => call[0]), ['recall']);
});

test('removing a part asks again without it, and adds up', async () => {
  const page = open(async (_, { ignore }) => answer({ understood: answer().understood.filter(part => !ignore.includes(part.type)) }));
  await page.module.runSearch('q');
  page.find('recall-chip')[1].children[0].dispatch('click');
  await settle();
  page.find('recall-chip')[0].children[0].dispatch('click');
  await settle();
  assert.deepEqual(page.calls.map(call => call[2]), [[], ['anchor'], ['anchor', 'kind']]);
});

test('searching by words leaves the context aside', async () => {
  const page = open(async () => answer());
  await page.module.runSearch('q');
  page.find('recall-words')[0].dispatch('click');
  await settle();
  assert.deepEqual(page.calls.at(-1), ['search', 'q', 'text']);
  assert.equal(page.box.hidden, true);
});

test('an ordinary query shows no context, a missed anchor says so', async () => {
  const page = open(async query => (query === 'sqlite'
    ? answer({ associative: false, understood: [], message: 'Aucun repère' })
    : answer({ fallback: true, message: 'Aucun moment enregistré.' })));
  await page.module.runSearch('sqlite');
  assert.equal(page.box.hidden, true);
  assert.match(page.$('results-meta').textContent, /^1 result$/);
  await page.module.runSearch('le site après zoom');
  assert.equal(page.find('recall-message')[0].textContent, 'Aucun moment enregistré. Results by words:');
  assert.match(page.$('results-meta').textContent, /^1 result$/);
});

test('without the context service the usual search still answers', async () => {
  const page = open(async () => null);
  await page.module.runSearch('q');
  assert.deepEqual(page.calls.map(call => call[0]), ['recall', 'search']);
  assert.match(page.$('results-grid').innerHTML, /Page 9/);
});

test('a late answer never replaces a newer one', async () => {
  const waiting = {};
  const page = open(query => new Promise(resolve => { waiting[query] = resolve; }));
  const first = page.module.runSearch('ancien');
  const second = page.module.runSearch('nouveau');
  waiting.nouveau(answer({ results: [result(2)] }));
  await second;
  waiting.ancien(answer({ results: [result(1)] }));
  await first;
  assert.match(page.$('results-grid').innerHTML, /Page 2/);
  assert.doesNotMatch(page.$('results-grid').innerHTML, /Page 1/);
});

test('look-alike images show apart, even without a word match, and never for an older query', async () => {
  const bad = '<img src=x onerror=alert(1)>';
  let late;
  const page = open(async () => answer({ associative: false, results: [] }), undefined, query => (query === 'vélo'
    ? { results: [result(7, { window_title: bad })] } : new Promise(resolve => { late = resolve; })));
  await page.module.runSearch('vélo');
  await settle();
  const strip = page.$('visual-strip');
  assert.equal(strip.hidden, false);
  assert.match(strip.textContent, /Similar images<img src=x/);
  assert.equal(strip.html, '');
  assert.equal(page.$('search-state-results').style.display, 'block');
  await page.module.runSearch('une autre image floue');
  await page.module.runSearch('x');
  late({ results: [result(8)] });
  await settle();
  assert.equal(strip.hidden, true);
});

test('a failing search falls back to words, and never passes for an empty answer', async () => {
  const words = open(async () => null, async (_, mode) => (mode === 'text' ? { results: [result(9)] } : null));
  await words.module.runSearch('youtube');
  assert.deepEqual(words.calls.map(call => call[2]), [[], 'hybrid', 'text']);
  assert.match(words.$('results-grid').innerHTML, /Page 9/);
  const broken = open(async () => null, async () => null);
  await broken.module.runSearch('youtube');
  assert.equal(broken.$('search-state-failed').style.display, 'flex');
  assert.equal(broken.$('search-state-empty-results').style.display, 'none');
});

test('the excerpt shows the words searched, wherever they are in the page', async () => {
  const text = `${'menu 📚 onglet '.repeat(60)}Partner at YC. Brivaël Le Pogam and 8 others follow ${'fin '.repeat(80)}`;
  const page = open(async () => answer({ associative: false, results: [result(1, { ocr_text: text })] }));
  await page.module.runSearch('brivael');
  assert.match(page.$('results-grid').innerHTML, /… [^<]*Partner at YC\. <mark>Brivaël<\/mark> Le Pogam/);
  await page.module.runSearch('menu');
  assert.match(page.$('results-grid').innerHTML, /result-excerpt"><mark>menu/);
});

test('marked words ignore accents and never break the text', async () => {
  const page = open(async () => answer({ associative: false, results: [result(1, { window_title: 'R&D <b>Été</b> à l’été', ocr_text: 'amp & co' })] }));
  await page.module.runSearch('ete & amp');
  const grid = page.$('results-grid').innerHTML;
  assert.match(grid, /R&amp;D &lt;b&gt;<mark>Été<\/mark>&lt;\/b&gt; à l’<mark>été<\/mark>/);
  assert.match(grid, /<mark>amp<\/mark> &amp; co/);
  assert.doesNotMatch(grid, /&amp;amp;|&<mark>/);
});

/** The search box with its own clock, history and opened captures. */
function box(saved = null, recall = async query => answer({ associative: false, results: [result(query.length)] })) {
  const timers = new Map();
  const stored = saved === null ? {} : { omni_search_history: saved };
  const opened = [];
  let last = 0;
  const page = open(recall, undefined, undefined, {
    Detail: { show: id => opened.push(id) },
    setTimeout: run => { timers.set(++last, run); return last; },
    clearTimeout: id => timers.delete(id),
    localStorage: { getItem: key => stored[key] ?? null, setItem: (key, value) => { stored[key] = value; }, removeItem: key => { delete stored[key]; } },
  });
  page.module.init();
  const input = page.$('search-input');
  return { ...page, opened, stored,
    type(text) { input.value = text; input.dispatch('input'); },
    async pause() { const due = [...timers.values()]; timers.clear(); due.forEach(run => run()); await settle(); },
    async enter() { input.dispatch('keydown', { key: 'Enter' }); await settle(); } };
}

test('a pause in the typing is searched and never kept, a confirmed search is', async () => {
  const page = box();
  page.type('mot de pas');
  await page.pause();
  assert.equal(page.calls.length, 1);
  assert.deepEqual(page.stored, {});
  page.type('mot de passe wifi');
  await page.pause();
  await page.enter();
  assert.deepEqual(page.opened, [17]);
  assert.deepEqual(JSON.parse(page.stored.omni_search_history), { confirmed: ['mot de passe wifi'] });
  assert.deepEqual(JSON.parse(box(page.stored.omni_search_history).stored.omni_search_history).confirmed, ['mot de passe wifi']);
});

test('the searches kept by an earlier version stay, and new ones go before them', async () => {
  const page = box('["facture","wifi"]');
  assert.deepEqual(page.stored, { omni_search_history: '["facture","wifi"]' });
  page.type('mot de passe');
  await page.pause();
  await page.enter();
  assert.deepEqual(JSON.parse(page.stored.omni_search_history), { confirmed: ['mot de passe', 'facture', 'wifi'] });
});

test('Enter during the pause searches what is typed and opens nothing of the previous search', async () => {
  const page = box();
  page.type('abc');
  await page.pause();
  page.type('abcdef');
  await page.enter();
  assert.deepEqual(page.opened, []);
  assert.deepEqual(page.calls.map(call => call[1]), ['abc', 'abcdef']);
  await page.pause();
  assert.equal(page.calls.length, 2, 'the pause does not search again');
  await page.enter();
  assert.deepEqual(page.opened, [6]);
});

test('Enter while the search is running opens nothing of the previous one', async () => {
  let finish;
  const page = box(null, query => (query === 'abc' ? answer({ associative: false }) : new Promise(resolve => { finish = resolve; })));
  page.type('abc');
  await page.pause();
  page.type('abcdef');
  await page.pause();
  await page.enter();
  assert.deepEqual(page.opened, []);
  finish(answer({ associative: false, results: [result(6)] }));
});

test('Words only bypasses interpretation and images, and can be turned off', async () => {
  const visual = [];
  const page = open(async () => answer(), undefined, async q => { visual.push(q); });
  page.module.init();
  page.$('search-input').value = 'guitare';
  const filter = page.$('words-only');
  filter.checked = true;
  filter.dispatch('change');
  await settle();
  assert.deepEqual(page.calls, [['search', 'guitare', 'text']]);
  assert.deepEqual(visual, []);
  filter.checked = false;
  filter.dispatch('change');
  await settle();
  assert.deepEqual(page.calls[1], ['recall', 'guitare', []]);
  assert.deepEqual(visual, ['guitare']);
});

test('one history keeps confirmed queries as text, drops cached answers and clears both keys', () => {
  const payload = '<img src=x onerror=alert(1)>';
  const entries = {
    omni_search_history: JSON.stringify({ confirmed: ['prior'] }),
    omni_cmd_history: JSON.stringify([{ text: payload, result: 'secret' }, { text: 'prior' }, null]),
  };
  const page = open(null, undefined, undefined, { localStorage: {
    getItem: key => entries[key] ?? null, setItem: (key, value) => { entries[key] = value; }, removeItem: key => { delete entries[key]; },
  } });
  page.module.init();
  assert.deepEqual(entries, { omni_search_history: JSON.stringify({ confirmed: ['prior', payload] }) });
  const chip = page.$('search-history-chips').children[1];
  assert.equal(chip.children[1].tag, '#text');
  assert.equal(chip.children[1].textContent, payload);
  page.$('btn-clear-history').dispatch('click');
  assert.deepEqual(entries, {});
});

test('exports are unavailable while a newer query is being typed', async () => {
  const page = box();
  page.type('first');
  await page.pause();
  assert.equal(page.module.selection().query, 'first');
  page.type('second');
  assert.equal(page.module.selection(), null);
  await page.pause();
  assert.equal(page.module.selection().query, 'second');
});

const WHY = '/api/coverage/search';
test('an empty search says the recorded cause in one line, and only for the question on screen', async () => {
  const none = answer({ associative: false, results: [] });
  const page = open(async () => none);
  const line = () => page.$('why-empty').textContent;
  for (const [why, text] of [
    [{ reason: 'paused', from: 1767000000, to: 1767007200 }, /^Capture was paused from .+ to .+\.$/],
    [{ reason: 'paused', from: 1767000000, to: 1767007200, going_on: true }, /^Capture has been paused since/],
    [{ reason: 'before', since: 1767000000, days: 30 }, /^Nothing is kept from before .+\. Captures are deleted after 30 days\.$/],
    [{ reason: 'before', since: 1767000000, days: 0 }, /^Nothing is kept from before [^.]+\.$/],
    [{ reason: 'meaning_damaged' }, /exact words/], [{ reason: 'indexing' }, /exact words for now/], [{ reason: 'closed', from: 1, to: 2 }, /was closed, or the computer asleep/],
    [{ reason: 'battery', from: 1, to: 2 }, /battery/], [{ reason: 'files_off' }, /not followed/], [{ reason: 'off', last: 1 }, /Capture is off/],
    [{ reason: 'empty', paused: true }, /capture is off/], [{ reason: 'nothing_then' }, /Nothing is kept from this period/], [{ reason: 'since', since: 1, days: 0 }, /is kept since/],
    [{ reason: 'something new' }, /^$/]]) {
    page.why = why;
    await page.module.runSearch('budget');
    await settle();
    assert.match(line(), text, why.reason);
  }
  assert.deepEqual(JSON.parse(JSON.stringify(page.calls.find(call => call[0] === WHY)[1])),
    { query: 'budget', start_ts: null, words_only: false, ignore: [], files: false });
  page.why = null;   // an older service, or none: the usual advice stays alone
  await page.module.runSearch('budget');
  await settle();
  assert.equal(line(), '');
});

test('a weak answer is said to be one, with its cause when there is one', async () => {
  const page = open(async () => answer({ associative: false, weak: true }));
  page.why = { reason: 'since', since: 1, days: 0 };
  await page.module.runSearch('budget');
  await settle();
  assert.equal(page.$('results-meta').textContent, 'No close match found. These are only suggestions.');
  page.why = { reason: 'meaning_missing' };
  await page.module.runSearch('budget');
  await settle();
  assert.match(page.$('results-meta').textContent, /^No close match found\. .*Only exact words are searched/);
  const sure = open(async () => answer({ associative: false }));
  await sure.module.runSearch('budget');
  await settle();
  assert.equal(sure.calls.some(call => call[0] === WHY), false);   // a good answer asks nothing more
});
