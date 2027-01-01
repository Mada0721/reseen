/** Reseen — Popup: pairing, manual save and control of automatic capture. */
const API = 'http://127.0.0.1:47891';
const $ = id => document.getElementById(id);
const { t } = OmniText;
OmniText.translatePage(document);

/** Light or dark as chosen in the application, kept so that the next opening starts with the right colours. */
function dress(appearance) {
  const dark = appearance === 'dark' || (appearance === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}
try { dress(localStorage.getItem('appearance')); } catch (_) { dress(); }

const HINTS = {
  off: t('Nothing is saved unless you click.'),
  allow: t('The browser only gives access to the sites in the list.'),
  all: t('Common email, bank, sign-in and payment pages are left out. Add your own exclusions.'),
};
const RESULTS = {
  saved: t('Saved to your memory.'),
  refused: t('Not saved: excluded page, private mode or sensitive content.'),
  not_paired: t('Pair the extension first.'),
  unavailable: t('Reseen is not responding. Open the app, then try again.'),
};

// What a site says of extensions like this one, in words anyone can check in its terms. The person decides.
const REASONS = {
  extension: t('{site} forbids browser extensions that keep what it shows. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.'),
  automatic: t('{site} forbids keeping what it shows with an automatic tool, even while you are signed in. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.'),
  any: t('{site} forbids collecting what it shows without its written permission. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.'),
};

let settings = OmniPolicy.DEFAULT_SETTINGS;
let tab = null;
let site = null;
let missing = new Set();   // Allowed sites the browser has not granted access to.

const note = text => { $('note').textContent = text; };

async function checkStatus() {
  try {
    const response = await fetch(`${API}/health`, { signal: AbortSignal.timeout(2000) });
    if (!response.ok) throw new Error();
    const { appearance = 'light' } = await response.json();
    dress(appearance);
    try { localStorage.setItem('appearance', appearance); } catch (_) { /* Asked again next time. */ }
    $('dot').className = 'dot ok';
    $('status-text').textContent = t('Running');
  } catch (_) {
    $('dot').className = 'dot err';
    $('status-text').textContent = t('Reseen is closed');
  }
}

async function showPairing() {
  const { apiToken } = await chrome.storage.local.get('apiToken');
  $('pairing').hidden = Boolean(apiToken);
  $('paired').hidden = !apiToken;
  $('automatic').hidden = $('items').hidden = !apiToken;
}

function siteRow(domain, excluded) {
  const row = document.createElement('li');
  const name = document.createElement('span');
  name.textContent = excluded ? t('{site} (excluded)', { site: domain }) : domain;
  if (excluded) name.className = 'excluded';
  row.append(name);
  if (!excluded && settings.captureMode === 'allow' && missing.has(domain)) {
    const grant = document.createElement('button');
    grant.textContent = t('Give access');
    grant.addEventListener('click', () => apply(settings));
    row.append(grant);
  }
  const remove = document.createElement('button');
  remove.className = 'danger';
  remove.textContent = t('Remove');
  remove.setAttribute('aria-label', t('Remove {site}', { site: domain }));
  remove.addEventListener('click', () => {
    const key = excluded ? 'blocklist' : 'allowlist';
    apply({ ...settings, [key]: settings[key].filter(item => item !== domain) });
    if (!excluded) chrome.permissions.remove({ origins: [`*://*.${domain}/*`] }).catch(() => {});
  });
  row.append(remove);
  return row;
}

async function render() {
  const checks = await Promise.all(settings.allowlist.map(domain =>
    chrome.permissions.contains({ origins: [`*://*.${domain}/*`] })));
  missing = new Set(settings.allowlist.filter((_, index) => !checks[index]));
  $('mode').value = settings.captureMode;
  $('mode-hint').textContent = HINTS[settings.captureMode];
  $('site-actions').hidden = !site || settings.captureMode === 'off';
  const refusal = site && OmniPolicy.forbidden(tab.url);
  const named = settings.allowlist.some(domain => site && OmniPolicy.hostMatches(site, domain));
  if (refusal) $('refusal').textContent = REASONS[refusal].replace('{site}', site);
  $('refusal').hidden = !refusal || named;
  $('btn-allow').textContent = !site ? t('Allow') : refusal && !named ? t('Allow {site} anyway', { site }) : t('Allow {site}', { site });
  $('btn-allow').hidden = settings.allowlist.includes(site) || settings.captureMode === 'all' && !settings.blocklist.includes(site) && (!refusal || named);
  $('btn-block').textContent = site ? t('Exclude {site}', { site }) : t('Exclude');
  $('btn-block').hidden = settings.blocklist.includes(site);
  $('glimpses').checked = settings.glimpses;
  $('glimpses').disabled = settings.captureMode === 'off';
  // Accepted when only two sites were read: the others wait for a click.
  $('all-items').hidden = !settings.glimpses || settings.allItems || settings.captureMode === 'off';
  $('feed-pictures').checked = settings.feedPictures;
  $('feed-pictures').disabled = !settings.glimpses || settings.captureMode === 'off';
  $('my-sites').hidden = !settings.allowlist.length && !settings.blocklist.length;
  if (settings.captureMode === 'allow' && missing.size) $('my-sites').open = true;   // A site waits for an access.
  $('sites').replaceChildren(
    ...settings.allowlist.map(domain => siteRow(domain, false)),
    ...settings.blocklist.map(domain => siteRow(domain, true)));
}

/**
 * Saves the choice, then asks the browser for exactly the sites it needs.
 * No await comes before the request: Chrome only accepts it during the click.
 * The prompt may close this popup; the service worker then finishes the setup.
 */
function apply(next) {
  const previous = settings;
  settings = OmniPolicy.normalizeSettings(next);
  const origins = OmniPolicy.originsFor(settings);
  chrome.storage.local.set(settings);
  const request = origins.length ? chrome.permissions.request({ origins }) : Promise.resolve(true);
  return request.catch(() => false).then(async granted => {
    if (!granted) {
      settings = previous;
      await chrome.storage.local.set(settings);
      note(t('Access denied. The setting was not changed.'));
    } else {
      // "All sites" access must not outlive the mode that needed it.
      if (previous.captureMode === 'all' && settings.captureMode !== 'all') {
        await chrome.permissions.remove({ origins: ['http://*/*', 'https://*/*'] }).catch(() => {});
      }
      if (origins.length && tab && OmniPolicy.evaluate(tab.url, settings).allowed) {
        await chrome.scripting.executeScript({ target: { tabId: tab.id },
          files: ['i18n.js', 'capture-policy.js', 'extract.js', 'glimpses.js', 'content.js'] }).catch(() => {});
      }
      note(t('Setting saved.'));
    }
    await render();
  });
}

$('mode').addEventListener('change', event => apply({ ...settings, captureMode: event.target.value }));
$('glimpses').addEventListener('change', async event => {
  settings = { ...settings, glimpses: event.target.checked, allItems: event.target.checked, feedPictures: false };
  await chrome.storage.local.set({ glimpses: settings.glimpses, allItems: settings.allItems, feedPictures: false });
  await render();
  note(t('Setting saved.'));
});
$('btn-all-items').addEventListener('click', async () => {
  settings = { ...settings, allItems: true };
  await chrome.storage.local.set({ allItems: true });
  await render();
  note(t('Setting saved.'));
});
$('feed-pictures').addEventListener('change', async event => {
  settings = OmniPolicy.normalizeSettings({ ...settings, feedPictures: event.target.checked });
  await chrome.storage.local.set({ feedPictures: settings.feedPictures });
  note(t('Setting saved.'));
});
$('btn-allow').addEventListener('click', () => apply({ ...settings,
  allowlist: [...settings.allowlist, site], blocklist: settings.blocklist.filter(item => item !== site) }));
$('btn-block').addEventListener('click', () => apply({ ...settings,
  blocklist: [...settings.blocklist, site], allowlist: settings.allowlist.filter(item => item !== site) }));

$('btn-test-feed').addEventListener('click', async () => {
  const button = $('btn-test-feed'), output = $('feed-result');
  $('preview-tools').hidden = true;
  $('tiles').replaceChildren();
  button.disabled = true;
  output.textContent = t('Checking…');
  try {
    const target = { tabId: tab.id };
    await chrome.scripting.executeScript({ target,
      files: ['i18n.js', 'capture-policy.js', 'extract.js', 'glimpses.js'] });
    const [{ result }] = await chrome.scripting.executeScript({
      target, func: address => globalThis.OmniGlimpses.preview(address), args: [tab.url],
    });
    if (!result) throw new Error();
    $('preview-tools').hidden = false;
    output.textContent = t('Links {links} · Readable images {pictures} · Blocked images {blocked}. Nothing saved.', result);
  } catch (_) {
    output.textContent = t('This page cannot be checked. Nothing saved.');
  } finally { button.disabled = false; }
});

function showCard(item) {
  const tile = document.createElement('figure');
  const image = document.createElement('img');
  image.src = 'data:image/jpeg;base64,' + item.feed_picture.jpeg;
  image.alt = '';
  const caption = document.createElement('figcaption');
  caption.textContent = item.title;
  tile.append(image, caption);
  if (!$('paired').hidden) {
    const save = document.createElement('button');
    save.textContent = t('Save this card');
    save.addEventListener('click', async () => {
      save.disabled = true;
      try {
        const [current] = await chrome.tabs.query({ active: true, windowId: tab.windowId });
        if (!OmniRegions.sameTab(tab, current) || !tile.isConnected) throw new Error();
        const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id },
          func: url => globalThis.OmniGlimpses.regions(url), args: [tab.url] });
        if (!result?.some(row => row.item.url === item.url && row.item.content === item.content &&
            row.stamp === item.previewStamp)) throw new Error();
        const { previewStamp, ...doc } = item;
        const reply = await chrome.runtime.sendMessage({ type: 'SAVE_CARD', address: tab.url, document: doc });
        if (reply?.ok) {
          save.textContent = t('Link saved. Image depends on desktop privacy settings.');
          return;
        }
        save.textContent = RESULTS[reply?.reason] || RESULTS.refused;
      } catch (_) { save.textContent = t('The page changed. Check again.'); }
    });
    tile.append(save);
  }
  $('tiles').append(tile);
}

