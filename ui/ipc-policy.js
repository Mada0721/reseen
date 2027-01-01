const path = require('path');

// The renderer never chooses which authority the main process lends it.
const CAPTURE = '/api/captures/\\d+';
const ZONE = '/api/settings/privacy/zones/\\d+';
const MEMORY = '/api/memory/\\d+';
const MEMORY_EVIDENCE = `${MEMORY}/evidence`;
const PROPOSAL = '/api/memory/proposals/\\d+/(?:accept|reject)';
const CHANGE_PROPOSAL = '/api/memory/change-proposals/\\d+/(?:accept|reject)';
const GRANT = '/api/agents/\\d+';
const PROJECT = '/api/projects/\\d+';
const HANDOFF = '/api/capsules/handoff';
const routes = {
  overlay: {
    GET: ['/api/status', '/api/settings', '/api/captures', CAPTURE, '/api/timeline/around/\\d+', '/api/sessions', '/api/sessions/resume'],
    POST: ['/api/search', '/api/recall/search', '/api/visual/search', '/api/visual/similar', '/api/timeline', `${CAPTURE}/view`,
      '/api/settings/private-mode/toggle', '/api/comparison', '/api/coverage/search', '/api/sessions/resume/open'],
    PUT: ['/api/sessions/resume'],
    DELETE: [CAPTURE],
  },
  // The bar can hand off selected captures, never manage agent keys in general.
  bar: {
    POST: ['/api/capsules', HANDOFF],
    DELETE: [`${HANDOFF}/\\d+`],
  },
  settings: {
    GET: ['/api/status', '/api/settings', '/api/settings/privacy/zones',
      '/api/settings/privacy/inventory', '/api/settings/privacy/recovery-key', '/api/settings/privacy/password', '/api/agents', '/api/agents/programs', '/api/agents/access-log',
      '/api/memory', '/api/memory/proposals', '/api/memory/change-proposals',
      '/api/memory/review-audit', MEMORY, '/api/projects', '/api/shield', '/api/visual/status', '/api/coverage', '/api/backup'],
    // Project membership is managed only in Settings.
    POST: ['/api/settings/private-mode/toggle', '/api/settings/privacy/zones', '/api/settings/privacy/preview', '/api/settings/privacy/password', '/api/settings/privacy/recovery-key',
      '/api/agents', '/api/agents/preview', '/api/visual/model', PROPOSAL, CHANGE_PROPOSAL, '/api/projects', `${PROJECT}/captures`],
    PATCH: ['/api/settings', MEMORY, MEMORY_EVIDENCE],
    DELETE: ['/api/settings/purge', ZONE, GRANT, '/api/agents/programs/\\d+', PROJECT,
      `${PROJECT}/captures/\\d+`],
  },
};

const ipcChannels = {
  overlay: new Set(['share-capture', 'open-settings', 'open-url', 'restart-app', 'look-behind', 'original-file', 'open-language-settings',
    'save-open-memory', 'bring-open-memory']),
  bar: new Set(['hide-bar', 'resize-bar', 'list-agents', 'agent-configuration']),
  prompt: new Set(['prompt-state', 'prompt-answer']),
  settings: new Set(['choose-folder', 'toggle-startup', 'get-startup-enabled',
    'get-extension-token', 'list-agents', 'agent-configuration', 'connect-agent', 'open-overlay-with-detail',
    'open-daemon-log', 'restart-daemon', 'shortcut-state', 'extra-shortcuts',
    'save-memory', 'choose-memory', 'restore-memory', 'save-open-memory']),
};

function authorizeIpcChannel(surface, channel) {
  return ipcChannels[surface]?.has(channel) || false;
}

function parseApiPath(path) {
  if (typeof path !== 'string' || path.length > 2048 || !path.startsWith('/api/') ||
      /[\\#\x00-\x1f]/.test(path) || /%(?:2f|5c|2e|00)/i.test(path)) return null;
  try {
    const url = new URL(path, 'http://127.0.0.1:47891');
    if (url.origin !== 'http://127.0.0.1:47891' || url.hash ||
        url.pathname !== path.split('?')[0] || url.pathname.includes('..')) return null;
    return url;
  } catch (_) { return null; }
}

/** The welcome turns the capture on. It can neither turn it off nor change another setting. */
function turnsCaptureOn(body) {
  const only = (object, key) => Boolean(object) && typeof object === 'object' && Object.keys(object).join() === key;
  return only(body, 'settings') && only(body.settings, 'capture_enabled') && body.settings.capture_enabled === true;
}

function authorizeApiRequest(surface, method, path, body, selectedId) {
  if (surface === 'bar' && method === 'POST' &&
      (!Number.isSafeInteger(selectedId) || selectedId < 1 || !Array.isArray(body?.capture_ids) ||
       body.capture_ids.length !== 1 || body.capture_ids[0] !== selectedId)) return false;
  if (surface === 'overlay' && method === 'PATCH') return path === '/api/settings' && turnsCaptureOn(body);
  const url = parseApiPath(path);
  if (!url || typeof method !== 'string' || !routes[surface]?.[method]) return false;
  return routes[surface][method].some(route => new RegExp(`^${route}$`).test(url.pathname));
}

function authorizeImageRequest(surface, method, urlString) {
  if (surface !== 'overlay' || method !== 'GET') return false;
  try {
    const url = new URL(urlString);
    return url.origin === 'http://127.0.0.1:47891' && !url.search && !url.hash &&
      /^\/api\/captures\/\d+\/(?:image|thumbnail)$/.test(url.pathname);
  } catch (_) { return false; }
}

function safeExternalUrl(value) {
  if (typeof value !== 'string' || value.length > 2048) return null;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch (_) { return null; }
}

/** The service names its questions, and this name goes back into an address. */
function safeQuestionId(id) {
  return (typeof id === 'string' || Number.isSafeInteger(id)) && /^[\w-]{1,128}$/.test(id) ? String(id) : null;
}

const DOCUMENTS = new Set(['.pdf', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.txt', '.md', '.markdown', '.rst', '.log']);

/** What the service says of the file behind a capture. A network address is left alone: asking for it would contact
 * another machine. Only documents are opened, whatever the service says: some files run. */
function originalFile(answer) {
  const state = ['same', 'changed', 'other', 'missing'].includes(answer?.state) ? answer.state : '';
  const others = (state && Array.isArray(answer.others) ? answer.others : []).slice(0, 3)
    .filter(other => Number.isSafeInteger(other?.id) && other.id > 0)
    .map(({ id, title, folder }) => ({ id, title: String(title ?? ''), folder: String(folder ?? '') }));
  if (!['same', 'changed'].includes(state)) return { state, path: null, opens: false, viewer: '', others };
  const file = answer.path;
  if (typeof file !== 'string' || !/^[a-z]:[\\/]/i.test(file) || /[:*?"<>|\x00-\x1f]/.test(file.slice(2))) {
    return { state: '', path: null, opens: false, viewer: '', others: [] };
  }
  return { state, path: path.normalize(file), opens: answer.opens === true && DOCUMENTS.has(path.extname(file).toLowerCase()),
    viewer: typeof answer.viewer === 'string' ? answer.viewer : '', others };
}

module.exports = { originalFile, safeQuestionId, authorizeApiRequest, authorizeImageRequest, authorizeIpcChannel, safeExternalUrl };
