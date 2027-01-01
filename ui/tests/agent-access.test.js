const test = require('node:test');
const assert = require('node:assert/strict');
const { Element, load } = require('./dom');
const { authorizeApiRequest, authorizeIpcChannel } = require('../ipc-policy');

const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise(resolve => setImmediate(resolve)); };

function open(replies, { checked = {}, omni = {} } = {}) {
  const asked = [];
  const document = { createElement: tag => new Element(tag), createTextNode: text => ({ textContent: text }), querySelector: () => null,
    querySelectorAll: name => (checked[name] || []).map(value => ({ value, addEventListener() {} })) };
  const page = load('agent-grants.js', 'AgentGrants', { Exports: { told: answer => (answer?.canceled ? '' : 'told') }, omni,
    API: { request: async (method, path, body) => { asked.push([method, path, body]); return replies[path] ?? null; } } });
  const getElementById = page.document?.getElementById;
  return Object.assign(page, { asked, document, getElementById });
}

const base = { '/api/agents': { agents: [] }, '/api/projects': { projects: [] }, '/api/agents/programs': { programs: [] } };

test('the log says who, when, what for and which items, in words', async () => {
  const items = Array.from({ length: 7 }, (_, i) => ({ kind: 'capture', id: i + 1, title: `Page ${i + 1}` }));
  const page = open({ ...base, '/api/agents/access-log?limit=30': { events: [
    { id: 3, agent_name: 'Helper', action: 'search', allowed: 1, status_code: 200, occurred_at: 1700000000, given: 9, items, path: '/api/agent-data/search', method: 'POST' },
    { id: 2, agent_name: null, action: 'connection', allowed: 0, status_code: 401, occurred_at: 1700000000, given: 0, items: [], path: '/mcp', method: 'POST' },
    { id: 1, agent_name: 'Later', action: 'invented', allowed: 1, status_code: 409, occurred_at: 1700000000, given: 0, items: [], path: '/x', method: 'GET' }] } });
  await page.module.refresh();
  const [first, second, third] = page.$('agent-access-log').children;
  assert.match(first.textContent, /Helper searched your captures.*9 items received/);
  assert.match(first.textContent, /Page 5/);
  assert.doesNotMatch(first.textContent, /Page 6|\/api\/|200/);
  assert.match(first.textContent, /2 items deleted or hidden since/);
  first.children.at(-1).click();
  assert.match(first.textContent, /Page 7/);
  assert.match(second.textContent, /An unknown key was refused/);
  assert.match(third.textContent, /Later made another request.*no answer/);
});

test('an open file is told in one sentence, and never as a success when it is not', () => {
  const { module } = load('exports.js', 'Exports');
  assert.equal(module.told({ canceled: true }), '');
  assert.match(module.told({ saved: 'a.jsonl', result: { observations: 2 } }), /^Saved: a\.jsonl, 2 captures\. This file is not encrypted\.$/);
  assert.match(module.told({ result: { observations: 1 } }), /^Brought in: 1 capture\.$/);
  assert.match(module.told({ error: 'newer' }), /newer version.*Nothing was changed/);
  for (const answer of [null, undefined, { error: 'surprise' }]) assert.match(module.told(answer), /did not work/);
});

test('a page can neither name a file nor reach the export by itself', () => {
  for (const surface of ['overlay', 'bar', 'settings', 'prompt']) {
    for (const path of ['/api/open-memory', '/api/open-memory/export', '/api/open-memory/import', '/api/open-memory/look']) {
      for (const method of ['GET', 'POST']) assert.equal(authorizeApiRequest(surface, method, path, {}), false, `${surface} ${path}`);
    }
  }
  assert.equal(authorizeIpcChannel('overlay', 'save-open-memory'), true);
  assert.equal(authorizeIpcChannel('settings', 'save-open-memory'), true);
  assert.equal(authorizeIpcChannel('settings', 'bring-open-memory'), false);
  for (const surface of ['bar', 'prompt']) assert.equal(authorizeIpcChannel(surface, 'save-open-memory'), false);
  assert.equal(authorizeApiRequest('settings', 'POST', '/api/agents/preview', {}), true);
  assert.equal(authorizeApiRequest('overlay', 'POST', '/api/agents/preview', {}), false);
});

test('an agent connected in one click has an end date, and the person is told', async () => {
  const end = Date.now() / 1000 + 365 * 86400;
  const asked = [];
  const { $ } = load('settings-extra.js', '0', { setInterval() {}, localStorage: { getItem: () => null, setItem() {} }, AgentGrants: { refresh: () => asked.push(['refreshed']) },
    omni: { shortcutState: async () => ({}), listAgents: async () => [], agentConfiguration: async () => '', connectAgent: async () => ({ ok: true }) },
    API: { getStatus: async () => null, getSettings: async () => ({}), request: async (method, path, body) => { asked.push([method, path, body]); return path === '/api/agents' ? { id: 1, token: 'made up', expires_at: end } : null; } } });
  await settle();
  $('agent-choice').selectedOptions = [{ textContent: 'Helper' }];
  $('btn-connect-agent').click();
  await settle();
  assert.equal(asked.find(([method, path]) => method === 'POST' && path === '/api/agents')[2].seconds, 365 * 86400);
  assert.match($('connect-agent-status').textContent, /Helper is connected.*This access ends on/);
});
