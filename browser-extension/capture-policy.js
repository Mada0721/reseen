/**
 * Reseen — Capture policy
 * Pure rules deciding which pages may be saved automatically. Shared by the
 * service worker, the popup, the content script and the Node tests.
 */
(function expose(root) {
  const DEFAULT_SETTINGS = Object.freeze({ captureMode: 'off', allowlist: [], blocklist: [], glimpses: false, allItems: false, feedPictures: false });
  const MODES = ['off', 'allow', 'all'];

  // "Every site" mode never includes these unless the person allows one explicitly.
  const SENSITIVE_HOSTS = [
    'accounts.google.com', 'mail.google.com', 'outlook.live.com', 'outlook.office.com',
    'mail.proton.me', 'web.whatsapp.com', 'messages.google.com', 'paypal.com', 'stripe.com',
    'login.microsoftonline.com', 'icloud.com', 'doctolib.fr', 'ameli.fr', 'impots.gouv.fr',
  ];
  const SENSITIVE_HOST_WORDS = /(?:^|[.-])(?:bank|banking|banque|login|signin|auth|sso|vault|webmail)(?:[.-]|$)/;
  const SENSITIVE_PATH = /(?:^|\/)(?:log-?in|sign-?in|sign-?up|oauth2?|sso|password|passwd|reset-password|2fa|mfa|checkout|payment|billing|connexion|paiement|mot-de-passe)(?:[/._-]|$)/i;
  const SECRET_PARAM = /token|secret|password|passwd|signature|session|api[_-]?key|^(?:key|sig|auth|code|state|sid|otp)$/i;
  const TRACKING_PARAM = /^(?:utm_.+|gclid|fbclid|msclkid|mc_eid|igshid)$/i;

  // Sites whose own terms refuse what this extension does, even for the person reading. "Every site" leaves
  // them out: each is read only once the person, told of it, has allowed that site by name.
  const FORBIDDEN = Object.freeze({
    'linkedin.com': 'extension',      // linkedin.com/help/linkedin/answer/a1341387, user agreement 8.2
    'facebook.com': 'automatic',      // facebook.com/legal/terms 3.2: also while signed in
    'instagram.com': 'automatic',     // help.instagram.com/581066165581870
    'threads.net': 'automatic', 'threads.com': 'automatic',   // same terms as Instagram
    'tiktok.com': 'any',              // tiktok.com/legal, 4.4: by hand or with a tool
    'reddit.com': 'any',              // redditinc.com/policies/user-agreement, July 2026: by any means
  });

  // An item of a list is never taken from these, even when the person allowed the site: its rows are
  // messages, accounts or orders, and each has a link of its own too.
  const PRIVATE_HOSTS = ['messenger.com', 'web.telegram.org', 'discord.com', 'slack.com', 'teams.microsoft.com',
    'teams.live.com', 'chat.google.com', 'mail.yahoo.com', 'outlook.com', 'drive.google.com', 'docs.google.com',
    'calendar.google.com', 'myaccount.google.com', 'web.de', 'gmx.net', 'zimbra.free.fr'];
  const PRIVATE_HOST_WORDS = /^(?:e?mail|messages?|messenger|chat|accounts?|my|mon-?compte|compte|admin|intranet|pay|wallet)\d*\./;
  const PRIVATE_PATH = /(?:^|\/)(?:my-?accounts?|accounts?|settings|preferences|messages?|messaging|inbox|mailbox|webmail|conversations?|notifications?|my-?orders?|orders?|order-history|cart|basket|wallet|invoices?|admin|mon-?compte|compte|parametres|reg(?:lages)|messagerie|mes-messages|commandes?|mes-commandes|panier|factures?|espace-client|espace-personnel)(?:[/.]|$)/i;

  /** Why a site refuses this extension: 'extension', 'automatic', 'any', or null. */
  function forbidden(address) {
    try {
      const host = new URL(address).hostname;
      const site = Object.keys(FORBIDDEN).find(domain => hostMatches(host, domain));
      return site ? FORBIDDEN[site] : null;
    } catch (_) { return null; }
  }

  function normalizeDomain(value) {
    const text = String(value || '').trim().toLowerCase();
    if (!text) return null;
    try {
      const url = new URL(/^[a-z][a-z0-9+.-]*:\/\//.test(text) ? text : `https://${text}`);
      if (!['http:', 'https:'].includes(url.protocol)) return null;
      const host = url.hostname.replace(/^\*?\.?/, '').replace(/^www\./, '').replace(/\.$/, '');
      // Requires a real domain: no wildcard, single label or IP address.
      return /^(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.)+[a-z][a-z0-9-]*$/.test(host) ? host : null;
    } catch (_) { return null; }
  }

  function hostMatches(host, domain) {
    return host === domain || host.endsWith(`.${domain}`);
  }

  function normalizeSettings(value) {
    const list = items => [...new Set((Array.isArray(items) ? items : [])
      .map(normalizeDomain).filter(Boolean))];
    return {
      captureMode: MODES.includes(value?.captureMode) ? value.captureMode : 'off',
      allowlist: list(value?.allowlist),
      blocklist: list(value?.blocklist),
      glimpses: value?.glimpses === true,
      // Asked apart from the first two sites: who said yes for them did not say yes for all.
      allItems: value?.glimpses === true && value?.allItems === true,
      feedPictures: value?.glimpses === true && value?.feedPictures === true,
    };
  }

  /** Returns { allowed, reason }. An exclusion always wins over an authorization. */
  function evaluate(urlString, settings) {
    const { captureMode, allowlist, blocklist } = normalizeSettings(settings);
    if (captureMode === 'off') return { allowed: false, reason: 'off' };
    let url;
    try { url = new URL(urlString); } catch (_) { return { allowed: false, reason: 'invalid_url' }; }
    if (!['http:', 'https:'].includes(url.protocol)) return { allowed: false, reason: 'unsupported_page' };
    const host = url.hostname.toLowerCase();
    if (!normalizeDomain(host)) return { allowed: false, reason: 'local_page' };
    if (blocklist.some(domain => hostMatches(host, domain))) return { allowed: false, reason: 'excluded_site' };
    // These are also where people write to each other.
    if (forbidden(url.href) && (PRIVATE_PATH.test(url.pathname) || PRIVATE_HOST_WORDS.test(host) || /^\/(?:direct|chat|messenger_media)(?:\/|$)/i.test(url.pathname))) {
      return { allowed: false, reason: 'sensitive_page' };
    }
    if (feed(host) === 'post' && /^\/(?:messages|i\/chat|settings|account|compose)(?:\/|$)/i.test(url.pathname)) {
      return { allowed: false, reason: 'sensitive_page' };
    }
    if (SENSITIVE_PATH.test(url.pathname)) return { allowed: false, reason: 'sensitive_page' };
    if (allowlist.some(domain => hostMatches(host, domain))) return { allowed: true, reason: 'allowed_site' };
    if (forbidden(url.href)) return { allowed: false, reason: 'site_forbids' };
    if (captureMode === 'allow') return { allowed: false, reason: 'site_not_allowed' };
    if (SENSITIVE_HOSTS.some(domain => hostMatches(host, domain)) || SENSITIVE_HOST_WORDS.test(host)) {
      return { allowed: false, reason: 'sensitive_site' };
    }
    return { allowed: true, reason: 'all_sites' };
  }

  // A busy computer may need seconds for each card of a full page. What was seen waits its turn this
  // long in memory, and is dropped at once when a permission changes.
  const DELIVERY_MS = 30000;

  /** Patterns never given to the script: the sites that refuse it, less those the person allowed by name. */
  function leftOut(settings) {
    const { allowlist } = normalizeSettings(settings);
    return Object.keys(FORBIDDEN).filter(domain => !allowlist.some(site => hostMatches(site, domain)))
      .map(domain => `*://*.${domain}/*`);
  }

  /** Match patterns to request from the browser, hence the exact sites it lets us read. */
  function originsFor(settings) {
    const { captureMode, allowlist } = normalizeSettings(settings);
    if (captureMode === 'all') return ['http://*/*', 'https://*/*'];
    if (captureMode === 'allow') return allowlist.map(domain => `*://*.${domain}/*`);
    return [];
  }

  function youTubeId(urlString) {
    try {
      const url = new URL(urlString);
      const host = url.hostname.toLowerCase();
      let id = null;
      if (hostMatches(host, 'youtube.com')) {
        id = url.pathname === '/watch' ? url.searchParams.get('v')
          : url.pathname.match(/^\/(?:shorts|live)\/([^/]+)/)?.[1];
      } else if (host === 'youtu.be') id = url.pathname.slice(1);
      return /^[\w-]{11}$/.test(id || '') ? id : null;
    } catch (_) { return null; }
  }

  /** Stable address to reopen, without fragments, trackers or credentials. */
  function cleanUrl(urlString, videoSeconds) {
    const id = youTubeId(urlString);
    if (id) {
      const seconds = Math.floor(Number(videoSeconds) || 0);
      return `https://www.youtube.com/watch?v=${id}${seconds > 0 ? `&t=${seconds}s` : ''}`;
    }
    const url = new URL(urlString);
    url.hash = '';
    url.username = '';
    url.password = '';
    for (const key of [...url.searchParams.keys()]) {
      if (SECRET_PARAM.test(key) || TRACKING_PARAM.test(key)) url.searchParams.delete(key);
    }
    return url.href;
  }

  function formatTime(value) {
    const total = Math.max(0, Math.floor(Number(value) || 0));
    const pad = number => String(number).padStart(2, '0');
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    return hours ? `${hours}:${pad(minutes)}:${pad(total % 60)}` : `${minutes}:${pad(total % 60)}`;
  }

  /** Small non-cryptographic fingerprint, used only to skip an unchanged page. */
  function fingerprint(text) {
    let hash = 5381;
    for (let i = 0; i < text.length; i += 1) hash = ((hash * 33) ^ text.charCodeAt(i)) >>> 0;
    return `${text.length}-${hash.toString(36)}`;
  }

  function feed(host) {
    if (['www.youtube.com', 'youtube.com', 'm.youtube.com'].includes(host)) return 'recommendation';
    if (['x.com', 'www.x.com', 'twitter.com', 'www.twitter.com'].includes(host)) return 'post';
    return null;
  }

  /** 'recommendation' or 'post' when items may be read on this page, whatever the settings; otherwise null. */
  function itemPage(address) {
    try {
      const url = new URL(address), host = url.hostname;
      if (url.protocol !== 'https:' || url.port || !publicHost(host)) return null;
      const exact = feed(host);
      if (exact) return exact;
      if ([...SENSITIVE_HOSTS, ...PRIVATE_HOSTS].some(domain => hostMatches(host, domain)) || SENSITIVE_HOST_WORDS.test(host) ||
          PRIVATE_HOST_WORDS.test(host) || SENSITIVE_PATH.test(url.pathname) || PRIVATE_PATH.test(url.pathname) ||
          (forbidden(address) && /^\/(?:direct|chat|messenger_media)(?:\/|$)/i.test(url.pathname))) return null;
      return 'post';
    } catch (_) { return null; }
  }

  /** A name anyone can reach: no number, no single word, no name kept for a home or an office. */
  function publicHost(host) {
    return Boolean(normalizeDomain(host)) && !host.endsWith('.') &&
      !/(?:^|\.)(?:localhost|local|localdomain|internal|intranet|lan|home|corp|private|arpa|onion|test|invalid)$/.test(host);
  }

  // What follows "?" often says where the click came from. These never name an item; those of COMES_FROM
  // may, so they are only left out when the path already names one: a longer link is better than a wrong one.
  const NEVER_NAMES = /^(?:utm_|at_(?:medium|campaign|custom|link|format|bbc|ptr)|pk_|mtm_|mc_[ce]id$|_hs|hsa_|pf_rd|pd_rd|wt[._]|xtor$|igshi?d?$|srsltid$|spm$|s_kwcid$|dib(?:_tag)?$|yclid$|dclid$|gbraid$|wbraid$|twclid$|ttclid$)/i;
  const COMES_FROM = /^(?:utm_|at_|pk_|mtm_|mc_|hs|_hs|pf_|pd_|wt[._]|trk|ref$|ref_|refer|src$|source|medium|cmp|spm$|scm$|xtor$|si$|smid$|ved$|usg$|ei$|sa$|share|from$|feature$|origin$|position$|pos$|rank$|algo|_encoding$|psc$|s_kwcid$|ns_|ito$|cid$|ncid$|ocid$|sr$|qid$|crid$)|click|clid$|visitor|session|campaign|track|affil|impression|_ref$/i;
  const NAMES_ITEM = /^(?:id|v|p|t|f|q|s|k|no|num|sku|query|search|article|story|item|variant|product|topic|thread|post|news|doc|page|[a-z]{1,3}id)$|[_-]id$|[a-z]Id$/;

  /** The end of the path names one thing: a number, an identifier or a title in words. */
  function namesItem(path) {
    const last = path.split('/').filter(Boolean).pop() || '';
    if (/^[@~]/.test(last) || /\.(?:php|aspx?|jsp|cgi|do)$/i.test(last)) return false;
    return /\d{4,}/.test(last) || /(?:^|[-_.])\d{3,}(?:$|[-_.])/.test(last) || (last.match(/[-_]/g) || []).length >= 2 ||
      /^(?=.*\d)(?=.*[A-Za-z])[\w-]{8,}$/.test(last);
  }

  /** One address for one thing, or null. The same rule is written in daemon/feed_identity.py. */
  function canonical(address) {
    try {
      const url = new URL(address);
      if (youTubeId(url.href)) return cleanUrl(url.href);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.port || !publicHost(url.hostname)) return null;
      const post = feed(url.hostname) === 'post' && url.pathname.match(/^\/(\w{1,15})\/status\/(\d{1,22})(?:\/|$)/);
      if (post) return `${url.origin}/${post[1]}/status/${post[2]}`;
      if (/^#(?:!|\/)/.test(url.hash)) return null;   // The page would open on something else without it.
      // Some shops write where the click came from at the end of the path.
      const path = url.pathname.replace(/\/([a-z]+)=[^/]*\/?$/i, (part, name) => (COMES_FROM.test(name) ? '' : part)) || '/';
      const named = namesItem(path);
      const kept = [];
      for (const part of url.search.slice(1).split('&')) {
        const name = part.split('=')[0];
        if (!name || TRACKING_PARAM.test(name) || NEVER_NAMES.test(name)) continue;
        if (SECRET_PARAM.test(name)) {
          // A visit number names no page. Any other secret, kept, may open an account; without it, something else.
          if (!named && !/^(?:sid|(?:php|j)?sess(?:ion)?(?:_?id)?)$/i.test(name)) return null;
        } else if (!named || !part.includes('=') || (NAMES_ITEM.test(name) && !COMES_FROM.test(name))) kept.push(part);
      }
      const result = url.origin + path + (kept.length ? '?' + kept.join('&') : '');
      return result.length <= 1500 ? result : null;
    } catch (_) { return null; }
  }

  /** A link of any site shown on another page: where it leads, never where the click came from. */
  function anyItemUrl(page, target) {
    // A search site may link through itself: the address it names is the one that opens.
    if (target.origin === page.origin && /^\/(?:l|r|url|out|go|away|link|redirect)\/?$/.test(target.pathname)) {
      const named = [...target.searchParams.values()].filter(value => /^https?:\/\//.test(value));
      if (new Set(named).size !== 1) return null;
      target = new URL(named[0]);
    }
    const url = canonical(target.href);
    if (!url || url === canonical(page.href)) return null;
    const clean = new URL(url);
    if (clean.origin === page.origin && clean.pathname === '/' && !clean.search) return null;
    return SENSITIVE_PATH.test(clean.pathname) || PRIVATE_PATH.test(clean.pathname) ? null : url;
  }

  /** Only a direct item from the site currently being viewed. Never carry query parameters from a post. */
  function itemUrl(address, link) {
    try {
      const page = new URL(address);
      const target = new URL(link, page);
      const kind = feed(page.hostname);
      if (!kind) return itemPage(address) ? anyItemUrl(page, target) : null;
      if (page.protocol !== 'https:' || target.origin !== page.origin) return null;
      if (kind === 'recommendation') {
        const id = youTubeId(target.href);
        return id && id !== youTubeId(address) ? cleanUrl(target.href) : null;
      }
      const path = target.pathname.match(/^\/(\w{1,15})\/status\/(\d{1,22})\/?$/);
      return path ? `${target.origin}/${path[1]}/status/${path[2]}` : null;
    } catch (_) { return null; }
  }

  // Site IDs outlive tracking parameters, video routes and changes to an X handle.
  function itemKey(address) {
    const video = youTubeId(address);
    if (video) return 'youtube:' + video;
    try {
      const url = new URL(address);
      const post = url.pathname.match(/^\/\w{1,15}\/status\/(\d{1,22})\/?$/);
      if (feed(url.hostname) === 'post') return post ? 'x:' + post[1] : null;
      return (url.pathname !== '/' || url.search) && canonical(address) === address ? 'web:' + address : null;
    } catch (_) { return null; }
  }

  /** What tells whether an item changed. Outside the two exact sites a counter or an age is not a change. */
  function itemPrint(address, content) {
    return fingerprint(feed(new URL(address).hostname) ? content : content.replace(/\d+/g, '#'));
  }

  const api = { DEFAULT_SETTINGS, DELIVERY_MS, normalizeDomain, normalizeSettings, hostMatches, evaluate, feed, itemUrl, itemKey,
    FORBIDDEN, forbidden, leftOut, itemPage, publicHost, canonical, namesItem, itemPrint,
    originsFor, youTubeId, cleanUrl, formatTime, fingerprint };
  root.OmniPolicy = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
