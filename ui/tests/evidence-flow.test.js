// Checking a result must not lose it: what stays, what is said when something is missing, what must go.
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { open, source } = require('./overlay');

const settle = () => new Promise(resolve => setImmediate(resolve));
const row = (id, extra = {}) => ({ id, timestamp: 1000 + id, source: 'screen', app_name: 'Demo', window_title: `Page ${id}`, ocr_text: 'motor text', tags: [], ...extra });

function start({ results = [row(1), row(2)], similar, captures = {}, language } = {}) {
  const page = open(language);
  const { API, One, Results, window, document } = page.context;
  const calls = [];
  API.recall = async () => ({ results });
  API.visual = async () => null;
  API.similar = async (...args) => { calls.push(args); return similar ? similar(...args) : { results: [] }; };
  API.getCaptureThumbnailUrl = API.getCaptureImageUrl = id => 'local/' + id;
  API.getMoments = async () => ({ moments: [] });
  API.getCapture = async id => (id in captures ? captures[id] : row(id));
  window.omni.openSettings = section => calls.push(['settings', section]);
  const leave = hidden => { document.hidden = hidden; page.page('visibilitychange'); };
  const region = (id = 50, timestamp = 9000) => { Results.fromRegion(id, {}, [0, 0, 20, 20], timestamp); return settle(); };
  const detail = async id => { One.show(id); await settle(); await settle(); };
  const meta = () => page.node('results-meta').textContent;
  return { ...page, API, One, Results, calls, leave, region, detail, meta, grid: () => page.node('results-grid').innerHTML };
}

test('looking at the source and coming back shows the same image results and the same open result', async () => {
  const ui = start({ similar: () => ({ results: [row(7)] }) });
  await ui.region();
  await ui.detail(7);
  ui.leave(true);
  assert.equal(ui.timers.at(-1).ms, 30 * 60 * 1000);
  ui.leave(false);
  ui.events['focus-search']();
  assert.equal(ui.One.isOpen(), true);
  ui.One.hide();
  ui.events['focus-search']();
  assert.match(ui.grid(), /data-id="7"/);
  assert.equal(ui.node('image-query').hidden, false);
  assert.equal(ui.calls.length, 1);
  // A picture left for good does not stay in memory.
  ui.leave(true);
  ui.timers.at(-1).run();
  assert.equal(ui.node('image-query').hidden, true);
  assert.equal(ui.grid(), '');
});

test('a deleted capture leaves the results at once, even from an answer already on its way', async () => {
  const ui = start();
  await ui.Results.runSearch('motor');
  ui.API.deleteCapture = async () => true;
  await ui.detail(1);
  ui.node('detail-delete').dispatch('click');
  assert.equal(ui.node('detail-confirm').hidden, false);
  ui.key('Escape');   // takes back the question, not the result
  assert.deepEqual([ui.node('detail-confirm').hidden, ui.One.isOpen()], [true, true]);
  ui.node('detail-delete-now').dispatch('click', { target: {} });
  await settle();
  assert.equal(ui.One.isOpen(), false);
  assert.deepEqual(Array.from(ui.Results.selection().results, hit => hit.id), [2]);
  assert.equal(ui.meta(), '1 result');
  await ui.Results.runSearch('motor');
  assert.doesNotMatch(ui.grid(), /data-id="1"/);
  assert.match(ui.grid(), /data-id="2"/);
});

test('a failed deletion keeps the capture and says so in the window', async () => {
  const ui = start();
  await ui.Results.runSearch('motor');
  ui.API.deleteCapture = async () => null;
  await ui.detail(1);
  ui.node('detail-delete-now').dispatch('click', { target: {} });
  await settle();
  assert.equal(ui.One.isOpen(), true);
  assert.match(ui.node('detail-notice').textContent, /could not be deleted/);
  assert.equal(ui.Results.selection().results.length, 2);
});

