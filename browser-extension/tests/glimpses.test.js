const test = require('node:test');
const assert = require('node:assert/strict');
const { replay, on, target, youtube, from, policy, load } = require('./feed');

test('a recommended title in view twice saves one direct link, never a playback position', async () => {
  const feed = await replay(youtube, target + '&t=35s&session=private', 'Making a tiny electric motor');
  await feed.sample();
  assert.equal(feed.worker.sent.length, 0);
  await feed.sample();
  await feed.sample();
  assert.equal(feed.worker.sent.length, 1);
  const [doc] = feed.worker.sent;
  assert.equal(doc.url, target);
  assert.match(doc.content, /Making a tiny electric motor/);
  assert.equal(doc.metadata.exposure, 'recommendation');
  assert.equal(doc.metadata.video_position, undefined);
  assert.equal(doc.source_type, 'browser');
});

test('the page and the video on screen go with the card, never a title left from the previous page', async () => {
  const places = [];
  const feed = await replay(youtube + '&list=private&t=40s', target, 'Making a tiny electric motor', (message, send) => {
    places.push({ ...message.document.metadata.seen_on });
    return send();
  });
  feed.document.title = '(3) How AI works - YouTube';
  await feed.sample(); await feed.sample();
  assert.deepEqual({ ...feed.worker.sent[0].metadata.seen_on }, places[0]);

  // YouTube changes the address first.
  const next = 'https://www.youtube.com/watch?v=ZZZZZZZZZZZ';
  feed.context.location = new URL(next);
  feed.node.href = 'https://www.youtube.com/watch?v=00000000001';
  await feed.sample(); await feed.sample();
  feed.document.title = 'Growing tomatoes - YouTube';
  feed.node.href = 'https://www.youtube.com/watch?v=00000000002';
  await feed.sample(); await feed.sample();
  assert.deepEqual(places, [{ url: youtube, title: 'How AI works', video_id: 'ABCDEFGHIJK' },
    { url: next, video_id: 'ZZZZZZZZZZZ' }, { url: next, title: 'Growing tomatoes', video_id: 'ZZZZZZZZZZZ' }]);
});

test('the worker keeps only the page the browser reports', async () => {
  const send = seen_on => {
    const worker = load(on);
    return worker.message({ type: 'GLIMPSE', document: { content: 'Visible recommendation about magnets', url: target,
      source_type: 'browser', metadata: { exposure: 'recommendation', seen_on } } }, from(youtube + '&t=9s'))
      .then(() => worker.sent[0].metadata.seen_on);
  };
  assert.deepEqual(await send({ url: youtube, title: 'How AI works' }), { url: youtube, title: 'How AI works' });
  assert.equal(await send({ url: 'https://www.youtube.com/watch?v=00000000009', title: 'Other' }), undefined);
});

test('hidden, obscured, sensitive and recycled posts never leak into a later visible post', async () => {
  const feed = await replay('https://x.com/home', 'https://x.com/old/status/123', 'Hidden post');
  feed.document.visibilityState = 'hidden';
  await feed.sample(); await feed.sample();
  feed.document.visibilityState = 'visible';
  feed.document.elementFromPoint = () => ({});
  await feed.sample(); await feed.sample();
  feed.document.elementFromPoint = () => feed.node;
  feed.context.OmniExtract.hasSecretField = () => true;
  await feed.sample(); await feed.sample();
  feed.context.OmniExtract.hasSecretField = () => false;
  await feed.sample();
  feed.node.href = 'https://x.com/diving/status/560?s=40';
  feed.node.innerText = 'Swimming under Arctic ice';
  await feed.sample();
  assert.equal(feed.worker.sent.length, 0);
  await feed.sample();
  assert.equal(feed.worker.sent.length, 1);
  assert.equal(feed.worker.sent[0].url, 'https://x.com/diving/status/560');
  assert.match(feed.worker.sent[0].content, /Swimming under Arctic ice/);
});

test('the worker rechecks consent, browser permissions, source and destination for every glimpse', async () => {
  const message = { type: 'GLIMPSE', document: { content: 'Visible recommendation about magnets',
    url: target, source_type: 'browser', metadata: { exposure: 'recommendation' } } };
  for (const settings of [{ captureMode: 'all' }, { ...on, glimpses: 'true' }, { ...on, captureMode: 'off' },
    { ...on, blocklist: ['youtube.com'] }]) {
    assert.equal((await load(settings).message(message, from(youtube))).ok, false);
  }
  assert.equal((await load(on, () => false).message(message, from(youtube))).ok, false);
  const worker = load(on);
  for (const sender of [from('https://x.com/home'), from('https://www.youtube.com/login'), from(target),
    { ...from(youtube), frameId: 4 }, { ...from(youtube), tab: { active: false } },
    { ...from(youtube), tab: { active: true, incognito: true } }]) {
    assert.equal((await worker.message(message, sender)).ok, false);
  }
  assert.equal((await worker.message({ ...message, type: 'AUTO_INGEST' }, from(youtube))).ok, false);
  assert.equal(worker.sent.length, 0);
  assert.equal((await worker.message(message, from(youtube))).ok, true);
  assert.equal((await worker.message(message, from(youtube))).reason, 'already_saved');
  assert.equal(policy.evaluate('https://x.com/messages/2', on).allowed, false);
});

