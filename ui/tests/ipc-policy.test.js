const test = require('node:test');
const assert = require('node:assert/strict');
const { safeQuestionId, authorizeApiRequest, authorizeImageRequest, authorizeIpcChannel, safeExternalUrl } = require('../ipc-policy');

test('the three windows receive only their intended API operations', () => {
  assert.equal(authorizeApiRequest('overlay', 'POST', '/api/search'), true);
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/captures?limit=5'), true);
  assert.equal(authorizeApiRequest('overlay', 'DELETE', '/api/captures/42'), true);
  assert.equal(authorizeApiRequest('overlay', 'DELETE', '/api/settings/purge'), false);
  assert.equal(authorizeApiRequest('pill', 'GET', '/api/captures?limit=5'), false);
  assert.equal(authorizeApiRequest('pill', 'POST', '/api/settings/private-mode/toggle'), false);
  assert.equal(authorizeApiRequest('pill', 'PATCH', '/api/settings'), false);
  assert.equal(authorizeApiRequest('settings', 'DELETE', '/api/settings/purge'), true);
  assert.equal(authorizeApiRequest('settings', 'POST', '/api/memory/proposals/3/accept'), true);
  assert.equal(authorizeApiRequest('settings', 'PATCH', '/api/memory/3/evidence'), true);
  assert.equal(authorizeApiRequest('overlay', 'PATCH', '/api/memory/3/evidence'), false);
  assert.equal(authorizeApiRequest('settings', 'GET', '/api/memory/review-audit'), true);
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/memory/review-audit'), false);
  assert.equal(authorizeApiRequest('settings', 'POST', '/api/projects/2/captures'), true);
  assert.equal(authorizeApiRequest('settings', 'DELETE', '/api/projects/2/captures/8'), true);
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/projects'), false);
  assert.equal(authorizeApiRequest('settings', 'POST', '/api/search'), false);
  assert.equal(authorizeApiRequest(null, 'GET', '/api/status'), false);
});

test('the search window turns the capture on, and changes nothing else', () => {
  const allowed = (body, path = '/api/settings') => authorizeApiRequest('overlay', 'PATCH', path, body);
  assert.equal(allowed({ settings: { capture_enabled: true } }), true);
  for (const body of [undefined, null, {}, 'capture_enabled', { settings: {} }, { settings: null }, { settings: ['capture_enabled'] },
    { settings: { capture_enabled: false } }, { settings: { capture_enabled: 'yes' } }, { settings: { retention_days: 0 } },
    { settings: { capture_enabled: true, blacklisted_apps: [] } }, { settings: { capture_enabled: true }, more: 1 }]) {
    assert.equal(allowed(body), false, JSON.stringify(body));
  }
  assert.equal(allowed({ settings: { capture_enabled: true } }, '/api/settings?x=1'), false);
  assert.equal(allowed({ settings: { capture_enabled: true } }, '/api/memory/3'), false);
  for (const surface of ['bar', 'pill', 'prompt']) {
    assert.equal(authorizeApiRequest(surface, 'PATCH', '/api/settings', { settings: { capture_enabled: true } }), false, surface);
  }
});

test('the name of a question can only be one part of an address', () => {
  assert.equal(safeQuestionId('q7Xk-_29'), 'q7Xk-_29');
  for (const id of ['', '../settings/purge', 'a/b', 'a?b', 'a b', 'a%2fb', 'a\n', null, undefined, {}, 'x'.repeat(129)]) {
    assert.equal(safeQuestionId(id), null, String(id));
  }
});

test('paths cannot escape or smuggle a different endpoint', () => {
  for (const path of ['//evil/api/status', '/api/captures/../settings/purge',
    '/api/captures/%2e%2e/settings/purge', '/api/captures/42%2fview',
    '/api/status#fragment', '/api/status\\evil', '/api/status\n']) {
    assert.equal(authorizeApiRequest('overlay', 'GET', path), false, path);
  }
  assert.equal(authorizeApiRequest('overlay', 'get', '/api/status'), false);
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/settings/purge'), false);
});

test('direct requests get a token only for capture images', () => {
  assert.equal(authorizeImageRequest('pill', 'GET', 'http://127.0.0.1:47891/api/captures/7/thumbnail'), false);
  assert.equal(authorizeImageRequest('overlay', 'GET', 'http://127.0.0.1:47891/api/captures/7/image'), true);
  assert.equal(authorizeImageRequest('settings', 'GET', 'http://127.0.0.1:47891/api/captures/7/image'), false);
  assert.equal(authorizeImageRequest('pill', 'POST', 'http://127.0.0.1:47891/api/captures/7/image'), false);
  assert.equal(authorizeImageRequest('pill', 'GET', 'http://127.0.0.1:47891/api/settings'), false);
});

test('external navigation permits web links only', () => {
  assert.equal(safeExternalUrl('https://example.com/page'), 'https://example.com/page');
  for (const url of ['javascript:alert(1)', 'file:///C:/secret', 'data:text/html,hello', '//example.com', 'bad']) {
    assert.equal(safeExternalUrl(url), null);
  }
});

