/**
 * Reseen — Main App Controller
 * Bootstraps all modules and wires up global interactions.
 */

// ── Detail Panel ─────────────────────────────────────────────────────────────

const Detail = (() => {
  let generation = 0;
  let previousFocus = null;

  /** A capture that no longer exists leaves every place that still showed it. */
  function dropped(id) {
    Search.forget(id);
    Timeline.forget(id);
    Onboarding.forget(id);
    if (document.getElementById('continue-work')?.open) Resume.load();
  }

  function setModal(active) {
    for (const id of ['workspace', 'view-tabs', 'btn-settings', 'status-bar']) {
      const element = document.getElementById(id);
      if (element) element.inert = active;
    }
  }

  async function nearby(capture, request, again) {
    const around = await API.getAround(capture.id) || {};
    if (request !== generation) return;
    const nav = document.getElementById('detail-nearby');
    if (!nav) return;
    nav.replaceChildren();
    for (const [label, moment] of [[t('Before'), around.before], [t('After'), around.after]]) {
      if (!moment) continue;
      const button = document.createElement('button');
      button.type = 'button';
      const time = document.createElement('strong');
      const sameDay = new Date(moment.timestamp * 1000).toDateString() === new Date(capture.timestamp * 1000).toDateString();
      time.textContent = label + ' · ' + (moment.timestamp === capture.timestamp ? t('at the same second') : I18n.dateTime(moment.timestamp, {
        hour: '2-digit', minute: '2-digit', second: '2-digit', ...(!sameDay && { day: 'numeric', month: 'short' })
      }));
      const title = document.createElement('span');
      title.textContent = moment.title || moment.site || I18n.app(moment.app);
      button.append(time, title);
      if (moment.gap) {
        const silence = document.createElement('span');
        silence.className = 'detail-gap';
        const minutes = (moment.gap.to - moment.gap.from) / 60, days = Math.round(minutes / 1440);
        silence.textContent = t('Nothing was saved in between: {time}.', { time: minutes < 2880 ? I18n.duration(minutes) : tn(days, '{n} day', '{n} days') }) +
          ' ' + Timeline.causeOf(moment.gap);
        button.append(silence);
      }
      button.addEventListener('click', () => show(moment.id));
      nav.append(button);
    }
    const film = document.createElement('button');
    film.type = 'button';
    film.className = 'detail-film';
    film.textContent = t('Show in Timeline');
    film.addEventListener('click', () => {
      const fromSearch = document.getElementById('view-search').classList.contains('active');
      Tabs.switchTo('timeline', { id: capture.id, timestamp: capture.timestamp });
      // Escape goes back one step: here, to the result left for its surroundings.
      if (fromSearch) Tabs.returnWith(() => { Tabs.switchTo('search'); again(); });
    });
    nav.append(film);
    nav.hidden = false;
  }

  /** `match` is what the search found in the text: { passage, words }. */
  function show(id, area, actions = [], match = null) {
    const panel = document.getElementById('detail-panel');
    if (!panel) return;

    panel.classList.remove('selecting-region');
    const request = ++generation;

    if (panel.style.display === 'none') previousFocus = document.activeElement;
    setModal(true);
    panel.setAttribute('aria-label', t('Capture'));
    panel.style.display = 'flex';
    panel.focus();
    panel.innerHTML = `
      <div style="padding:40px;display:flex;flex-direction:column;align-items:center;gap:12px;">
        <div class="skeleton" style="width:100%;height:200px;"></div>
        <div class="skeleton" style="width:80%;height:16px;"></div>
        <div class="skeleton" style="width:60%;height:16px;"></div>
      </div>
    `;

    API.getCapture(id).then(capture => {
      if (request !== generation) return;
      if (!capture) {
        if (capture === null) dropped(id);
        panel.innerHTML = `<div class="empty-state"><p class="text-muted" role="alert">${capture === null
          ? t('This capture no longer exists.') : t('Reseen is not responding')}</p>
          <button type="button" class="btn btn-ghost" id="detail-back">${t('Back')}</button></div>`;
        const back = document.getElementById('detail-back');
        back?.addEventListener('click', hide);
        back?.focus();
        return;
      }

      API.recordView(id);
      renderDetail(capture, request, area, actions, match);
      nearby(capture, request, () => show(id, area, actions, match));
    });
  }

  /** The scanned pages whose text is not here: an answer without them must not look complete. */
  function unreadLine({ source, source_metadata: saved }) {
    if (source !== 'file') return '';
    try { if (typeof saved === 'string') saved = JSON.parse(saved); } catch (_) { return ''; }
    const waiting = Array.isArray(saved?.pages_to_read) ? saved.pages_to_read.length : 0, lost = Number(saved?.pages_left_out) || 0;
    return [waiting ? t('Scanned pages not read yet: {n}. They are read while you are away.', { n: waiting }) : '',
      lost ? t('Pages not read: {n}.', { n: lost }) : ''].filter(Boolean).join(' ');
  }

  /** What can no longer be reached, then what is still here. Silent when nothing is missing. */
  function keptLine(capture, { url, conflict, text }, pictureFailed, file) {
    const web = capture.source === 'browser' || capture.source === 'youtube';
    const missing = [];
    if (conflict) missing.push(t('The saved link does not match this item, so it is not offered.'));
    else if (file === 'missing') missing.push(t('The file cannot be found at its saved place.'));
    else if (file === 'other') missing.push(t('Another file, or a newer version, is now at its saved place.'));
    else if (file === 'changed') missing.push(t('The file has changed since this copy.'));
    else if (!url && web) missing.push(t('No usable link was saved.'));
    let picture = capture.image_path ? t('the picture') : capture.thumbnail_path ? t('a small picture') : '';
    if (pictureFailed) {
      picture = '';
      missing.push(t('The picture cannot be shown.'));
    } else if (!picture && capture.source === 'screen') missing.push(t('The picture is no longer kept.'));
    else if (picture && !capture.image_path) missing.push(t('The full picture is no longer kept.'));
    const unread = unreadLine(capture);
    if (!missing.length) return capture.picture_id && !pictureFailed ? t('The picture is your screen around that moment.') : unread;
    const kept = [picture, text ? t('the text') : ''].filter(Boolean).join(' + ');
    return [...missing, kept ? t('Saved here: {what}.', { what: kept }) : '', unread].filter(Boolean).join(' ');
  }

  function renderDetail(capture, request, area, actions, match) {
    const panel = document.getElementById('detail-panel');
    // A text read in the browser may show the picture of the screen at that moment.
    const pictureId = Number(capture.picture_id) || capture.id;
    const hasImage = capture.image_path || capture.thumbnail_path || capture.picture_id;
    const fullTime = I18n.dateTime(capture.timestamp, {
      weekday: 'long', month: 'long', day: 'numeric',
      hour: '2-digit', minute: '2-digit', second: '2-digit'
    });

    const evidence = captureEvidence(capture);
    const { tags, text, label, site, url, action } = evidence;
    const name = [site || I18n.app(capture.app_name), capture.window_title].filter(Boolean).join(' · ');
    panel.setAttribute('aria-label', name);
    const web = capture.source === 'browser' || capture.source === 'youtube';
    const textTitle = web || capture.source === 'file' ? t('Saved text') : t('Text on screen');
    const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[char]);

    panel.innerHTML = `
      <div class="detail-header">
        <button class="btn-icon" id="detail-back" title="${t('Back')}" aria-label="${t('Back')}">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M10 12L6 8l4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
          </svg>
        </button>
        <div class="detail-meta">
          <span class="app-name">${escapeHtml(name)}</span>
          ${label ? `<span class="detail-observation">${escapeHtml(label)}</span>` : ''}
          <span class="timestamp">${fullTime} · ${t('Capture')} #${Number(capture.id)}</span>
        </div>
        <div class="detail-actions">
          ${url
            ? `<button class="btn btn-primary btn-sm" id="detail-open-url" title="${escapeHtml(url)}">${escapeHtml(action)}</button>`
            : capture.source === 'file' ? `<button type="button" class="btn btn-primary btn-sm" id="detail-open-file" hidden>${match?.page ? t('Open at page {page}', { page: Number(match.page) }) : t('Open the file')}</button>
              <button type="button" class="btn btn-secondary btn-sm" id="detail-show-file" hidden>${t('Show in folder')}</button>`
            : web ? '' : `<span class="text-small text-muted">${t('No link to reopen')}</span>`
          }
          <button type="button" class="btn btn-secondary btn-sm" id="detail-share">${t('Share with an agent')}</button>
          ${web ? '' : tags.slice(0, 1).map(tag => `<span class="badge badge-accent">${escapeHtml(t(tag))}</span>`).join('')}
          <button class="btn-icon" id="detail-delete" title="${t('Delete')}" aria-label="${t('Delete')}">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path d="M2 4h10M5 4V2h4v2M6 7v4M8 7v4M3 4l.7 8h6.6L11 4"
                    stroke="var(--danger)" stroke-width="1.3" stroke-linecap="round"/>
            </svg>
          </button>
        </div>
      </div>

      <div id="detail-confirm" class="detail-line" role="group" aria-labelledby="detail-confirm-text" hidden>
        <span id="detail-confirm-text">${t('Delete this capture? This cannot be undone.')}</span>
        <button type="button" class="btn btn-ghost btn-sm" id="detail-keep">${t('Cancel')}</button>
        <button type="button" class="btn btn-danger btn-sm" id="detail-delete-now">${t('Delete')}</button>
      </div>
      <p id="detail-notice" class="detail-line" role="alert" hidden></p>
      <p id="detail-kept" class="detail-line" hidden></p>
      <div id="detail-others" class="detail-line" role="group" aria-label="${t('Other documents it may be')}" hidden></div>
      <div id="detail-refine" role="group" aria-label="${t('Refine the image search')}" hidden></div>
      <nav id="detail-nearby" aria-label="${t('Nearby moments')}" hidden></nav>
      <div class="detail-body">
      ${hasImage ? `
        <div class="detail-image-container">
          <button class="btn btn-ghost btn-sm" id="region-start" disabled>${t('Search an area')}</button>
          <div id="region-tools" hidden>
            <span class="text-caption" id="region-tip">${t('Drag to select. Arrows move, Shift + arrows resize.')}</span>
            <button class="btn btn-ghost btn-sm" id="region-cancel">${t('Cancel')}</button>
            <button class="btn btn-primary btn-sm" id="region-find">${t('Find other appearances')}</button>
          </div>
          <div id="region-stage"><div id="region-frame">
          <img id="detail-image"
               class="detail-image" draggable="false"
               src="${API.getCaptureImageUrl(pictureId)}"
               alt="${escapeHtml(t('Picture of {title}', { title: capture.window_title || I18n.app(capture.app_name) }))}"
          />
          <div id="area-hint" hidden></div>
          <div id="region-box" hidden tabindex="0" role="group" aria-describedby="region-tip"></div>
          </div></div>
        </div>
      ` : ''}

      <section class="detail-text-section" aria-label="${textTitle}">
        <div class="detail-text-head">
          <h2>${textTitle}</h2>
          ${text ? `<button type="button" class="btn btn-ghost btn-sm" id="text-raw" aria-pressed="false">${t('Show as captured')}</button>
          <button type="button" class="btn btn-ghost btn-sm" id="text-copy">${t('Copy the text')}</button>` : ''}
        </div>
        <div class="detail-text select-text" id="detail-text" tabindex="0" role="region" aria-label="${textTitle}">${text ? '' : `<p class="text-muted">${t('No text on this capture.')}</p>`}</div>
      </section>
      </div>
    `;

    const say = (id, message) => {
      if (request !== generation) return;
      const line = document.getElementById(id);
      line.textContent = message;
      line.hidden = !message;
    };
    /** When the place is taken by something else, the person chooses: nothing is guessed. */
    const showOthers = others => {
      const row = document.getElementById('detail-others');
      row.replaceChildren(...others.map(other => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'filters-toggle';
        button.textContent = [other.title, other.folder].filter(Boolean).join(' · ');
        button.addEventListener('click', () => show(other.id));
        return button;
      }));
      row.hidden = !others.length;
    };
    let pictureFailed = false, file = '';
    const showKept = () => say('detail-kept', keptLine(capture, evidence, pictureFailed, file));
    showKept();
    if (hasImage) {
      bindRegion(panel, pictureId, capture.timestamp, request, area);
      document.getElementById('detail-image').addEventListener('error', () => {
        if (request !== generation) return;
        pictureFailed = true;
        panel.querySelector('.detail-image-container')?.remove();
        showKept();
      });
    }
    if (capture.source === 'file') {
      const folder = document.getElementById('detail-show-file'), opener = document.getElementById('detail-open-file');
      const look = async act => {
        const found = await window.omni.originalFile?.(capture.id, act, match?.page).catch(() => null) || {};
        if (request !== generation) return;
        file = found.state || '';
        folder.hidden = !['same', 'changed'].includes(file);
        opener.hidden = folder.hidden || !found.opens;
        showKept();
        showOthers(found.others || []);
        say('detail-notice', act === 'open' && !found.opened ? t('The file could not be opened.') : '');
      };
      folder.addEventListener('click', () => look('show'));
      opener.addEventListener('click', () => look('open'));
      look();
    }
    if (text) {
      const body = document.getElementById('detail-text'), raw = document.getElementById('text-raw');
      let captured = false;
      SavedText.render(body, text, match);
      raw.addEventListener('click', () => {
        captured = !captured;
        raw.setAttribute('aria-pressed', String(captured));
        raw.textContent = captured ? t('Show in order') : t('Show as captured');
        body.classList.toggle('is-raw', captured);
        if (captured) body.replaceChildren(...Search.markedText(text, match || {}));
        else SavedText.render(body, text, match);
        body.scrollTop = 0;
      });
      document.getElementById('text-copy').addEventListener('click', async event => {
        const button = event.currentTarget;
        const copied = await navigator.clipboard.writeText(text).then(() => true, () => false);
        button.textContent = copied ? t('Copied') : t('Could not copy');
      });
    }
    const refinements = document.getElementById('detail-refine');
    refinements.replaceChildren();
    for (const action of actions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'filters-toggle';
      button.textContent = action.label;
      button.addEventListener('click', () => {
        if (request === generation) action.run();
      });
      refinements.append(button);
    }
    refinements.hidden = !actions.length;
    // Bind actions
    const back = document.getElementById('detail-back');
    back?.addEventListener('click', hide);
    back?.focus();

    document.getElementById('detail-open-url')?.addEventListener('click', async () => {
      if (!url || request !== generation) return;
      try {
        if (await window.omni.openUrl(url) !== false) return;
      } catch (_) { /* The desktop could not hand the address to the browser. */ }
      say('detail-notice', t('The link could not be opened.'));
    });

    document.getElementById('detail-share')?.addEventListener('click', () => {
      if (request === generation) window.omni.send('share-capture', capture.id);
    });

    // Asked in place, next to what it deletes.
    const confirmation = document.getElementById('detail-confirm');
    document.getElementById('detail-delete')?.addEventListener('click', () => {
      confirmation.hidden = false;
      document.getElementById('detail-keep').focus();
    });
    document.getElementById('detail-keep')?.addEventListener('click', () => {
      confirmation.hidden = true;
      document.getElementById('detail-delete').focus();
    });
    document.getElementById('detail-delete-now')?.addEventListener('click', async event => {
      event.target.disabled = true;
      const deleted = await API.deleteCapture(capture.id);
      if (deleted) dropped(capture.id);
      if (request !== generation) return;
      if (deleted) { hide(); return; }
      event.target.disabled = false;
      say('detail-notice', t('This capture could not be deleted. Check that Reseen is running, then try again.'));
    });
  }

  function bindRegion(panel, id, timestamp, request, area) {
    const get = name => document.getElementById(name);
    const image = get('detail-image'), frame = get('region-frame'), box = get('region-box');
    const start = get('region-start'), find = get('region-find'), tools = get('region-tools');
    const clamp = (n, max) => Math.min(max, Math.max(0, n));
    let rect, anchor;
    const ready = () => {
      if (request !== generation || !image.naturalWidth || image.naturalWidth < 8 || image.naturalHeight < 8) return;
      frame.style.setProperty('--ratio', image.naturalWidth / image.naturalHeight);
      start.disabled = false;
      get('area-hint').hidden = true;
      if (Array.isArray(area) && area.length === 4 &&
          area.every(v => Number.isFinite(v) && v >= 0 && v <= 1)) {
        const [left, top, right, bottom] = area;
        const hint = get('area-hint');
        hint.hidden = false;
        hint.setAttribute('title', t('Similar area'));
        Object.assign(hint.style, { left: left * 100 + '%', top: top * 100 + '%',
          width: (right - left) * 100 + '%', height: (bottom - top) * 100 + '%' });
      }
    };
    image.addEventListener('load', ready);
    ready();
    function draw(left, top, right, bottom) {
      const w = image.naturalWidth, h = image.naturalHeight;
      rect = [left, top, right, bottom];
      const width = right - left, height = bottom - top;
      Object.assign(box.style, { left: left / w * 100 + '%', top: top / h * 100 + '%',
        width: width / w * 100 + '%', height: height / h * 100 + '%' });
      box.setAttribute('aria-label', [left, top, width + ' × ' + height].join(', '));
      find.disabled = Math.min(width, height) < 8 || Math.max(width, height) > 80 * Math.min(width, height);
      get('region-tip').textContent = find.disabled ? t('Select a larger area')
        : t('Drag to select. Arrows move, Shift + arrows resize.');
    }
    function point(event) {
      const bounds = frame.getBoundingClientRect();
      return [clamp(Math.round((event.clientX - bounds.left) / bounds.width * image.naturalWidth), image.naturalWidth),
        clamp(Math.round((event.clientY - bounds.top) / bounds.height * image.naturalHeight), image.naturalHeight)];
    }
    start.addEventListener('click', () => {
      panel.classList.add('selecting-region');
      start.hidden = true;
      tools.hidden = box.hidden = false;
      draw(0, 0, image.naturalWidth, image.naturalHeight);
      box.focus();
    });
    get('region-cancel').addEventListener('click', () => {
      anchor = null;
      panel.classList.remove('selecting-region');
      start.hidden = false;
      tools.hidden = box.hidden = true;
      start.focus();
    });
    frame.addEventListener('pointerdown', event => {
      if (box.hidden || event.button !== 0 || anchor) return;
      event.preventDefault();
      frame.setPointerCapture(event.pointerId);
      anchor = { point: point(event), id: event.pointerId, previous: rect };
      box.focus();
    });
    function drag(event) {
      if (!anchor || event.pointerId !== anchor.id) return;
      const [x, y] = anchor.point, [u, v] = point(event);
      draw(Math.min(x, u), Math.min(y, v), Math.max(x, u), Math.max(y, v));
    }
    frame.addEventListener('pointermove', drag);
    frame.addEventListener('pointerup', event => {
      if (anchor && event.pointerId === anchor.id) { drag(event); anchor = null; }
    });
    frame.addEventListener('lostpointercapture', event => {
      if (!anchor || event.pointerId !== anchor.id) return;
      draw(...anchor.previous);
      anchor = null;
    });
    box.addEventListener('keydown', event => {
      if (event.key === 'Enter') { find.click(); return; }
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const axis = ['ArrowLeft', 'ArrowRight'].includes(event.key) ? 0 : 1;
      const step = (event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1) * (event.ctrlKey ? 1 : 8);
      const next = rect.slice(), max = axis ? image.naturalHeight : image.naturalWidth;
      const delta = Math.min(max - rect[axis + 2], Math.max(step,
        event.shiftKey ? rect[axis] + 8 - rect[axis + 2] : -rect[axis]));
      if (!event.shiftKey) next[axis] += delta;
      next[axis + 2] += delta;
      draw(...next);
    });
    find.addEventListener('click', () => {
      if (request !== generation || box.hidden || find.disabled || anchor) return;
      Search.fromRegion(id, image, rect, timestamp);
      Tabs.switchTo('search');
    });
  }

  function hide() {
    const panel = document.getElementById('detail-panel');
    if (panel) panel.style.display = 'none';
    ++generation;
    panel?.classList.remove('selecting-region');
    panel?.replaceChildren();
    setModal(false);
    // A result is not a field, and it may be gone: the keyboard then goes back to where results are chosen.
    if (previousFocus && previousFocus !== document.body && previousFocus.isConnected !== false) previousFocus.focus();
    else document.getElementById(document.getElementById('view-timeline').classList.contains('active') ? 'film-track' : 'search-input')?.focus();
    previousFocus = null;
  }

  const isOpen = () => document.getElementById('detail-panel')?.style.display !== 'none';

  return { show, hide, isOpen };
})();