test('a visible item is retried after the desktop service recovers', async () => {
  let tries = 0;
  const feed = await replay(youtube, target, 'Green motor diagram', (_, send) =>
    ++tries === 1 ? Promise.resolve({ ok: false, reason: 'unavailable' }) : send());
  await feed.sample(); await feed.sample();
  assert.equal(tries, 1);
  await feed.sample(1000);
  assert.equal(feed.worker.sent.length, 1);
  assert.equal(feed.worker.sent[0].url, target);
});

test('a lost reply reuses the exposure time and accepts the worker deduplication receipt', async () => {
  const times = [];
  const feed = await replay(youtube, target, 'Green motor diagram', async (message, send) => {
    times.push(message.document.timestamp);
    const reply = await send();
    if (times.length === 1) throw Error('channel closed after commit');
    return reply;
  });
  for (const ms of [250, 250, 500, 500, 3000]) await feed.sample(ms);
  assert.equal(feed.worker.sent.length, 1);
  assert.deepEqual(times, [1767100000, 1767100000]);
});

test('while awaiting a reply only one message is in flight', async () => {
  let release, calls = 0;
  const feed = await replay(youtube, target, 'Green motor diagram', () => {
    calls++;
    return new Promise(resolve => { release = resolve; });
  });
  feed.step(); feed.step(); feed.step(); feed.step();
  assert.equal(calls, 1);
  release({ ok: true });
  await feed.sample();
  await feed.sample();
  assert.equal(calls, 1);
});

test('a queued item expires on pause even if capture resumes before the worker gets to it', async () => {
  const worker = load(on);
  const message = { type: 'GLIMPSE', document: { content: 'A green motor in a workshop',
    url: target, source_type: 'browser', metadata: { exposure: 'recommendation' } } };
  const queued = worker.message(message, from(youtube));
  worker.local.captureMode = 'off';
  worker.listeners.changed({ captureMode: { newValue: 'off' } }, 'local');
  worker.local.captureMode = 'allow';
  worker.listeners.changed({ captureMode: { newValue: 'allow' } }, 'local');
  assert.equal((await queued).reason, 'expired');
  assert.equal((await worker.message({ ...message, until: Date.now() - 1 }, from(youtube))).reason, 'late');
  assert.equal(worker.sent.length, 0);
  assert.equal((await worker.message(message, from(youtube))).ok, true);
});

test('a full page of cards reaches a slow app, and a withdrawal still drops the ones waiting', async () => {
  for (const withdrawn of [false, true]) {
    let now = 1767100000000;
    const worker = load(on, () => true, undefined, 'en', { now: () => now });
    const answers = Array.from({ length: 12 }, (_, i) => worker.message({ type: 'GLIMPSE', until: now + 30000,
      document: { content: 'A green motor in a workshop', url: 'https://www.youtube.com/watch?v=' + String(i).padStart(11, '0'),
        source_type: 'browser', metadata: { exposure: 'recommendation' } } }, from(youtube)).then(reply => {
      now += 1500;   // This card took the app a second and a half.
      if (withdrawn && i === 3) worker.listeners.changed({ glimpses: {} }, 'local');
      return reply;
    }));
    const kept = (await Promise.all(answers)).filter(reply => reply.ok).length;
    assert.ok(withdrawn ? kept < 6 : kept === 12, `${kept} kept`);
  }
});

test('a restored worker saves the unchanged item once and never sends an address lookup', async () => {
  const restored = load(on, () => true, undefined, 'en', { now: () => 1767100001500 });
  let attempts = 0;
  const feed = await replay(youtube, target, 'Green motor diagram', message =>
    ++attempts === 1 ? Promise.reject(Error('service stopped')) : restored.message(message, from(youtube)));
  for (const ms of [250, 250, 1000, 1000]) await feed.sample(ms);
  assert.equal(attempts, 2);
  assert.deepEqual(restored.paths, ['/api/ingest']);
  assert.equal(restored.sent[0].timestamp, 1767100000);
});

test('a reused card on a different feed needs two fresh samples before a new save', async () => {
  const feed = await replay(youtube, target, 'Original motor diagram');
  await feed.sample();
  feed.context.location = new URL('https://www.youtube.com/feed/subscriptions');
  await feed.sample();
  assert.equal(feed.worker.sent.length, 0);
  await feed.sample();
  assert.equal(feed.worker.sent.length, 1);
});