test('deleting the capture a fragment comes from also removes the fragment', async () => {
  const ui = start({ similar: () => ({ results: [row(7)] }) });
  await ui.region(50);
  ui.Results.forget(50);
  assert.equal(ui.node('image-query').hidden, true);
  assert.equal(ui.node('region-example').hidden, true);
  assert.equal(ui.Results.selection(), null);
});

test('a capture that is gone leaves the list, a silent service does not pass for a deletion', async () => {
  const ui = start({ captures: { 1: null, 2: undefined } });
  await ui.Results.runSearch('motor');
  await ui.detail(2);
  assert.match(ui.node('detail-panel').innerHTML, /not responding/);
  assert.equal(ui.Results.selection().results.length, 2);
  await ui.detail(1);
  assert.match(ui.node('detail-panel').innerHTML, /no longer exists/);
  assert.deepEqual(Array.from(ui.Results.selection().results, hit => hit.id), [2]);
});

test('leaving private mode never announces a capture that is off', () => {
  const ui = start();
  const dot = () => ui.node('privacy-indicator').title;
  ui.events['status-update']({ private_mode: false, capture_enabled: false, today_captures: 0, total_captures: 3 });
  assert.equal(dot(), 'Capture is paused');
  ui.events['private-mode-changed'](true);
  assert.equal(dot(), 'Private mode is on');
  ui.events['private-mode-changed'](false);
  assert.equal(dot(), 'Capture is paused');
  assert.equal(ui.node('privacy-indicator').attributes['aria-label'], 'Capture is paused');
  ui.events['status-update']({ private_mode: false, capture_enabled: true });
  assert.equal(dot(), 'Capture is on');
});

test('without the optional model the image search leads to its setting and runs again on return', async () => {
  let installed = false;
  const ui = start({ similar: () => (installed ? { results: [row(7)] } : { results: [], message: 'The visual model is not installed yet.' }) });
  await ui.region();
  assert.equal(ui.meta(), 'The visual model is not installed yet.');
  assert.equal(ui.node('image-setup').hidden, false);
  ui.node('image-setup').dispatch('click');
  assert.deepEqual(ui.calls.at(-1), ['settings', 'image-search']);
  ui.leave(true);
  installed = true;
  ui.leave(false);
  await settle();
  assert.equal(ui.node('image-setup').hidden, true);
  assert.match(ui.grid(), /data-id="7"/);
});

test('Search earlier reaches the earliest kept sighting, and says how far the history goes', async () => {
  const day = 86400 * 365;
  let answer = { results: [row(9, { timestamp: 8000 })] };
  const ui = start({ similar: () => answer });
  await ui.region(50, 9000);
  const earlier = async () => {
    ui.node('search-input').dispatch('keydown', { key: 'Enter' });
    await settle();
    ui.node('detail-refine').children[0].dispatch('click');
    await settle();
  };
  assert.equal(ui.calls[0][6], '');
  answer = { covers_from: day, weak: false, results: [row(3, { timestamp: 5000 }), row(2, { timestamp: 4000 })] };
  await earlier();
  assert.deepEqual([ui.calls[1][2], ui.calls[1][6]], [7999, 'earliest']);
  assert.match(ui.grid(), /^[^]*data-id="2"[^]*Earliest kept[^]*data-id="3"/);
  assert.equal(ui.grid().match(/Earliest kept/g).length, 1);
  assert.match(ui.meta(), /It may have appeared before\. Pictures are kept since .*1971/);
  answer = { covers_from: null, weak: false, results: [] };
  await earlier();
  assert.equal(ui.meta(), 'No earlier sighting is kept.');
});

