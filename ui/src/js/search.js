/**
 * Reseen — Search Module
 */

// Lists contain the saved tags and URL. The detail endpoint also returns source_metadata.
// Describe the observation without inferring a click, a watch duration or a page visit.
function captureEvidence(capture) {
  const parsed = value => {
    try { return typeof value === 'string' ? JSON.parse(value) : value; }
    catch (_) { return null; }
  };
  const values = parsed(capture.tags);
  const tags = Array.isArray(values) ? values.filter(tag => typeof tag === 'string') : [];
  const metadata = parsed(capture.source_metadata) || {};
  const text = capture.ocr_text || '';
  const source = capture.source;
  const web = source === 'browser' || source === 'youtube';
  const saved = { tags, text, label: '', site: '', url: '', action: t('Open the page') };
  let link;
  try {
    if (typeof capture.url !== 'string' || capture.url.length > 2048) return saved;
    link = new URL(capture.url);
  } catch (_) { return saved; }
  if (!['https:', 'http:'].includes(link.protocol) || link.username || link.password) return saved;
  saved.url = capture.url;
  if (!web) return saved;
  saved.site = link.hostname.replace(/^www\./, '');
  const video = /^https:\/\/www\.youtube\.com\/watch\?v=([\w-]{11})(?:&t=(\d+)s?)?$/.exec(link.href);
  const post = /^https:\/\/(?:www\.)?(?:x|twitter)\.com\/\w{1,15}\/status\/(\d{1,22})$/.exec(link.href);
  const exposure = metadata.exposure || tags.find(tag => tag === 'recommendation' || tag === 'post');
  // An item shown in a list of any other site: an article, a product, a discussion. Its key is its own address.
  if (source === 'browser' && tags.includes('item')) {
    const item = video && !video[2] ? 'youtube:' + video[1] : post ? 'x:' + post[1] : 'web:' + capture.url;
    const known = metadata.exposure && (metadata.item_key ? metadata.item_key === item : metadata.link === 'page');
    if (capture.source_metadata && !known) return { ...saved, url: '', conflict: true };
    return { ...saved, label: t('Displayed on this page') };
  }
  if (source === 'browser' && exposure) {
    const item = exposure === 'recommendation' && video && !video[2] ? 'youtube:' + video[1]
      : exposure === 'post' && post ? 'x:' + post[1] : '';
    if (!item || (metadata.item_key && metadata.item_key !== item)) return { ...saved, url: '', conflict: true };
    return exposure === 'recommendation'
      ? { ...saved, site: 'YouTube', label: t('Recommendation shown'), action: t('Open video') }
      : { ...saved, site: 'X', label: t('Post shown'), action: t('Open post') };
  }
  if (source !== 'youtube' || !video) return { ...saved, label: t('Page saved') };
  if (metadata.video_id && metadata.video_id !== video[1]) return { ...saved, url: '', conflict: true };
  saved.site = 'YouTube';
  saved.label = t('Video page saved');
  saved.action = t('Open video');
  const linked = Number(video[2]);
  const position = metadata.video_position ?? linked;
  if (Number.isSafeInteger(position) && position >= 0) {
    if (video[2] && linked !== position) return { ...saved, url: '', conflict: true };
    const pad = number => String(number).padStart(2, '0');
    const hours = Math.floor(position / 3600);
    const minutes = Math.floor((position % 3600) / 60);
    const time = `${hours ? `${hours}:${pad(minutes)}` : minutes}:${pad(position % 60)}`;
    saved.label = t('Player position at {time}', { time });
    if (linked === position) saved.action = t('Open at {time}', { time });
    // Hide the extension's redundant player line, never a similar line in the transcript.
    const header = text.match(/^([^\n]+(?:\n\nChannel: [^\n]+)?)\n\n(?:Watched until|Player position) (\d+(?::\d\d){1,2})(?=\n\n|$)/);
    if (header?.[2] === time) saved.text = header[1] + text.slice(header[0].length);
  }
  return saved;
}