test('similar adjacent cards keep their own text bounds and item IDs when reordered', async () => {
  const feed = await replay(youtube, target, 'Green motor, part one');
  const first = feed.node;
  const second = { ...first, href: 'https://www.youtube.com/shorts/98765432109?feature=foo',
    closest: () => second, contains: element => element === second, innerText: 'Green motor, part two' };
  const order = [first, second];
  for (const card of order) card.getBoundingClientRect = () => {
    const left = 10 + 250 * order.indexOf(card);
    return { top: 10, bottom: 60, left, right: left + 200, width: 200, height: 50 };
  };
  feed.document.elementFromPoint = x => order[Number(x > 240)];
  feed.observe(second);
  await feed.sample();
  order.reverse();
  await feed.sample();
  const docs = feed.worker.sent;
  assert.equal(docs.length, 2);
  assert.deepEqual(docs.map(doc => [doc.metadata.item_key, doc.metadata.text_bounds_css.left, doc.url]), [
    ['youtube:12345678901', 260, target],
    ['youtube:98765432109', 10, 'https://www.youtube.com/watch?v=98765432109'],
  ]);
  assert.match(docs[1].content, /part two/);
  assert.ok(docs.every(doc => !doc.image && !doc.thumbnail));
});

test('an uninterrupted view stays one impression, a later return keeps a separate time', async () => {
  const feed = await replay('https://x.com/home', 'https://x.com/workshop/status/123', 'Green motor in the garden');
  await feed.sample(); await feed.sample(); await feed.sample(61000);
  assert.equal(feed.worker.sent.length, 1);
  feed.document.visibilityState = 'hidden';
  await feed.sample();
  feed.document.visibilityState = 'visible';
  await feed.sample(); await feed.sample();
  const [first, second] = feed.worker.sent;
  assert.equal(first.metadata.item_key, 'x:123');
  assert.equal(first.metadata.item_key, second.metadata.item_key);
  assert.ok(second.timestamp > first.timestamp + 60);
  assert.equal(policy.itemKey('https://x.com/renamed/status/123?s=42'), 'x:123');
});

test('a nested quote cannot lend its link to an outer post', async () => {
  const feed = await replay('https://x.com/home', 'https://x.com/outside/status/123', 'Green motor in the garden');
  const quoted = { href: 'https://x.com/wrong/status/456', closest: () => ({}) };
  feed.node.contains = () => true;
  feed.node.querySelector = query => query === 'time' ? { closest: () => quoted } : feed.node;
  await feed.sample(); await feed.sample();
  assert.equal(feed.worker.sent.length, 0);
});

test('retries are bounded, expire and stop on permanent refusals', async () => {
  for (const [reason, delay, count] of [['unavailable', 1000, 4], ['unavailable', 8000, 3],
    ['refused', 1000, 1], ['not_paired', 1000, 1]]) {
    let attempts = 0;
    const feed = await replay(youtube, target, 'Green motor diagram', async () => {
      attempts++;
      return { ok: false, reason };
    });
    for (const ms of [250, 250, delay, 1000, 1000, 2000, 9000]) await feed.sample(ms);
    assert.equal(attempts, count, reason);
  }
});

test('a card still on screen is saved once the app is back, with the time it is seen again', async () => {
  let back = false;
  const feed = await replay(youtube, target, 'Green motor diagram', (_, send) =>
    back ? send() : Promise.resolve({ ok: false, reason: 'unavailable' }));
  for (const ms of [250, 250, 1000, 2000, 2000, 2000]) await feed.sample(ms);
  assert.equal(feed.worker.sent.length, 0);
  back = true;
  for (const ms of [2000, 2000, 2000]) await feed.sample(ms);
  assert.equal(feed.worker.sent.length, 1);
  assert.ok(feed.worker.sent[0].timestamp >= 1767100000 + 10);
});

test('leaving the viewport, sensitive fields and permission changes cancel retries', async () => {
  for (const change of [
    feed => { feed.node.isConnected = false; },
    feed => { feed.document.visibilityState = 'hidden'; },
    feed => { feed.context.OmniExtract.hasSecretField = () => true; },
    feed => { feed.worker.local.glimpses = false; },
    feed => { feed.worker.local.captureMode = 'off'; },
    feed => { feed.worker.local.blocklist = ['youtube.com']; },
  ]) {
    let tries = 0;
    const feed = await replay(youtube, target, 'Green motor diagram', (_, send) =>
      ++tries === 1 ? Promise.reject(Error('offline')) : send());
    await feed.sample(); await feed.sample();
    change(feed);
    await feed.sample(1000);
    await feed.sample(3000);
    assert.equal(feed.worker.sent.length, 0);
  }
});