test('a weak answer, or a service without this search, promises no earliest sighting', async () => {
  let answer = { results: [row(9)] };
  const ui = start({ similar: () => answer });
  await ui.region();
  ui.node('search-input').dispatch('keydown', { key: 'Enter' });
  await settle();
  ui.node('detail-refine').children[0].dispatch('click');
  await settle();
  assert.doesNotMatch(ui.grid() + ui.meta(), /Earliest|kept/);
  answer = { covers_from: 500, weak: true, results: [row(9, { area: [0, 0, 1, 1] })] };
  await ui.Results.runSearch('');
  assert.match(ui.meta(), /^No close match found\. These are only suggestions\./);
  assert.doesNotMatch(ui.grid(), /Earliest/);
});

test('the fragment itself can be the earliest one: a later sighting never takes its place', async () => {
  const ui = start({ similar: () => ({ covers_from: 1, weak: false, results: [row(9, { timestamp: 5000 })] }) });
  await ui.region(50, 100);
  ui.node('search-input').dispatch('keydown', { key: 'Enter' });
  await settle();
  ui.node('detail-refine').children[0].dispatch('click');
  await settle();
  assert.doesNotMatch(ui.grid(), /Earliest kept/);
});

test('the passage is marked in the saved text as nodes, whatever it contains', () => {
  const { Results } = start();
  const bad = '<img src=x onerror=alert(1)>';
  const parts = Results.markedText(`Été before. ${bad} an été passage. été after`, { passage: `… ${bad} an été passage. …`, words: ['ete', '(a|b)+'] });
  assert.equal(parts.map(part => part.textContent).join(''), `Été before. ${bad} an été passage. été after`);
  assert.ok(parts.every(part => part.html === ''));
  assert.deepEqual(Array.from(parts.filter(part => part.tag === 'mark'), part => part.textContent), ['été']);
  const words = Results.markedText('one motor, two motors', { words: ['motor'] });
  assert.equal(words.filter(part => part.tag === 'mark').length, 2);
  assert.equal(Results.markedText('plain', {}).length, 1);
});