// ── Tab Navigation ────────────────────────────────────────────────────────────

const Tabs = (() => {
  const views = {
    search:   document.getElementById('view-search'),
    timeline: document.getElementById('view-timeline'),
  };

  let back = null;   // where Escape returns from the Timeline, when a result led there

  function goBack() {
    const run = back;
    back = null;
    run?.();
    return Boolean(run);
  }

  function switchTo(name, place) {
    if (!views[name]) return;
    back = null;

    Exports.close();
    // Hide detail panel when switching tabs
    Detail.hide();

    // Update tabs
    document.querySelectorAll('.tab-btn').forEach(btn => {
      const active = btn.dataset.view === name;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', String(active));
    });

    // Update views
    Object.entries(views).forEach(([key, el]) => {
      if (el) el.classList.toggle('active', key === name);
    });

    // Activate view-specific logic
    if (name === 'timeline') Timeline.activate(place);
    if (name === 'search')   Search.focus();
  }

  function init() {
    document.querySelectorAll('.tab-btn').forEach(btn => {
      btn.addEventListener('click', () => switchTo(btn.dataset.view));
    });
  }

  return { init, switchTo, goBack, returnWith: run => { back = run; } };
})();


window.addEventListener('storage', event => { if (event.key === 'reseen.wiped') location.reload(); });

