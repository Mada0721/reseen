/**
 * Reseen — Share the capture chosen in the inspector.
 * Preparing the preview never creates access or copies anything.
 */
const Bar = (() => {
  const DURATIONS = [[900, '15 minutes'], [3600, '1 hour'], [86400, '24 hours']];
  const $ = id => document.getElementById(id);

  let capsuleRequest = 0;
  let currentId = null;
  let grants = []; // metadata only, for convenient revocation while this window is alive

  const el = (tag, cls = '', text = '') => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const button = (text, run, cls = '') => {
    const node = el('button', `bar-btn ${cls}`.trim(), text);
    node.type = 'button';
    node.addEventListener('click', () => run(node));
    return node;
  };
  const captures = n => tn(n, '{n} capture', '{n} captures');
  const say = text => { $('bar-status').textContent = text; };

  function when(timestamp) {
    const date = new Date(timestamp * 1000);
    const time = I18n.time(timestamp);
    const day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const days = Math.round((day(new Date()) - day(date)) / 86400000);
    if (days === 0) return t('today at {time}', { time });
    if (days === 1) return t('yesterday at {time}', { time });
    return t('{day} at {time}', { day: I18n.date(timestamp, { day: 'numeric', month: 'short', year: 'numeric' }), time });
  }

  function showMessage(title, detail = '', action = null) {
    const box = $('bar-message');
    box.replaceChildren(el('strong', '', title), ...(detail ? [el('span', '', detail)] : []));
    if (action) box.append(el('div'), action);
    box.hidden = false;
    say(`${title} ${detail}`.trim());
  }

  function reset() {
    capsuleRequest += 1;
    currentId = null;
    for (const id of ['bar-capsule', 'bar-message']) {
      $(id).replaceChildren();
      $(id).hidden = true;
    }
    say('');
  }

  function close() {
    reset();
    window.omni.send('hide-bar');
  }

  function feedback(text, error = false) {
    const node = $('bar-feedback');
    if (!node) return;
    node.textContent = text;
    node.className = `bar-feedback${error ? ' error' : ''}`;
    node.hidden = !text;
    say(text);
  }

  async function openCapsule(captureId) {
    reset();
    // The main process also sends zero when closing or hiding the window.
    if (!Number.isSafeInteger(captureId) || captureId <= 0) return;
    currentId = captureId;
    const request = capsuleRequest;
    showMessage(t('Preparing the preview…'));
    $('bar-close').focus();
    const response = await window.omni.api('POST', '/api/capsules', { capture_ids: [captureId] })
      .catch(() => ({ ok: false }));
    if (request !== capsuleRequest) return;
    if (!response.ok) {
      showMessage(t('The captures could not be prepared.'), t('Check that Reseen is running, then try again.'),
        button(t('Try again'), () => openCapsule(captureId)));
      return;
    }
    const items = response.data?.items;
    if (!Array.isArray(items) || items.length !== 1 || items[0]?.id !== captureId) {
      showMessage(t('These captures cannot be shared.'), t('They are private or have been deleted.'));
      return;
    }
    $('bar-message').hidden = true;
    renderCapsule(response.data, request);
  }

  function renderCapsule(capsule, request) {
    const panel = $('bar-capsule');
    const list = el('ol', 'bar-included');
    list.tabIndex = 0;
    list.setAttribute('aria-label', t('Exact content sent'));
    for (const item of capsule.items) {
      const row = el('li');
      row.append(el('div', 'bar-title', item.title || item.app_name || t('Capture')),
        el('div', 'bar-meta', [item.app_name && I18n.app(item.app_name), when(item.timestamp)].filter(Boolean).join(' · ')));
      if (item.url) row.append(el('div', 'bar-url', item.url));
      row.append(el('div', 'bar-text', item.excerpt || t('No text on this capture.')));
      list.append(row);
    }

    const note = el('p', 'bar-note', t('Passwords, keys and card numbers it recognizes are hidden. Read it before sending.'));

    const copyRow = el('div', 'bar-row');
    const copyText = el('div', 'bar-grow', t('To paste into any assistant. What you paste cannot be taken back.'));
    copyText.prepend(el('strong', '', t('Copy the content')));
    const markdown = button(t('Copy as Markdown'), () => copy(request, capsule.markdown, t('Copied as Markdown.')), 'primary');
    copyRow.append(copyText, button(t('Copy as JSON'), () => copy(request, capsule.json, t('Copied as JSON.'))), markdown);

    const accessRow = el('div', 'bar-row');
    const accessText = el('div', 'bar-grow', t('Read-only. The agent can read the full text of these captures, and nothing else, until you end it. What it has read stays with it. Copies the MCP configuration.'));
    accessText.prepend(el('strong', '', t('Give temporary access')));
    const duration = el('select', 'bar-select');
    duration.setAttribute('aria-label', t('Length of access'));
    for (const [seconds, label] of DURATIONS) {
      const option = el('option', '', t(label));
      option.value = String(seconds);
      duration.append(option);
    }
    duration.value = '3600';
    const agent = el('select', 'bar-select');
    agent.setAttribute('aria-label', t('Agent'));
    window.omni.listAgents().catch(() => []).then(agents => {
      agent.append(...[...agents].sort((a, b) => b.installed - a.installed).map(({ id, name }) => {
        const option = el('option', '', name || (id === 'any' ? t('Any other AI or program') : id === 'address' ? t('Another agent, by address (MCP)') : t('Another agent (MCP)')));
        option.value = id;
        return option;
      }));
    });
    accessRow.append(accessText, agent, duration, button(t('Create access'), node =>
      handoff(request, capsule.items[0].id, Number(duration.value), node, agent.value || 'other')));

    const access = el('div', 'bar-access');
    access.id = 'bar-access';
    const status = el('p', 'bar-feedback');
    status.id = 'bar-feedback';
    status.hidden = true;
    panel.replaceChildren(list, note, copyRow, accessRow, status, access);
    renderGrants();
    panel.hidden = false;
    say(capsule.items[0].title || t('Capture'));
  }

  async function copy(request, text, done) {
    if (request !== capsuleRequest) return;
    try {
      await navigator.clipboard.writeText(text);
      if (request === capsuleRequest) feedback(done);
    } catch (_) { if (request === capsuleRequest) feedback(t('Could not copy. Try again.'), true); }
  }

  /** The key only leaves this function through the clipboard. */
  async function handoff(request, captureId, seconds, node, agent) {
    if (request !== capsuleRequest || node.disabled) return;
    const notify = (...args) => { if (request === capsuleRequest) feedback(...args); };
    node.disabled = true;
    let grant = null;
    try {
      const response = await window.omni.api('POST', '/api/capsules/handoff', { capture_ids: [captureId], seconds });
      grant = response.ok ? response.data : null;
      if (!grant?.token || grant.source_ids?.length !== 1 || grant.source_ids[0] !== captureId) {
        if (grant?.id) throw new Error();
        notify(t('Access not created. Check that Reseen is running, then try again.'), true);
        return;
      }
      // A late key must not reach the clipboard after a close or a changed selection.
      if (request !== capsuleRequest) throw new Error();
      const configuration = await window.omni.agentConfiguration(agent, grant.token);
      if (request !== capsuleRequest || !configuration) throw new Error();
      await navigator.clipboard.writeText(configuration);
      if (request !== capsuleRequest) throw new Error();
      track(grant, captureId);
      notify(agent === 'any' ? t('Instructions copied, key included. Paste them to your AI, or follow them in your program.')
        : t('Configuration copied, key included. Paste it into the MCP configuration of your agent, then restart it.'));
    } catch (_) {
      // A key nobody received must not stay active.
      if (!grant?.id) notify(t('Access not created. Try again.'), true);
      else if (await revoke(grant.id)) notify(t('Could not copy. The access was cut.'), true);
      else { track(grant, captureId); notify(t('Could not copy, and the access could not be cut. Try again below.'), true); }
    } finally { node.disabled = false; }
  }

  function track(grant, captureId) {
    grants.push({ id: grant.id, expires_at: grant.expires_at, captureId });
    renderGrants();
  }

  async function revoke(id) {
    const response = await window.omni.api('DELETE', `/api/capsules/handoff/${id}`).catch(() => ({ ok: false }));
    // 404: already revoked in Settings.
    return response.ok || response.status === 404;
  }

  function renderGrants() {
    grants = grants.filter(grant => grant.expires_at * 1000 > Date.now());
    const box = $('bar-access');
    if (!box) return;
    const active = grants.filter(grant => grant.captureId === currentId);
    box.hidden = !active.length;
    box.replaceChildren(...active.map(grant => {
      const row = el('div', 'bar-row');
      const text = el('div', 'bar-grow', t('{captures}, read-only, until {time}', { captures: captures(1), time: I18n.dateTime(grant.expires_at) }));
      text.prepend(el('strong', '', t('Access is active')));
      row.append(text, button(t('Cut access'), async node => {
        node.disabled = true;
        const request = capsuleRequest;
        if (await revoke(grant.id)) {
          grants = grants.filter(other => other !== grant);
          renderGrants();
          if (request === capsuleRequest) feedback(t('Access cut. The key no longer works.'));
        } else {
          node.disabled = false;
          if (request === capsuleRequest) feedback(t('Could not cut the access. Check that Reseen is running, then try again.'), true);
        }
      }, 'bar-danger'));
      return row;
    }));
  }

  // ── Window ────────────────────────────────────────────────

  $('bar-close').addEventListener('click', close);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.isComposing) {
      event.preventDefault();
      close();
    }
  });
  window.omni.on('share-capture', openCapsule);
  new ResizeObserver(() => window.omni.send('resize-bar', Math.ceil($('bar').getBoundingClientRect().height)))
    .observe($('bar'));

  return { state: () => ({ grants }) };
})();
