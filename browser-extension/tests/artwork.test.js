const test = require('node:test');
const assert = require('node:assert/strict');
const { replay, youtube, target } = require('./feed');

async function card({ permission = true, post = false } = {}) {
  const url = post ? 'https://x.com/a/status/456' : target;
  const page = await replay(post ? 'https://x.com/home' : youtube, url, 'Green motor in the garden');
  const { node, document, context, worker } = page;
  const link = { href: post ? url + '/photo/1' : url };
  const image = {
    complete: true, isConnected: true, naturalWidth: 640, naturalHeight: 360,
    currentSrc: post ? 'https://pbs.twimg.com/media/example.jpg' : 'https://i.ytimg.com/vi/12345678901/hq.jpg',
    closest: selector => selector === 'a[href]' ? link : selector.includes('tweetPhoto') ? photo : node,
    getBoundingClientRect: () => ({ top: 80, bottom: 260, left: 10, right: 330, width: 320, height: 180 }),
  };
  // X draws the photo in a block over a transparent image.
  const drawn = { ...image, closest: () => node };
  const photo = { querySelectorAll: () => [drawn] };
  const selected = [], requests = [];
  context.AbortSignal = AbortSignal;
  context.fetch = async (address, options) => {
    requests.push({ address, options });
    return { ok: true, blob: async () => 'pixels' };
  };
  context.createImageBitmap = async () => ({ width: 640, height: 360, close() {} });
  node.querySelectorAll = () => [image];
  context.getComputedStyle = element => ({ objectFit: 'fill', visibility: 'visible', transform: 'none',
    opacity: post && element === image ? '0' : '1', backgroundImage: `url("${image.currentSrc}")`,
    backgroundSize: 'cover', backgroundPosition: '50% 50%' });
  document.elementFromPoint = (x, y) => y < 70 ? node : post ? drawn : image;
  document.createElement = tag => {
    assert.equal(tag, 'canvas');
    return {
      getContext: () => ({ drawImage: img => selected.push(img) }),
      toDataURL: () => 'data:image/jpeg;base64,/9j/2Q==',
    };
  };
  worker.local.feedPictures = permission;
  await page.changed({ feedPictures: {} }, 'local');
  await new Promise(resolve => setImmediate(resolve));
  return { ...page, link, image, selected, requests, async save() {
    await page.sample(); await page.sample(); await page.sample();
    assert.equal(worker.sent.length, 1);
    return worker.sent[0];
  } };
}

test('only the authorized, visible artwork for the exact link goes with the item', async () => {
  for (const post of [false, true]) {
    const page = await card({ post });
    const doc = await page.save();
    assert.equal(page.selected.length, 1);
    // One request, for the address on screen, without cookies or the address of the page.
    assert.deepEqual(page.requests.map(request => request.address), [page.image.currentSrc]);
    const { credentials, referrerPolicy, redirect, cache } = page.requests[0].options;
    assert.deepEqual([credentials, referrerPolicy, redirect, cache], ['omit', 'no-referrer', 'error', 'force-cache']);
    assert.equal(doc.feed_picture.jpeg, '/9j/2Q==');
    assert.equal(doc.feed_picture.bounds.top, 80);
    assert.equal(doc.feed_picture.item_key, post ? 'x:456' : 'youtube:12345678901');
    assert.equal(doc.metadata.video_position, undefined);
    assert.equal(JSON.stringify(doc).includes(page.image.currentSrc), false);
  }
});

test('disabled, unreadable, stale, clipped, covered and ambiguous images fall back to text', async () => {
  const off = await card({ permission: false });
  assert.equal((await off.save()).feed_picture, undefined);
  assert.equal(off.selected.length + off.requests.length, 0);
  for (const modify of [
    p => { p.link.href = youtube; },
    p => { p.image.complete = false; },
    p => { p.image.currentSrc = 'https://i.ytimg.com/vi/00000000000/hq.jpg'; },
    p => { p.context.innerHeight = 120; },
    p => { p.node.querySelectorAll = () => [p.image, p.image]; },
    p => { p.document.elementFromPoint = (x, y) => y < 70 ? p.node : {}; },
    p => { p.document.createElement = () => { throw Error('unreadable'); }; },
    p => { p.context.fetch = async () => { throw TypeError('Failed to fetch'); }; },
    p => { p.context.fetch = async () => ({ ok: false }); },
    p => { p.image.currentSrc = 'https://elsewhere.example/vi/12345678901/hq.jpg'; },
    p => { p.context.createImageBitmap = async () => ({ width: 100, height: 100, close() {} }); },
    p => { p.context.getComputedStyle = () => ({ objectFit: 'cover', visibility: 'hidden' }); },
  ]) {
    const page = await card();
    modify(page);
    const doc = await page.save();
    assert.equal(doc.feed_picture, undefined);
    assert.equal(doc.url, target);
  }
});

