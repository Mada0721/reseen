/** Reseen — Direct links for recommendations and posts that actually came into view.
 * No navigation, request about an item that was not displayed, or snapshot of the feed.
 */
(() => {
  const { t } = OmniText;
  const SELECTORS = {
    recommendation: [
      'a#video-title', 'a#video-title-link', 'a.yt-lockup-metadata-view-model__title',
      'a.yt-lockup-metadata-view-model__title-link', // The picture of a Short is a link too: its words are a badge such as "New", not the title.
      'a.shortsLockupViewModelHostEndpoint:not([aria-hidden="true"])',
      'yt-lockup-view-model h3 a[href]', 'ytd-rich-item-renderer h3 a[href]',
      'ytd-compact-video-renderer #video-title',
    ].join(', '),
    post: 'article[data-testid="tweet"]',
  };
  const IMAGE_HOSTS = { recommendation: /^i\d*\.ytimg\.com$/, post: /^pbs\.twimg\.com$/ };
  const MAX_PICTURE = 8e6;   // Bytes of one picture on screen; a longer one is left out.
  // YouTube and X have rules of their own, more precise. Everywhere else the structure of the page decides.
  const kind = OmniPolicy.feed(location.hostname);
  const tidy = value => String(value || '').replace(/\s+/g, ' ').trim();
  // Long fractional CSS coordinates can resemble secrets in serialized metadata.
  // Keep the original precision for hit testing, stability checks and drawing.
  const savedBounds = bounds => Object.fromEntries(Object.entries(bounds)
    .map(([key, value]) => [key, Math.round(value * 100) / 100]));

  const VIDEO_CARD = 'ytd-rich-item-renderer, ytd-compact-video-renderer, ytd-video-renderer, yt-lockup-view-model, ytm-shorts-lockup-view-model, yt-shorts-lockup-view-model';

  // The part of the page that shows the picture. X draws a photo as a background and
  // keeps the image element itself transparent.
  function surface(img) {
    if (!kind || getComputedStyle(img).opacity === '1') return img;
    if (kind !== 'post') return null;
    return Array.from(img.closest('[data-testid="tweetPhoto"]')?.querySelectorAll('div') || [])
      .find(node => getComputedStyle(node).backgroundImage === `url("${img.currentSrc}")`) || null;
  }

  // Under the mouse, YouTube plays its preview over the picture of the card, which stays in place below.
  // The picture may still be kept when it was first seen whole with nothing over it.
  const uncovered = new WeakMap();

  // Only an already loaded picture, entirely in view and belonging to this exact link.
  // before: the look of the last sample. A picture still moving is not searched for what covers it.
  function artwork(node, url, before) {
    if (!kind) {
      const img = url && OmniExtract.items.picture(node, url);
      return img ? displayed(img, hit => node.contains(hit), before) : null;
    }
    const post = kind === 'post', cards = post ? SELECTORS.post : VIDEO_CARD;
    const card = post ? node : node.closest(cards);
    if (!card) return null;
    const images = card.querySelectorAll(post ? '[data-testid="tweetPhoto"] img' : 'a[href] img');
    const candidates = [];
    for (const img of images) {
      const link = img.closest('a[href]');
      if (!link || img.closest(cards) !== card) continue;
      if (post) {
        const address = new URL(link.href);
        if (address.origin + address.pathname !== url + '/photo/1') continue;
      } else {
        if (OmniPolicy.itemUrl(location.href, link.href) !== url) continue;
        const id = /\/(?:vi|vi_webp)\/([\w-]{11})\//.exec(img.currentSrc || '')?.[1];
        if (!id || id !== OmniPolicy.youTubeId(url)) continue;
      }
      candidates.push(img);
    }
    if (candidates.length !== 1 || (post && images.length !== 1)) return null;
    const art = displayed(candidates[0], hit => hit?.closest?.(cards) === card, undefined,
      !post && uncovered.get(candidates[0]) === candidates[0].currentSrc ? 'ytd-video-preview' : '');
    if (art) uncovered.set(art.img, art.src);
    return art;
  }

  /** The place and look of a picture entirely on screen, or null. over: what may play on top of it. */
  function displayed(img, inCard, before, over = '') {
    if (!img.isConnected || !img.complete || !img.currentSrc || img.naturalWidth < 64 || img.naturalHeight < 36) return null;
    const shown = surface(img);
    if (!shown) return null;
    const { top, left, right, bottom, width, height } = shown.getBoundingClientRect();
    if (left < 0 || top < 0 || right > innerWidth || bottom > innerHeight || width < 64 || height < 36) return null;
    const css = getComputedStyle(shown);
    if (css.visibility !== 'visible' || css.opacity !== '1' || css.transform !== 'none') return null;
    if (shown.checkVisibility && !shown.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return null;
    const bounds = { top, left, right, bottom, viewportWidth: innerWidth, viewportHeight: innerHeight,
      scale: globalThis.devicePixelRatio || 1 };
    const fit = shown === img ? css.objectFit : css.backgroundSize;
    const position = shown === img ? css.objectPosition : css.backgroundPosition;
    const art = { img, src: img.currentSrc, bounds, fit, position,
      stamp: OmniPolicy.fingerprint(JSON.stringify([img.currentSrc, bounds, fit, position])) };
    if (before !== undefined && before !== art.stamp) return art;
    // A card may put its own small badge, such as the duration, on an edge of the picture.
    // Anything from outside the card, or over the middle, means the picture was covered.
    let clear = 0;
    for (const x of [0.1, 0.5, 0.9]) for (const y of [0.1, 0.5, 0.9]) {
      const hit = document.elementFromPoint(left + x * width, top + y * height);
      // Many cards lay their link, with nothing in it, over the picture.
      if (hit === shown || (over && hit?.closest?.(over)) || (!kind && hit?.tagName === 'A' && (hit.contains(shown) || !hit.matches(':has(img, svg, video)')) && inCard(hit))) clear++;
      else if ((x === 0.5 && y === 0.5) || !inCard(hit)) return null;
    }
    // "New" in one corner and the row of the duration leave five points out of nine.
    return clear < 5 ? null : art;
  }

  /** A server anyone can reach, or on YouTube and X the one of their pictures. Never this computer nor its network. */
  const imageServer = ({ protocol, port, hostname, username }) => protocol === 'https:' && !port && !username &&
    (kind ? IMAGE_HOSTS[kind].test(hostname) : OmniPolicy.publicHost(hostname));

  /** What the server sent, never more than the limit, or null. */
  async function limited(response) {
    if (Number(response.headers?.get('content-length')) > MAX_PICTURE) return null;
    const reader = response.body.getReader(), parts = [];
    for (let size = 0; ;) {
      const { done, value } = await reader.read();
      if (done) return new Blob(parts);
      size += value.byteLength;
      if (size > MAX_PICTURE) { await reader.cancel(); return null; }
      parts.push(value);
    }
  }

  // The page may show an image from another server but no script may read its pixels.
  // Many servers let any page read a public picture that is asked for with its origin, so the
  // address just displayed is read again: from the browser's own copy when it can be reused,
  // without cookies, and never for a picture that was not on screen.
  async function pixels({ img, src }) {
    const address = new URL(src);
    if (img.naturalWidth * img.naturalHeight > 5e7) return null;
    // A picture of the page's own server is already readable where it is: nothing is asked again.
    if (!kind && (address.protocol === 'data:' || address.origin === location.origin)) return createImageBitmap(img);
    if (!imageServer(address)) return null;
    const response = await fetch(src, { mode: 'cors', cache: 'force-cache', credentials: 'omit',
      referrerPolicy: 'no-referrer', redirect: 'error', signal: AbortSignal.timeout(1000) });
    if (!response.ok) return null;
    const data = kind ? await response.blob() : await limited(response);
    if (!data) return null;
    const bitmap = await createImageBitmap(data);
    // Another shape at the same address is another picture.
    if (Math.abs(bitmap.width / bitmap.height - img.naturalWidth / img.naturalHeight) < 0.02) return bitmap;
    bitmap.close();
    return null;
  }

  /** Adds a small copy of the visible part of the picture, and tells whether it could. */
  async function encode(art, item) {
    const { bounds, fit, position } = art;
    const width = bounds.right - bounds.left, height = bounds.bottom - bounds.top;
    if (!['fill', 'contain', 'cover'].includes(fit) || (fit === 'cover' && position !== '50% 50%')) return false;
    const bitmap = await pixels(art);
    if (!bitmap) return false;
    try {
      let w = bitmap.width, h = bitmap.height;
      if (fit === 'cover') {
        const factor = Math.max(width / w, height / h);
        w = width / factor;
        h = height / factor;
      }
      const scale = Math.min(1, 384 / Math.max(w, h));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
      if (Math.min(canvas.width, canvas.height) < 24) return false;
      canvas.getContext('2d').drawImage(bitmap, (bitmap.width - w) / 2, (bitmap.height - h) / 2,
        w, h, 0, 0, canvas.width, canvas.height);
      const data = canvas.toDataURL('image/jpeg', 0.82);
      if (!data.startsWith('data:image/jpeg;base64,') || data.length > 200000) return false;
      item.feed_picture = { item_key: OmniPolicy.itemKey(item.url), bounds: savedBounds(bounds), jpeg: data.split(',')[1] };
      return true;
    } finally { bitmap.close(); }
  }

  // The page on which a card appeared: the video being watched, a search or a profile.
  // YouTube and X change the address before the title, so a title still left over from the
  // previous page is not used.
  let place = '', title = '', leftover = null;
  function seenOn() {
    const url = OmniPolicy.cleanUrl(location.href);
    const now = tidy(document.title).replace(/^\(\d+\+?\) /, '').replace(/ - YouTube$/, '').slice(0, 300);
    if (url !== place) {
      leftover = place ? title : null;
      place = url;
    }
    if (now !== leftover) leftover = null;
    title = now;
    const video = OmniPolicy.youTubeId(url);
    return { url, ...(now && leftover === null && { title: now }), ...(video && { video_id: video }) };
  }

  // The block a visible link belongs to, for the pages without rules of their own.
  const blocks = new WeakMap();

  /** Nodes to read for what is observed: the item itself, or on any site the block around a link. */
  function* seen(observed) {
    if (kind) { yield* observed; return; }
    const once = new Set();
    for (const link of observed) {
      if (!link.isConnected) { observed.delete?.(link); continue; }
      const item = OmniExtract.items.of(link);
      if (!item || once.has(item.node)) continue;
      once.add(item.node);
      blocks.set(item.node, item);
      yield item.node;
    }
  }

  /** At least half of it on screen, with its middle not covered by something else. */
  function inView(node, block) {
    const rect = node.getBoundingClientRect();
    const left = Math.max(0, rect.left), right = Math.min(innerWidth, rect.right);
    const top = Math.max(0, rect.top), bottom = Math.min(innerHeight, rect.bottom);
    if (rect.width < 10 || rect.height < 8 || right - left < rect.width / 2 ||
        bottom - top < Math.min(rect.height, innerHeight) / 2) return null;
    if (block) {
      const hit = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
      if (!hit || !block.contains(hit)) return null;
    }
    return { left, top, right, bottom };
  }

  function readAny(node) {
    const block = blocks.get(node);
    if (!block || !node.isConnected) return null;
    const { title } = block, { items } = OmniExtract;
    // The date of a post leads to it; its words are the post itself.
    const label = title && !block.dated ? title : node;
    const place = inView(label, node);
    if (!place || (label !== node && !inView(node)) ||
        (label.checkVisibility && !label.checkVisibility({ opacityProperty: true, visibilityProperty: true }))) return null;
    let url = block.url;
    const text = items.words(node, url);
    const name = title && !block.dated ? tidy(label.innerText) : '';
    // A bare list of short names is a menu, wherever the page puts it.
    const named = items.wordy(name) || (name.length >= 15 && text.length >= name.length + 10) || (name.length >= 3 && items.picture(node, url));
    if (!url || block.dated || !named) {
      // Words without a name to put on the link: they stay, with the address of the page.
      if (items.prose(node).length < (block.dated ? 25 : 60) || !items.wordy(text)) return null;
      if (!block.dated) url = null;
    }
    const site = location.hostname.replace(/^www\./, '');
    return {
      content: t('Shown on {site}', { site }) + '\n' + text, title: (name || text).slice(0, 140),
      source_type: 'browser', app_name: 'Browser', url: url || OmniPolicy.cleanUrl(location.href),
      tags: ['web', 'item'], metadata: { exposure: 'post', domain: location.hostname, text_bounds_css: savedBounds({ ...place,
        viewportWidth: innerWidth, viewportHeight: innerHeight }), ...(!url && { link: 'page' }), seen_on: seenOn() },
    };
  }

  const printOf = item => OmniPolicy.itemPrint(location.href, item.content);
  // Several blocks without a link of their own share the address of the page.
  const nameOf = item => (item.metadata.link === 'page' ? 'page:' + printOf(item) : item.url);

  function read(node, pictures) {
    if (!kind) return readAny(node);
    const textNode = kind === 'post' ? node.querySelector('[data-testid="tweetText"]') : node;
    const link = kind === 'post' ? node.querySelector('time')?.closest('a[href]') : node.closest('a[href]');
    if (!link || (kind === 'post' && !node.contains(link))) return null;
    if (kind === 'post' && ((textNode && textNode.closest(SELECTORS.post) !== node) ||
        link.closest(SELECTORS.post) !== node)) return null;
    const url = OmniPolicy.itemUrl(location.href, link.href);
    if (!url) return null;
    if (!textNode) {
      if (!pictures || kind !== 'post') return null;
      const label = t('X post with an image by @{author}', { author: new URL(url).pathname.split('/')[1] });
      return { content: label, title: label, source_type: 'browser', app_name: 'Browser', url,
        tags: ['web', kind], metadata: { exposure: kind, domain: location.hostname, image_only: true, seen_on: seenOn() } };
    }
    const rect = textNode.getBoundingClientRect();
    const left = Math.max(0, rect.left), right = Math.min(innerWidth, rect.right);
    const top = Math.max(0, rect.top), bottom = Math.min(innerHeight, rect.bottom);
    if (right - left < rect.width / 2 || bottom - top < Math.min(rect.height, innerHeight) / 2 ||
        rect.width < 10 || rect.height < 8) return null;
    const target = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
    if (!target || !textNode.contains(target)) return null;
    const text = tidy(textNode.innerText).slice(0, 4000);
    if (!text) return null;
    const label = kind === 'post' ? t('X post by @{author}', { author: new URL(url).pathname.split('/')[1] })
      : t('YouTube recommendation');
    // Visible text bounds in viewport CSS pixels. Never use these as desktop screenshot coordinates.
    const textBounds = savedBounds({ left, top, right, bottom, viewportWidth: innerWidth, viewportHeight: innerHeight });
    return {
      content: label + '\n' + text, title: label + ' · ' + text.slice(0, 140),
      source_type: 'browser', app_name: 'Browser', url,
      tags: ['web', kind], metadata: { exposure: kind, domain: location.hostname, text_bounds_css: textBounds, seen_on: seenOn() },
    };
  }

  async function canCheck(address) {
    const { blocklist } = await chrome.storage.local.get({ blocklist: [] });
    return (kind || OmniPolicy.itemPage(address)) && !chrome.extension.inIncognitoContext && location.href === address &&
      document.visibilityState === 'visible' &&
      OmniPolicy.evaluate(address, { captureMode: 'all', blocklist }).allowed &&
      !OmniExtract.hasSecretField() && (kind || !OmniExtract.isForm());
  }

  /** What is on the page now, for a check asked in the popup. */
  function present() {
    if (kind) return document.querySelectorAll(SELECTORS[kind]);
    OmniExtract.items.changed();
    return seen(new Set(Array.from(document.querySelectorAll('a[href]')).filter(link => {
      const { top, bottom, width } = link.getBoundingClientRect();
      return width && bottom > 0 && top < innerHeight;
    })));
  }

  // Only for the popup's explicit preview. Use visible media links, including
  // photos rendered as backgrounds. Never read or request a remote image here.
  async function regions(address) {
    if (!await canCheck(address) || (globalThis.visualViewport?.scale || 1) !== 1) return null;
    const rows = new Map(), post = kind === 'post';
    for (const node of present()) {
      const item = read(node, true);
      if (!item || rows.has(item.url)) continue;
      if (!kind) {
        const art = artwork(node, item.url);
        item.metadata.item_key = OmniPolicy.itemKey(item.url);
        if (item.metadata.link === 'page' || !art || !item.metadata.item_key) continue;
        rows.set(item.url, { item, bounds: savedBounds(art.bounds), stamp: art.stamp });
        if (rows.size === 12) break;
        continue;
      }
      const card = post ? node : node.closest(VIDEO_CARD);
      if (!card) continue;
      const links = Array.from(card.querySelectorAll(post ? 'a[href*="/photo/"]' : 'a[href]')).filter(a =>
        a.closest(post ? SELECTORS.post : VIDEO_CARD) === card && (post
          ? a.href.split(/[?#]/)[0].startsWith(item.url + '/photo/')
          : OmniPolicy.itemUrl(address, a.href) === item.url && a.querySelector('img')));
      if (links.length !== 1 || (post && links[0].href.split(/[?#]/)[0] !== item.url + '/photo/1')) continue;
      const link = links[0];
      const media = post ? link : link.querySelector('img');
      const src = media.currentSrc || '';
      if (!post && (/\/(?:vi|vi_webp)\/([\w-]{11})\//.exec(src)?.[1] !== OmniPolicy.youTubeId(item.url) ||
          !media.complete || !media.naturalWidth)) continue;
      const { left, top, right, bottom, width, height } = media.getBoundingClientRect();
      if (left < 0 || top < 0 || right > innerWidth || bottom > innerHeight || width < 64 || height < 36) continue;
      const points = [0.08, 0.5, 0.92];
      if (!points.every(x => points.every(y => {
        const hit = document.elementFromPoint(left + width * x, top + height * y);
        return hit === link || hit?.closest?.('a[href]') === link;
      }))) continue;
      const bounds = savedBounds({ left, top, right, bottom, viewportWidth: innerWidth,
        viewportHeight: innerHeight, scale: globalThis.devicePixelRatio || 1 });
      item.metadata.item_key = OmniPolicy.itemKey(item.url);
      const stamp = OmniPolicy.fingerprint(JSON.stringify([link.href, src, scrollX, scrollY, left, top, width, height]));
      rows.set(item.url, { item, bounds, stamp });
      if (rows.size === 12) break;
    }
    return [...rows.values()];
  }

  // One explicit activeTab check. The popup holds focus while the tab remains visible.
  // No observer, message, saved permission or capture survives this call.
  async function preview(address) {
    async function sample() {
      if (!await canCheck(address)) return null;
      const items = new Map();
      for (const node of present()) {
        const item = read(node, true);
        if (!item) continue;
        let art;
        try { art = artwork(node, item.url); } catch (_) { /* Unsupported layout. */ }
        items.set(node, { item, art });
      }
      return items;
    }
    const first = await sample();
    if (!first) return null;
    await new Promise(resolve => setTimeout(resolve, 250));
    const second = await sample();
    if (!second) return null;
    const links = new Set(), pictures = new Set(), blocked = new Set();
    for (const [node, { item, art }] of second) {
      const before = first.get(node);
      if (before?.item.url !== item.url || before.item.content !== item.content) continue;
      if (art && art.stamp === before.art?.stamp) {
        const read = await encode(art, item).catch(() => false);
        (read ? pictures : blocked).add(item.url);
      }
      if (item.metadata.link !== 'page' && (!item.metadata.image_only || item.feed_picture)) links.add(item.url);
    }
    return { links: links.size, pictures: pictures.size, blocked: blocked.size };
  }

  function start() {
    if (chrome.extension.inIncognitoContext || (!kind && !OmniPolicy.itemPage(location.origin + '/'))) return;
    let timer, observer, additions, revision = 0;
    let settings = OmniPolicy.DEFAULT_SETTINGS;
    const visible = new Set(), recent = new Map();
    // Pending holds a fingerprint and timing only. Read the visible item again on every retry.
    const pending = new Map(), frames = new WeakMap();
    const lookOf = (node, block) => [block.url, node.textContent.length, node.getElementsByTagName('img').length].join(' ');
    const saved = new WeakMap();   // Blocks already acknowledged on any site: not read again while they stay the same.
    let previous = new Map();

    const watching = () => document.visibilityState === 'visible' && document.hasFocus() &&
      OmniPolicy.evaluate(location.href, settings).allowed && !OmniExtract.hasSecretField() &&
      (kind || (OmniPolicy.itemPage(location.href) && !OmniExtract.isForm()));

    /** late: the text is saved already, only its picture was missing. */
    async function deliver(item, state, node, art, late) {
      state.busy = true;
      const name = nameOf(item);
      let tried = false;   // Asked for and unreadable: not worth another try.
      if (art) {
        const permission = revision, address = location.href;
        tried = !await encode(art, item).catch(() => false);   // The text then goes alone.
        if (permission !== revision || address !== location.href) return;
        // Still the same picture, in the same place, for the same item.
        let after;
        if (!kind) OmniExtract.items.changed();   // Its link too is read again.
        try { after = watching() && read(node, true)?.url === item.url && artwork(node, item.url); } catch (_) { /* Gone. */ }
        if (!after || after.stamp !== art.stamp) delete item.feed_picture;
      }
      if (late && !item.feed_picture) {
        if (pending.get(name) === state) pending.delete(name);
        late.picture = tried;
        return;
      }
      if (item.metadata.image_only && !item.feed_picture) {
        state.busy = false;
        if (tried) state.next = Infinity;
        return;
      }
      state.attempts++;
      item.timestamp = late ? late.timestamp : Math.floor(state.start / 1000);
      let reply;
      try {
        reply = await chrome.runtime.sendMessage({ type: 'GLIMPSE', document: item, until: state.start + OmniPolicy.DELIVERY_MS });
      } catch (_) { /* Lost channel or worker restart. */ }
      if (pending.get(name) !== state) return;
      if (reply?.ok || reply?.reason === 'already_saved') {
        pending.delete(name);
        recent.set(name, { print: state.print, timestamp: item.timestamp, picture: tried || Boolean(item.feed_picture) });
        if (recent.size > 300) recent.delete(recent.keys().next().value);
        return;
      }
      state.busy = false;
      // A privacy refusal must never turn into an automatic save after a pause.
      const away = !reply || ['unavailable', 'late'].includes(reply.reason);
      state.next = away && state.attempts < 3 ? Date.now() + state.attempts * 1000 : Infinity;
      // The app is closed or restarting. What is still on screen later is seen, and dated, again.
      state.again = away ? state.start + 10000 : Infinity;
    }

    let page = location.href;
    function tick() {
      if (page !== location.href) {
        previous.clear();
        pending.clear();
        page = location.href;
      }
      const current = new Map();
      if (watching()) {
        for (const node of seen(visible)) {
          if (!node.isConnected) { visible.delete(node); continue; }
          const block = !kind && blocks.get(node), kept = block && saved.get(node);
          if (kept && kept.look === lookOf(node, block) && recent.has(kept.name)) {
            current.set(kept.name, kept.print);
            continue;
          }
          const item = read(node, settings.feedPictures);
          if (!item) continue;
          const print = printOf(item), name = nameOf(item);
          if (!kind && current.has(name)) continue;   // The same item shown twice on this page.
          current.set(name, print);
          const known = recent.get(name);
          const late = known?.print === print ? known : null;
          if (late && (late.picture || !settings.feedPictures || (block && (!block.url || !OmniExtract.items.picture(node, block.url))))) {
            if (block) saved.set(node, { look: lookOf(node, block), name, print });
            continue;
          }
          let art;
          if (settings.feedPictures) {
            try { art = artwork(node, item.url, kind ? undefined : frames.get(node)?.stamp || ''); } catch (_) { /* Unsupported layout. */ }
          }
          const before = frames.get(node);
          if (art) frames.set(node, { stamp: art.stamp, url: item.url, print });
          else frames.delete(node);
          // Two consecutive samples filter out a fast swipe and partially recycled feed rows.
          if (previous.get(name) !== print) continue;
          const now = Date.now();
          const stable = art && before?.stamp === art.stamp && before.url === item.url && before.print === print;
          // Saved without a picture that was still loading or partly out of view.
          if (late && !stable) continue;
          let state = pending.get(name);
          if (!state || state.print !== print || (!state.busy && now >= state.again)) {
            // One try every ten seconds once the first three failed.
            state = { print, start: now, attempts: state?.print === print ? 2 : 0, next: now, again: now + 10000 };
            pending.set(name, state);
          }
          // Give newly loaded or repositioned artwork one more sample. Never hold text indefinitely.
          if (art && !stable && now - state.start < 250) continue;
          if (!state.busy && now >= state.next && now - state.start < 8000) {
            deliver(item, state, node, stable ? art : null, late);
          }
        }
      }
      for (const [url, state] of pending) {
        if (current.get(url) !== state.print) pending.delete(url);
      }
      // Another appearance after leaving the viewport can be meaningful. The worker
      // coalesces rapid returns across tabs and reloads.
      for (const url of recent.keys()) if (!current.has(url)) recent.delete(url);
      previous = current;
    }

    function configure(next) {
      settings = OmniPolicy.normalizeSettings(next);
      clearInterval(timer);
      observer?.disconnect();
      additions?.disconnect();
      visible.clear();
      previous.clear();
      pending.clear();
      recent.clear();
      if (!settings.glimpses || settings.captureMode === 'off' || (!kind && !settings.allItems)) return;
      observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (entry.isIntersecting) visible.add(entry.target);
          else visible.delete(entry.target);
        }
      });
      const selector = kind ? SELECTORS[kind] : 'a';
      function observe(node) {
        if (node.nodeType !== 1) return;
        if (node.matches(selector)) observer.observe(node);
        for (const child of node.querySelectorAll(selector)) observer.observe(child);
      }
      observe(document.documentElement);
      additions = new MutationObserver(records => {
        if (!kind) OmniExtract.items.changed();
        for (const record of records) for (const node of record.addedNodes) observe(node);
      });
      additions.observe(document.documentElement, { childList: true, subtree: true });
      timer = setInterval(tick, 250);
    }
    async function load() {
      const request = ++revision;
      configure(OmniPolicy.DEFAULT_SETTINGS);
      try {
        const next = await chrome.storage.local.get(OmniPolicy.DEFAULT_SETTINGS);
        if (revision === request) configure(next);
      } catch (_) { /* Remain off when settings are unavailable. */ }
    }
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === 'local' && (changes.apiToken || Object.keys(changes).some(key => key in OmniPolicy.DEFAULT_SETTINGS))) load();
    });
    load();
  }
  globalThis.OmniGlimpses = { start, preview, regions };
})();
