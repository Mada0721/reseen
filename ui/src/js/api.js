/**
 * Reseen — API Client
 * Thin wrapper around the local FastAPI server via IPC.
 */

const API = {
  async request(method, path, body = null) {
    try {
      const result = await window.omni.api(method, path, body);
      if (!result.ok) {
        // Suppress noisy startup errors (daemon not ready yet)
        if (result.status !== 503 && result.error !== 'fetch failed') {
          console.warn(`API error [${method} ${path}]:`, result.error || result.status);
        }
        return null;
      }
      return result.data;
    } catch (e) {
      // Swallow parse errors (non-JSON response from crashed endpoint)
      console.warn(`API exception [${method} ${path}]:`, e.message);
      return null;
    }
  },

  // Search
  async search(query, mode = 'hybrid', options = {}) {
    return this.request('POST', '/api/search', {
      query,
      mode,
      limit: options.limit || 30,
      app_filter: options.appFilter || null,
      start_ts: options.startTs || null,
      end_ts: options.endTs || null,
    });
  },

  async similar(picture, start_ts, end_ts, query = '', tag = 'all', exclude_sites = [], order = '') {
    const source = typeof picture === 'string' ? { jpeg: picture }
      : { capture_id: picture.capture_id, box: picture.box };
    return this.request('POST', '/api/visual/similar', { ...source, start_ts, end_ts, query, tag, exclude_sites,
      ...(order && { order }) });
  },

  /** Search by context: what came before, after or during. Falls back to words by itself. */
  async visual(query, options = {}) {
    return this.request('POST', '/api/visual/search', {
      query, limit: 6, start_ts: options.startTs || null, end_ts: options.endTs || null,
    });
  },

  async recall(query, options = {}) {
    return this.request('POST', '/api/recall/search', {
      query,
      limit: options.limit || 30,
      start_ts: options.startTs || null,
      end_ts: options.endTs || null,
      ignore: options.ignore || [],
    });
  },

  // Captures
  /** Null when the capture no longer exists, undefined when the service could not say. */
  async getCapture(id) {
    const result = await window.omni.api('GET', `/api/captures/${id}`).catch(() => null);
    return result?.ok ? result.data : result?.status === 404 ? null : undefined;
  },

  async deleteCapture(id) {
    return this.request('DELETE', `/api/captures/${id}`);
  },

  getCaptureImageUrl(id) {
    return `http://127.0.0.1:47891/api/captures/${id}/image`;
  },

  getCaptureThumbnailUrl(id) {
    return `http://127.0.0.1:47891/api/captures/${id}/thumbnail`;
  },

  // Timeline
  /** Every moment of a period, without its text. */
  async getMoments(startTs, endTs) {
    return this.request('POST', '/api/timeline', { start_ts: startTs, end_ts: endTs, light: true });
  },

  /** What came just before and just after a capture, however long ago. */
  async getAround(id) {
    return this.request('GET', `/api/timeline/around/${id}`);
  },

  // Settings
  async getSettings() {
    return this.request('GET', '/api/settings');
  },

  async updateSettings(settings) {
    return this.request('PATCH', '/api/settings', { settings });
  },

  async togglePrivateMode() {
    return this.request('POST', '/api/settings/private-mode/toggle');
  },

  async getPrivacyZones() {
    return this.request('GET', '/api/settings/privacy/zones');
  },

  // Status
  async getStatus() {
    return this.request('GET', '/api/status');
  },

  // Sessions
  async getSessions(dateTs = null, days = 1) {
    const q = dateTs ? `?date_ts=${dateTs}&days=${days}` : `?days=${days}`;
    return this.request('GET', `/api/sessions${q}`);
  },

  // Importance
  async recordView(captureId) {
    return this.request('POST', `/api/captures/${captureId}/view`);
  },
};

// Pages refuse code written inside their text, so pictures report here. These events do not bubble.
document.addEventListener('load', ({ target }) => {
  if (target.dataset?.loaded) target.dataset.loaded = 'true';
}, true);
document.addEventListener('error', ({ target }) => {
  const missing = target.dataset?.missing;
  if (!missing) return;
  (missing === 'parent' ? target.parentElement : target).style.display = 'none';
  if (missing === 'next') target.nextElementSibling.style.display = 'flex';
}, true);