test('a picture that comes entirely into view after its text joins the same item, once', async () => {
  const page = await card();
  const whole = page.image.getBoundingClientRect;
  page.image.getBoundingClientRect = () => ({ top: -90, bottom: 90, left: 10, right: 330, width: 320, height: 180 });
  for (let i = 0; i < 4; i++) await page.sample();
  assert.equal(page.worker.sent.length, 1);
  assert.equal(page.worker.sent[0].feed_picture, undefined);
  page.image.getBoundingClientRect = whole;
  for (let i = 0; i < 6; i++) await page.sample(20000);
  assert.equal(page.worker.sent.length, 2);
  const [text, picture] = page.worker.sent;
  assert.equal(picture.feed_picture.completes, true);
  assert.equal(picture.timestamp, text.timestamp);
  assert.equal(page.requests.length, 1);
});

test('an unreadable picture is asked for once and its text is not sent again', async () => {
  const page = await card();
  let asked = 0;
  page.context.fetch = async () => { asked++; throw TypeError('Failed to fetch'); };
  for (let i = 0; i < 8; i++) await page.sample();
  assert.equal(asked, 1);
  assert.equal(page.worker.sent.length, 1);
});

test('a page cannot claim that a picture completes an item', async () => {
  const { load, on, from } = require('./feed');
  const worker = load({ ...on, feedPictures: true });
  await worker.message({ type: 'GLIMPSE', document: { content: 'Visible recommendation about magnets', url: target,
    source_type: 'browser', timestamp: 5, metadata: { exposure: 'recommendation' },
    feed_picture: { item_key: 'youtube:12345678901', completes: true } } }, from(youtube));
  assert.equal(worker.sent[0].feed_picture.completes, undefined);
});

test('a picture that was not on screen is never asked for', async () => {
  for (const modify of [
    p => { p.context.innerHeight = 120; },
    p => { p.document.elementFromPoint = (x, y) => y < 70 ? p.node : {}; },
    p => { p.document.visibilityState = 'hidden'; },
    p => { p.context.OmniExtract.hasSecretField = () => true; },
    p => { p.worker.local.blocklist = ['youtube.com']; return p.changed({ blocklist: {} }, 'local'); },
    p => { p.image.currentSrc = 'https://elsewhere.example/vi/12345678901/hq.jpg'; },
  ]) {
    const page = await card();
    await modify(page);
    for (let i = 0; i < 4; i++) await page.sample();
    assert.equal(page.requests.length, 0, String(modify));
  }
});

// YouTube lays its player over the card under the mouse 0.1 s after it arrives; the picture stays in place below.
const preview = { closest: selector => (selector === 'ytd-video-preview' ? preview : null) };

test('the preview YouTube plays under the mouse does not cost the picture seen just before', async () => {
  const page = await card();
  await page.sample();
  page.document.elementFromPoint = (x, y) => y < 70 ? page.node : preview;
  for (let i = 0; i < 5; i++) await page.sample();
  assert.equal(page.worker.sent.length, 1);
  assert.equal(page.worker.sent[0].feed_picture.item_key, 'youtube:12345678901');
  assert.equal(page.requests.length, 1);
});

test('a picture never seen uncovered, replaced below the preview or covered by anything else is not kept', async () => {
  for (const [first, modify] of [
    [0, () => {}],
    [1, p => { p.image.currentSrc = 'https://i.ytimg.com/vi/12345678901/other.jpg'; }],
    [1, p => { p.document.elementFromPoint = (x, y) => y < 70 ? p.node : { closest: () => null }; }],
  ]) {
    const page = await card();
    for (let i = 0; i < first; i++) await page.sample();
    page.document.elementFromPoint = (x, y) => y < 70 ? page.node : preview;
    modify(page);
    for (let i = 0; i < 6; i++) await page.sample();
    assert.equal(page.worker.sent.length, 1);
    assert.equal(page.worker.sent[0].feed_picture, undefined);
    assert.equal(page.requests.length, 0);
  }
});

