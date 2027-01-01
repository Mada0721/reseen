// Continue: sentences with their source, and pages reopened once, only after a yes.
const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');

const settle = () => new Promise(resolve => setTimeout(resolve, 5));
const source = (id, title = `Screen ${id}`) => ({ id, timestamp: 1000 + id, app_name: 'code', title });
const pages = [1, 2, 3].map(id => ({ capture_id: id, url: `https://shop.test/${id}`, title: `Page ${id}`, site: 'shop.test', seen: 5000, position: null }));
const files = [{ capture_id: 11, title: 'quote.pdf', folder: 'papers', seen: 5000 }, { capture_id: 12, title: 'gone.pdf', folder: 'papers', seen: 5000 },
  { capture_id: 13, title: 'secret.pdf', folder: 'old', seen: 5000 }];
const card = (extra = {}) => ({ start_ts: 1000, end_ts: 5000, capture_count: 3, user_note: null, pages, files, sources: [source(9)], ...extra });

function open(shown, { already = [{}], states = {}, openUrl } = {}) {
  const calls = [], opened = [], stored = {};
  const omni = {
    openUrl: async url => { opened.push(url); return openUrl ? openUrl(url, opened) : true; },
    originalFile: async (id, act) => {
      const found = states[id] || { state: 'same', opens: true };
      if (act) opened.push(`${act}:${id}`);
      return act === 'open' ? { ...found, opened: true } : found;
    },
  };
  const API = { request: async (method, path, body) => {
    calls.push([method, path, body]);
    if (path === '/api/sessions/resume/open') return already.length > 1 ? already.shift() : already[0];
    if (method === 'PUT') return { card: { ...shown, user_note: { ...body, version: 1, updated_at: 6000, earlier: false, source: source(9) } } };
    return { card: shown };
  } };
  const globals = { API, omni, Detail: { show: id => calls.push(['show', id]) }, sessionStorage: {
    getItem: key => stored[key] ?? null, setItem: (key, value) => { stored[key] = value; } } };
  const page = load('resume.js', 'Resume', globals);
  const all = (node, test) => [...(test(node) ? [node] : []), ...node.children.flatMap(child => all(child, test))];
  const root = page.$('resume-card');
  const button = (label, at = 0) => all(root, node => node.tag === 'button' && node.textContent === label)[at];
  return { ...page, calls, opened, root, button, all: test => all(root, test),
    items: () => all(root, node => node.classes.has('resume-item')).map(node => ({ box: node.children[0], text: node.textContent })) };
}

async function chosen(options, shown = card()) {
  const page = open(shown, options);
  page.module.render(shown);
  await settle();
  return page;
}

test('the session shows its times and sources, and says when nothing can be reopened', () => {
  const page = open(card());
  page.module.render(card({ pages: [], files: [] }));
  assert.match(page.root.textContent, /From .+ to .+3 saved moments/);
  assert.match(page.root.textContent, /No page address or followed file was saved/);
  assert.equal(page.items().length, 0);
  page.all(node => node.tag === 'button' && /Screen 9/.test(node.textContent))[0].click();
  assert.deepEqual(page.calls.at(-1), ['show', 9]);
});

test('an earlier note can be edited, or a new one added to this session', async () => {
  const note = { source_id: 4, version: 3, goal: '', state: 'waiting', blocker: '', next_step: 'call Lea', updated_at: 900, earlier: true, source: source(4) };
  const shown = card({ user_note: note });
  for (const [label, id, version, before] of [['Edit my note', 4, 3, 'call Lea'], ['Add a note to this session', 9, 0, '']]) {
    const page = open(shown);
    page.module.render(shown);
    assert.match(page.root.textContent, /Your note from an earlier session/);
    page.button(label).click();
    const next = page.all(node => node.tag === 'input')[1];
    assert.equal(next.value, before);
    next.value = 'call Marie';
    page.button('Save my note').click();
    await settle();
    const [, , body] = page.calls.find(([method]) => method === 'PUT');
    assert.deepEqual([body.source_id, body.expected_version, body.next_step], [id, version, 'call Marie']);
    assert.match(page.root.textContent, /call Marie/);
  }
});

test('two entries only are opened, once; the open tab, the missing file and the revoked folder are explained', async () => {
  const page = await chosen({ already: [{ open: { 1: 'address', 3: 'title' }, unread: 1 }], states: { 12: { state: 'missing' }, 13: { state: '' } } });
  assert.deepEqual(page.opened, [], 'nothing opens before a yes');
  const [first, second, third, quote, gone, revoked] = page.items();
  assert.deepEqual([first, second, third, quote, gone, revoked].map(({ box }) => [box.checked, box.disabled]),
    [[false, true], [true, false], [false, false], [true, false], [false, true], [false, true]]);
  assert.match(first.text, /Already open/);
  assert.match(third.text, /A tab with this title is already open/);
  assert.match(gone.text, /moved or deleted/);
  assert.match(revoked.text, /no longer followed/);
  assert.match(page.root.textContent, /Some browser tabs could not be checked/);
  const go = page.button('Reopen the selection');
  go.click();
  go.click();
  await settle();
  go.click();
  await settle();
  assert.deepEqual(page.opened, ['https://shop.test/2', 'open:11']);
});

test('the pages and files are offered at once, and nothing opens by itself', async () => {
  const page = await chosen({});
  assert.ok(page.items().length);
  assert.deepEqual([page.opened, page.button('Stop').hidden], [[], true]);
});

test('stopped between two pages, the rest stays and nothing opens twice', async () => {
  let page;
  page = await chosen({ already: [{ open: {}, unread: 0 }], openUrl: (url, opened) => { if (opened.length === 1) page.button('Stop').click(); return true; } });
  page.button('Reopen the selection').click();
  await settle();
  assert.deepEqual(page.opened, ['https://shop.test/1']);
  assert.match(page.root.textContent, /1 opened\. 2 not opened\./);
  // The window was closed and opened again: what was opened is not proposed as if it were not.
  page.module.render(card());
  await settle();
  assert.equal(page.items()[0].box.checked, false);
  assert.match(page.items()[0].text, /Opened a moment ago/);
});

test('a page opened by hand while choosing is skipped, a failure is said and can be tried again', async () => {
  const page = await chosen({ already: [{ open: {}, unread: 0 }, { open: { 1: 'address' }, unread: 0 }], openUrl: url => !url.endsWith('/2') });
  page.items().slice(3).forEach(({ box }) => { box.checked = false; });
  page.button('Reopen the selection').click();
  await settle();
  assert.deepEqual(page.opened, ['https://shop.test/2', 'https://shop.test/3']);
  assert.match(page.items()[1].text, /Could not be opened/);
  assert.equal(page.items()[1].box.checked, true);
});

test('a file that may start something is only shown in its folder', async () => {
  const page = await chosen({ states: { 11: { state: 'same', opens: false } } }, card({ pages: [], files: files.slice(0, 1) }));
  assert.match(page.items()[0].text, /shown in its folder/);
  page.button('Reopen the selection').click();
  await settle();
  assert.deepEqual(page.opened, ['show:11']);
});
