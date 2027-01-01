const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');

const plain = value => JSON.parse(JSON.stringify(value));
const moment = (id, timestamp, app = 'code', title = '', has_image = true) => ({ id, timestamp, app, title, has_image });
const tick = () => new Promise(resolve => setTimeout(resolve, 5));

/** A film opened on yesterday, so that it starts at its first moment. */
async function open(moments, extra = {}) {
  const asked = [];
  const API = {
    getMoments: async (...range) => { asked.push(range); return moments && { moments }; },
    getCaptureThumbnailUrl: id => `thumb/${id}`, getCaptureImageUrl: id => `full/${id}`,
  };
  const opened = [];
  const film = load('timeline.js', 'Timeline', { API, Detail: { show: id => opened.push(id) }, ...extra });
  film.module.init();
  film.$('tl-prev').dispatch('click');
  await tick();
  film.frame(0);
  const track = film.$('film-track');
  return { ...film, asked, opened, track, key: (key, event = {}) => { track.dispatch('keydown', { key, ...event }); film.frame(0); },
    caption: () => film.$('film-canvas').drawn.join('|') };
}

function yesterday(hour) {
  const date = new Date(Date.now() - 86400000);
  date.setHours(hour, 0, 0, 0);
  return date.getTime() / 1000;
}

test('captured app names and titles are displayed as text', async () => {
  const payload = '<img src=x onerror=alert(1)>';
  const film = await open([moment(1, yesterday(9), payload, payload)]);
  const [chapter] = film.$('film-chapters').children;
  assert.equal(chapter.children[1].textContent, payload);
  assert.equal(chapter.children[2].textContent, payload);
  assert.equal(chapter.html, '');
  assert.equal(film.$('film-chapters').html, '');
});

test('a day is asked once, from midnight to midnight', async () => {
  const film = await open([moment(1, yesterday(9))]);
  assert.equal(film.asked.length, 1);
  const [start, end] = film.asked[0].map(value => new Date(value * 1000));
  assert.deepEqual([start.getHours(), start.getMinutes(), start.getSeconds()], [0, 0, 0]);
  assert.deepEqual([end.getHours(), end.getMinutes(), end.getSeconds()], [23, 59, 59]);
  assert.equal(start.getDate(), end.getDate());
});

test('an empty day and an unreachable service are told apart', async () => {
  assert.match((await open([])).$('film-empty').textContent, /Nothing was saved/);
  const film = await open(null);
  assert.match(film.$('film-empty').textContent, /not responding/);
  assert.ok(film.$('film').classes.has('is-empty'));
  film.key('ArrowRight');
  film.key('Enter');
  assert.deepEqual(film.opened, []);
});

test('the closest moment is found on both sides', () => {
  const { indexAt } = load('timeline.js', 'Timeline', { API: {} }).module;
  const moments = [10, 20, 40].map((time, id) => moment(id, time));
  assert.deepEqual([0, 10, 14, 16, 29, 31, 99].map(time => indexAt(moments, time)), [0, 0, 0, 1, 1, 2, 2]);
  assert.equal(indexAt([], 5), 0);
});

test('chapters ignore short glances and are cut by long silences', () => {
  const { buildChapters } = load('timeline.js', 'Timeline', { API: {} }).module;
  const moments = [];
  for (let i = 0; i < 200; i += 1) moments.push(moment(i, i * 6, i === 50 ? 'slack' : 'code', 'recall.py - Visual Studio Code'));
  for (let i = 200; i < 400; i += 1) moments.push(moment(i, i * 6, 'chrome', 'Doc - Google Chrome'));
  for (let i = 400; i < 420; i += 1) moments.push(moment(i, 3600 + i * 6, 'chrome', 'Doc - Google Chrome'));
  const chapters = plain(buildChapters(moments));
  assert.deepEqual(chapters.map(c => [c.app, c.from, c.to, c.title]),
    [['VS Code', 0, 199, 'recall.py'], ['Chrome', 200, 399, 'Doc'], ['Chrome', 400, 419, 'Doc']]);
  assert.equal(chapters[2].start, 6000);
  assert.deepEqual(plain(buildChapters([])), []);
});

