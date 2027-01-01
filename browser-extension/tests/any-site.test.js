// Items of any site: what the person allowed, where a link may lead, and which picture may be read again.
// The shape of real pages is measured in Chrome and Edge by tests/measure/recovery/sites/measure.cjs.
const test = require('node:test');
const assert = require('node:assert/strict');
const { replay, load, from, policy } = require('./feed');

const page = 'https://www.shop.example/mugs';
const target = 'https://www.shop.example/p/blue-mug-12345';
const on = { captureMode: 'allow', allowlist: ['shop.example'], glimpses: true, allItems: true };
const item = (url = target, metadata = {}) => ({ type: 'GLIMPSE', document: { content: 'Shown on shop.example\nA blue mug', title: 'A blue mug', url,
  source_type: 'browser', tags: ['web', 'item'], metadata: { exposure: 'post', ...metadata } } });

test('the worker keeps an item of an allowed site with its own key, once', async () => {
  const worker = load(on);
  assert.equal((await worker.message(item(), from(page))).ok, true);
  assert.equal(worker.sent[0].metadata.item_key, 'web:' + target);
  assert.equal((await worker.message(item(), from(page))).reason, 'already_saved');
  // The result of a search may lead elsewhere. Its site is not read, only its link is kept.
  assert.equal((await worker.message(item('https://elsewhere.example/a/12345'), from(page))).ok, true);
});

test('nothing is taken without the yes for all sites, on another site, or where a page is private', async () => {
  for (const [settings, sender] of [[{ ...on, allItems: false }, page], [{ ...on, allItems: 'true' }, page], [{ ...on, glimpses: false }, page],
    [{ ...on, captureMode: 'off' }, page], [{ ...on, blocklist: ['shop.example'] }, page], [on, 'https://other.example/'], [on, 'http://www.shop.example/mugs'],
    [on, 'https://www.shop.example/login'], [on, 'https://www.shop.example/my-account/x'], [on, 'https://www.shop.example/orders'], [on, 'https://www.shop.example/messages/4'],
    [{ ...on, captureMode: 'all' }, 'https://mail.google.com/mail/u/0'], [{ ...on, captureMode: 'all' }, 'https://www.my-bank.example/'],
    [{ ...on, allowlist: ['mail.google.com'] }, 'https://mail.google.com/mail/u/0'], [{ ...on, allowlist: ['discord.com'] }, 'https://discord.com/channels/1']]) {
    const worker = load(settings);
    assert.equal((await worker.message(item(new URL('/p/blue-mug-12345', sender).href), from(sender))).ok, false, JSON.stringify([settings, sender]));
    assert.equal(worker.sent.length, 0);
  }
  const worker = load(on);
  for (const sender of [{ ...from(page), frameId: 2 }, { ...from(page), tab: { active: false } }, { ...from(page), tab: { active: true, incognito: true } }]) {
    assert.equal((await worker.message(item(), sender)).ok, false);
  }
  assert.equal((await load(on, () => false).message(item(), from(page))).ok, false);
});

test('a site excluded by the person is not reached through a link either', async () => {
  const worker = load({ ...on, blocklist: ['elsewhere.example'] });
  for (const url of ['https://elsewhere.example/a/12345', 'https://www.my-bank.example/a/12345', 'https://www.shop.example/account/12345', 'https://www.shop.example/p/a?token=abc']) {
    assert.equal((await worker.message(item(url), from(page))).ok, false, url);
  }
});

test('a site whose terms refuse it is read only once the person allowed it by name', async () => {
  for (const [url, reason] of [['https://www.linkedin.com/feed/', 'extension'], ['https://www.facebook.com/', 'automatic'], ['https://www.instagram.com/', 'automatic'],
    ['https://www.tiktok.com/foryou', 'any'], ['https://old.reddit.com/', 'any']]) {
    assert.equal(policy.forbidden(url), reason);
    const site = new URL(url).hostname.replace(/^www\./, ''), domain = Object.keys(policy.FORBIDDEN).find(name => policy.hostMatches(site, name));
    const pattern = `*://*.${domain}/*`, shown = item(new URL('/p/something-12345', url).href);
    const read = { type: 'AUTO_INGEST', document: { content: 'A page', url, source_type: 'browser', metadata: {} } };
    const every = { ...on, captureMode: 'all', allowlist: [] };
    assert.equal(policy.evaluate(url, every).reason, 'site_forbids');
    let worker = load(every);
    assert.equal((await worker.message(shown, from(url))).ok, false);
    assert.equal((await worker.message(read, from(url))).ok, false);
    await worker.listeners.installed();
    assert.ok(worker.scripts.get('reseen-auto').excludeMatches.includes(pattern));
    for (const captureMode of ['allow', 'all']) {
      const chosen = { ...on, captureMode, allowlist: [site] };
      worker = load(chosen);
      assert.equal((await worker.message(shown, from(url))).ok, true, url);
      assert.equal((await load(chosen).message(read, from(url))).ok, true, url);
      await worker.listeners.installed();
      const { excludeMatches } = worker.scripts.get('reseen-auto');
      assert.ok(!excludeMatches.includes(pattern) && excludeMatches.length === Object.keys(policy.FORBIDDEN).length - 1);
      assert.equal((await load({ ...chosen, blocklist: [site] }).message(shown, from(url))).ok, false);
    }
  }
  assert.equal(policy.forbidden('https://notlinkedin.com/'), null);
});