// ── Status Polling ────────────────────────────────────────────────────────────

const STARTING_MS = 20000;   // the service of a slow computer; silence means trouble only after that
let answered = false;

function updateWelcome(status) {
  Onboarding.update(status);
  const resume = document.getElementById('continue-work');
  if (resume) {
    resume.hidden = !status?.total_captures || Boolean(status.private_mode);
    if (resume.hidden) resume.open = false;
  }
  const title = document.getElementById('welcome-title');
  const description = document.getElementById('welcome-description');
  if (!title || !description) return;
  const total = Number.isFinite(status?.total_captures) ? status.total_captures : null;
  if (!status) {
    if (!answered && performance.now() < STARTING_MS) return;   // the page already says it is connecting
    title.textContent = t('Reseen is starting, or not responding');
    description.textContent = t('If this lasts, restart Reseen. Your memories stay on this computer.');
  } else if (status.private_mode) {
    title.textContent = t('Private mode is on');
    description.textContent = t('Nothing new is captured. You can still search what is already saved.');
  } else if (!status.capture_enabled && total === 0) {
    title.textContent = t('Welcome to Reseen');
    description.textContent = t('Find again what you saw, read or decided. Nothing is captured until you turn on a source.');
  } else if (!status.capture_enabled) {
    title.textContent = t('Capture is paused');
    description.textContent = t('Turn it back on in Settings when you want. You can still search what is already saved.');
  } else if (status.can_read === false) {
    title.textContent = t('Windows cannot read the text of your screen yet');
    description.textContent = t('Nothing new is captured. Add text recognition to your language in the Windows settings.');
  } else if (total === 0) {
    title.textContent = t('Your memory starts here');
    description.textContent = t('Capture is on. Come back after a few minutes of work to find something again.');
  } else if (total !== null) {
    title.textContent = t('What are you looking for?');
    description.textContent = tn(total, '{n} moment saved.', '{n} moments saved.')
      + ` ${t('Try “the site I was reading just after a video”.')}`;
  } else {
    title.textContent = t('What are you looking for?');
    description.textContent = t('Try “the site I was reading just after a video”.');
  }
}