test('a chapter of many short visits names every site, a glance elsewhere does not', () => {
  const { buildChapters } = load('timeline.js', 'Timeline', { API: {} }).module;
  const visit = (id, site, seconds) => ({ ...moment(id, seconds, 'chrome', `${site} page`), site });
  const browsing = [visit(0, 'Google', 0), visit(1, 'YouTube', 5), visit(2, 'Wikipedia', 15), visit(3, 'GitHub', 21)];
  assert.deepEqual(plain(buildChapters(browsing, 30)).map(c => [c.app, c.title]),
    [['YouTube', '+ Wikipedia, Google, GitHub']]);
  const watching = [visit(0, 'YouTube', 0), visit(1, 'Google', 40), visit(2, 'YouTube', 43), visit(3, 'YouTube', 90)];
  assert.deepEqual(plain(buildChapters(watching, 30)).map(c => [c.app, c.title]), [['YouTube', 'YouTube page']]);
});

test('browsing between two long stays is never lost in them, whatever the time it started', () => {
  const { buildChapters } = load('timeline.js', 'Timeline', { API: {} }).module;
  for (const shift of [0, 7, 19, 26]) {
    const at = (id, seconds, app, site) => ({ ...moment(id, shift + seconds, app, `${site || app} page`), site });
    const day = [at(0, 0, 'code'), at(1, 100, 'code'), at(2, 200, 'chrome', 'Google'), at(3, 207, 'chrome', 'YouTube'),
      at(4, 217, 'chrome', 'Wikipedia'), at(5, 225, 'code'), at(6, 400, 'code')];
    assert.deepEqual(plain(buildChapters(day, 20)).map(c => [c.app, c.from, c.to]),
      [['VS Code', 0, 1], ['YouTube', 2, 4], ['VS Code', 5, 6]]);
  }
});

test('titles lose the name of the program only', () => {
  const { cleanTitle } = load('timeline.js', 'Timeline', { API: {} }).module;
  assert.equal(cleanTitle('Un index - YouTube - Google Chrome'), 'Un index');
  assert.equal(cleanTitle('Paris - Lyon'), 'Paris - Lyon');
});

test('the thumbnail cache is bounded, keeps pinned images and closes the others', async () => {
  const { createCache } = load('timeline.js', 'Timeline', { API: {} }).module;
  let active = 0;
  let most = 0;
  const closed = [];
  const cache = createCache({ limit: 5, parallel: 2, onReady() {},
    async load(id) {
      most = Math.max(most, active += 1);
      await null;
      active -= 1;
      if (id === 3) throw new Error('missing');
      return { close: () => closed.push(id) };
    } });
  cache.pin([1]);
  cache.want([1, 2, 3, 4, 5, 6, 7, 8]);
  await tick();
  assert.equal(most, 2);
  assert.equal(cache.size, 5);
  assert.ok(cache.has(1));
  assert.deepEqual(closed, [2, 4]);
  assert.equal(cache.has(3), false);
  cache.clear();
  assert.equal(cache.size, 0);
  assert.deepEqual(closed.sort(), [1, 2, 4, 5, 6, 7, 8]);
});

test('only the latest wishes are fetched and late answers are thrown away', async () => {
  const { createCache } = load('timeline.js', 'Timeline', { API: {} }).module;
  const loads = [];
  let closed = 0;
  const cache = createCache({ limit: 9, parallel: 1, onReady() {},
    load: id => new Promise(resolve => loads.push([id, () => resolve({ close: () => { closed += 1; } })])) });
  cache.want([1, 2, 3]);
  cache.want([8]);
  loads[0][1]();
  await tick();
  assert.deepEqual(loads.map(([id]) => id), [1, 8]);
  cache.clear();
  loads[1][1]();
  await tick();
  assert.equal(cache.size, 0);
  assert.equal(closed, 2);
});

test('many pointer moves are drawn in one frame', async () => {
  const start = yesterday(9);
  const film = await open(Array.from({ length: 361 }, (_, i) => moment(i, start + i * 10, 'code', `t${i}`)));
  film.frame(0);
  film.track.dispatch('pointermove', { clientX: 900 });
  assert.equal(film.frame(0), 0, 'nothing moves before the button is pressed');
  film.track.dispatch('pointerdown', { button: 0, pointerId: 1, clientX: 100 });
  for (let x = 100; x <= 250; x += 1) film.track.dispatch('pointermove', { clientX: x });
  assert.equal(film.frame(0), 1);
  // 09:00 to 11:00 on 1000 px: 250 px is 09:30.
  assert.equal(film.$('film-playhead').style.transform, 'translate3d(250px,0,0)');
  assert.match(film.caption(), /09:30:00/);
  film.track.dispatch('pointerup');
  film.track.dispatch('pointermove', { clientX: 900 });
  assert.equal(film.frame(0), 0);
});

