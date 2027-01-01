/**
 * Reseen — Background Service Worker
 * Owns the pairing key, applies the capture policy and registers automatic
 * capture on the authorized sites only.
 */
importScripts('i18n.js', 'capture-policy.js');

const API = 'http://127.0.0.1:47891';
const SCRIPT_ID = 'reseen-auto';
const REPEAT_MS = 24 * 60 * 60 * 1000;
const FEED_REPEAT_MS = 60 * 1000;
const MAX_RECENT = 300;

async function getSettings() {
  return OmniPolicy.normalizeSettings(await chrome.storage.local.get(OmniPolicy.DEFAULT_SETTINGS));
}

/** 'expired' when a permission changed since the item was seen, 'late' when it waited too long. */
function outdated({ policy, expires }) {
  return policy !== policyVersion ? 'expired' : Date.now() >= expires ? 'late' : null;
}

async function ingest(document, delivery) {
  const { apiToken } = await chrome.storage.local.get('apiToken');
  if (!apiToken) return { ok: false, reason: 'not_paired' };
  const old = delivery && outdated(delivery);
  if (old) return { ok: false, reason: old };
  try {
    const response = await fetch(`${API}/api/ingest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${apiToken}` },
      body: JSON.stringify(document),
      signal: AbortSignal.timeout(delivery ? Math.max(1, delivery.expires - Date.now()) : 30000),
    });
    if ([502, 503, 504].includes(response.status)) return { ok: false, reason: 'unavailable' };
    if (response.status === 401) return { ok: false, reason: 'not_paired' };
    if (!response.ok) return { ok: false, reason: 'refused' };
    const data = await response.json();
    return { ok: data.ok === true, reason: data.ok === true ? 'saved' : 'refused' };
  } catch (_) { return { ok: false, reason: 'unavailable' }; }
}

// ── Automatic capture ────────────────────────────────────────────────────────

function isRepeat(previous, document, print, now, repeatMs) {
  if (!previous || now - previous.at > repeatMs) return false;
  if (document.source_type === 'youtube') {
    return Math.abs((document.metadata?.video_position || 0) - (previous.position || 0)) < 30;
  }
  return previous.print === print;
}

/** The page a card was seen on is the one the browser reports, never one a script names. */
function checkPlace(document, address) {
  if (document.metadata.seen_on?.url !== OmniPolicy.cleanUrl(address)) delete document.metadata.seen_on;
}

async function autoIngest(document, sender, glimpse) {
  if (!document || typeof document.content !== 'string' || !sender.tab || sender.tab.incognito) {
    return { ok: false, reason: 'refused' };
  }
  try {
    // Only an item may lead to another site, as the result of a search does. Its link is checked below.
    if (!glimpse && new URL(document.url).hostname !== new URL(sender.url).hostname &&
        !OmniPolicy.youTubeId(document.url)) return { ok: false, reason: 'refused' };
  } catch (_) { return { ok: false, reason: 'refused' }; }
  // Checked here too: a page opened before a site was excluded still runs its script.
  const settings = await getSettings();
  const withoutLink = glimpse && document.metadata?.link === 'page';
  if (glimpse) {
    const url = new URL(sender.url);
    const exact = OmniPolicy.feed(url.hostname), kind = OmniPolicy.itemPage(sender.url);
    if (!settings.glimpses || !kind || (!exact && !settings.allItems) || (exact && withoutLink) || sender.frameId !== 0 || !sender.tab.active ||
        document.source_type !== 'browser' || document.metadata?.exposure !== kind ||
        (withoutLink ? OmniPolicy.cleanUrl(sender.url) : OmniPolicy.itemUrl(sender.url, document.url)) !== document.url ||
        !await chrome.permissions.contains({ origins: [url.origin + '/*'] })) {
      return { ok: false, reason: 'refused' };
    }
  } else if (document.metadata?.exposure) return { ok: false, reason: 'refused' };
  for (const url of [sender.url, document.url]) {
    // The page must be allowed. A link shown on it is a part of the page, unless its site is excluded or sensitive.
    const elsewhere = glimpse && url !== sender.url && new URL(url).origin !== new URL(sender.url).origin;
    const verdict = OmniPolicy.evaluate(url, elsewhere ? { ...settings, captureMode: 'all' } : settings);
    // A link to a site that refuses the extension reads nothing there.
    if (!verdict.allowed && !(elsewhere && verdict.reason === 'site_forbids')) return { ok: false, reason: verdict.reason };
  }

  const { recent = {} } = await chrome.storage.session.get('recent');
  if (glimpse) {
    document.metadata.item_key = withoutLink ? undefined : OmniPolicy.itemKey(document.url);
    checkPlace(document, sender.url);
    if (withoutLink || !settings.feedPictures || document.feed_picture?.item_key !== document.metadata.item_key) {
      delete document.feed_picture;
    }
    if (document.metadata.image_only && !document.feed_picture) return { ok: false, reason: 'refused' };
  } else delete document.feed_picture;
  const now = Date.now();
  const print = glimpse ? OmniPolicy.itemPrint(sender.url, document.content) : OmniPolicy.fingerprint(document.content);
  const key = glimpse ? 'glimpse:' + (document.metadata.item_key || 'page:' + print) : document.metadata?.video_id || document.url;
  const previous = recent[key];
  const repeat = isRepeat(previous, document, print, now, glimpse ? FEED_REPEAT_MS : REPEAT_MS);
  // Its text was saved before its picture was entirely in view: the picture joins the same item.
  const completes = Boolean(document.feed_picture && previous?.print === print && !previous.picture &&
    (repeat || previous.timestamp === document.timestamp));
  if (repeat && !completes) return { ok: false, reason: 'already_saved' };
  if (completes) {
    document.timestamp = previous.timestamp;
    document.feed_picture.completes = true;
  } else if (document.feed_picture) delete document.feed_picture.completes;

  const result = await ingest(document, glimpse);
  if (result.ok || (completes && result.reason === 'refused')) {
    recent[key] = { at: completes ? previous.at : now, print, position: document.metadata?.video_position || 0,
      ...(glimpse && { timestamp: document.timestamp, picture: Boolean(document.feed_picture) }) };
    const kept = Object.entries(recent).sort((a, b) => b[1].at - a[1].at).slice(0, MAX_RECENT);
    await chrome.storage.session.set({ recent: Object.fromEntries(kept) });
  }
  return result;
}