const countLabel = status => t('{total} captures, {today} today',
  { total: I18n.number(status.total_captures || 0), today: I18n.number(status.today_captures || 0) });

async function updateStatus() {
  const sbDot   = document.getElementById('daemon-status-dot');
  const sbCount = document.getElementById('status-capture-count');

  const status = await API.getStatus();
  // Someone waits in front of the window: look again soon until the service answers.
  setTimeout(updateStatus, status ? 10000 : 400);
  if (!status) {
    updateWelcome(status);
    if (!answered && performance.now() < STARTING_MS) return;
    showPrivacy('paused', t('Reseen is not responding'));
    if (sbDot) sbDot.className = 'status-dot offline';
    if (sbCount) {
      sbCount.textContent = t('Not responding');
    }
    return;
  }

  answered = true;
  showStatus(status);
}

let known = null;   // the last full answer; live messages only bring what changed

function showStatus(news) {
  known = { ...known, ...news };
  updateWelcome(known);
  const sbDot   = document.getElementById('daemon-status-dot');
  const sbCount = document.getElementById('status-capture-count');
  if (sbDot) sbDot.className = 'status-dot';
  if (sbCount && known.today_captures !== undefined) sbCount.textContent = countLabel(known);

  if (known.private_mode) showPrivacy('private', t('Private mode is on'));
  else if (!known.capture_enabled) showPrivacy('paused', t('Capture is paused'));
  else if (known.can_read === false) showPrivacy('paused', t('Windows cannot read the text of your screen yet'));
  else showPrivacy('active', t('Capture is on'));
}

