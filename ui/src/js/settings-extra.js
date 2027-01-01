/**
 * Reseen — Settings Extra
 * Handles UI features not covered by the generic settings-app.js bindings:
 * private mode toggle, about stats, MCP config copy.
 */

(async function init() {
  // ── About stats ───────────────────────────────────────
  const status = await API.getStatus();
  if (status) {
    const mb = status.storage_mb;
    _set('stat-total',   I18n.number(status.total_captures));
    _set('stat-today',   I18n.number(status.today_captures));
    _set('stat-storage', mb > 1024 ? t('{n} GB', { n: I18n.number((mb / 1024).toFixed(1)) }) : t('{n} MB', { n: I18n.number(mb.toFixed(0)) }));
    _set('stat-embed',   { ready: t('Ready'), missing: t('Missing: reinstall Reseen'), damaged: t('Damaged: reinstall Reseen') }[status.meaning] || t('Not loaded yet'));

    // Private mode card
    _syncPrivateCard(status.private_mode);
  }

  // ── Private mode toggle ───────────────────────────────
  document.getElementById('btn-toggle-private')?.addEventListener('click', async () => {
    const result = await API.togglePrivateMode();
    if (result) _syncPrivateCard(result.private_mode);
  });

  showTakenShortcuts();
  document.getElementById('extra-shortcuts').addEventListener('change', async event => {
    await window.omni.extraShortcuts(event.target.checked);
    showTakenShortcuts();
  });

  // ── MCP config copy ───────────────────────────────────
  await listAgents();
  document.getElementById('btn-recovery-key')?.addEventListener('click', async () => {
    const status = document.getElementById('recovery-key-status');
    try {
      const current = field('recovery-current');
      const path = '/api/settings/privacy/recovery-key';
      const state = await API.request('GET', '/api/settings/privacy/password');
      if (!state) { status.textContent = t('Could not copy. Try again.'); return; }
      if (state.renewing) { status.textContent = t('The new recovery key is not ready yet. Try again in a few minutes.'); return; }
      const found = current.hidden ? await API.request('GET', path) : await API.request('POST', path, { current: current.value });
      if (!found && !current.hidden) { status.textContent = t('Not copied. Check the current password.'); return; }
      const { key } = found;
      current.value = '';
      await navigator.clipboard.writeText(key);
      status.textContent = t('Recovery key copied. Anyone who has it and your files can read your memory.');
    } catch (_) { status.textContent = t('Could not copy. Try again.'); }
  });
  const field = id => document.getElementById(id);
  const passwordStatus = text => { field('password-status').textContent = text; };
  async function showPassword() {
    const state = await API.request('GET', '/api/settings/privacy/password');
    field('password-current').hidden = field('recovery-current').hidden = field('btn-password-remove').hidden = !state?.set;
    field('btn-password-set').textContent = state?.set ? t('Change the password') : t('Protect with a password');
  }
  async function changePassword(remove) {
    const next = remove ? '' : field('password-new').value;
    if (!remove && next.length < 8) { passwordStatus(t('Choose at least 8 characters.')); return; }
    const done = await API.request('POST', '/api/settings/privacy/password', { current: field('password-current').value, new: next });
    if (!done) { passwordStatus(t('Not changed. Check the current password.')); return; }
    field('password-new').value = field('password-current').value = '';
    passwordStatus(done.set ? t('Password set. Reseen restarts and gives your memory a new key. In a few minutes, copy the new recovery key: the earlier one stops working.')
      : t('Password removed.'));
    showPassword();
  }
  if (field('btn-password-set')) {
    field('btn-password-set').addEventListener('click', () => changePassword(false));
    field('btn-password-remove').addEventListener('click', () => changePassword(true));
    showPassword();
  }
  document.getElementById('btn-connect-agent')?.addEventListener('click', () => connectAgent(true));
  document.getElementById('btn-copy-agent')?.addEventListener('click', () => connectAgent(false));
  document.getElementById('btn-open-agent-access')?.addEventListener('click', () => {
    document.querySelector('.settings-advanced').open = true;
    document.querySelector('[data-section="agents"]')?.click();
  });
  document.getElementById('btn-copy-mcp-config')?.addEventListener('click', () => {
    const text = document.getElementById('mcp-config-block')?.textContent || '';
    navigator.clipboard.writeText(text.trim()).then(() => {
      const btn = document.getElementById('btn-copy-mcp-config');
      if (btn) {
        btn.textContent = t('Copied');
        setTimeout(() => { btn.textContent = t('Copy'); }, 2000);
      }
    });
  });
})();