test('private messages stay out of these sites even once allowed', () => {
  for (const url of ['https://www.linkedin.com/messaging/thread/2/', 'https://www.facebook.com/messages/t/1', 'https://www.instagram.com/direct/inbox/',
    'https://www.tiktok.com/messages', 'https://www.reddit.com/chat/room/1', 'https://chat.reddit.com/room/1']) {
    assert.equal(policy.evaluate(url, { ...on, allowlist: Object.keys(policy.FORBIDDEN) }).reason, 'sensitive_page', url);
    assert.equal(policy.itemPage(url), null, url);
  }
});

test('a link to such a site is kept from another page, unless the person excluded it', async () => {
  const link = item('https://www.reddit.com/r/birds/comments/abc12345/a_small_owl');
  assert.equal((await load(on).message(link, from(page))).ok, true);
  assert.equal((await load({ ...on, blocklist: ['reddit.com'] }).message(link, from(page))).ok, false);
});

test('words without a trusted link stay with the address of their page, never with a key or a picture', async () => {
  const worker = load({ ...on, feedPictures: true });
  const message = item(page, { link: 'page', item_key: 'web:' + target });
  message.document.feed_picture = { item_key: 'web:' + target };
  assert.equal((await worker.message(message, from(page))).ok, true);
  assert.equal(worker.sent[0].url, page);
  assert.equal(worker.sent[0].metadata.item_key, undefined);
  assert.equal(worker.sent[0].feed_picture, undefined);
  assert.equal((await worker.message(item(target, { link: 'page' }), from(page))).ok, false);   // an address that is not the page
});

test('a counter that moves is not a new item', async () => {
  const worker = load(on);
  const views = n => { const message = item(); message.document.content = `Shown on shop.example\nA blue mug, ${n} views`; return message; };
  await worker.message(views(12), from(page));
  assert.equal((await worker.message(views(13), from(page))).reason, 'already_saved');
});

test('one thing has one address, without what says where the click came from', () => {
  for (const [given, kept] of [
    ['https://www.shop.example/Mug/dp/B0CX23V2ZK/ref=sr_1_3?crid=2X&keywords=x&sr=8-3', 'https://www.shop.example/Mug/dp/B0CX23V2ZK'],
    ['https://a.example/item?id=42&utm_source=x', 'https://a.example/item?id=42'],
    ['https://a.example/viewtopic.php?f=1&t=33&sid=0af3', 'https://a.example/viewtopic.php?f=1&t=33'],
    ['https://a.example/x?code=12', null], ['https://a.example/#/x/1', null], ['https://user:pass@a.example/x/12345', null],
    ['javascript:alert(1)', null], ['https://a.example:8443/x', null]]) {
    assert.equal(policy.canonical(given), kept, given);
    if (kept) assert.equal(policy.canonical(kept), kept);
  }
  assert.equal(policy.itemUrl('https://search.example/?q=a', '/l/?uddg=https%3A%2F%2Fa.example%2Fphare-12345&rut=1'), 'https://a.example/phare-12345');
  assert.equal(policy.itemUrl(page, page + '#more'), null);
  assert.equal(policy.itemUrl(page, '/'), null);
});

