/**
 * Reseen — Page extraction
 * Builds the document saved by both the popup button and automatic capture.
 */
(function expose(root) {
  const { youTubeId, cleanUrl, formatTime } = root.OmniPolicy;
  const MAX_CHARS = 20000;

  const tidy = text => String(text || '').replace(/[ \t]+/g, ' ').replace(/\s*\n\s*\n\s*/g, '\n\n').trim();
  const textOf = selector => tidy(document.querySelector(selector)?.textContent);

  function hasSecretField() {
    return Boolean(document.querySelector('input[type="password"], input[autocomplete^="cc-"]'));
  }

  /** Playback position, or null when an advertisement or no video is playing. */
  function videoPosition() {
    if (document.querySelector('#movie_player.ad-showing')) return null;
    const video = document.querySelector('#movie_player video, video.html5-main-video, video');
    return video && Number.isFinite(video.currentTime) ? Math.floor(video.currentTime) : null;
  }

  function videoDuration() {
    const video = document.querySelector('#movie_player video, video.html5-main-video, video');
    return video && Number.isFinite(video.duration) ? Math.floor(video.duration) : null;
  }

  /** Lines such as "[1:04] text", available only when the transcript panel is open. */
  function transcript() {
    return [...document.querySelectorAll('ytd-transcript-segment-renderer')].map(segment => {
      const time = tidy(segment.querySelector('.segment-timestamp')?.textContent);
      const text = tidy(segment.querySelector('.segment-text')?.textContent);
      return text && (time ? `[${time}] ${text}` : text);
    }).filter(Boolean).join('\n');
  }

  function videoDocument(id) {
    const position = videoPosition();
    const title = textOf('ytd-watch-metadata h1') || document.title.replace(/ - YouTube$/, '');
    const channel = textOf('ytd-watch-metadata ytd-channel-name a');
    const description = textOf('ytd-watch-metadata #description-inline-expander');
    const spoken = transcript();
    return {
      content: [title, channel && `Channel: ${channel}`,
        position !== null ? `Player position ${formatTime(position)}` : '', description, spoken]
        .filter(Boolean).join('\n\n').slice(0, MAX_CHARS),
      source_type: 'youtube',
      title,
      url: cleanUrl(location.href, position),
      app_name: 'Browser',
      tags: ['video', 'youtube'],
      metadata: { domain: 'youtube.com', video_id: id, channel,
        video_position: position, video_duration: videoDuration(), is_transcript: Boolean(spoken) },
    };
  }

  function pageDocument() {
    // innerText of the live page keeps line breaks and leaves out hidden text.
    const main = document.querySelector('article, main, [role="main"]');
    let content = tidy(main?.innerText);
    if (content.length < 200) content = tidy(document.body?.innerText);
    return {
      content: content.slice(0, MAX_CHARS),
      source_type: 'browser',
      title: document.title,
      url: cleanUrl(location.href),
      app_name: 'Browser',
      tags: ['web'],
      metadata: { domain: location.hostname },
    };
  }

  // ── Items of any page ──────────────────────────────────────────────────────
  // An item is a repeated block with one main link of its own to another page and some words. Structure,
  // roles, sizes and addresses decide, never the name of a class: those change and belong to one site.
  const HEADING = 'h1, h2, h3, h4, h5, h6, [role="heading"]';
  const ALONE = 'article, [role="article"]';
  const LISTED = 'li, [role="listitem"], ' + ALONE;
  const FURNITURE = 'nav, dialog, [role="navigation"], [role="menu"], [role="menubar"], [role="toolbar"], [role="tablist"], ' +
    '[role="banner"], [role="contentinfo"], [role="search"], [role="dialog"], [role="listbox"], [aria-modal="true"], [contenteditable="true"]';
  const WHEN = /^(?:\d+\s?(?:s|sec|min|mn|m|h|hr|d|j|w|sem|mo|y|an)s?\.?|il y a\s\d+\s\S+|\d+\s\S+\sago|just now|\u00e0 l\u2019instant|hier|yesterday)$/i;
  const MAX_LINKS = 60, MAX_WORDS = 1000;

  const line = value => String(value || '').replace(/\s+/g, ' ').trim();
  const wordy = text => text.length >= 20 || text.split(' ').length >= 4;

  let changes = 0;                       // Bumped when the page gains or loses elements.
  let addresses = new Map(), addressesOf = '';
  let shapes = new WeakMap(), judged = new WeakMap(), found = new WeakMap();

  function address(link) {
    if (addressesOf !== location.href || addresses.size > 3000) {
      addresses = new Map();
      addressesOf = location.href;
      judged = new WeakMap();
      found = new WeakMap();
    }
    const { href } = link;
    if (typeof href !== 'string' || !href) return null;   // A link inside a drawing has another type.
    if (!addresses.has(href)) addresses.set(href, root.OmniPolicy.itemUrl(location.href, href));
    return addresses.get(href);
  }

  /** The kinds of elements in a block, enough to tell a card from the paragraph next to it. */
  function shape(node) {
    let kinds = shapes.get(node);
    if (kinds) return kinds;
    kinds = new Set();
    const walk = (parent, depth) => {
      for (const child of parent.children) {
        if (kinds.size >= 24) return;
        kinds.add(depth + child.tagName);
        if (depth < 4) walk(child, depth + 1);
      }
    };
    walk(node, 1);
    shapes.set(node, kinds);
    return kinds;
  }

  function alike(a, b) {
    if (a.tagName !== b.tagName || !b.querySelector('a') && b.tagName !== 'A') return false;
    const left = shape(a), right = shape(b);
    let same = 0;
    for (const kind of left) if (right.has(kind)) same++;
    return same * 2 >= left.size + right.size - same;
  }

  /** The nearest blocks built like this one, a few on each side: a list of 500 costs what a list of 10 does. */
  function neighbours(node) {
    const close = [];
    for (const side of ['previousElementSibling', 'nextElementSibling']) {
      let other = node[side];
      for (let i = 0, kept = 0; other && i < 6 && kept < 2; i++, other = other[side]) {
        if (alike(node, other)) { close.push(other); kept++; }
      }
    }
    return close;
  }

  const links = node => {
    const all = Array.from(node.getElementsByTagName('a'));
    if (node.tagName === 'A') all.unshift(node);
    return all;
  };

  /** One path is the other's beginning and already names something: a page of comments, a photo of a post. */
  const within = (short, long) => root.OmniPolicy.namesItem(new URL(short).pathname) && under(short, long);

  function under(short, long) {
    const a = new URL(short), b = new URL(long);
    return a.origin === b.origin && !a.search && a.pathname !== '/' &&
      (b.pathname === a.pathname || b.pathname.startsWith(a.pathname.replace(/\/$/, '') + '/'));
  }

  /** A link inside a sentence: more words around it than in it. */
  function inside(link, text) {
    let around = 0;
    for (const child of link.parentElement?.childNodes || []) if (child.nodeType === 3) around += line(child.nodeValue).length;
    return around >= 40 && around > text.length;
  }

  /** Where the block leads: { url, link, title } when one address clearly wins, { vague } when none does. */
  function judge(node, close) {
    const all = links(node).filter(link => link.href);
    if (all.length > MAX_LINKS) return { many: true };
    // A quoted post or an answer inside the block has a link of its own.
    let own = all.filter(link => {
      const inner = link.closest(ALONE + ', blockquote');
      return !inner || inner === node || !node.contains(inner);
    });
    if (!own.length) own = all;
    const box = node.getBoundingClientRect();
    let rows = new Map();
    for (const link of own) {
      const url = address(link);
      if (!url) continue;
      let row = rows.get(url);
      if (!row) rows.set(url, row = { url, title: null, text: '', marks: new Map() });
      const text = line(link.textContent);
      let heading = link.closest(HEADING) || link.querySelector(HEADING);
      if (heading && !node.contains(heading)) heading = null;
      if (heading) row.marks.set('heading', Math.max(row.marks.get('heading') || 0, wordy(line(heading.textContent)) ? 6 : 2));
      else if (text.length <= 40 && (link.querySelector('time') || link.closest('time') || WHEN.test(text))) row.marks.set('time', 4);
      if (!row.marks.has('picture') && Array.from(link.querySelectorAll('img, video, picture')).some(large)) row.marks.set('picture', 2);
      const size = link.getBoundingClientRect();
      if (size.width * size.height > box.width * box.height * 0.6) row.marks.set('cover', 4);
      if (heading && !row.heading) row.title = row.heading = heading;
      if (text.length > row.text.length) {
        row.text = text;
        if (!row.heading || !wordy(line(row.heading.textContent))) row.title = link;   // A price in a heading is no name.
      }
      if (!inside(link, text) || row.marks.size) row.apart = true;
    }
    // Links inside sentences: a paragraph, not an item.
    if (![...rows.values()].some(row => row.apart)) return {};
    for (const row of [...rows.values()]) {
      const parent = [...rows.values()].find(other => other !== row && under(other.url, row.url));
      if (!parent) continue;
      // The date under the page of an author leads to a post; the last answer of a discussion belongs to it.
      if (!within(parent.url, row.url) || (row.marks.has('time') && !parent.heading && !/\/\d{1,5}\/?$/.test(new URL(row.url).pathname))) {
        if (row.marks.has('time') || !parent.heading) parent.owner = true;
        continue;
      }
      for (const [mark, worth] of row.marks) parent.marks.set(mark, Math.max(worth, parent.marks.get(mark) || 0));
      rows.delete(row.url);
    }
    // The author, the category and the shop come back from one block to the next. The link of an item does not.
    if (rows.size > 1) {
      const shared = new Set(close.flatMap(other => links(other).slice(0, MAX_LINKS).map(address)));
      const alone = [...rows].filter(([url]) => !shared.has(url));
      if (alone.length) rows = new Map(alone);
    }
    const list = [...rows.values()], lengths = list.map(row => row.text.length).sort((a, b) => b - a);
    for (const row of list) {
      row.worth = row.owner ? 0 : [...row.marks.values()].reduce((sum, worth) => sum + worth, 0);
      if (!row.owner && row.apart && row.text.length === lengths[0] && wordy(row.text)) row.worth += 2 + Number(lengths[0] >= 2 * (lengths[1] || 0));
    }
    // A post that shows an outside page: the date leads to the post, the picture to the page.
    const dated = list.filter(row => row.marks.has('time') && new URL(row.url).origin === location.origin);
    if (dated.length === 1) {
      for (const row of list) if (row !== dated[0] && new URL(row.url).origin !== location.origin) row.worth = Math.min(row.worth, 1);
    }
    list.sort((a, b) => b.worth - a.worth);
    if (list.length === 1 || (list[0].worth >= 2 && list[0].worth - list[1].worth >= 2)) {
      // "Listen" or "Read" is the only link of some blocks: their one heading is the name.
      const [first] = list, headings = wordy(line(first.title.textContent)) ? [] : node.querySelectorAll(HEADING);
      if (headings.length === 1 && wordy(line(headings[0].textContent))) first.title = headings[0];
      return first;
    }
    return { vague: true };
  }

  function large(media) {
    const { width, height } = media.getBoundingClientRect();
    return width >= 64 && height >= 36;
  }

  function furniture(link) {
    if (link.closest(FURNITURE)) return true;
    const edge = link.closest('header, footer');
    return Boolean(edge && !edge.parentElement?.closest('main, [role="main"], ' + LISTED));
  }

  function search(link) {
    const url = address(link);
    let best = null, vague = null;
    if (furniture(link)) return null;
    for (let node = link, depth = 0; node && node !== document.body && depth < 18; node = node.parentElement, depth++) {
      if (node.getBoundingClientRect().height > 2.5 * innerHeight) break;
      // A cell of a table belongs to its row.
      if (/^T[DH]$/.test(node.tagName) && neighbours(node.parentElement).length) continue;
      const close = neighbours(node);
      if (!node.matches(ALONE) && close.length < (node.matches(LISTED) ? 1 : 2)) continue;
      let verdict = judged.get(node);
      if (!verdict || verdict.changes !== changes) judged.set(node, verdict = { ...judge(node, close), changes });
      if (verdict.many) break;
      if (verdict.url && verdict.url === url) best = { node, url, title: verdict.title, dated: verdict.marks.has('time') && !verdict.heading };
      else if (verdict.url) {
        // A theme or an author inside a card is a part of the card, not an item.
        if (best && !wordy(line(best.title.textContent))) best = null;
        else if (best) break;
        vague = null;
      } else if (verdict.vague) {
        if (best) break;
        vague = vague || node;
      }
    }
    if (best) return best;
    return vague ? { node: vague, url: null, title: null } : null;
  }

  /** The block a visible link belongs to: { node, url, title }, url null when no link can be trusted, or null. */
  function item(link) {
    address(link);   // Another page empties what was known.
    const known = found.get(link), now = Date.now();
    if (known && known.href === link.href && (known.changes === changes || now - known.at < 1000)) return known.item;
    let result = null;
    try { result = search(link); } catch (_) { /* Unusual markup. */ }
    // One link inside with an item of its own: this block is a list, not an item.
    if (result && !result.url && links(result.node).some(other => other !== link && other.href && search(other)?.url)) result = null;
    found.set(link, { href: link.href, changes, at: now, item: result });
    return result;
  }

  /** The words a person sees in a block: neither hidden text nor the titles of other items inside. */
  function words(node, url) {
    const parts = [];
    let size = 0;
    const walker = document.createTreeWalker(node, 4 /* text */);
    while (size < MAX_WORDS && walker.nextNode()) {
      const text = line(walker.currentNode.nodeValue), parent = walker.currentNode.parentElement;
      if (!text || !parent || parent.closest('script, style, noscript, template, textarea, select, option, [contenteditable="true"]')) continue;
      const { width, height } = parent.getBoundingClientRect();
      if (width < 2 || height < 2 || (parent.checkVisibility && !parent.checkVisibility({ opacityProperty: true, visibilityProperty: true }))) continue;
      const link = parent.closest('a'), row = parent.closest(LISTED);
      if (link && row && row !== node && node.contains(row) && address(link) && address(link) !== url && wordy(line(link.textContent)) &&
          url && !within(url, address(link))) continue;
      parts.push(text);
      size += text.length + 1;
    }
    return line(parts.join(' ')).slice(0, MAX_WORDS);
  }

  /** The words of a block outside its links. */
  function prose(node) {
    let text = '';
    const walker = document.createTreeWalker(node, 4 /* text */);
    while (text.length < 400 && walker.nextNode()) {
      if (!walker.currentNode.parentElement?.closest('a, button, script, style, time')) text += ' ' + walker.currentNode.nodeValue;
    }
    return line(text);
  }

  /** The picture of the item, when only one can be. */
  function picture(node, url) {
    const images = Array.from(node.querySelectorAll('img')).filter(img => large(img) &&
      (!img.checkVisibility || img.checkVisibility({ opacityProperty: true, visibilityProperty: true })));
    const linked = images.filter(img => { const link = img.closest('a'); return link && (address(link) === url || (address(link) && within(url, address(link)))); });
    if (linked.length) return linked.length === 1 ? linked[0] : null;
    return images.length === 1 && !images[0].closest('a') ? images[0] : null;
  }

  /** A page where a person types about themselves. A search box or an address for a newsletter is not one. */
  const codes = new WeakMap();   // Hundreds of them on some pages: each is looked at once a second.
  function isForm() {
    let typed = 0;
    for (const field of document.querySelectorAll('textarea, [autocomplete], input:not([type]), input[type="text"], input[type="email"], input[type="tel"], input[type="date"], input[type="url"]')) {
      if (!field.getClientRects().length || field.closest('[role="search"]') || !field.matches('input, textarea, select')) continue;
      // The code for sharing a video, hidden until asked for. The same field in sight may be a profile.
      if (field.readOnly && field.checkVisibility) {
        const known = codes.get(field), now = Date.now();
        if (!known || now - known.at > 1000) codes.set(field, { at: now, hidden: !field.checkVisibility({ opacityProperty: true, visibilityProperty: true }) });
        if (codes.get(field).hidden) continue;
      }
      if (/^(?:one-time-code|bday|street-address|address-line|postal-code|current-password|new-password|given-name|family-name)/.test(field.autocomplete || '')) return true;
      if (++typed >= 3) return true;
    }
    return false;
  }

  const items = { of: item, words, prose, picture, within, wordy, changed() { changes++; } };

  function snapshot() {
    const id = youTubeId(location.href);
    return id ? videoDocument(id) : pageDocument();
  }

  root.OmniExtract = { snapshot, items, isForm, hasSecretField, videoPosition };
})(globalThis);
