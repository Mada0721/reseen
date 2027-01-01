const test = require('node:test');
const assert = require('node:assert/strict');
const { replay, youtube, target, load } = require('./feed');
const crop = require('../regions.js');

const box = { left: 10, top: 40, right: 330, bottom: 220, viewportWidth: 800, viewportHeight: 600, scale: 1.25 };
const link = { url: target, content: 'Artemis update', metadata: { item_key: 'youtube:12345678901' } };
const row = { item: link, bounds: box, stamp: 'scene' };

test('only the popup can save a selected card, exclusions and matching IDs still apply', async () => {
  const popup = { url: 'chrome-extension://self/popup.html' };
  const doc = { ...link, source_type: 'browser', metadata: { ...link.metadata, exposure: 'recommendation' },
    feed_picture: { item_key: link.metadata.item_key, bounds: box, jpeg: 'test' } };
  const message = { type: 'SAVE_CARD', address: youtube, document: doc };
  const worker = load({ captureMode: 'off' });
  assert.equal(await worker.message(message, { ...popup, tab: { id: 1 } }), undefined);
  assert.equal(await worker.message(message, { url: youtube }), undefined);
  assert.equal((await worker.message({ ...message, address: 'https://x.com/home' }, popup)).ok, false);
  worker.local.blocklist = ['youtube.com'];
  assert.equal((await worker.message(message, popup)).ok, false);
  worker.local.blocklist = [];
  assert.equal((await worker.message({ ...message, document: { ...doc, feed_picture: {} } }, popup)).ok, false);
  assert.equal(worker.sent.length, 0);
  assert.equal((await worker.message(message, popup)).ok, true);
  assert.deepEqual(worker.sent, [doc]);
  assert.equal(worker.local.captureMode, 'off');
});

test('only use stable regions at the expected tab resolution, rounding inwards', () => {
  const [hit] = crop.match([row], [row], 1000, 750);
  assert.deepEqual(hit.pixels, [13, 50, 399, 225]);
  for (const change of [{ stamp: 'other' }, { item: { ...link, url: youtube } },
    { item: { ...link, content: 'Another title' } }, { bounds: { ...box, left: 12 } }]) {
    assert.equal(crop.match([row], [{ ...row, ...change }], 1000, 750).length, 0);
  }
  for (const dimensions of [[800, 600], [1000, 900], [0, 0]]) {
    assert.equal(crop.match([row], [row], ...dimensions).length, 0);
  }
  for (const change of [{ left: -1 }, { top: NaN }, { bottom: 700 }, { right: 11 }]) {
    const invalid = { ...row, bounds: { ...box, ...change } };
    assert.equal(crop.match([invalid], [invalid], 1000, 750).length, 0);
  }
});

test('a different tab, window, page or private context cancels the one-off check', () => {
  const tab = { id: 8, windowId: 1, active: true, url: youtube, incognito: false };
  assert.ok(crop.sameTab(tab, tab));
  for (const change of [{ id: 7 }, { windowId: 2 }, { active: false }, { url: target }, { incognito: true }]) {
    assert.equal(crop.sameTab(tab, { ...tab, ...change }), false);
  }
});

test('single photo on X uses its owning link even when the site draws it as a background', async () => {
  const url = 'https://x.com/NASA/status/2138009661886365950';
  const page = await replay('https://x.com/NASA', url, 'Lunar exploration and science');
  const { node, document, context, worker } = page;
  context.scrollX = context.scrollY = 0;
  const photo = { href: url + '/photo/1', closest: () => node,
    getBoundingClientRect: () => ({ ...box, top: 100, width: 320, height: 120 }) };
  node.querySelectorAll = () => [photo];
  document.querySelectorAll = () => [node];
  document.elementFromPoint = (x, y) => y < 70 ? node : photo;
  const read = () => context.OmniGlimpses.regions('https://x.com/NASA');
  assert.equal((await read())[0].item.url, url);
  photo.href = url + '/photo/2';
  assert.equal((await read()).length, 0);
  photo.href = url + '/photo/1';
  document.elementFromPoint = (x, y) => y < 70 ? node : {};
  assert.equal((await read()).length, 0);
  worker.local.blocklist = ['x.com'];
  assert.equal(await read(), null);
  assert.equal(worker.sent.length, 0);
});
