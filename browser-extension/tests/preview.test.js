const test = require('node:test');
const assert = require('node:assert/strict');
const { replay, youtube, target } = require('./feed');

test('a paused player supplies a position, without claiming watch time', async () => {
  const { context, document } = await replay(youtube, target, 'Example title of a video');
  document.title = 'Test flight - YouTube';
  document.querySelectorAll = () => [];
  document.querySelector = s => s.includes('video,') ? { currentTime: 65, duration: 360, paused: true } : null;
  require('node:vm').runInContext(require('node:fs').readFileSync(require.resolve('../extract.js'), 'utf8'), context);
  const doc = context.OmniExtract.snapshot();
  assert.match(doc.content, /Player position 1:05/);
  assert.equal(doc.metadata.video_position, 65);
  assert.match(doc.url, /&t=65s$/);
});

test('one-off feed checks report only counts and do not send or change settings', async () => {
  const { context, worker, document, node } = await replay(youtube, target, 'Example title of a video');
  worker.local.captureMode = 'off';
  const before = JSON.stringify(worker.local);
  document.hasFocus = () => false; // Chrome focuses the popup.
  node.querySelectorAll = () => [];
  document.querySelectorAll = () => [node, node];
  context.setTimeout = fn => fn();
  const result = await context.OmniGlimpses.preview(youtube);
  assert.deepEqual({ ...result }, { links: 1, pictures: 0, blocked: 0 });
  assert.equal(JSON.stringify(worker.local), before);
  assert.equal(worker.sent.length, 0);
});

test('the preview refuses excluded sites, navigation, hidden tabs and secret fields', async () => {
  for (const change of [
    p => { p.worker.local.blocklist = ['youtube.com']; },
    p => { p.context.location = new URL(target); },
    p => { p.document.visibilityState = 'hidden'; },
    p => { p.context.OmniExtract.hasSecretField = () => true; },
    p => { p.context.chrome.extension.inIncognitoContext = true; },
  ]) {
    const page = await replay(youtube, target, 'Example title of a video');
    let read = false;
    page.document.querySelectorAll = () => { read = true; return [page.node]; };
    page.context.setTimeout = fn => { change(page); fn(); };
    change(page);
    assert.equal(await page.context.OmniGlimpses.preview(youtube), null);
    assert.equal(read, false);
  }
});

test('a changing link is not counted, and a mid-check exclusion cancels the preview', async () => {
  const page = await replay(youtube, target, 'Example title of a video');
  page.document.querySelectorAll = () => [page.node];
  page.context.setTimeout = fn => { page.node.href = target.replace('12345678901', 'abcdefghijk'); fn(); };
  assert.equal((await page.context.OmniGlimpses.preview(youtube)).links, 0);
  page.context.setTimeout = fn => { page.worker.local.blocklist = ['youtube.com']; fn(); };
  assert.equal(await page.context.OmniGlimpses.preview(youtube), null);
});
