const { contextBridge } = require('electron');
let last;
contextBridge.exposeInMainWorld('omni', {
  getAppearance: () => ({ language: 'fr', theme: 'dark' }),
  on() {},
  request: () => last,
  api: async (_, path, body) => {
    if (path === '/api/visual/similar') last = body;
    const match = { id: 21, timestamp: 200, site_filter: 'youtube.com', image_path: 'synthetic', app_name: 'Demo' };
    if (path === '/api/visual/similar') return {
      ok: true, data: { results: [{ ...match, area: [.25, .1, .75, .9] }] }
    };
    if (path === '/api/captures/21') return { ok: true, data: match };
    const data = path === '/api/captures/18'
      ? { id: 18, timestamp: 100, image_path: 'synthetic', app_name: 'Demo' } : null;
    return { ok: true, data };
  },
});
