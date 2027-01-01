const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./worker.js');

const page = (url, content = 'A page about memory') => ({ content, url, source_type: 'browser', metadata: {} });
const auto = (document, url = document.url, tab = {}) => [{ type: 'AUTO_INGEST', document }, { url, tab: { id: 1, ...tab } }];

test('the worker enforces the policy itself', async () => {
  const worker = load({ captureMode: 'allow', allowlist: ['example.com'] });
  assert.equal((await worker.message(...auto(page('https://example.com/a')))).ok, true);
  assert.equal((await worker.message(...auto(page('https://other.com/a')))).reason, 'site_not_allowed');
  assert.equal((await worker.message(...auto(page('https://example.com/b'), 'https://other.com/'))).ok, false);
  assert.equal((await worker.message(...auto(page('https://example.com/c'), undefined, { incognito: true }))).ok, false);
  assert.equal(worker.sent.length, 1);
});

test('unchanged pages are sent once, changed pages again', async () => {
  const worker = load({ captureMode: 'all' });
  const results = await Promise.all([
    worker.message(...auto(page('https://example.com/a'))),
    worker.message(...auto(page('https://example.com/a'))),
    worker.message(...auto(page('https://example.com/a', 'Updated'))),
  ]);
  assert.deepEqual(results.map(result => result.ok), [true, false, true]);
});

test('a video is saved again only from a clearly different position', async () => {
  const worker = load({ captureMode: 'allow', allowlist: ['youtube.com'] });
  const video = position => ({ ...page(`https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=${position}s`),
    source_type: 'youtube', metadata: { video_id: 'dQw4w9WgXcQ', video_position: position } });
  const outcomes = [];
  for (const position of [60, 70, 600]) outcomes.push((await worker.message(...auto(video(position)))).ok);
  assert.deepEqual(outcomes, [true, false, true]);
});

test('only granted sites are registered, and turning off unregisters', async () => {
  const worker = load({ captureMode: 'allow', allowlist: ['a.com', 'b.com'] }, origin => origin.includes('a.com'));
  await worker.listeners.installed();
  assert.deepEqual([...worker.scripts.get('reseen-auto').matches], ['*://*.a.com/*']);
  worker.local.captureMode = 'off';
  await worker.listeners.added();
  assert.equal(worker.scripts.size, 0);
});

test('a page cannot use the manual save message', async () => {
  const worker = load({ captureMode: 'off' });
  assert.equal(await worker.message({ type: 'INGEST', document: page('https://a.com/') }, { tab: { id: 1 } }), undefined);
  assert.equal(worker.sent.length, 0);
});