/** A shortcut another app took does nothing here: say it where it is listed. */
async function showTakenShortcuts() {
  const shortcuts = await window.omni.shortcutState();
  document.getElementById('extra-shortcuts').checked = 'Alt+P' in shortcuts;
  document.querySelectorAll('[data-shortcut]').forEach(note => {
    note.hidden = shortcuts[note.dataset.shortcut] !== false;
  });
}

/** The choices that are not one agent in particular. */
function agentKind(id) {
  return id === 'any' ? t('Any other AI or program') : id === 'address' ? t('Another agent, by address (MCP)') : t('Another agent (MCP)');
}

/** The agents found on this computer come first. */
async function listAgents() {
  const choice = document.getElementById('agent-choice');
  if (!choice) return;
  const agents = await window.omni.listAgents().catch(() => []);
  const group = (label, members) => {
    if (!members.length) return;
    const box = document.createElement('optgroup');
    box.label = label;
    for (const { id, name } of members) {
      const option = document.createElement('option');
      option.value = id;
      option.textContent = name || agentKind(id);
      box.append(option);
    }
    choice.append(box);
  };
  group(t('On this computer'), agents.filter(agent => agent.installed));
  group(t('Others'), agents.filter(agent => !agent.installed));
  const show = async () => {
    const agent = agents.find(({ id }) => id === choice.value);
    const automatic = Boolean(agent?.installed && agent.automatic);
    document.getElementById('btn-connect-agent').hidden = !automatic;
    document.getElementById('btn-copy-agent').className = `btn btn-sm ${automatic ? 'btn-ghost' : 'btn-primary'}`;
    document.getElementById('connect-agent-status').textContent = '';
    document.getElementById('mcp-config-block').textContent = await window.omni.agentConfiguration(choice.value).catch(() => '') || '';
  };
  choice.addEventListener('change', show);
  await show();
}

/** Creates a read-only key, then adds it to the agent or copies the text to paste. */
async function connectAgent(automatic) {
  const choice = document.getElementById('agent-choice');
  const buttons = ['btn-connect-agent', 'btn-copy-agent'].map(id => document.getElementById(id));
  const status = document.getElementById('connect-agent-status');
  const id = choice.value;
  const name = choice.selectedOptions[0]?.textContent || '';
  buttons.forEach(button => { button.disabled = true; });
  status.textContent = '';
  let grant = null;
  try {
    grant = await API.request('POST', '/api/agents', {
      name: `${name} · ${I18n.date(Date.now() / 1000)}`, scopes: ['context.read', 'memory.read'], seconds: 365 * 86400,
    });
    if (!grant?.token) {
      status.textContent = t('Key not created. Check that Reseen is running, then try again.');
      return;
    }
    const added = automatic ? await window.omni.connectAgent(id, grant.token) : null;
    if (added?.ok) {
      status.textContent = t('{agent} is connected. Close it completely and open it again to use Reseen.', { agent: name });
    } else {
      await navigator.clipboard.writeText(await window.omni.agentConfiguration(id, grant.token));
      status.textContent = added?.file
        ? t('Reseen could not change the file of {agent} safely, so it left it as it was. The configuration is copied: add it to {file}, then restart the agent.', { agent: name, file: added.file })
        : id === 'any' ? t('Instructions copied, key included. Paste them to your AI, or follow them in your program.')
        : id === 'claude-code' ? t('Command copied, key included. Paste it into a terminal, then restart the agent.')
          : t('Configuration copied, key included. Paste it into the MCP configuration of your agent, then restart it.');
    }
    if (grant.expires_at) status.textContent += ' ' + t('This access ends on {date}. You can cut it sooner, just below.', { date: I18n.date(grant.expires_at) });
    try {
      const state = JSON.parse(localStorage.getItem('reseen.onboarding')) || {};
      localStorage.setItem('reseen.onboarding', JSON.stringify({ ...state, agent: true }));
    } catch (_) {}
  } catch (_) {
    // A key nobody received must not stay active.
    const active = grant?.id && !await API.request('DELETE', `/api/agents/${grant.id}`);
    status.textContent = active ? t('Could not copy, and the key is still active. Cut it just below.')
      : t('Could not copy. No key was kept.');
  } finally {
    buttons.forEach(button => { button.disabled = false; });
    AgentGrants.refresh();
  }
}