test('the badge of the card may cover an edge, never the middle or most of the picture', async () => {
  for (const [covered, kept] of [[(x, y) => y > 240, true], [(x, y) => y > 240 || (x < 60 && y < 110), true],
    [(x, y) => y > 240 || y < 110, false], [(x, y) => x > 150 && x < 190 && y > 150 && y < 190, false],
    [(x, y) => y > 150, false]]) {
    const page = await card();
    const badge = { closest: () => page.node };
    page.document.elementFromPoint = (x, y) => y < 70 ? page.node : covered(x, y) ? badge : page.image;
    assert.equal(Boolean((await page.save()).feed_picture), kept, String(covered));
  }
});

test('a picture that moves or changes while it is read is not kept, its text is', async () => {
  for (const change of [
    p => { p.image.getBoundingClientRect = () => ({ top: 90, bottom: 270, left: 10, right: 330, width: 320, height: 180 }); },
    p => { p.document.elementFromPoint = (x, y) => y < 70 ? p.node : {}; },
    p => { p.link.href = youtube; },
  ]) {
    const page = await card();
    const read = page.context.fetch;
    page.context.fetch = (...args) => { change(page); return read(...args); };
    const doc = await page.save();
    assert.equal(doc.feed_picture, undefined, String(change));
    assert.equal(doc.url, target);
  }
});

test('a withdrawal or another page while a picture is read cancels the item', async () => {
  for (const change of [
    p => { p.worker.local.glimpses = false; return p.changed({ glimpses: {} }, 'local'); },
    p => { p.context.location = new URL('https://www.youtube.com/feed/subscriptions'); },
  ]) {
    const page = await card();
    const read = page.context.fetch;
    page.context.fetch = async (...args) => { await change(page); return read(...args); };
    await page.sample(); await page.sample();
    assert.equal(page.worker.sent.length, 0, String(change));
  }
});

test('lazy artwork has a bounded wait and an unchanged image needs two visibility samples', async () => {
  const page = await card();
  page.image.complete = false;
  await page.sample();
  page.image.complete = true;
  await page.sample();
  assert.equal(page.worker.sent.length, 0);
  await page.sample();
  assert.equal(page.worker.sent.length, 1);
  assert.equal(page.worker.sent[0].feed_picture.item_key, 'youtube:12345678901');
});

test('a picture-only X post needs separate image permission and a readable image', async () => {
  for (const permission of [false, true]) {
    const page = await card({ post: true, permission });
    const query = page.node.querySelector;
    page.node.querySelector = selector => selector.includes('tweetText') ? null : query(selector);
    await page.sample(); await page.sample();
    assert.equal(page.worker.sent.length, Number(permission));
    if (permission) {
      assert.ok(page.worker.sent[0].content.trim().length >= 20, "meets the local ingest minimum even for a short handle");
      assert.equal(page.worker.sent[0].metadata.text_bounds_css, undefined);
      assert.equal(page.worker.sent[0].feed_picture.item_key, 'x:456');
    }
  }
});

test('fractional Chromium coordinates do not produce long digit strings in stored bounds', async () => {
  const page = await card();
  const rect = page.node.getBoundingClientRect();
  const image = page.image.getBoundingClientRect();
  page.node.getBoundingClientRect = () => ({ ...rect, bottom: 58.80000114440918 });
  page.image.getBoundingClientRect = () => ({ ...image, bottom: 258.80000114440918 });
  const doc = await page.save();
  assert.equal(doc.metadata.text_bounds_css.bottom, 58.8);
  assert.equal(doc.feed_picture.bounds.bottom, 258.8);
});

test('the worker discards image bytes when the image option is withdrawn', async () => {
  const page = await card();
  await page.sample();
  page.worker.local.feedPictures = false;
  await page.sample();
  assert.equal(page.worker.sent.length, 1);
  assert.equal(page.worker.sent[0].feed_picture, undefined);
});