// One at a time, so that two tabs never overwrite each other's record.
let queue = Promise.resolve();
function enqueue(task) {
  const result = queue.then(task);
  queue = result.catch(() => {});
  return result;
}

async function syncRegistration() {
  const settings = await getSettings();
  const wanted = OmniPolicy.originsFor(settings);
  const granted = await Promise.all(wanted.map(origin => chrome.permissions.contains({ origins: [origin] })));
  const matches = wanted.filter((_, index) => granted[index]);
  const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [SCRIPT_ID] });
  if (!matches.length) {
    if (existing.length) await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] });
    return;
  }
  const script = { id: SCRIPT_ID, matches, excludeMatches: OmniPolicy.leftOut(settings), js: ['i18n.js', 'capture-policy.js', 'extract.js', 'glimpses.js', 'content.js'],
    runAt: 'document_idle', persistAcrossSessions: true };
  if (existing.length) await chrome.scripting.updateContentScripts([script]);
  else await chrome.scripting.registerContentScripts([script]);
}

let syncing = Promise.resolve();
// A queued item cannot outlive a permission change, even if permission is later restored.
let policyVersion = 0;
function scheduleSync() {
  syncing = syncing.then(syncRegistration)
    .catch(error => console.warn('Reseen: automatic capture not updated', error));
  return syncing;
}

chrome.runtime.onInstalled.addListener(scheduleSync);
chrome.runtime.onStartup.addListener(scheduleSync);
chrome.permissions.onAdded.addListener(scheduleSync);
chrome.permissions.onRemoved.addListener(() => {
  policyVersion++;
  return scheduleSync();
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local') return;
  if (changes.apiToken || Object.keys(changes).some(key => key in OmniPolicy.DEFAULT_SETTINGS)) policyVersion++;
  if (changes.captureMode || changes.allowlist || changes.blocklist) scheduleSync();
});

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return undefined;
  if (message?.type === 'AUTO_INGEST' || message?.type === 'GLIMPSE') {
    const now = Date.now();
    const until = Number.isSafeInteger(message.until) ? message.until : now + OmniPolicy.DELIVERY_MS;
    const glimpse = message.type === 'GLIMPSE'
      ? { policy: policyVersion, expires: Math.min(until, now + OmniPolicy.DELIVERY_MS) } : null;
    enqueue(() => {
      const old = glimpse && outdated(glimpse);
      return old ? { ok: false, reason: old } : autoIngest(message.document, sender, glimpse);
    })
      .then(reply, () => reply({ ok: false, reason: 'unavailable' }));
    return true;
  }
  // Explicit save from the popup, which has no tab of its own.
  if (message?.type === 'SAVE_CARD' && !sender.tab && sender.url === chrome.runtime.getURL('popup.html')) {
    const doc = message.document;
    const revision = policyVersion;
    getSettings().then(settings => {
      const { address } = message;
      const key = OmniPolicy.itemKey(doc?.url);
      // The person clicked, on a page whose refusal the popup shows.
      const open = verdict => verdict.allowed || verdict.reason === 'site_forbids';
      const policy = { captureMode: 'all', blocklist: settings.blocklist };
      if (!key || doc.source_type !== 'browser' || doc.metadata?.item_key !== key ||
          doc.feed_picture?.item_key !== key || OmniPolicy.itemUrl(address, doc.url) !== doc.url ||
          !open(OmniPolicy.evaluate(address, policy)) || !open(OmniPolicy.evaluate(doc.url, policy)) ||
          doc.metadata.exposure !== OmniPolicy.itemPage(address)) {
        return { ok: false, reason: 'refused' };
      }
      checkPlace(doc, address);
      return ingest(doc, { policy: revision, expires: Date.now() + 30000 });
    }).then(reply, () => reply({ ok: false, reason: 'refused' }));
    return true;
  }
  if (message?.type === 'INGEST' && !sender.tab) {
    if (message.document?.feed_picture) return undefined;
    ingest(message.document).then(reply);
    return true;
  }
  return undefined;
});
