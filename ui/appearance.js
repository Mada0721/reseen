/** Language and theme chosen in Settings, resolved with what Windows uses. */
const fs = require('fs');

const LANGUAGES = ['en', 'fr'];
const locales = { fr: require('./src/js/locales/fr.js') };

function readChoice(configPath) {
  try {
    const { language, appearance } = JSON.parse(fs.readFileSync(configPath, 'utf8'));
    return { language, appearance };
  } catch (_) { return {}; }   // No configuration before the first start of the service.
}

function resolve({ language, appearance } = {}, { locale = 'en', dark = false } = {}) {
  const system = String(locale).slice(0, 2).toLowerCase();
  return {
    language: LANGUAGES.includes(language) ? language : LANGUAGES.includes(system) ? system : 'en',
    theme: appearance === 'dark' || (appearance === 'system' && dark) ? 'dark' : 'light',
  };
}

/** Same rule as t() in the windows: English is the key. */
function translate(language, text, values = {}) {
  return (locales[language]?.[text] ?? text).replace(/\{(\w+)\}/g, (match, name) => (name in values ? values[name] : match));
}

module.exports = { LANGUAGES, readChoice, resolve, translate };
