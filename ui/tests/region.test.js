const test = require('node:test');
const assert = require('node:assert/strict');
const { open } = require('./overlay');

async function select() {
  const page = open();
  const { node, context: { API, One } } = page;
  const calls = [];
  API.getCapture = async id => ({ id, image_path: 'local', timestamp: 100, tags: [] });
  API.getCaptureImageUrl = () => 'local';
  API.getMoments = async () => ({ moments: [] });
  API.similar = async (...args) => { calls.push(args); return { results: [] }; };
  Object.assign(node('detail-image'), { naturalWidth: 1600, naturalHeight: 900 });
  One.show(18);
  await new Promise(resolve => setImmediate(resolve));
  node('region-start').dispatch('click');
  const frame = node('region-frame');
  frame.getBoundingClientRect = () => ({ left: 20, top: 55, width: 800, height: 450 });
  const pointer = (kind, x, y) => frame.dispatch(kind, { button: 0, pointerId: 7, clientX: x, clientY: y });
  return { ...page, calls, pointer };
}

test('reverse drag on a scaled capture clamps to source pixels and omits the screenshot', async () => {
  const { node, pointer, calls } = await select();
  pointer('pointerdown', 620, 167.5);
  pointer('pointerup', 900, 12);
  node('region-find').dispatch('click');
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][0])), { capture_id: 18, box: [1200, 0, 1600, 225] });
  assert.equal(node('detail-panel').style.display, 'none');
  assert.equal(node('region-example').hidden, false);
  node('remove-image').dispatch('click');
  assert.equal(node('region-example').hidden, true);
});

test('reject tiny regions, restore cancelled drags and allow keyboard resizing', async () => {
  const { node, pointer, calls } = await select();
  pointer('pointerdown', 100, 100);
  pointer('pointerup', 101, 101);
  assert.equal(node('region-find').disabled, true);
  node('region-cancel').dispatch('click');
  node('region-start').dispatch('click');
  pointer('pointerdown', 200, 200);
  pointer('pointermove', 300, 300);
  pointer('lostpointercapture');
  node('region-box').dispatch('keydown', { key: 'ArrowLeft', shiftKey: true });
  node('region-box').dispatch('keydown', { key: 'ArrowRight' });
  node('region-find').dispatch('click');
  assert.deepEqual(Array.from(calls[0][0].box), [8, 0, 1600, 900]);
});

test('similarity evidence follows the selected result and clears on the next capture', async () => {
  const { node, context: { API, One, Results } } = await select();
  API.similar = async () => ({ results: [{ id: 21, timestamp: 100, area: [.25, .1, .75, .9] }] });
  node('region-find').dispatch('click');
  await new Promise(resolve => setImmediate(resolve));
  assert.match(node('results-grid').innerHTML, /Similar area/);
  node('search-input').dispatch('keydown', { key: 'Enter' });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(node('area-hint').style.width, '50%');
  assert.equal(node('area-hint').style.left, '25%');
  assert.match(node('detail-panel').innerHTML, /Capture #21/);
  One.show(22);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(node('area-hint').hidden, true);
  One.hide();
  API.similar = async () => ({ results: [{ id: 22, timestamp: 100, area: null }] });
  await Results.runSearch('');
  assert.doesNotMatch(node('results-grid').innerHTML, /Similar area/);
});

test('earlier, later and site exclusions compose, undo independently and expire with the image', async () => {
  const { node, context: { API, Results } } = await select();
  const calls = [];
  API.similar = async (...args) => {
    calls.push(args);
    const timestamp = calls.length === 2 ? 150 : 200;
    return { results: [{ id: 21, timestamp, site_filter: 'youtube.com', tags: [] }] };
  };
  const settle = () => new Promise(resolve => setImmediate(resolve));
  node('region-find').dispatch('click');
  await settle();
  node('search-input').value = 'artmis';
  async function refine(index) {
    node('search-input').dispatch('keydown', { key: 'Enter' });
    await settle();
    node('detail-refine').children[index].dispatch('click');
    await settle();
  }
  await refine(0);
  assert.equal(calls[1][2], 199);
  assert.equal(calls[1][3], 'artmis');
  await refine(1);
  assert.equal(calls[2][1], 151);
  assert.equal(calls[2][2], 199);
  await refine(2);
  assert.equal(calls[3][5][0], 'youtube.com');
  assert.equal(node('image-refinements').children.length, 3);
  node('image-refinements').children[0].dispatch('click');
  await settle();
  assert.equal(node('image-refinements').children.length, 2);
  assert.equal(calls[4][5][0], 'youtube.com');
  Results.clear();
  assert.equal(node('image-refinements').children.length, 0);
});

test('an empty filtered result keeps an undo action and ignores a stale detail', async () => {
  const { node, context: { API, Results } } = await select();
  const calls = [];
  API.similar = async (...args) => {
    calls.push(args);
    return { results: args[5].length ? [] : [{ id: 21, timestamp: 200, site_filter: 'youtube.com' }] };
  };
  const settle = () => new Promise(resolve => setImmediate(resolve));
  node('region-find').dispatch('click');
  await settle();
  node('search-input').dispatch('keydown', { key: 'Enter' });
  await settle();
  const actions = node('detail-refine').children;
  actions[2].dispatch('click');
  await settle();
  assert.match(node('results-meta').textContent, /Remove a filter/);
  assert.equal(Results.selection(), null);
  actions[0].dispatch('click');
  assert.equal(calls.length, 2);
  node('image-refinements').children[0].dispatch('click');
  await settle();
  assert.equal(calls[2][5].length, 0);
  assert.match(node('results-grid').innerHTML, /data-id="21"/);
});
