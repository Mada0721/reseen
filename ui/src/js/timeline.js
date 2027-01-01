/**
 * Reseen — Film de la journée
 * One continuous scrubber over a day, an hour or a week. Input only records where to go;
 * a single animation frame draws thumbnails on a canvas and moves the playhead with a
 * transform. Layout, the full image and accessible text wait until the film is at rest.
 */

const Timeline = (() => {
  const SESSION_GAP = 15 * 60;
  const KEYFRAMES = 120;        // Spread over the whole period for fast moves.
  const NEARBY = 14;            // Thumbnails decoded around the current moment.
  const CACHE_LIMIT = 220;
  const PARALLEL = 6;
  const REST_MS = 140;
  const CAPTION = 46;
  const FONT = '"Segoe UI", system-ui, sans-serif';

  // ── Pure helpers ──────────────────────────────────────────

  function cleanTitle(title) {
    let text = String(title || '').trim();
    for (let previous = null; previous !== text;) {
      previous = text;
      text = text.replace(/\s+[-–—]\s+(?:Google Chrome|(?:[^-–—]+[-–—] )?Microsoft\u200b? Edge|Mozilla Firefox|Brave|Visual Studio Code|YouTube|Word|Excel|PowerPoint|Figma|Slack)$/, '');
    }
    return text;
  }

  /** In a browser, the site says more than the browser. */
  const placeOf = moment => moment.site || I18n.app(moment.app);

  /** Index of the moment closest to a time. */
  function indexAt(moments, time) {
    let low = 0;
    let high = moments.length - 1;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (moments[middle].timestamp < time) low = middle + 1; else high = middle;
    }
    return low > 0 && time - moments[low - 1].timestamp <= moments[low].timestamp - time ? low - 1 : low;
  }

  const mostFrequent = counts => [...counts].reduce((best, item) => (item[1] > best[1] ? item : best), ['', 0])[0];

  /**
   * Chapters follow what the person really did: a stay of `least` seconds in one place is
   * a chapter. Shorter stays that follow each other make a chapter together, and a glance
   * elsewhere does not cut a stay in two. A long silence always does, and so does the
   * passage to another piece of work, even in the same place.
   */
  function buildChapters(moments, least = 120) {
    const chapters = [];
    let start = 0;
    while (start < moments.length) {
      let end = start + 1;
      if (moments[start].gap) { start = end; continue; }
      while (end < moments.length && !moments[end].gap && !moments[end].starts &&
        moments[end].timestamp - moments[end - 1].timestamp <= SESSION_GAP) end += 1;
      chapters.push(...sessionChapters(moments, start, end, least));
      start = end;
    }
    return chapters;
  }

  /** The chapters of moments[start..end[, which no long silence separates. */
  function sessionChapters(moments, start, end, least) {
    const timeOf = i => (i < end ? moments[i].timestamp : moments[end - 1].timestamp + 1);
    const lasts = part => timeOf(part.to + 1) - timeOf(part.from);
    // What `part` is called, and whether it is one stay or a series of short ones.
    const join = (list, part, sameAs = part) => {
      const last = list[list.length - 1];
      if (last && last.app === sameAs.app && last.long === sameAs.long) last.to = part.to;
      else list.push({ ...sameAs, from: part.from, to: part.to });
    };

    const stays = [];
    for (let i = start; i < end; i += 1) {
      const app = placeOf(moments[i]);
      if (stays.length && stays[stays.length - 1].app === app) stays[stays.length - 1].to = i;
      else stays.push({ app, from: i, to: i });
    }
    // Short stays in a row become one part without a name yet.
    const parts = [];
    for (const stay of stays) {
      const long = lasts(stay) >= least;
      join(parts, stay, { app: long ? stay.app : null, long });
    }
    const chapters = [];
    parts.forEach((part, i) => {
      const before = chapters[chapters.length - 1];
      if (!part.long && lasts(part) < least && parts.length > 1) {
        if (before) before.to = part.to;                 // A glance, after what it interrupted.
        else parts[i + 1].from = part.from;
      } else {
        join(chapters, part);
      }
    });

    return chapters.map(({ app: name, from, to }) => {
      const places = new Map();
      for (let i = from; i <= to; i += 1) {
        const place = placeOf(moments[i]);
        places.set(place, (places.get(place) || 0) + timeOf(i + 1) - timeOf(i));
      }
      const app = name || mostFrequent(places) || placeOf(moments[from]);
      const titles = new Map();
      for (let i = from; i <= to; i += 1) {
        const title = placeOf(moments[i]) === app && cleanTitle(moments[i].title);
        if (title) titles.set(title, (titles.get(title) || 0) + timeOf(i + 1) - timeOf(i) + 1);
      }
      // Many short visits: naming only the longest one would hide where the others went.
      const others = [...places].filter(([place]) => place !== app).sort((x, y) => y[1] - x[1]).map(([place]) => place);
      return { app, from, to, start: moments[from].timestamp, end: to + 1 < end ? timeOf(to + 1) : moments[to].timestamp,
        title: !name && others.length ? `+ ${others.join(', ')}` : mostFrequent(titles) };
    });
  }

  /** Decoded thumbnails, oldest use evicted first. Only the latest wish list is fetched. */
  function createCache({ limit, parallel, load, onReady }) {
    const items = new Map();     // id → bitmap, or null when it cannot be shown.
    let loading = new Set();
    let pinned = new Set();
    let wanted = [];

    function get(id) {
      const item = items.get(id);
      if (item) { items.delete(id); items.set(id, item); }
      return item;
    }
    function store(id, bitmap) {
      items.set(id, bitmap);
      for (const [key, item] of items) {
        if (items.size <= limit) break;
        if (pinned.has(key) || key === id) continue;
        items.delete(key);
        item?.close?.();
      }
    }
    function pump() {
      const batch = loading;     // Replaced by clear(): late answers are then thrown away.
      while (batch.size < parallel && wanted.length) {
        const id = wanted.shift();
        if (items.has(id) || batch.has(id)) continue;
        batch.add(id);
        load(id).catch(() => null).then(bitmap => {
          if (batch !== loading) { bitmap?.close?.(); return; }
          batch.delete(id);
          store(id, bitmap);
          onReady(id);
          pump();
        });
      }
    }
    return {
      get,
      has: id => Boolean(items.get(id)),
      want(ids) { wanted = ids.filter(id => !items.has(id) && !loading.has(id)); pump(); },
      pin(ids) { pinned = new Set(ids); },
      clear() {
        for (const item of items.values()) item?.close?.();
        items.clear();
        loading = new Set();
        pinned = new Set();
        wanted = [];
      },
      get size() { return items.size; },
    };
  }

  // ── State ─────────────────────────────────────────────────

  const $ = id => document.getElementById(id);
  /** Canvases cannot use CSS variables: they read the current theme here. */
  const color = name => getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim() || '#888';
  let palette = {};
  const readPalette = () => Object.fromEntries(['film-stage', 'bg-surface', 'text-primary', 'text-secondary', 'text-muted', 'text-accent']
    .map(name => [name, color(name)]));
  const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let currentDate = new Date();
  let currentZoom = 'day';
  let moments = [];
  let chapters = [];
  let keyframes = [];           // Indexes into moments, ascending.
  let range = { start: 0, end: 1 };
  let position = 0;             // Fractional index into moments.
  let goal = 0;                 // Where the wheel is heading.
  let direction = 1;
  let drawn = null;
  let chapterShown = -1;
  let frame = 0;
  let movedAt = 0;
  let restTimer = 0;
  let dragging = false;
  let size = { width: 0, height: 0, ratio: 1, track: 1, trackLeft: 0 };
  let loadToken = 0;
  let stage = null;
  const wrapped = new Map();

  const cache = createCache({
    limit: CACHE_LIMIT,
    parallel: PARALLEL,
    async load(id) {
      const image = new Image();
      image.src = API.getCaptureThumbnailUrl(id);
      await image.decode();
      return createImageBitmap(image);
    },
    onReady: () => schedule(),
  });

  // ── Dates ─────────────────────────────────────────────────

  function getDateRange() {
    const start = new Date(currentDate);
    if (currentZoom === 'hour') {
      const endTs = Math.floor(start.getTime() / 1000);
      return { startTs: endTs - 3600, endTs };
    }
    start.setHours(0, 0, 0, 0);
    if (currentZoom === 'week') start.setDate(start.getDate() - (start.getDay() + 6) % 7);
    // Calendar days, because two of them each year do not last 24 hours.
    const end = new Date(start);
    end.setDate(end.getDate() + (currentZoom === 'week' ? 7 : 1));
    return { startTs: start.getTime() / 1000, endTs: end.getTime() / 1000 - 1 };
  }

  function formatDateLabel() {
    if (currentZoom === 'day' && new Date().toDateString() === currentDate.toDateString()) return t('Today');
    if (currentZoom === 'week') {
      const { startTs } = getDateRange();
      return t('Week of {day}', { day: I18n.date(startTs, { day: 'numeric', month: 'long' }) });
    }
    return I18n.date(currentDate.getTime() / 1000, currentZoom === 'hour'
      ? { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }
      : { weekday: 'long', day: 'numeric', month: 'long' });
  }

  function formatClock(timestamp, seconds = false) {
    return I18n.time(timestamp, { hour: '2-digit', minute: '2-digit', ...(seconds && { second: '2-digit' }) });
  }
  function formatMoment(timestamp, seconds = true) {
    if (currentZoom !== 'week') return formatClock(timestamp, seconds);
    return `${I18n.date(timestamp, { weekday: 'short' })} ${formatClock(timestamp)}`;
  }

  // ── Loading ───────────────────────────────────────────────

  /** Each long silence takes its place between two moments: a time without anything is never shown as the nearest one. */
  function withGaps(found, gaps = [], starts = []) {
    for (const index of starts) if (found[index]) found[index].starts = true;
    const silences = gaps.map(gap => ({ id: `gap-${gap.from}`, timestamp: (gap.from + gap.to) / 2, gap, has_image: false,
      app: '', title: t('Nothing was saved from {from} to {to}.', { from: formatMoment(gap.from, false), to: formatMoment(gap.to, false) }) }));
    return silences.length ? [...found, ...silences].sort((a, b) => a.timestamp - b.timestamp) : found;
  }

  const causeOf = gap => ({ paused: t('Capture was paused.'), battery: t('Capture had stopped to save the battery.'),
    closed: t('Reseen was closed, or the computer asleep.') }[gap?.reason] || t('No cause was recorded.'));

  /** Opens on `place`, a capture of the period, or on the usual moment. */
  async function load(place = null) {
    const token = ++loadToken;
    const { startTs, endTs } = getDateRange();
    const data = await API.getMoments(startTs, endTs);
    if (token !== loadToken) return;

    cache.clear();
    wrapped.clear();
    moments = data?.moments || [];
    if (moments.length) moments = withGaps(moments, data.gaps, data.starts);
    range = visibleRange(startTs, endTs);
    chapters = buildChapters(moments, Math.max(20, (range.end - range.start) / 600));
    const images = moments.flatMap((moment, index) => (moment.has_image ? [index] : []));
    const step = Math.max(1, images.length / KEYFRAMES);
    keyframes = Array.from({ length: Math.min(KEYFRAMES, images.length) }, (_, i) => images[Math.floor(i * step)]);
    cache.pin(keyframes.map(index => moments[index].id));

    // The current period opens on now, any other on its beginning.
    const current = endTs * 1000 > Date.now() - 60000;
    const placed = place ? moments.findIndex(moment => moment.id === place.id) : -1;
    position = goal = placed >= 0 ? placed : place && moments.length ? indexAt(moments, place.timestamp) : current ? lastIndex() : 0;
    direction = current ? -1 : 1;
    drawn = null;
    chapterShown = -1;

    $('film').classList.toggle('is-empty', !moments.length);
    $('film-empty').textContent = data ? [t('Nothing was saved in this period.'),
      data.gaps?.[0]?.reason && causeOf(data.gaps[0])].filter(Boolean).join(' ') : t('Reseen is not responding');
    renderChapters();
    measure();
    settle();
    schedule();
  }

  /** A day shows its active hours only: an empty night would waste half of the scrubber. */
  function visibleRange(start, end) {
    if (currentZoom !== 'day' || !moments.length) return { start, end };
    const from = new Date(moments[0].timestamp * 1000);
    from.setMinutes(0, 0, 0);
    const to = new Date(moments[moments.length - 1].timestamp * 1000);
    to.setMinutes(60, 0, 0);
    return { start: from.getTime() / 1000, end: to.getTime() / 1000 };
  }

  // ── Position ──────────────────────────────────────────────

  const lastIndex = () => Math.max(0, moments.length - 1);
  const clamp = value => Math.min(lastIndex(), Math.max(0, value));

  function timeAt(value) {
    const index = Math.floor(value);
    const next = Math.min(lastIndex(), index + 1);
    return moments[index].timestamp + (moments[next].timestamp - moments[index].timestamp) * (value - index);
  }

  function chapterAt(index) {
    let low = 0;
    let high = chapters.length - 1;
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (chapters[middle].from <= index) low = middle; else high = middle - 1;
    }
    return low;
  }

  /** Instant moves (drag, keys, chapters) set both; the wheel only moves the goal. */
  function moveTo(value, { glide = false } = {}) {
    if (!moments.length) return;
    goal = clamp(value);
    if (goal !== position) direction = goal > position ? 1 : -1;
    if (!glide || reducedMotion()) position = goal;
    schedule();
  }

  function dragTo(clientX) {
    const ratio = Math.min(1, Math.max(0, (clientX - size.trackLeft) / size.track));
    const time = range.start + ratio * (range.end - range.start);
    const silence = moments.findIndex(({ gap }) => gap && time > gap.from && time < gap.to);
    moveTo(silence < 0 ? indexAt(moments, time) : silence);
  }

  // ── Frame loop ────────────────────────────────────────────

  function schedule() {
    if (!frame) frame = requestAnimationFrame(render);
  }

  function render() {
    frame = 0;
    if (!moments.length || !stage) return;

    if (position !== goal) {
      position += (goal - position) * .28;
      if (Math.abs(goal - position) < .4) position = goal;
    }

    const index = Math.round(position);
    const x = (timeAt(position) - range.start) / (range.end - range.start) * size.track;
    $('film-playhead').style.transform = `translate3d(${x}px,0,0)`;
    drawStage(index);

    const chapter = chapterAt(index);
    if (chapter !== chapterShown) {
      const buttons = $('film-chapters').children;
      buttons[chapterShown]?.classList.remove('current');
      buttons[chapter]?.classList.add('current');
      chapterShown = chapter;
    }
    if (position !== goal) schedule();
  }

  function drawStage(index) {
    const moment = moments[index];
    const exact = moment.has_image ? cache.get(moment.id) : undefined;
    const waiting = moment.has_image && exact === undefined;
    // While moving, the closest decoded frame of the same chapter stands in for this one.
    const bitmap = exact || (waiting ? standIn(index) : null);
    if (drawn && drawn.id === moment.id && drawn.bitmap === bitmap && drawn.waiting === waiting) return;
    if (drawn?.id !== moment.id) {
      movedAt = performance.now();
      $('film-full').classList.remove('visible');
      restTimer ||= setTimeout(rest, REST_MS);
      preload(index);
    }
    drawn = { id: moment.id, bitmap, waiting };

    const { width, height } = size;
    const picture = height - CAPTION;
    stage.fillStyle = palette['film-stage'];
    stage.fillRect(0, 0, width, height);
    if (bitmap) {
      const scale = Math.min(width / bitmap.width, picture / bitmap.height);
      const w = bitmap.width * scale;
      const h = bitmap.height * scale;
      stage.drawImage(bitmap, (width - w) / 2, (picture - h) / 2, w, h);
    } else if (!waiting) {
      drawText(moment, width, picture);
    }
    drawCaption(moment, width, height);
  }

  function standIn(index) {
    const { from, to } = chapters[chapterAt(index)];
    for (let distance = 1; distance <= NEARBY; distance += 1) {
      for (const near of [index - distance * direction, index + distance * direction]) {
        if (near >= from && near <= to && cache.has(moments[near].id)) return cache.get(moments[near].id);
      }
    }
    let best = null;
    for (const key of keyframes) {
      if (key > to) break;
      if (key >= from && cache.has(moments[key].id) && (best === null || Math.abs(key - index) < Math.abs(best - index))) best = key;
    }
    return best === null ? null : cache.get(moments[best].id);
  }

  /** Pages and files have no screenshot: their title is the frame. */
  function drawText(moment, width, height) {
    let lines = wrapped.get(moment.id);
    stage.font = `600 21px ${FONT}`;
    if (!lines) {
      lines = [''];
      for (const word of (cleanTitle(moment.title) || placeOf(moment)).split(/\s+/)) {
        const line = `${lines[lines.length - 1]} ${word}`.trim();
        if (stage.measureText(line).width <= width * .7 || !lines[lines.length - 1]) lines[lines.length - 1] = line;
        else if (lines.length === 3) { lines[2] += '…'; break; }
        else lines.push(word);
      }
      wrapped.set(moment.id, lines);
    }
    const top = height / 2 - (lines.length - 1) * 15;
    stage.textAlign = 'center';
    stage.fillStyle = palette['text-muted'];
    stage.font = `12px ${FONT}`;
    stage.fillText(moment.gap ? causeOf(moment.gap) : t('Saved without a picture'), width / 2, top - 34);
    stage.fillStyle = palette['text-primary'];
    stage.font = `600 21px ${FONT}`;
    lines.forEach((line, i) => stage.fillText(line, width / 2, top + i * 30, width * .86));
  }

  function drawCaption(moment, width, height) {
    const middle = height - CAPTION / 2;
    stage.fillStyle = palette['bg-surface'];
    stage.fillRect(0, height - CAPTION, width, CAPTION);
    stage.textAlign = 'left';
    stage.fillStyle = palette['text-primary'];
    stage.font = `600 14px ${FONT}`;
    if (moment.gap) {
      stage.fillText(`${formatMoment(moment.gap.from, false)} – ${formatMoment(moment.gap.to, false)}`, 14, middle);
      return;
    }
    stage.fillText(formatMoment(moment.timestamp), 14, middle);
    stage.fillStyle = palette['text-accent'];
    stage.font = `12px ${FONT}`;
    const app = placeOf(moment);
    stage.fillText(app, 104, middle, 90);
    const left = 118 + Math.min(90, stage.measureText(app).width);
    stage.save();
    stage.beginPath();
    stage.rect(left, height - CAPTION, width - left - 100, CAPTION);
    stage.clip();
    stage.fillStyle = palette['text-secondary'];
    stage.fillText(cleanTitle(moment.title), left, middle);
    stage.restore();
  }

  function preload(index) {
    const ids = [];
    const add = i => { if (moments[i]?.has_image) ids.push(moments[i].id); };
    add(index);
    for (let distance = 1; distance <= NEARBY; distance += 1) {
      add(index + distance * direction);
      if (distance <= NEARBY / 2) add(index - distance * direction);
    }
    for (const key of keyframes) ids.push(moments[key].id);
    cache.want(ids);
  }

  // ── At rest ───────────────────────────────────────────────

  function rest() {
    restTimer = 0;
    if (performance.now() - movedAt < REST_MS) restTimer = setTimeout(rest, REST_MS);
    else settle();
  }

  /** Everything that needs layout, a full image or a screen reader. */
  function settle() {
    const track = $('film-track');
    const index = Math.round(position);
    const moment = moments[index];
    $('film-open').disabled = !moment || Boolean(moment.gap);
    track.setAttribute('aria-valuemax', String(lastIndex()));
    track.setAttribute('aria-valuenow', String(index));
    track.setAttribute('aria-valuetext', moment?.gap ? `${moment.title} ${causeOf(moment.gap)}` : moment
      ? `${formatMoment(moment.timestamp)}, ${placeOf(moment)}, ${cleanTitle(moment.title)}` : t('No moment'));
    if (!moment) return;

    const list = $('film-chapters');
    const button = list.children[chapterAt(index)];
    if (button) list.scrollTo({ left: button.offsetLeft - (list.clientWidth - button.offsetWidth) / 2,
      behavior: reducedMotion() ? 'auto' : 'smooth' });

    if (!moment.has_image) return;
    const full = $('film-full');
    const url = API.getCaptureImageUrl(moment.id);
    if (full.src !== url) full.src = url;
    full.decode().then(() => {
      if (full.src === url && moments[Math.round(position)] === moment) full.classList.add('visible');
    }).catch(() => { /* The thumbnail stays. */ });
  }

  // ── Static drawing ────────────────────────────────────────

  function fitCanvas(canvas, width, height) {
    canvas.width = Math.round(width * size.ratio);
    canvas.height = Math.round(height * size.ratio);
    const context = canvas.getContext('2d');
    context.setTransform(size.ratio, 0, 0, size.ratio, 0, 0);
    context.textBaseline = 'middle';
    return context;
  }

  function measure() {
    const box = $('film-stage');
    const track = $('film-track').getBoundingClientRect();
    if (!box.clientWidth || !track.width) return;
    size = { width: box.clientWidth, height: box.clientHeight, ratio: window.devicePixelRatio || 1,
      track: track.width, trackLeft: track.left };
    palette = readPalette();
    stage = fitCanvas($('film-canvas'), size.width, size.height);
    drawn = null;
    drawMap(fitCanvas($('film-map'), track.width, track.height), track.width, track.height);
  }

  function rankApps() {
    const time = new Map();
    for (const chapter of chapters) time.set(chapter.app, (time.get(chapter.app) || 0) + chapter.end - chapter.start + 1);
    return [...time].sort((a, b) => b[1] - a[1]).map(([app]) => app);
  }

  const tintOf = (ranks, app) => `tint-${ranks.indexOf(app) in [0, 1, 2, 3, 4] ? ranks.indexOf(app) + 1 : 'other'}`;

  function drawMap(map, width, height) {
    const span = range.end - range.start;
    const blocks = height - 18;
    const x = time => (time - range.start) / span * width;
    const ranks = rankApps();
    map.fillStyle = palette['film-stage'];
    map.fillRect(0, 0, width, blocks);
    map.font = `11px ${FONT}`;
    for (const chapter of chapters) {
      const left = x(chapter.start);
      const wide = Math.max(2, x(chapter.end) - left - 1);
      map.fillStyle = color(tintOf(ranks, chapter.app));
      map.fillRect(left, 0, wide, blocks);
      if (map.measureText(chapter.app).width + 12 <= wide) {
        map.fillStyle = palette['text-primary'];
        map.fillText(chapter.app, left + 6, blocks / 2);
      }
    }
    // Hours or days.
    map.fillStyle = palette['text-muted'];
    const steps = [300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600, 43200, 86400];
    const step = currentZoom === 'week' ? 86400 : steps.find(value => value / span * width >= 58) || 86400;
    const tick = new Date(range.start * 1000);
    tick.setHours(0, 0, 0, 0);
    for (; tick.getTime() / 1000 < range.end; tick.setSeconds(tick.getSeconds() + step)) {
      const time = tick.getTime() / 1000;
      if (time < range.start) continue;
      const label = currentZoom === 'week' ? I18n.date(time, { weekday: 'short', day: 'numeric' }) : formatClock(time);
      if (x(time) + map.measureText(label).width <= width) map.fillText(label, x(time) + 1, height - 7);
    }
  }

  function renderChapters() {
    const ranks = rankApps();
    $('film-chapters').replaceChildren(...chapters.map(chapter => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'film-chapter';
      button.style.setProperty('--tint', `var(--${tintOf(ranks, chapter.app)})`);
      const when = document.createElement('span');
      when.className = 'film-chapter-time';
      when.textContent = `${formatMoment(chapter.start, false)} – ${formatClock(chapter.end)}`;
      const app = document.createElement('strong');
      app.textContent = chapter.app;
      const title = document.createElement('span');
      title.className = 'film-chapter-title';
      title.textContent = chapter.title;
      button.title = chapter.title;
      button.append(when, app, title);
      button.addEventListener('click', () => moveTo(chapter.from));
      return button;
    }));
  }

  // ── Navigation ────────────────────────────────────────────

  function openCurrent() {
    const moment = moments[Math.round(position)];
    if (moment && !moment.gap) Detail.show(moment.id);
  }

  function onKey(event) {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (!moments.length) return;
    const index = Math.round(position);
    const chapter = chapterAt(index);
    const step = event.shiftKey ? 10 : 1;
    const target = {
      ArrowRight: () => index + step, ArrowUp: () => index + step,
      ArrowLeft: () => index - step, ArrowDown: () => index - step,
      PageDown: () => chapters[chapter + 1]?.from ?? lastIndex(),
      PageUp: () => (index > chapters[chapter].from ? chapters[chapter].from : chapters[chapter - 1]?.from ?? 0),
      Home: () => 0, End: () => lastIndex(),
    }[event.key];
    if (target) moveTo(target());
    else if (event.key === 'Enter') openCurrent();
    else return;
    event.preventDefault();
  }

  function onWheel(event) {
    event.preventDefault();
    if (!moments.length) return;
    const delta = (Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY) *
      (event.deltaMode === 1 ? 33 : 1);
    const step = event.shiftKey ? 1 : Math.max(1, moments.length / 250);
    moveTo(goal + delta / 100 * step, { glide: true });
  }

  function shiftDate(sign) {
    const next = new Date(currentDate);
    if (currentZoom === 'hour') next.setTime(next.getTime() + sign * 3600000);
    else next.setDate(next.getDate() + sign * (currentZoom === 'week' ? 7 : 1));
    if (next <= new Date()) show(next, currentZoom);
  }

  function show(date, zoom, place) {
    currentDate = date;
    currentZoom = zoom;
    document.querySelectorAll('.timeline-zoom .chip').forEach(chip => {
      chip.classList.toggle('active', chip.dataset.zoom === zoom);
      chip.setAttribute('aria-pressed', String(chip.dataset.zoom === zoom));
    });
    $('tl-date-label').textContent = formatDateLabel();
    return load(place);
  }

  /** A deleted capture leaves the film at once, and the film stays where it was. */
  function forget(id) {
    const index = moments.findIndex(moment => moment.id === id);
    if (index < 0) return;
    $('film-full').classList.remove('visible');
    $('film-full').removeAttribute('src');
    const shown = moments[Math.round(position)];
    return load(shown.id === id ? moments[index + 1] || moments[index - 1] : shown);
  }

  function init() {
    $('tl-prev').addEventListener('click', () => shiftDate(-1));
    $('tl-next').addEventListener('click', () => shiftDate(1));
    document.querySelectorAll('.timeline-zoom .chip').forEach(chip => {
      chip.addEventListener('click', () => show(currentDate, chip.dataset.zoom));
    });
    $('film-open').addEventListener('click', openCurrent);

    const track = $('film-track');
    track.addEventListener('pointerdown', event => {
      if (event.button || !moments.length) return;
      const box = track.getBoundingClientRect();   // Read once; never inside the frame loop.
      size.trackLeft = box.left;
      size.track = box.width;
      dragging = true;
      track.setPointerCapture(event.pointerId);
      dragTo(event.clientX);
    });
    track.addEventListener('pointermove', event => { if (dragging) dragTo(event.clientX); });
    for (const name of ['pointerup', 'pointercancel']) track.addEventListener(name, () => { dragging = false; });
    track.addEventListener('keydown', onKey);
    for (const id of ['film-stage', 'film-track']) $(id).addEventListener('wheel', onWheel, { passive: false });
    window.addEventListener('resize', () => { measure(); schedule(); });

    $('tl-date-label').textContent = formatDateLabel();
  }

  function activate(place) {
    $('film-track').focus({ preventScroll: true });
    return place ? show(new Date(place.timestamp * 1000), 'day', place) : load();
  }

  return { init, activate, forget, causeOf,
    buildChapters, indexAt, createCache, cleanTitle, appLabel: I18n.app };
})();