$('btn-preview').addEventListener('click', async () => {
  const button = $('btn-preview'), output = $('feed-result');
  $('tiles').replaceChildren();
  button.disabled = $('btn-test-feed').disabled = true;
  output.textContent = t('Checking…');
  try {
    const items = await OmniRegions.capture(tab);
    output.textContent = items.length ? t('Card previews {count}. Nothing saved.', { count: items.length })
      : t('No complete image found. Scroll slightly and try again.');
    items.forEach(showCard);
  } catch (_) { output.textContent = t('This page cannot be checked. Nothing saved.'); }
  finally { button.disabled = $('btn-test-feed').disabled = false; }
});

$('btn-ingest').addEventListener('click', async () => {
  $('btn-ingest').disabled = true;
  note(t('Saving…'));
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['capture-policy.js', 'extract.js'] });
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: () => globalThis.OmniExtract.snapshot(),
    });
    if (!result || result.content.length < 20) { note(t('Not enough text on this page.')); return; }
    const reply = await chrome.runtime.sendMessage({ type: 'INGEST', document: result });
    const position = result.metadata.video_position;
    note(reply.ok && position ? t('Video saved at {time}.', { time: OmniPolicy.formatTime(position) })
      : RESULTS[reply.reason] || RESULTS.refused);
  } catch (_) {
    note(t('The browser does not allow reading this page.'));
  } finally { $('btn-ingest').disabled = false; }
});

$('btn-pair').addEventListener('click', async () => {
  const token = $('api-token').value.trim();
  if (!token) return;
  const response = await fetch(`${API}/api/ingest/pair-check`, {
    method: 'POST', headers: { Authorization: `Bearer ${token}` },
  }).catch(() => null);
  if (!response) { note(RESULTS.unavailable); return; }
  if (!response.ok) { note(t('This pairing key is not valid.')); return; }
  await chrome.storage.local.set({ apiToken: token });
  $('api-token').value = '';
  note(t('Extension paired.'));
  await showPairing();
});

(async function init() {
  checkStatus();
  settings = OmniPolicy.normalizeSettings(await chrome.storage.local.get(OmniPolicy.DEFAULT_SETTINGS));
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  site = /^https?:/.test(tab?.url || '') ? OmniPolicy.normalizeDomain(tab.url) : null;
  $('test-feed').hidden = !site || tab.incognito || !OmniPolicy.itemPage(tab.url) ||
    !['all_sites', 'site_forbids'].includes(OmniPolicy.evaluate(tab.url, { captureMode: 'all', blocklist: settings.blocklist }).reason);
  if (site) $('page-site').textContent = site;
  await showPairing();
  await render();
})();