test('a text without a picture shows the one lent by the screen, in the list and once open, and says so', async () => {
  const web = { source: 'browser', url: 'https://a.example/recipes', picture_id: 40 };
  const ui = start({ results: [row(1, web), row(2, { ...web, picture_id: null })], captures: { 1: row(1, web) } });
  await ui.Results.runSearch('motor');
  assert.match(ui.grid(), /src="local\/40"/);
  assert.doesNotMatch(ui.grid(), /local\/[12]"/);
  await ui.detail(1);
  assert.match(ui.node('detail-panel').innerHTML, /src="local\/40"/);
  assert.equal(ui.node('detail-kept').textContent, 'The picture is your screen around that moment.');
  ui.node('detail-image').dispatch('error');
  assert.equal(ui.node('detail-kept').textContent, 'The picture cannot be shown. Saved here: the text.');
});

test('what is missing and what is kept are said, and nothing is said when all is here', async () => {
  const web = { source: 'browser', url: 'https://x.com/alex/status/456', tags: ['post'], source_metadata: { exposure: 'post', item_key: 'x:789' } };
  const ui = start({ captures: { 1: row(1, web), 2: row(2, { image_path: '', thumbnail_path: 't', url: 'https://a.example/' }),
    3: row(3, { url: 'https://a.example/' }), 4: row(4, { image_path: 'i', url: 'https://a.example/' }), 5: row(5, { source: 'file', source_metadata: '{}' }),
    6: row(6, { source: 'file', source_metadata: '{"pages_to_read":[4,5,6],"pages_left_out":2}' }) } });
  let state = 'missing', opens = false, others = [{ id: 1, title: '<b>c</b>.pdf', folder: 'Old' }];
  const asked = [];
  ui.context.window.omni.originalFile = async (id, act, page) => { asked.push([id, act, page]); return { state, opens, others, opened: false }; };
  const kept = async id => { await ui.detail(id); await settle(); return ui.node('detail-kept').textContent; };
  assert.equal(await kept(1), 'The saved link does not match this item, so it is not offered. Saved here: the text.');
  assert.equal(await kept(2), 'The full picture is no longer kept. Saved here: a small picture + the text.');
  assert.equal(await kept(3), 'The picture is no longer kept. Saved here: the text.');
  assert.equal(await kept(4), '');
  assert.equal(ui.node('detail-kept').hidden, true);
  ui.node('detail-image').dispatch('error');
  assert.equal(ui.node('detail-kept').textContent, 'The picture cannot be shown. Saved here: the text.');
  assert.equal(await kept(5), 'The file cannot be found at its saved place. Saved here: the text.');
  assert.equal(ui.node('detail-show-file').hidden, true);
  assert.deepEqual(ui.node('detail-others').children.map(button => button.textContent), ['<b>c</b>.pdf · Old']);
  state = 'changed', opens = true, others = [];
  assert.equal(await kept(5), 'The file has changed since this copy. Saved here: the text.');
  assert.equal(ui.node('detail-show-file').hidden, false);
  assert.deepEqual([ui.node('detail-open-file').hidden, ui.node('detail-others').hidden], [false, true]);
  ui.node('detail-open-file').click();
  await settle();
  assert.deepEqual(asked.at(-1), [5, 'open', undefined]);
  assert.equal(ui.node('detail-notice').textContent, 'The file could not be opened.');
  state = 'same';
  assert.equal(await kept(6), 'Scanned pages not read yet: 3. They are read while you are away. Pages not read: 2.');
});

test('a result opens at its place in the Timeline, and Escape comes back to it', async () => {
  const ui = start();
  ui.node('view-search').classList.add('active');   // as the page starts
  await ui.Results.runSearch('motor');
  await ui.detail(1);
  ui.node('detail-nearby').children[0].dispatch('click');
  assert.equal(ui.One.isOpen(), false);
  assert.equal(ui.node('view-timeline').classList.contains('active'), true);
  ui.key('Escape');
  await settle();
  assert.equal(ui.node('view-search').classList.contains('active'), true);
  assert.equal(ui.One.isOpen(), true);
  assert.deepEqual(ui.done, []);
  ui.key('Escape');
  ui.key('Escape');
  assert.deepEqual(ui.done, []);
});

test('the keyboard returns to the field, which names the result it would open', async () => {
  const ui = start();
  await ui.Results.runSearch('motor');
  const input = ui.node('search-input');
  assert.deepEqual([input.attributes['aria-expanded'], input.attributes['aria-activedescendant']], ['true', 'result-1']);
  input.dispatch('keydown', { key: 'ArrowDown' });
  assert.equal(input.attributes['aria-activedescendant'], 'result-2');
  assert.equal(ui.node('search-live').textContent, '2 results');
  let focused = 0;
  input.focus = () => { focused += 1; };
  ui.context.document.body = {};
  ui.context.document.activeElement = ui.context.document.body;   // a click on a result leaves the keyboard nowhere
  await ui.detail(1);
  ui.One.hide();
  assert.equal(focused, 1);
  await ui.Results.runSearch('');
  assert.deepEqual([input.attributes['aria-expanded'], input.attributes['aria-activedescendant']], ['false', undefined]);
});

test('the service receives the order only when it is asked, and an absent capture differs from a silence', async () => {
  const sent = [];
  let reply = { ok: true, data: {} };
  const context = { document: { addEventListener() {} }, console: { warn() {} }, window: { omni: { api: async (...args) => { sent.push(args); return reply; } } } };
  const API = vm.runInNewContext(`${source('api.js')};API`, context);
  await API.similar({ capture_id: 1, box: [0, 0, 9, 9] }, 1, 2);
  await API.similar({ capture_id: 1, box: [0, 0, 9, 9] }, 1, 2, '', 'all', [], 'earliest');
  assert.deepEqual(sent.map(([, , body]) => body.order), [undefined, 'earliest']);
  reply = { ok: false, status: 404 };
  assert.equal(await API.getCapture(1), null);
  reply = { ok: false, error: 'fetch failed' };
  assert.equal(await API.getCapture(1), undefined);
});

