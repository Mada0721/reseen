const test = require('node:test');
const assert = require('node:assert/strict');
const { open } = require('./overlay');

const video = 'https://www.youtube.com/watch?v=12345678901';
const post = 'https://x.com/alex/status/456';
const row = { id: 8, timestamp: 1000, source: 'browser', app_name: 'Browser', window_title: 'Motor', tags: '["web"]' };

async function show(changes, language = 'en') {
  const { context: { API, One, Results, window }, node } = open(language);
  const opened = [];
  window.omni.openUrl = value => { opened.push(value); };
  API.getMoments = async () => ({ moments: [] });
  const capture = { ...row, ...changes };
  // Only the detail route includes the full metadata.
  const { source_metadata, ...summary } = capture;
  API.recall = API.visual = async () => ({ results: [summary] });
  API.getCaptureThumbnailUrl = id => 'local/' + id;
  API.getCapture = async () => capture;
  await Results.runSearch('motor');
  One.show(capture.id);
  await new Promise(resolve => setImmediate(resolve));
  return { grid: node('results-grid').innerHTML, strip: node('visual-strip').textContent,
    detail: node('detail-panel').innerHTML, kept: node('detail-kept').textContent, open: () => node('detail-open-url').dispatch('click'), opened };
}

test('a displayed feed item never implies a visit or playback and opens only its original address', async () => {
  for (const [url, type, status, action] of [
    [video, 'recommendation', 'Recommendation shown', 'Open video'],
    [post, 'post', 'Post shown', 'Open post'],
  ]) {
    const ui = await show({ url, tags: JSON.stringify(['web', type]),
      source_metadata: JSON.stringify({ exposure: type, video_position: 20 }) });
    for (const view of [ui.grid, ui.strip, ui.detail]) {
      assert.ok(view.includes(status), view);
      assert.doesNotMatch(view, /watched|visited|resume|player position|page saved/i);
    }
    assert.ok(ui.detail.includes(action));
    assert.deepEqual(ui.opened, []);
    ui.open();
    assert.deepEqual(ui.opened, [url]);
  }
});

test('an item of any other site opens its own address, and only when its key is that address', async () => {
  for (const url of ['https://www.shop.example/p/blue-mug-12345', 'https://news.example/item?id=4242', video, post]) {
    const key = url === video ? 'youtube:12345678901' : url === post ? 'x:456' : 'web:' + url;
    const entry = { url, tags: ['web', 'item'], source_metadata: { exposure: 'post', item_key: key } };
    const ui = await show(entry);
    for (const view of [ui.grid, ui.strip, ui.detail]) {
      assert.ok(view.includes('Displayed on this page'), view);
      assert.doesNotMatch(view, /Post shown|Page saved|visited/);
    }
    ui.open();
    assert.deepEqual(ui.opened, [url]);
    assert.match((await show(entry, 'fr')).detail, /Affiché sur cette page/);
    for (const wrong of ['web:https://www.shop.example/p/other-12345', key + '/', 'x:1', undefined]) {
      const other = await show({ ...entry, source_metadata: { exposure: 'post', item_key: wrong } });
      assert.doesNotMatch(other.detail, /id="detail-open-url"/, String(wrong));
      assert.match(other.kept, /does not match this item/);
      other.open();
      assert.deepEqual(other.opened, []);
    }
  }
  // Words without a link of their own open the page they were on.
  const page = await show({ url: 'https://news.example/today', tags: ['web', 'item'], source_metadata: { exposure: 'post', link: 'page' } });
  page.open();
  assert.deepEqual(page.opened, ['https://news.example/today']);
});

test('a saved page on the same host is distinct from a recommendation in French', async () => {
  const saved = await show({ url: post }, 'fr');
  const displayed = await show({ url: post, tags: ['web', 'post'], source_metadata: { exposure: 'post' } }, 'fr');
  for (const view of ['grid', 'strip', 'detail']) {
    assert.match(saved[view], /Page enregistrée/);
    assert.match(displayed[view], /Publication affichée/);
  }
  assert.match(saved.detail, /Ouvrir la page/);
  assert.match(displayed.detail, /Ouvrir la publication/);
});

test('display a saved player position without claiming the person watched that far', async () => {
  const url = video + '&t=3723s';
  const ui = await show({ url, source: 'youtube', tags: ['video', 'youtube'],
    source_metadata: { video_position: 3723 }, ocr_text: 'Motor\n\nWatched until 1:02:03\n\nDescription' }, 'fr');
  for (const view of [ui.grid, ui.strip, ui.detail]) {
    assert.match(view, /Position du lecteur à 1:02:03/);
    assert.doesNotMatch(view, /Watched until|Reprendre/);
  }
  assert.match(ui.detail, /Ouvrir à 1:02:03/);
  ui.open();
  assert.deepEqual(ui.opened, [url]);
});

test('zero seconds differs from an unknown player position on a saved video', async () => {
  const firstFrame = await show({ url: video, source: 'youtube', tags: ['video'],
    source_metadata: { video_position: 0 }, ocr_text: 'Motor\n\nChannel: Demo\n\nPlayer position 0:00\n\nOne motor' });
  const unknown = await show({ url: video, source: 'youtube', tags: ['video'],
    source_metadata: { video_position: null }, ocr_text: 'Motor\n\nNo player available' });
  // The list has no position metadata or t=0. Only details can distinguish zero from null.
  assert.match(firstFrame.detail, /Player position at 0:00/);
  for (const view of ['grid', 'strip']) assert.match(firstFrame[view], /Video page saved/);
  for (const view of ['grid', 'strip', 'detail']) {
    assert.match(unknown[view], /Video page saved/);
    assert.doesNotMatch(unknown[view], /Player position/);
  }
});

test('a conflicting item or position cannot send the person to the wrong link', async () => {
  for (const entry of [
    { source: 'browser', tags: ['post'], url: post, source_metadata: { exposure: 'post', item_key: 'x:789' } },
    { source: 'youtube', url: video + '&t=99s', source_metadata: { video_position: 25 } },
    { source: 'youtube', url: video, source_metadata: { video_id: '09876543210' } },
  ]) {
    const ui = await show(entry);
    assert.match(ui.kept, /does not match this item.*Saved here|does not match this item/);
    assert.doesNotMatch(ui.detail, /id="detail-open-url"/);
    ui.open();
    assert.deepEqual(ui.opened, []);
  }
});

test('ignore misleading titles, unsupported tags and lookalike domains', async () => {
  const ui = await show({ url: 'https://youtube.com.example.org/watch?v=12345678901&t=21s',
    tags: '["recommendation"]', window_title: 'YouTube recommendation' });
  for (const view of [ui.grid, ui.strip, ui.detail]) {
    assert.doesNotMatch(view, /Recommendation shown|Player position|Open video|Open at|Resume/);
  }
  const broken = await show({ url: 'javascript:alert(1)', tags: 'malformed', source_metadata: 'malformed' });
  assert.equal(broken.kept, 'No usable link was saved.');
  assert.doesNotMatch(broken.detail, /id="detail-open-url"/);
  broken.open();
  assert.deepEqual(broken.opened, []);
});
