/** Every English text the interface can ask a translation for. */
const fs = require('node:fs');
const path = require('node:path');

const SRC = path.join(__dirname, '../src');
const read = file => fs.readFileSync(path.join(SRC, file), 'utf8');
const scripts = () => fs.readdirSync(path.join(SRC, 'js')).filter(name => name.endsWith('.js'));
const pages = () => fs.readdirSync(SRC).filter(name => name.endsWith('.html'));
const unquote = text => text.replace(/\\(.)/g, '$1');
const STRING = /'((?:[^'\\\n]|\\.)*)'/g;

/** Literals of a call: the first of t(), the first two of tn(). */
function calls(source) {
  const found = [];
  for (const match of source.matchAll(/(?<![\w.$])(tn?)\(/g)) {
    const start = match.index + match[0].length;
    let depth = 1, end = start, quote = '';
    for (; end < source.length && depth; end += 1) {
      const char = source[end];
      if (quote) { if (char === '\\') end += 1; else if (char === quote) quote = ''; continue; }
      if (char === "'") quote = char;
      else if ('([{'.includes(char)) depth += 1;
      else if (')]}'.includes(char)) depth -= 1;
    }
    const body = source.slice(start, end - 1);
    const literals = [...body.matchAll(STRING)].map(item => unquote(item[1]));
    if (match[1] === 't') { if (/^\s*'/.test(body)) found.push(literals[0]); } else found.push(...literals.slice(0, 2));
  }
  return found;
}

function pageTexts(html) {
  const body = html.slice(html.indexOf('<body')).replace(/<!--[\s\S]*?-->/g, '').replace(/<script[\s\S]*?<\/script>/g, '');
  const decode = text => text.replace(/&amp;/g, '&').replace(/&nbsp;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"');
  const texts = [...body.matchAll(/>([^<>]+)</g)].map(match => match[1]);
  const attributes = [...body.matchAll(/\s(?:placeholder|title|aria-label)="([^"]*)"/g)].map(match => match[1]);
  return [...texts, ...attributes].map(text => decode(text).trim().replace(/\s+/g, ' ')).filter(text => /\p{L}{2}|e\.g\./u.test(text));
}

module.exports = {
  scripts, pages, read,
  scriptKeys: () => [...new Set([...scripts().map(name => read(`js/${name}`)),
    fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8')].flatMap(calls))],
  pageKeys: () => [...new Set(pages().flatMap(name => pageTexts(read(name))))],
};
