const test = require('node:test');
const assert = require('node:assert/strict');
const policy = require('../capture-policy.js');

const evaluate = (url, settings) => policy.evaluate(url, settings).reason;

test('nothing is captured by default', () => {
  assert.equal(evaluate('https://example.com/', policy.DEFAULT_SETTINGS), 'off');
  assert.equal(evaluate('https://example.com/', undefined), 'off');
});

test('allow mode covers listed domains and subdomains only', () => {
  const settings = { captureMode: 'allow', allowlist: ['https://www.example.com/page'] };
  assert.equal(evaluate('https://docs.example.com/a', settings), 'allowed_site');
  assert.equal(evaluate('https://notexample.com/', settings), 'site_not_allowed');
  assert.equal(evaluate('https://example.com.evil.net/', settings), 'site_not_allowed');
});

test('exclusions win and sensitive pages stay out in every mode', () => {
  const both = { captureMode: 'all', allowlist: ['example.com'], blocklist: ['private.example.com'] };
  assert.equal(evaluate('https://private.example.com/', both), 'excluded_site');
  assert.equal(evaluate('https://example.com/account/login', both), 'sensitive_page');
  assert.equal(evaluate('https://mail.google.com/mail/u/0', both), 'sensitive_site');
  assert.equal(evaluate('https://my-bank.example.org/', both), 'sensitive_site');
  assert.equal(evaluate('https://example.org/blog/logins-explained', both), 'all_sites');
  for (const url of ['http://localhost:3000/', 'http://192.168.1.1/', 'file:///C:/a.html', 'chrome://settings']) {
    assert.equal(policy.evaluate(url, both).allowed, false, url);
  }
});

test('requested access matches the chosen mode exactly', () => {
  assert.deepEqual(policy.originsFor({ captureMode: 'off', allowlist: ['a.com'] }), []);
  assert.deepEqual(policy.originsFor({ captureMode: 'allow', allowlist: ['a.com', '*', 'com'] }), ['*://*.a.com/*']);
});

test('saved addresses reopen videos at the second and drop secrets', () => {
  assert.equal(policy.cleanUrl('https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=x&t=3', 754.9),
    'https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=754s');
  assert.equal(policy.cleanUrl('https://youtu.be/dQw4w9WgXcQ', 0), 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');
  assert.equal(policy.cleanUrl('https://example.com/a?q=1&access_token=abc&utm_source=x#top'), 'https://example.com/a?q=1');
  assert.equal(policy.formatTime(3754), '1:02:34');
});
