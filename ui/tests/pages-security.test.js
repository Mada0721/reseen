const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const SRC = path.join(__dirname, '..', 'src');
const pages = fs.readdirSync(SRC).filter(name => name.endsWith('.html'));

// The pages show text captured on the web: nothing written in it may run or call another address.
test('every page only runs its own scripts and speaks only to this computer', () => {
  assert.deepStrictEqual([...pages].sort(), ['bar.html', 'index.html', 'prompt.html', 'settings.html']);
  for (const name of pages) {
    const html = fs.readFileSync(path.join(SRC, name), 'utf8');
    const policy = html.match(/http-equiv="Content-Security-Policy" content="([^"]+)"/)?.[1];
    assert.ok(policy, name);
    assert.match(policy, /default-src 'none'/, name);
    assert.match(policy, /script-src 'self'(;|$)/, name);
    for (const url of policy.match(/https?:\/\/[^\s;]+/g) || []) assert.strictEqual(url, 'http://127.0.0.1:47891', name);
    assert.ok(html.indexOf('Content-Security-Policy') < html.search(/<(link|script)/), name);
    assert.doesNotMatch(html, /<script(?![^>]*\ssrc=)/, name);
    assert.doesNotMatch(html, /\son[a-z]+\s*=\s*["']/i, name);
  }
});

test('no script writes a handler inside the page text, which the pages now refuse', () => {
  const folder = path.join(SRC, 'js');
  for (const name of fs.readdirSync(folder).filter(file => file.endsWith('.js'))) {
    assert.doesNotMatch(fs.readFileSync(path.join(folder, name), 'utf8'), /\son[a-z]+=["']/, name);
  }
});