function _syncPrivateCard(isPrivate) {
  const dot   = document.getElementById('pm-dot');
  const label = document.getElementById('pm-label');
  const desc  = document.getElementById('pm-desc');
  const btn   = document.getElementById('btn-toggle-private');

  if (dot)   dot.className  = 'private-mode-dot' + (isPrivate ? ' private' : '');
  if (label) label.textContent = isPrivate ? t('Private mode is on') : t('Private mode is off');
  if (desc)  desc.textContent  = isPrivate
    ? t('Nothing is captured')
    : t('Capture follows your settings and exclusions');
  if (btn)   btn.textContent   = isPrivate ? t('Turn off private mode') : t('Turn on private mode');
}

function _set(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

// ── Connectors Section ────────────────────────────────────────────────────────

(async function initConnectors() {
  const mark = (node, ok) => { node.className = `setting-desc ${ok ? 'status-ok' : 'status-bad'}`; };

  // Load connector status
  async function refreshConnectorStatus() {
    try {
      const d = await API.getStatus();
      const list = document.getElementById('connector-status-list');
      if (!list) return;
      const connectors = d.connectors || [];
      if (!connectors.length) {
        list.textContent = t('No other source is active.');
        return;
      }
      list.replaceChildren();
      for (const c of connectors) {
        const [state, status] = c.running ? ['ok', t('Active')] : c.available ? ['wait', t('Off')] : ['bad', t('Not installed')];
        const row = document.createElement('span');
        row.className = 'connector-state';
        const dot = document.createElement('span');
        dot.className = `connector-dot status-${state}`;
        const name = document.createElement('b');
        name.textContent = I18n.source(c.name);
        row.append(dot, name, document.createTextNode(` ${status}`));
        list.append(row);
      }
    } catch (_) {
      const list = document.getElementById('connector-status-list');
      if (list) list.textContent = t('Reseen is not responding.');
    }
  }

  // Load saved connector settings
  async function loadConnectorSettings() {
    try {
      const d = await API.getSettings();

      showFolders([d.connector_file_watch_dirs || []].flat());
    } catch (_) {}
  }

  // Save helper
  async function saveSetting(key, value) {
    try {
      return Boolean(await API.updateSettings({ [key]: value }));
    } catch (_) { return false; }
  }

  function showFolders(folders) {
    document.getElementById('btn-add-folder').onclick = async () => {
      const folder = await window.omni.chooseFolder();
      if (folder && !folders.includes(folder)) keepFolders([...folders, folder]);
    };
    renderTagList('file-folders', folders, folder => keepFolders(folders.filter(other => other !== folder)));
  }

  /** The service reads its folders when it starts: it starts again by itself. */
  async function keepFolders(folders) {
    const said = document.getElementById('file-connector-status');
    const saved = await saveSetting('connector_file_watch_dirs', folders);
    said.textContent = saved ? t('Saved') : t('Could not save it. Try again.');
    mark(said, saved);
    if (!saved) return;
    showFolders(folders);
    await window.omni.restartDaemon();
  }
  document.getElementById('toggle-file-connector')?.addEventListener('change', () => setTimeout(() => window.omni.restartDaemon(), 500));

  // View daemon logs
  document.getElementById('btn-view-logs')?.addEventListener('click', () => {
    window.omni.openDaemonLog();
  });

  // Restart daemon
  document.getElementById('btn-restart-daemon')?.addEventListener('click', async () => {
    const st  = document.getElementById('restart-daemon-status');
    const btn = document.getElementById('btn-restart-daemon');
    if (!btn) return;
    btn.disabled = true;
    btn.textContent = t('Restarting…');
    if (st) st.textContent = '';

    try {
      await window.omni.restartDaemon();
            // Wait a bit then refresh connector status
      setTimeout(async () => {
        await refreshConnectorStatus();
        if (st) st.textContent = '';
        btn.disabled = false;
        btn.textContent = t('Restart Reseen’s service');
      }, 4000);
    } catch (_) {
      if (st) { st.textContent = t('The service did not restart. Try again.'); mark(st, false); }
      btn.disabled = false;
      btn.textContent = t('Restart Reseen’s service');
    }
  });

  // Init
  await refreshConnectorStatus();
  await loadConnectorSettings();

  // Refresh connector status every 30s while they are on screen
  setInterval(() => {
    const section = document.getElementById('section-about');
    if (section && section.classList.contains('active')) {
      refreshConnectorStatus();
    }
  }, 30000);
})();