test('the keyboard moves by moment, by chapter, and opens the current one', async () => {
  const start = yesterday(9);
  const film = await open([
    ...Array.from({ length: 20 }, (_, i) => moment(100 + i, start + i * 10)),
    ...Array.from({ length: 20 }, (_, i) => moment(200 + i, start + 3000 + i * 10, 'chrome')),
  ]);
  const at = () => { film.key('Enter'); return film.opened.pop(); };
  assert.equal(at(), 100);
  film.key('ArrowRight'); assert.equal(at(), 101);
  film.key('ArrowRight', { shiftKey: true }); assert.equal(at(), 111);
  film.key('PageDown'); assert.equal(at(), 200);
  film.key('PageUp'); assert.equal(at(), 100);
  film.key('ArrowLeft'); assert.equal(at(), 100);
  film.key('End'); assert.equal(at(), 219);
  film.key('ArrowLeft', { ctrlKey: true }); assert.equal(at(), 219);
});

test('a selected chapter stays put until another manual action', async () => {
  const start = yesterday(9);
  const film = await open([moment(1, start), moment(2, start + 3000, 'chrome'), moment(3, start + 3100, 'chrome')]);
  film.$('film-chapters').children[1].dispatch('click');
  film.frame(0);
  film.key(' ');
  await tick();
  film.frame(100);
  film.frame(6000);
  film.key('Enter');
  assert.deepEqual(film.opened, [2]);
});

test('reduced motion moves the wheel selection immediately', async () => {
  const start = yesterday(9);
  const film = await open([moment(1, start), moment(2, start + 5), moment(3, start + 3000, 'chrome', 'Doc')],
    { matchMedia: () => ({ matches: true }) });
  film.track.dispatch('wheel', { deltaX: 0, deltaY: 200 });
  film.frame(1500);
  film.key('Enter');
  assert.deepEqual(film.opened, [3]);
});

test('a moment without image is shown by its title', async () => {
  const film = await open([moment(1, yesterday(9), 'Browser', 'Une page', false)]);
  assert.match(film.caption(), /Saved without a picture\|Une page/);
});

test('a long silence is a place of its own, with its cause, between what came before and after', async () => {
  const at = yesterday(9), gap = { from: at + 60, to: at + 4 * 3600, reason: 'paused' };
  const found = [moment(1, at), moment(2, at + 60), moment(3, gap.to), moment(4, gap.to + 60)];
  const film = load('timeline.js', 'Timeline', { Detail: { show: id => opened.push(id) },
    API: { getMoments: async () => ({ moments: found, gaps: [gap], starts: [0, 2] }), getCaptureThumbnailUrl: id => id, getCaptureImageUrl: id => id } });
  const opened = [];
  film.module.init();
  film.$('tl-prev').dispatch('click');
  await tick();
  film.frame(0);
  const track = film.$('film-track'), said = async () => { film.frame(0); await new Promise(resolve => setTimeout(resolve, 320)); return track.attributes['aria-valuetext']; };
  assert.equal(film.$('film-chapters').children.length, 2);
  // Pointed at two hours after the last capture: the nearest one is not shown in its place.
  track.dispatch('pointerdown', { button: 0, pointerId: 1, clientX: 1000 * 2 / 5 });
  assert.match(await said(), /^Nothing was saved from .+ to .+\. Capture was paused\.$/);
  assert.equal(film.$('film-open').disabled, true);
  track.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(opened, []);
  track.dispatch('keydown', { key: 'ArrowRight' });
  film.frame(0);
  track.dispatch('keydown', { key: 'Enter' });
  track.dispatch('keydown', { key: 'ArrowLeft' });
  track.dispatch('keydown', { key: 'ArrowLeft' });
  film.frame(0);
  track.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(opened, [3, 2]);
});

test('two pieces of work in the same program are two chapters', () => {
  const { buildChapters } = load('timeline.js', 'Timeline', { API: {} }).module;
  const day = [0, 100, 200, 300, 400].map((at, i) => ({ ...moment(i, at, 'code', i < 2 ? 'a.py - atlas' : 'b.html - bakery'), starts: i === 0 || i === 2 }));
  assert.deepEqual(plain(buildChapters(day)).map(c => [c.app, c.from, c.to, c.title]),
    [['VS Code', 0, 1, 'a.py - atlas'], ['VS Code', 2, 4, 'b.html - bakery']]);
});
