/**
 * Reseen — Language and theme of a window
 * English is the source text and the key; locales/<language>.js holds the other languages.
 * Loaded before every other script, so that the page is translated before it is used.
 */
const I18n = (() => {
  const appearance = window.omni?.getAppearance?.() || {};
  const language = appearance.language || 'en';
  const words = window.OMNI_LOCALES?.[language] || {};
  const rules = new Intl.PluralRules(language);
  const system = globalThis.navigator?.language || '';
  // The regional habits of the person when they match the language on screen.
  const locale = system.toLowerCase().startsWith(language) ? system : { en: 'en-GB', fr: 'fr-FR' }[language] || language;

  const fill = (text, values) => (values
    ? text.replace(/\{(\w+)\}/g, (match, name) => (name in values ? String(values[name]) : match)) : text);
  const t = (text, values) => fill(words[text] ?? text, values);
  /** t() with the singular or the plural sentence; {n} is the formatted count. */
  const tn = (n, one, many, values) =>
    t(rules.select(n) === 'one' ? one : many, { n: number(n), ...values });
  const number = value => Number(value).toLocaleString(locale);
  const date = (timestamp, options) => new Date(timestamp * 1000).toLocaleDateString(locale, options);
  const time = (timestamp, options = { hour: '2-digit', minute: '2-digit' }) =>
    new Date(timestamp * 1000).toLocaleTimeString(locale, options);
  const dateTime = (timestamp, options = { dateStyle: 'medium', timeStyle: 'short' }) =>
    new Date(timestamp * 1000).toLocaleString(locale, options);
  function duration(value) {
    const minutes = Math.round(value);
    return minutes >= 60 ? t('{h}h {m}m', { h: Math.floor(minutes / 60), m: minutes % 60 }) : t('{m} min', { m: minutes });
  }

  function ago(timestamp) {
    const seconds = Date.now() / 1000 - timestamp;
    if (seconds < 60) return t('just now');
    if (seconds < 3600) return t('{n} min ago', { n: Math.floor(seconds / 60) });
    if (seconds < 86400) return t('{n} h ago', { n: Math.floor(seconds / 3600) });
    const sameYear = new Date(timestamp * 1000).getFullYear() === new Date().getFullYear();
    return dateTime(timestamp, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', ...(!sameYear && { year: 'numeric' }) });
  }

  const APPS = { code: 'VS Code', chrome: 'Chrome', msedge: 'Edge', firefox: 'Firefox', brave: 'Brave', browser: 'Browser', filesystem: 'Files',
    winword: 'Word', excel: 'Excel', powerpnt: 'PowerPoint', outlook: 'Outlook', explorer: 'File Explorer', slack: 'Slack',
    windowsterminal: 'Terminal', wt: 'Terminal', powershell: 'PowerShell', 'ms-teams': 'Teams' };
  /** The name people know, instead of the one of the program file. */
  function app(name) {
    const text = String(name || '').trim();
    const known = APPS[text.toLowerCase()];
    return known ? t(known) : text ? text[0].toUpperCase() + text.slice(1) : t('Unknown app');
  }

  const SOURCES = { screen: 'Screen', browser: 'Browser', file: 'Files', agent_note: 'Agent notes', youtube: 'YouTube' };
  const source = name => t(SOURCES[name] || name || 'Other');

  /** The text written in the HTML files; what scripts add goes through t(). */
  function translatePage(root) {
    const walker = document.createTreeWalker(root, 4 /* text */);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const text = node.nodeValue.trim().replace(/\s+/g, ' ');
      if (text && words[text]) node.nodeValue = node.nodeValue.replace(node.nodeValue.trim(), () => words[text]);
    }
    for (const name of ['placeholder', 'title', 'aria-label']) {
      for (const node of root.querySelectorAll(`[${name}]`)) node.setAttribute(name, t(node.getAttribute(name)));
    }
  }

  const page = document.documentElement;
  if (page?.dataset) {
    page.lang = language;
    page.dataset.theme = appearance.theme || 'light';
    if (language !== 'en') { translatePage(document.body); document.title = t(document.title); }
  }
  // A new language reloads the window; a new theme only changes its colours.
  window.omni?.on?.('appearance-changed', next => {
    page.dataset.theme = next.theme;
    window.dispatchEvent(new Event('resize'));   // Canvases read their colours again.
  });

  return { language, locale, t, tn, number, date, time, dateTime, duration, ago, app, source };
})();
const { t, tn } = I18n;