function showPrivacy(state, text) {
  const dot = document.getElementById('privacy-indicator');
  if (!dot) return;
  dot.className = `privacy-dot ${state}`;
  dot.title = text;
  dot.setAttribute('aria-label', text);
}


function goBack() {
  if (Exports.close()) return;
  if (document.getElementById('detail-panel')?.classList.contains('selecting-region')) {
    document.getElementById('region-cancel').click();
    return;
  }
  const question = document.getElementById('detail-confirm');
  if (Detail.isOpen() && question && !question.hidden) document.getElementById('detail-keep').click();
  else if (Detail.isOpen()) Detail.hide();
  else if (Tabs.goBack()) return;
  else if (document.getElementById('view-search').classList.contains('active') && document.getElementById('continue-work')?.open) {
    document.getElementById('continue-work').open = false;
    Search.focus();
  }
}

// ── Bootstrap ─────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  // Init modules
  Search.init();
  Timeline.init();
  Tabs.init();
  Exports.init();
  document.getElementById('continue-work')?.addEventListener('toggle', event => {
    if (event.target.open && !document.querySelector('.resume-editor')) Resume.load();
  });

  // Wire header buttons
  document.getElementById('btn-settings')?.addEventListener('click', () => {
    window.omni.openSettings();
  });

  // IPC events from main process
  // Coming back to a result left open, for its video or its page, shows it again.
  window.omni.on('focus-search', () => { if (!Detail.isOpen()) Tabs.switchTo('search'); });

  window.omni.on('switch-tab', (tab) => {
    Tabs.switchTo(tab);
  });

  window.omni.on('open-detail', (captureId) => {
    if (captureId) Detail.show(captureId);
  });

  window.omni.on('private-mode-changed', (isPrivate) => {
    if (known) showStatus({ private_mode: isPrivate });   // whether the capture is on is another setting
    else if (isPrivate) showPrivacy('private', t('Private mode is on'));
  });

  // Real-time SSE status (replaces 10s polling for immediate updates)
  window.omni.on('status-update', (data) => {
    if (data) showStatus(data);
  });

  updateStatus();

  // First in line, before any field: Escape goes back one step. From the home it does nothing: the window has its own button.
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopImmediatePropagation();
    goBack();
  }, true);

  // Keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    if (e.isComposing || e.shiftKey) return;
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      Tabs.switchTo('search');
    } else if (e.altKey && !e.ctrlKey && !e.metaKey) {
      // Keep the earlier Alt+3 binding. Physical digit keys also work on AZERTY.
      const key = e.code || 'Digit' + e.key;
      if (!['Digit1', 'Digit2', 'Digit3'].includes(key)) return;
      e.preventDefault();
      Tabs.switchTo(key === 'Digit1' ? 'search' : 'timeline');
    }
  });

  // Focus search on load
  Search.focus();
});