const Search = (() => {
  const KEEP_PICTURE_MS = 30 * 60 * 1000;
  let debounceTimer = null;
  let currentResults = [];
  let selectedIndex = -1;
  let currentFilter = 'all';
  let currentTimeRange = 0;
  let picture = null;
  let before = null, after = null;
  let earliest = false;    // asks for the oldest sightings instead of the closest look
  let startedAt = null;    // when the capture that gave the fragment was made
  let blocked = false;     // the last image search needs the optional model
  let shownWords = '';     // the words marked in the results shown
  const excludedSites = new Set();
  const gone = new Set();  // deleted here: an answer already on its way may still hold them

  function renderRefinements() {
    const row = document.getElementById('image-refinements');
    row.replaceChildren();
    function chip(name, undo) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'filters-toggle on';
      button.textContent = name + ' ×';
      button.setAttribute('aria-label', t('Remove {name}', { name }));
      button.addEventListener('click', () => {
        undo();
        runSearch($input().value.trim());
        $input().focus();
      });
      row.append(button);
    }
    const when = ts => I18n.dateTime(ts, { dateStyle: 'medium', timeStyle: 'medium' });
    if (before !== null) chip(t('Before {when}', { when: when(before) }), () => { before = null; earliest = false; });
    if (after !== null) chip(t('After {when}', { when: when(after) }), () => { after = null; });
    for (const site of excludedSites) chip(t('Without {site}', { site }), () => excludedSites.delete(site));
    row.hidden = !row.children.length;
  }

  function showHit(hit) {
    const match = { passage: hit.passage, words: hit.passage_words || wordsOf(shownWords), page: hit.page };
    if (!picture) return Detail.show(hit.id, hit.area, [], match);
    const version = runId;
    const actions = [];
    function add(label, apply) {
      actions.push({ label, run() {
        if (!picture || version !== runId) return;
        apply();
        Tabs.switchTo('search');
        runSearch($input().value.trim());
      } });
    }
    if (hit.timestamp > 0) add(t('Search earlier'), () => { before = hit.timestamp; earliest = true; });
    add(t('Search later'), () => { after = hit.timestamp; });
    if (hit.site_filter && excludedSites.size < 12) {
      add(t('Exclude {site}', { site: hit.site_filter }), () => excludedSites.add(hit.site_filter));
    }
    Detail.show(hit.id, hit.area, actions, match);
  }
  let readingImage = false;
  let runId = 0;           // Only the latest request may change the screen.
  // ── Search History ────────────────────────────────────────
  // Only searches that were confirmed or opened, never what was merely being typed.
  let searchHistory = [];
  let searched = '';       // The question behind the results shown.

  function loadHistory() {
    try {
      const saved = JSON.parse(localStorage.getItem('omni_search_history') || '{}');
      // Earlier versions kept a plain list: it stays, and the searches to come replace it.
      const list = Array.isArray(saved) ? saved : saved?.confirmed;
      searchHistory = Array.isArray(list) ? list.filter(q => typeof q === 'string') : [];
    } catch (_) { searchHistory = []; }
    // Merge confirmed queries from the former palette. Never copy cached snippets.
    try {
      const legacy = JSON.parse(localStorage.getItem('omni_cmd_history') || 'null');
      if (!Array.isArray(legacy)) return;
      const queries = legacy.map(item => item?.text).filter(q => typeof q === 'string' && q.trim());
      searchHistory = [...new Set([...searchHistory, ...queries])].slice(0, 12);
      localStorage.setItem('omni_search_history', JSON.stringify({ confirmed: searchHistory }));
      localStorage.removeItem('omni_cmd_history');
    } catch (_) {}
  }

  function saveToHistory() {
    if (picture || readingImage) return;
    const query = searched.trim();
    if (!query || query.length < 2) return;
    searchHistory = [query, ...searchHistory.filter(q => q !== query)].slice(0, 12);
    try { localStorage.setItem('omni_search_history', JSON.stringify({ confirmed: searchHistory })); } catch (_) {}
    renderHistoryChips();
  }

  function renderHistoryChips() {
    const row = document.getElementById('search-history-row');
    const chips = document.getElementById('search-history-chips');
    if (!row || !chips) return;

    if (picture || !searchHistory.length || $input()?.value.trim()) {
      row.style.display = 'none';
      return;
    }
    row.style.display = 'flex';
    chips.replaceChildren();
    searchHistory.slice(0, 8).filter(q => typeof q === 'string').forEach(q => {
      const chip = document.createElement('button');
      chip.className = 'history-chip';
      const icon = document.createElement('span');
      icon.className = 'history-chip-icon';
      icon.setAttribute('aria-hidden', 'true');
      icon.textContent = '↶';
      chip.append(icon, document.createTextNode(q));
      chip.addEventListener('click', () => {
        const input = document.getElementById('search-input');
        if (input) {
          input.value = q;
          input.dispatchEvent(new Event('input'));
          input.focus();
        }
      });
      chips.append(chip);
    });
  }

  function clearHistory() {
    searchHistory = [];
    try {
      localStorage.removeItem('omni_search_history');
      localStorage.removeItem('omni_cmd_history');
    } catch (_) {}
    renderHistoryChips();
  }

  // Exports are available only for the query currently visible on screen.
  function selection() {
    return debounceTimer === null && currentResults.length ? { query: searched, results: currentResults } : null;
  }

  // ── DOM refs ─────────────────────────────────────────────
  const $input        = () => document.getElementById('search-input');
  const $grid         = () => document.getElementById('results-grid');
  const $meta         = () => document.getElementById('results-meta');

  // ── State helpers ─────────────────────────────────────────
  function showState(state) {
    ['empty', 'loading', 'results', 'empty-results', 'failed'].forEach(s => {
      const el = document.getElementById(`search-state-${s}`);
      if (el) el.style.display = s === state ? 'flex' : 'none';
    });
    if (state === 'results') {
      document.getElementById('search-state-results').style.display = 'block';
    }
    document.getElementById('image-setup').hidden = true;
    // Announced from outside the parts that come and go, which screen readers would miss.
    say({ results: $meta().textContent, 'empty-results': t('Nothing found.'), failed: t('The search failed.') }[state] || '');
  }

  function say(text) {
    document.getElementById('search-live').textContent = text;
  }

  // ── Highlight match ───────────────────────────────────────
  // One character for one character, so that positions stay those of the text.
  const fold = value => [...value].map(char => char.normalize('NFD')[0].toLowerCase()[0]).join('');
  const wordsOf = query => fold((query || '').normalize('NFC')).split(/[^\p{L}\p{N}]+/u).filter(Boolean);

  /** The text cut in [part, searched or not], whatever the accents. */
  function cut(text, query, most = Infinity) {
    const value = String(text || '').normalize('NFC');
    const all = wordsOf(query);
    const telling = all.filter(word => word.length > 2);
    const words = (telling.length ? telling : all).sort((a, b) => b.length - a.length);
    if (!words.length) return [[value, false]];
    const chars = [...value];
    const parts = [];
    let end = 0;
    for (const match of fold(value).matchAll(new RegExp(words.join('|'), 'g'))) {
      if ((most -= 1) < 0) break;
      parts.push([chars.slice(end, match.index).join(''), false]);
      end = match.index + match[0].length;
      parts.push([chars.slice(match.index, end).join(''), true]);
    }
    return [...parts, [chars.slice(end).join(''), false]].filter(([part]) => part);
  }

  const highlight = (text, query) => cut(text, query).map(([part, on]) => (on ? `<mark>${_esc(part)}</mark>` : _esc(part))).join('');

  const nodesOf = parts => parts.map(([part, on]) => {
    if (!on) return document.createTextNode(part);
    const mark = document.createElement('mark');
    mark.textContent = part;
    return mark;
  });

  /** The page of a document is always said, also when the question was about a moment. */
  function titled({ window_title: title, page }) {
    return page > 1 && title && !/ · p\. \d+$/.test(title) ? `${title} · p. ${page}` : title;
  }

  /** A whole saved text with the passage found marked, as nodes. Without a passage, the words themselves. */
  function markedText(text, { passage = '', words = [] }) {
    const query = words.join(' ');
    const wanted = String(passage || '').replace(/^[…\s]+|[…\s]+$/g, '');
    const at = wanted ? text.indexOf(wanted) : -1;
    if (at >= 0) {
      return nodesOf([[text.slice(0, at), false], ...cut(wanted, query, 200), [text.slice(at + wanted.length), false]].filter(([part]) => part));
    }
    // Comparing every letter of a very long document would freeze the window.
    return nodesOf(text.length > 200000 ? [[text, false]] : cut(text, query, 200));
  }

  /** The part of the text that holds the words searched, so that each result shows why it is there. */
  function excerptAround(text, query, length = 180) {
    const chars = [...text];
    const folded = fold(text);
    const words = wordsOf(query).filter(word => word.length > 2);
    const near = (word, from) => { const at = folded.indexOf(word, from); return at < 0 ? Infinity : at; };
    // The passage with the most different words wins; the first one when they tie.
    let best = { at: 0, count: 0 };
    for (const word of words) {
      for (let at = folded.indexOf(word), seen = 0; at >= 0 && seen < 50; at = folded.indexOf(word, at + 1), seen += 1) {
        const count = words.filter(other => near(other, at) < at + length - 60).length;
        if (count > best.count || (count === best.count && at < best.at)) best = { at, count };
      }
    }
    let start = best.at < length - 40 ? 0 : best.at - 40;
    while (start > 0 && /\S/.test(chars[start - 1]) && best.at - start < 60) start -= 1;
    return (start ? '… ' : '') + chars.slice(start, start + length).join('');
  }

  // Source types use the same thin outline as the navigation.
  function sourceIcon(source, size = 22) {
    const paths = {
      screen: 'M3 4H21V17H3ZM12 17V21M8 21H16',
      file: 'M5 2H14L19 7V22H5ZM14 2V7H19M9 12H15M9 16H13',
      youtube: 'M3 8Q3 5 6 5H18Q21 5 21 8V16Q21 19 18 19H6Q3 19 3 16ZM10 9L15 12L10 15Z',
      browser: 'M3 12A9 9 0 1 0 21 12A9 9 0 1 0 3 12M3 12H21M12 3Q4 12 12 21Q20 12 12 3',
      agent_note: 'M3 4H21V17H10L5 21V17H3ZM8 9H16M8 13H13',
    };
    const shape = Object.hasOwn(paths, source) ? paths[source] : paths.screen;
    return '<svg aria-hidden="true" width="' + size + '" height="' + size +
      '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"><path d="' + shape + '"/></svg>';
  }

  function sourceBadge(source) {
    if (!source || source === 'screen') return '';
    const label = I18n.source(source);
    return `<span class="result-source-badge">${_esc(label)}</span>`;
  }

  function renderCard(capture, query, index) {
    const { tags, text, label, site } = captureEvidence(capture);
    const hasImage  = capture.has_image || capture.image_path || capture.thumbnail_path || capture.picture_id;
    const excerpt   = capture.passage ? '' : excerptAround(text, query);

    // Both screen captures and authorized browser artwork use the local preview endpoint.
    const thumbnailHtml = hasImage
      ? `<img src="${API.getCaptureThumbnailUrl(Number(capture.picture_id) || capture.id)}"
              loading="lazy" data-loaded="false" alt=""
              data-missing="next" />
         <div class="result-thumbnail-placeholder" style="display:none">${sourceIcon(capture.source)}</div>`
      : `<div class="result-thumbnail-placeholder" style="font-size:22px">${sourceIcon(capture.source)}</div>`;

    return `
      <div class="result-card" role="option" aria-selected="false" id="result-${Number(capture.id)}" data-id="${capture.id}" data-index="${index}">
        <div class="result-thumbnail">${thumbnailHtml}</div>
        <div class="result-content">
          <div class="result-title">${highlight(titled(capture) || capture.app_name || t('Unknown app'), query)}</div>
          ${capture.reason ? `<div class="result-reason">${_esc(capture.reason)}</div>` : ''}
          <div class="result-excerpt">${highlight(excerpt, query)}</div>
          <div class="result-footer">
            <span class="result-app-icon">${sourceIcon(capture.source, 14)}</span>
            <span class="result-app">${_esc(site || I18n.app(capture.app_name))}</span>
            ${label ? `<span class="result-observation">${_esc(label)}</span>` : sourceBadge(capture.source)}
            ${label ? '' : tags.slice(0, 2).filter(tag => tag.toLowerCase() !== String(capture.app_name).toLowerCase()).map(tag => `<span class="badge badge-accent">${_esc(t(tag))}</span>`).join('')}
            <span class="result-time" title="${_esc(I18n.dateTime(capture.timestamp, { dateStyle: 'full', timeStyle: 'medium' }))}">${I18n.ago(capture.timestamp)}</span>
          </div>
        </div>
      </div>
    `;
  }

  function _esc(s) {
    return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  }

  // ── Context understood ────────────────────────────────────
  /** Shows how a sentence was read; each part can be removed when it is wrong. */
  function renderContext(query, data, ignore) {
    const box = document.getElementById('recall-context');
    if (!box) return;
    box.hidden = !data?.associative;
    box.replaceChildren();
    if (box.hidden) return;
    const make = (tag, className, text) => {
      const node = document.createElement(tag);
      node.className = className;
      node.textContent = text;
      return node;
    };
    const row = make('div', 'recall-row', '');
    row.append(make('span', '', t('Understood:')));
    data.understood.forEach(part => {
      const chip = make('span', 'recall-chip', part.label);
      const remove = make('button', '', '×');
      remove.type = 'button';
      remove.setAttribute('aria-label', t('Ignore: {label}', { label: part.label }));
      remove.addEventListener('click', () => runSearch(query, { ignore: [...ignore, part.type] }));
      chip.append(remove);
      row.append(chip);
    });
    const words = make('button', 'recall-words', t('Search the words instead'));
    words.type = 'button';
    words.addEventListener('click', () => runSearch(query, { wordsOnly: true }));
    row.append(words);
    box.append(row);
    const message = [data.message, data.fallback && data.results.length ? t('Results by words:') : '']
      .filter(Boolean).join(' ');
    if (message) box.append(make('p', 'recall-message', message));
  }

  // ── Why it is empty ───────────────────────────────────────
  /** The recorded cause of a search that found little, in one sentence. Never what was refused. */
  function cause(found, weak) {
    const when = ts => I18n.dateTime(ts, { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
    const day = ts => I18n.date(ts, { dateStyle: 'long' });
    const values = { from: found.from && when(found.from), to: found.to && when(found.to) };
    const kept = text => [text, found.days ? tn(found.days, 'Captures are deleted after {n} day.', 'Captures are deleted after {n} days.') : ''].filter(Boolean).join(' ');
    const sentences = {
      empty: () => (found.paused ? t('Nothing is kept yet: capture is off.') : t('Nothing is kept yet.')),
      before: () => kept(t('Nothing is kept from before {when}.', { when: day(found.since) })),
      paused: () => (found.going_on ? t('Capture has been paused since {from}.', values) : t('Capture was paused from {from} to {to}.', values)),
      battery: () => t('Capture stopped to save the battery from {from} to {to}.', values),
      closed: () => t('Reseen was closed, or the computer asleep, from {from} to {to}.', values),
      nothing_then: () => t('Nothing is kept from this period.'),
      files_off: () => t('Your documents are not followed. Settings, Browser and folders can change that.'),
      off: () => t('Capture is off. The last capture is from {when}.', { when: when(found.last) }),
      meaning_missing: () => t('Only exact words are searched: the part that understands meaning is missing. Reinstall Reseen to bring it back.'),
      meaning_damaged: () => t('Only exact words are searched: the part that understands meaning is damaged. Reinstall Reseen to repair it.'),
      meaning_loading: () => t('Only exact words are searched for now: Reseen is still starting.'),
      indexing: () => t('Some captures can only be found by their exact words for now.'),
      since: () => (weak ? '' : kept(t('What you saw is kept since {when}.', { when: day(found.since) }))),
    };
    return sentences[found.reason]?.() || '';
  }

  async function explain(run, weak, question) {
    const found = await API.request('POST', '/api/coverage/search', { ...question, files: currentFilter === 'document' });
    const text = found && run === runId ? cause(found, weak) : '';
    if (!text || !weak && !document.getElementById('visual-strip').hidden) return;   // an image was found meanwhile
    if (weak) $meta().textContent += ` ${text}`;
    else document.getElementById('why-empty').textContent = text;
    say(`${weak ? $meta().textContent : `${t('Nothing found.')} ${text}`}`);
  }

  // ── Search execution ──────────────────────────────────────
  /** Screens that look like the description, apart from the list so that nothing moves in it. */
  /** The passages come from pages and files: they enter the list as text, never as HTML. */
  function fillPassages(results, words) {
    $grid().querySelectorAll('.result-card').forEach((card, index) => {
      const { passage, passage_words: found } = results[index] || {};
      if (!passage) return;
      const query = found?.length ? found.join(' ') : words;
      card.querySelector('.result-excerpt').replaceChildren(...nodesOf(cut(excerptAround(passage, query), query)));
    });
  }

  /** Takes a deleted capture out of what is shown, and forgets a search started from its picture. */
  function forget(id) {
    gone.add(id);
    if (picture?.capture_id === id) { clear(); return; }
    document.getElementById(`visual-${id}`)?.remove();
    if (!document.querySelector('#visual-strip .visual-card')) document.getElementById('visual-strip').hidden = true;
    const index = currentResults.findIndex(result => result.id === id);
    if (index < 0) return;
    currentResults.splice(index, 1);
    document.getElementById(`result-${id}`)?.remove();
    selectedIndex = Math.min(selectedIndex, currentResults.length - 1);
    if (!currentResults.length && document.getElementById('visual-strip').hidden) { showState('empty-results'); return; }
    $meta().textContent = tn(currentResults.length, '{n} result', '{n} results');
    say($meta().textContent);
    updateSelection();
  }

  /** What an image search found, without promising more than what is kept. */
  function imageSummary(data, hits, filtered) {
    if (!data) return t('Image search failed.');
    if (data.message) return data.message;
    const history = earliest && 'covers_from' in data;
    const since = history && Number.isFinite(data.covers_from)
      ? t('Pictures are kept since {when}.', { when: I18n.dateTime(data.covers_from, { dateStyle: 'medium' }) }) : '';
    let text;
    if (!hits.length) {
      text = filtered ? t('No match with these filters. Remove a filter to search more widely.')
        : history ? t('No earlier sighting is kept.')
        : before !== null || after !== null ? t('No match with these filters. Remove a filter to search more widely.')
        : t('No similar image found.');
    } else if (data.weak) text = t('No close match found. These are only suggestions.');
    else if (history) text = t('Oldest kept first. It may have appeared before.');
    else text = hits.some(hit => hit.area) ? t('Similar areas highlighted in details')
      : t('Suggestions only. No close area located in the first results.');
    return [text, since].filter(Boolean).join(' ');
  }

  async function showLookalikes(query, options, run) {
    const strip = document.getElementById('visual-strip');
    strip.hidden = true;
    // A single object or colour can be enough to find a picture.
    if (query.trim().length < 2) return;
    const found = ((await API.visual(query, options))?.results || []).filter(capture => !gone.has(capture.id));
    if (run !== runId || !found.length) return;
    const title = document.createElement('h2');
    title.textContent = t('Similar images');
    const row = document.createElement('div');
    row.className = 'visual-row';
    for (const capture of found) {
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'visual-card';
      card.id = `visual-${capture.id}`;
      const image = document.createElement('img');
      image.alt = '';
      image.src = API.getCaptureThumbnailUrl(capture.id);
      const name = document.createElement('span');
      name.textContent = capture.window_title || capture.app_name || t('Capture');
      const time = document.createElement('span');
      time.className = 'visual-time';
      time.textContent = I18n.ago(capture.timestamp);
      card.append(image, name);
      const { label } = captureEvidence(capture);
      if (label) {
        const status = document.createElement('span');
        status.className = 'visual-observation';
        status.textContent = label;
        card.append(status);
      }
      card.append(time);
      card.addEventListener('click', () => { saveToHistory(); Detail.show(capture.id, undefined, [], { words: wordsOf(shownWords) }); });
      row.append(card);
    }
    strip.replaceChildren(title, row);
    // "No recorded moment" would contradict the image shown below it.
    document.getElementById('recall-context')?.querySelector('.recall-message')?.remove();
    strip.hidden = false;
    // Words may have found nothing while an image did.
    if (!currentResults.length) {
      $meta().textContent = t('No result by words');
      $grid().innerHTML = '';
      showState('results');
    }
  }

  function forgetImage() {
    readingImage = false;
    picture = null;
    before = after = null;
    earliest = blocked = false;
    startedAt = null;
    excludedSites.clear();
    renderRefinements();
    const preview = document.getElementById('region-example');
    preview.hidden = true;
    preview.width = 64;
    document.getElementById('image-example').hidden = false;
    document.getElementById('image-query').hidden = true;
    document.getElementById('image-example').removeAttribute('src');
    document.getElementById('words-only').disabled = false;
  }

  function fromRegion(id, image, box, timestamp) {
    clear();
    const [x, y, right, bottom] = box;
    const w = right - x, h = bottom - y;
    const preview = document.getElementById('region-example');
    const scale = Math.min(64 / w, 42 / h);
    // Display only. The local service rechecks the source for every request.
    preview.getContext('2d').drawImage(image, x, y, w, h,
      (64 - w * scale) / 2, (42 - h * scale) / 2, w * scale, h * scale);
    preview.hidden = false;
    document.getElementById('image-example').hidden = true;
    document.getElementById('image-query').hidden = false;
    document.getElementById('words-only').disabled = true;
    picture = { capture_id: id, box };
    startedAt = timestamp;
    runSearch('');
  }

  async function fromImage(file) {
    if (!file) return;
    const words = $input().value;
    clear();
    $input().value = words;
    const run = runId;
    readingImage = true;
    showState('loading');
    try {
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 16 * 1024 * 1024) throw Error();
      const bitmap = await createImageBitmap(file);
      try {
        if (run !== runId) return;
        const ratio = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(bitmap.width * ratio);
        canvas.height = Math.round(bitmap.height * ratio);
        if (Math.min(canvas.width, canvas.height) < 8) throw Error();
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = 'white';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const data = canvas.toDataURL('image/jpeg', 0.88);
        picture = data.split(',')[1];
        document.getElementById('image-example').src = data;
        document.getElementById('image-query').hidden = false;
        document.getElementById('words-only').disabled = true;
      } finally { bitmap.close(); }
    } catch (_) {
      if (run !== runId) return;
      $grid().innerHTML = '';
      $meta().textContent = t('Choose a PNG, JPEG or WebP up to 16 MB.');
      showState('results');
      return;
    }
    finally { if (run === runId) readingImage = false; }
    await runSearch($input().value.trim());
  }

  async function runSearch(query, { ignore = [], wordsOnly = false } = {}) {
    if (readingImage) return;
    const run = ++runId;
    clearTimeout(debounceTimer);
    debounceTimer = null;
    searched = query;
    // Enter must never open a result of the previous search.
    currentResults = [];
    selectedIndex = -1;
    updateSelection();
    document.getElementById('visual-strip').hidden = true;
    renderContext(query, null, ignore);
    renderHistoryChips();
    if (!query.trim() && !picture) {
      showState('empty');
      return;
    }

    showState('loading');

    const now = Math.floor(Date.now() / 1000);
    const options = {
      limit: 30,
      startTs: currentTimeRange > 0 ? now - currentTimeRange : null,
      endTs: now,
    };

    if (picture) {
      renderRefinements();
      const start = after === null ? options.startTs : Math.max(options.startTs ?? 0, after + 1);
      const end = before === null ? now : Math.min(now, before - 1);
      const data = await API.similar(picture, start, end, query, currentFilter, [...excludedSites], earliest ? 'earliest' : '');
      if (run !== runId) return;
      const hits = (data?.results || []).filter(r => !gone.has(r.id) && (currentFilter === 'all' || captureEvidence(r).tags.includes(currentFilter)));
      const filtered = Boolean(query || excludedSites.size || after !== null || currentFilter !== 'all' || currentTimeRange);
      const oldest = earliest && data && 'covers_from' in data && !data.weak;
      if (oldest) hits.sort((a, b) => a.timestamp - b.timestamp);
      // The capture the fragment comes from is not in the results, though it may be the older one.
      const first = oldest && !filtered && !(startedAt !== null && startedAt <= hits[0]?.timestamp) ? hits[0] : null;
      shownWords = query;
      currentResults = hits;
      selectedIndex = hits.length ? 0 : -1;
      $meta().textContent = imageSummary(data, hits, filtered);
      $grid().innerHTML = hits.map((r, i) => {
        const approximate = r.approximate || [];
        const exact = (r.matched || []).filter(word => !approximate.includes(word));
        const reasons = r === first ? [t('Earliest kept')] : [];
        if (r.area) reasons.push(t('Similar area'));
        if (exact.length) reasons.push(t('Found {words}', { words: exact.join(', ') }));
        if (approximate.length) reasons.push(t('Close spelling for {words}', { words: approximate.join(', ') }));
        const reason = reasons.join(' · ') || (query ? t('Visual similarity only') : '');
        return renderCard({ ...r, reason }, query, i);
      }).join('');
      showState('results');
      // The service answers with a message when the optional model is off or missing.
      blocked = Boolean(data?.message) && !hits.length;
      document.getElementById('image-setup').hidden = !blocked;
      updateSelection();
      fillPassages(hits, query);
      _bindCardClicks();
      return;
    }
    const words = wordsOnly || document.getElementById('words-only')?.checked;
    const mode = words ? 'text' : 'hybrid';
    const contextual = words ? null : await API.recall(query, { ...options, ignore });
    if (run !== runId) return;
    let data = contextual || await API.search(query, mode, options);
    if (run !== runId) return;
    // Words alone need no model: better their results than none.
    if (!data && !words) data = await API.search(query, 'text', options);
    if (run !== runId) return;
    renderContext(query, contextual, ignore);

    if (!words) showLookalikes(query, options, run);

    if (!data) {
      showState('failed');
      return;
    }

    let results = (data.results || []).filter(r => !gone.has(r.id));

    // Apply tag filter
    if (currentFilter !== 'all') {
      results = results.filter(r => captureEvidence(r).tags.includes(currentFilter));
    }

    currentResults = results;
    selectedIndex = results.length > 0 ? 0 : -1;

    const question = { query, start_ts: options.startTs, words_only: Boolean(words), ignore };
    if (results.length === 0) {
      document.getElementById('why-empty').textContent = '';
      showState('empty-results');
      if (!data.results.length) explain(run, false, question);   // a filter that hides everything is its own cause
      return;
    }

    const byContext = contextual?.associative && !contextual.fallback;
    $meta().textContent = data.weak ? t('No close match found. These are only suggestions.') : `${byContext ? tn(results.length, '{n} result by context', '{n} results by context')
      : tn(results.length, '{n} result', '{n} results')}${data.close_words?.length ? ` · ${t('similar words included')}` : ''}`;
    const marked = [contextual?.associative ? contextual.words.join(' ') : query, ...(data.close_words || [])].join(' ');
    shownWords = marked;
    $grid().innerHTML = results.map((r, i) => renderCard(r, marked, i)).join('');
    fillPassages(results, marked);
    $grid().classList.add('stagger');
    showState('results');
    if (data.weak) explain(run, true, question);
    Onboarding.mark('searched');
    updateSelection();
    _bindCardClicks();
  }

  function _bindCardClicks() {
    $grid().querySelectorAll('.result-card').forEach(el => {
      el.addEventListener('click', () => {
        const hit = currentResults.find(r => r.id === Number(el.dataset.id));
        if (!hit) return;
        selectedIndex = currentResults.indexOf(hit);
        updateSelection();
        saveToHistory();
        showHit(hit);
      });
    });
  }

  // ── Keyboard navigation ───────────────────────────────────
  function updateSelection() {
    $grid().querySelectorAll('.result-card').forEach((el, i) => {
      el.classList.toggle('selected', i === selectedIndex);
      el.setAttribute('aria-selected', String(i === selectedIndex));
      if (i === selectedIndex) {
        el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    });
    // The keyboard stays in the field; this names the result it would open.
    const chosen = currentResults[selectedIndex];
    $input().setAttribute('aria-expanded', String(currentResults.length > 0));
    if (chosen) $input().setAttribute('aria-activedescendant', `result-${chosen.id}`);
    else $input().removeAttribute('aria-activedescendant');
  }

  function navigate(dir) {
    if (currentResults.length === 0) return;
    selectedIndex = Math.max(0, Math.min(currentResults.length - 1, selectedIndex + dir));
    updateSelection();
  }

  /** Enter: searches what is typed when it has not been yet, else opens the selected result. */
  function confirm() {
    const waiting = debounceTimer !== null;
    if (waiting) runSearch($input().value.trim());
    saveToHistory();
    if (!waiting) openSelected();
  }

  function openSelected() {
    if (selectedIndex >= 0 && currentResults[selectedIndex]) {
      showHit(currentResults[selectedIndex]);
    }
  }

  // ── Init ─────────────────────────────────────────────────
  function init() {
    const input = $input();
    if (!input) return;
    const file = document.getElementById('image-file');
    document.getElementById('btn-image').addEventListener('click', () => file.click());
    document.getElementById('image-setup').addEventListener('click', () => window.omni.openSettings('image-search'));
    file.addEventListener('change', () => {
      const chosen = file.files?.[0];
      file.value = '';
      fromImage(chosen);
    });
    document.getElementById('remove-image').addEventListener('click', () => {
      forgetImage();
      runSearch(input.value.trim());
      input.focus();
    });
    input.addEventListener('paste', event => {
      const image = Array.from(event.clipboardData?.files || []).find(f => f.type.startsWith('image/'));
      if (image) { event.preventDefault(); fromImage(image); }
    });
    // Looking at the source hides this window: the search must be there on return. The picture of
    // a search left for good does not stay in memory.
    let leaving = null;
    document.addEventListener('visibilitychange', () => {
      clearTimeout(leaving);
      if (document.hidden) leaving = setTimeout(() => { if (picture) clear(); }, KEEP_PICTURE_MS);
      else if (picture && blocked) runSearch(input.value.trim());   // the model may be there now
    });
    document.getElementById('search-restart')?.addEventListener('click', () => window.omni.restartApp());
    input.addEventListener('input', () => {
      if (readingImage) return;
      runId++;
      currentResults = [];
      selectedIndex = -1;
      clearTimeout(debounceTimer);
      const q = input.value.trim();
      if (!q) {
        runSearch('');
        return;
      }
      debounceTimer = setTimeout(() => runSearch(q), picture ? 500 : 220);
    });

    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); navigate(1); }
      if (e.key === 'ArrowUp')   { e.preventDefault(); navigate(-1); }
      if (e.key === 'Enter')     { e.preventDefault(); confirm(); }
    });

    const words = document.getElementById('words-only');
    words?.addEventListener('change', () => {
      if (input.value.trim()) runSearch(input.value.trim());
    });

    // Filter chips
    document.querySelectorAll('#filter-chips .chip').forEach(chip => {
      chip.addEventListener('click', () => {
        document.querySelectorAll('#filter-chips .chip').forEach(c => {
          c.classList.toggle('active', c === chip);
          c.setAttribute('aria-pressed', String(c === chip));
        });
        currentFilter = chip.dataset.filter;
        if (picture || input.value.trim()) runSearch(input.value.trim());
      });
    });

    // Time filter
    document.getElementById('time-filter')?.addEventListener('change', (e) => {
      currentTimeRange = parseInt(e.target.value);
      if (picture || input.value.trim()) runSearch(input.value.trim());
    });

    // Folded filters that still apply must show on their button.
    const filters = document.getElementById('btn-filters');
    const row = document.getElementById('filters-row');
    const markFilters = () => filters?.classList.toggle('on',
      words?.checked || currentFilter !== 'all' || currentTimeRange > 0);
    filters?.addEventListener('click', () => {
      row.hidden = !row.hidden;
      filters.setAttribute('aria-expanded', String(!row.hidden));
    });
    row?.addEventListener('click', markFilters);
    row?.addEventListener('change', markFilters);

    showState('empty');
    loadHistory();
    renderHistoryChips();

    document.getElementById('btn-clear-history')?.addEventListener('click', clearHistory);
  }

  function focus() {
    const input = $input();
    if (input) {
      input.focus();
      input.select();
    }
    renderHistoryChips();
  }

  function clear() {
    forgetImage();
    searched = '';
    document.getElementById('visual-strip').hidden = true;
    $grid().innerHTML = '';
    const input = $input();
    if (input) input.value = '';
    clearTimeout(debounceTimer);
    debounceTimer = null;
    runId += 1;
    renderHistoryChips();
    renderContext('', null, []);
    currentResults = [];
    selectedIndex = -1;
    updateSelection();
    showState('empty');
  }

  return { init, focus, clear, selection, runSearch, fromRegion, forget, markedText, excerptAround };
})();