/** One card with a picture, on a page without rules of its own. */
async function card(src, { size = 1000, headers = {}, natural = [640, 360], covered = false } = {}) {
  const feed = await replay(page, target, 'A blue mug from the workshop');
  const { node, context, document, worker } = feed, requests = [], drawn = [];
  Object.assign(node, { tagName: 'DIV', textContent: 'A blue mug', getElementsByTagName: () => [] });
  const image = { tagName: 'IMG', complete: true, isConnected: true, currentSrc: src, naturalWidth: natural[0], naturalHeight: natural[1],
    getBoundingClientRect: () => ({ top: 80, bottom: 260, left: 10, right: 330, width: 320, height: 180 }) };
  node.contains = other => other === node || other === image;
  context.OmniExtract = { hasSecretField: () => false, isForm: () => false, items: { of: () => ({ node, url: target, title: node }), changed() {},
    words: () => 'A blue mug from the workshop', prose: () => '', wordy: () => true, picture: () => image } };
  context.OmniExtract.hasSecretField = () => false;
  Object.assign(context, { AbortSignal, Blob, URL, getComputedStyle: () => ({ objectFit: 'fill', visibility: 'visible', transform: 'none', opacity: '1' }),
    createImageBitmap: async from_ => { drawn.push(from_); return { width: natural[0], height: natural[1], close() {} }; },
    fetch: async (address, options) => {
      requests.push({ address, options });
      return { ok: true, headers: new Headers(headers), body: new ReadableStream({ start(c) { for (let i = 0; i < size; i += 1e6) c.enqueue(new Uint8Array(Math.min(1e6, size - i))); c.close(); } }) };
    } });
  document.elementFromPoint = (x, y) => (y < 70 ? node : covered ? { tagName: 'DIV' } : image);
  document.createElement = () => ({ getContext: () => ({ drawImage() {} }), toDataURL: () => 'data:image/jpeg;base64,/9j/2Q==' });
  worker.local = Object.assign(worker.local, on, { feedPictures: true });
  await feed.changed({ allItems: {} }, 'local');
  await new Promise(resolve => setImmediate(resolve));
  for (let i = 0; i < 4; i++) { await feed.sample(); await new Promise(resolve => setTimeout(resolve, 5)); }
  await feed.sample();
  assert.equal(worker.sent.filter(doc => !doc.feed_picture?.completes).length, 1);
  return { requests, drawn, image, sent: worker.sent, picture: worker.sent.find(doc => doc.feed_picture)?.feed_picture };
}

test('the picture on screen is asked for once at its exact address, without cookies nor referrer', async () => {
  const src = 'https://images.cdn.example/m/12.jpg?w=640';
  const { requests, picture, sent } = await card(src);
  assert.deepEqual(requests.map(request => request.address), [src]);
  const { credentials, referrerPolicy, redirect, mode } = requests[0].options;
  assert.deepEqual([credentials, referrerPolicy, redirect, mode], ['omit', 'no-referrer', 'error', 'cors']);
  assert.equal(picture.item_key, 'web:' + target);
  assert.equal(JSON.stringify(sent).includes('cdn.example'), false);
});

test('a picture of the page itself is read where it is, without any request', async () => {
  const { requests, picture, drawn, image } = await card('https://www.shop.example/m/12.jpg');
  assert.equal(requests.length, 0);
  assert.equal(drawn[0], image);
  assert.ok(picture);
});

test('this computer, its network, another scheme or port are never asked for a picture', async () => {
  for (const src of ['https://localhost/a.jpg', 'https://127.0.0.1/a.jpg', 'https://10.1.2.3/a.jpg', 'https://192.168.1.1/a.jpg', 'https://172.16.0.9/a.jpg',
    'https://169.254.169.254/latest', 'https://8.8.8.8/a.jpg', 'https://2130706433/a.jpg', 'https://0x7f.1/a.jpg', 'https://[::1]/a.jpg', 'https://[fe80::1]/a.jpg', 'https://[::ffff:10.0.0.1]/a.jpg',
    'https://nas/a.jpg', 'https://nas.local/a.jpg', 'https://box.home/a.jpg', 'https://wiki.corp/a.jpg', 'https://x.internal/a.jpg', 'https://router.lan/a.jpg', 'https://a.localhost/a.jpg',
    'https://localhost./a.jpg', 'https://nas.local./a.jpg', 'http://images.cdn.example/a.jpg', 'https://images.cdn.example:8443/a.jpg', 'https://me:pw@images.cdn.example/a.jpg', 'blob:https://other.example/1', 'file:///c:/a.jpg']) {
    const { requests, picture } = await card(src);
    assert.equal(requests.length, 0, src);
    assert.equal(picture, undefined, src);
  }
});

test('a picture covered by something else is not taken, its text stays', async () => {
  const { requests, picture } = await card('https://images.cdn.example/m/12.jpg', { covered: true });
  assert.equal(requests.length, 0);
  assert.equal(picture, undefined);
});

test('a picture over the size limit is dropped, announced or not, and its text stays', async () => {
  for (const options of [{ size: 9e6 }, { headers: { 'content-length': '9000000' } }]) {
    const { requests, picture } = await card('https://images.cdn.example/huge.jpg', options);
    assert.equal(requests.length, 1);
    assert.equal(picture, undefined);
  }
  const { requests, picture } = await card('https://images.cdn.example/poster.jpg', { natural: [9000, 9000] });
  assert.equal(requests.length, 0);
  assert.equal(picture, undefined);
});

test('who accepted YouTube and X only is not read elsewhere', async () => {
  const feed = await replay(page, target, 'A blue mug from the workshop');
  let asked = 0;
  feed.context.OmniExtract.items = { of: () => { asked++; return null; }, changed() {} };
  Object.assign(feed.worker.local, on, { allItems: false });
  await feed.changed({ allowlist: {} }, 'local');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(feed.step, undefined);   // not even a timer
  assert.equal(asked, 0);
});