test('application controls are scoped to their window', () => {
  assert.equal(authorizeIpcChannel('settings', 'restart-daemon'), true);
  assert.equal(authorizeIpcChannel('pill', 'restart-daemon'), false);
  assert.equal(authorizeIpcChannel('overlay', 'toggle-startup'), false);
  assert.equal(authorizeIpcChannel('settings', 'toggle-startup'), true);
  assert.equal(authorizeIpcChannel('pill', 'open-overlay-with-query'), false);
  assert.equal(authorizeIpcChannel('settings', 'get-extension-token'), true);
  assert.equal(authorizeIpcChannel('settings', 'connect-agent'), true);
  for (const channel of ['look-behind']) {
    for (const surface of ['bar', 'pill', 'settings', 'prompt']) assert.equal(authorizeIpcChannel(surface, channel), false, channel);
    assert.equal(authorizeIpcChannel('overlay', channel), true, channel);
  }
  assert.equal(authorizeIpcChannel('overlay', 'connect-agent'), false);
  assert.equal(authorizeIpcChannel('overlay', 'get-extension-token'), false);
  assert.equal(authorizeIpcChannel(null, 'open-settings'), false);
});

test('only the selected capture can be previewed and shared', () => {
  for (const [method, path] of [['POST', '/api/capsules'],
    ['POST', '/api/capsules/handoff'], ['DELETE', '/api/capsules/handoff/12']]) {
    assert.equal(authorizeApiRequest('bar', method, path, { capture_ids: [4] }, 4), true, path);
    if (method === 'POST') {
      for (const ids of [[], [3], [4, 5], ['4']]) {
        assert.equal(authorizeApiRequest('bar', method, path, { capture_ids: ids }, 4), false, path);
      }
    }
  }
  for (const [method, path] of [['POST', '/api/agents'], ['GET', '/api/agents'], ['DELETE', '/api/agents/12'],
    ['DELETE', '/api/captures/4'], ['GET', '/api/captures'], ['GET', '/api/settings'], ['PATCH', '/api/settings'],
    ['DELETE', '/api/capsules/handoff/12/x'], ['DELETE', '/api/capsules/handoff'], ['POST', '/api/search/agent']]) {
    assert.equal(authorizeApiRequest('bar', method, path), false, path);
  }
  for (const path of ['/api/search', '/api/recall/search', '/api/visual/search', '/api/visual/similar']) {
    assert.equal(authorizeApiRequest('bar', 'POST', path, { capture_ids: [4] }, 4), false);
  }
  assert.equal(authorizeIpcChannel('overlay', 'share-capture'), true);
  assert.equal(authorizeApiRequest('overlay', 'POST', '/api/recall/search'), true);
  for (const surface of ['overlay', 'pill', 'settings']) {
    assert.equal(authorizeApiRequest(surface, 'POST', '/api/capsules/handoff'), false, surface);
  }
  assert.equal(authorizeImageRequest('bar', 'GET', 'http://127.0.0.1:47891/api/captures/7/thumbnail'), false);
  for (const channel of ['hide-bar', 'resize-bar', 'list-agents', 'agent-configuration']) {
    assert.equal(authorizeIpcChannel('bar', channel), true, channel);
  }
  for (const channel of ['restart-daemon', 'toggle-startup', 'get-extension-token', 'open-settings', 'connect-agent']) {
    assert.equal(authorizeIpcChannel('bar', channel), false, channel);
  }
  assert.equal(authorizeIpcChannel('overlay', 'open-url'), true);
  assert.equal(authorizeIpcChannel('pill', 'open-url'), false);
});

test('only Settings can install the image model, and no window reaches more than it shows', () => {
  assert.equal(authorizeApiRequest('settings', 'POST', '/api/visual/model'), true);
  for (const surface of ['overlay', 'bar', 'pill']) {
    assert.equal(authorizeApiRequest(surface, 'POST', '/api/visual/model'), false, surface);
  }
  assert.equal(authorizeApiRequest('bar', 'POST', '/api/visual/search'), false);
  assert.equal(authorizeApiRequest('pill', 'POST', '/api/visual/search'), false);
  assert.equal(authorizeApiRequest('pill', 'GET', '/api/shield'), false);
  assert.equal(authorizeApiRequest('bar', 'GET', '/api/shield'), false);
});

test('no page can answer for the person who is asked about a program', () => {
  for (const surface of ['overlay', 'bar', 'pill', 'settings', 'prompt']) {
    assert.equal(authorizeApiRequest(surface, 'POST', '/api/agents/programs/1'), false, surface);
    assert.equal(authorizeIpcChannel(surface, 'prompt-answer'), surface === 'prompt', surface);
  }
  assert.equal(authorizeApiRequest('settings', 'DELETE', '/api/agents/programs/1'), true);
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/settings/privacy/password'), false);
});

test('the past is asked by the overlay only, for one capture', () => {
  for (const [method, path] of [['GET', '/api/timeline/around/7']]) {
    assert.equal(authorizeApiRequest('overlay', method, path, {}), true);
    assert.equal(authorizeApiRequest('settings', method, path, {}), false);
    assert.equal(authorizeApiRequest('bar', method, path, {}, 7), false);
  }
});
