/**
 * Reseen — Settings App
 */

let currentSettings = {};

function settingStatus(message, error = false) {
  const element = document.getElementById('settings-save-status');
  if (!element) return;
  element.textContent = message;
  element.classList.toggle('error', error);
}

async function saveSetting(key, value) {
  const result = await API.updateSettings({ [key]: value });
  if (!result?.updated) {
    settingStatus(t('This setting could not be saved. Check that Reseen is running, then try again.'), true);
    return false;
  }
  currentSettings[key] = value;
  settingStatus(t('Saved'));
  return true;
}

function bindBlacklist(containerId, key) {
  const render = () => renderTagList(containerId, currentSettings[key] || [], async item => {
    const next = (currentSettings[key] || []).filter(value => value !== item);
    if (await saveSetting(key, next)) render();
  });
  render();
  return render;
}

// ── Navigation ────────────────────────────────────────────
document.querySelectorAll('.nav-item').forEach(btn => {
  btn.addEventListener('click', () => {
    const section = btn.dataset.section;
    document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.settings-section').forEach(s => s.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(`section-${section}`)?.classList.add('active');
  });
});

function showSection(section) {
  if (section === 'image-search') {
    showSection('capture');
    document.getElementById('btn-visual').scrollIntoView({ block: 'center' });
    return;
  }
  if (section === 'restore') {
    showSection('security');
    if (typeof Backup !== 'undefined') Backup.invite();   // while the page loads, it does so itself
    return;
  }
  const button = [...document.querySelectorAll('.nav-item')].find(item => item.dataset.section === section);
  if (!button) return;
  const advanced = button.closest('details');
  if (advanced) advanced.open = true;
  button.click();
}
window.omni.on('show-section', showSection);
if (location.hash) showSection(location.hash.slice(1));

// ── Load & bind settings ──────────────────────────────────
async function loadSettings() {
  const [settings, status] = await Promise.all([
    API.getSettings(),
    API.getStatus(),
  ]);

  if (!settings) {
    settingStatus(t('Settings are unavailable. Check that Reseen is running, then reopen Settings.'), true);
    return;
  }
  currentSettings = settings;

  // Bind toggles
  document.querySelectorAll('input[type="checkbox"][data-key]').forEach(input => {
    const key = input.dataset.key;
    if (key in settings) {
      input.checked = Boolean(settings[key]);
    }
    input.addEventListener('change', async () => {
      const next = input.checked;
      input.disabled = true;
      const saved = await saveSetting(key, next);
      input.disabled = false;
      if (!saved) input.checked = Boolean(currentSettings[key]);
    });
  });

  // Bind selects
  document.querySelectorAll('select[data-key]').forEach(select => {
    const key = select.dataset.key;
    if (key in settings) {
      select.value = String(settings[key]);
    }
    select.addEventListener('change', async () => {
      const val = isNaN(select.value) ? select.value : Number(select.value);
      select.disabled = true;
      const saved = await saveSetting(key, val);
      select.disabled = false;
      if (!saved) select.value = String(currentSettings[key]);
    });
  });

  // Bind sliders
  bindSlider('capture_interval_ms', settings, 'interval-value', v => t('{n} s', { n: I18n.number(v / 1000) }));
  bindSlider('image_quality', settings, 'quality-value', v => `${v}%`);
  bindSlider('max_storage_gb', settings, 'storage-value', v => t('{n} GB', { n: v }), value =>
    !status || status.storage_mb <= value * 1024
    || confirm(t('Reseen uses {used} GB. With a limit of {limit} GB, the oldest pictures are deleted for good. Their text stays. Continue?', { used: I18n.number((status.storage_mb / 1024).toFixed(1)), limit: value })));

  // Privacy blacklists
  bindBlacklist('blacklist-apps', 'blacklisted_apps');
  bindBlacklist('blacklist-urls', 'blacklisted_urls');

  renderTagList(
    'meeting-apps',
    settings.meeting_mode_apps || [],
    null
  );

  // Storage bar
  if (status) {
    const maxMb = (settings.max_storage_gb || 10) * 1024;
    const pct = Math.min(100, (status.storage_mb / maxMb) * 100);
    const fill = document.getElementById('storage-bar-fill');
    const usedEl = document.getElementById('storage-used');
    const maxEl = document.getElementById('storage-max');
    if (fill) fill.style.width = `${pct}%`;
    if (usedEl) usedEl.textContent = t('{n} MB used', { n: I18n.number(status.storage_mb.toFixed(1)) });
    if (maxEl) maxEl.textContent = t('limit: {n} GB', { n: settings.max_storage_gb });
  }
}

function bindSlider(key, settings, valueId, format, accept = () => true) {
  const slider = document.querySelector(`input[type="range"][data-key="${key}"]`);
  const valueEl = document.getElementById(valueId);
  if (!slider) return;

  if (key in settings) {
    slider.value = settings[key];
    if (valueEl) valueEl.textContent = format(Number(slider.value));   // an older setting may be out of range
  }

  slider.addEventListener('input', () => {
    const val = Number(slider.value);
    if (valueEl) valueEl.textContent = format(val);
  });
  slider.addEventListener('change', async () => {
    slider.disabled = true;
    const saved = accept(Number(slider.value)) && await saveSetting(key, Number(slider.value));
    slider.disabled = false;
    if (!saved) slider.value = currentSettings[key];
    if (valueEl) valueEl.textContent = format(Number(slider.value));
  });
}

function renderTagList(containerId, items, onRemove) {
  const container = document.getElementById(containerId);
  if (!container) return;

  container.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('span');
    empty.className = 'text-muted text-small';
    empty.textContent = t('Nothing added');
    container.append(empty);
  }
  items.forEach(item => {
    const row = document.createElement('div');
    row.className = 'tag-item';
    const label = document.createElement('span');
    label.textContent = item;
    row.append(label);
    if (onRemove) {
      const button = document.createElement('button');
      button.className = 'tag-remove';
      button.textContent = '×';
      button.setAttribute('aria-label', t('Remove {name}', { name: item }));
      button.addEventListener('click', () => onRemove(item));
      row.append(button);
    }
    container.append(row);
  });

}

// ── Add blacklist items ───────────────────────────────────
document.getElementById('btn-add-app')?.addEventListener('click', async () => {
  const input = document.getElementById('new-blacklist-app');
  const val = input?.value.trim();
  if (!val) return;

  const updated = [...(currentSettings.blacklisted_apps || []), val];
  if (await saveSetting('blacklisted_apps', updated)) {
    bindBlacklist('blacklist-apps', 'blacklisted_apps');
    input.value = '';
  }
});

document.getElementById('btn-add-url')?.addEventListener('click', async () => {
  const input = document.getElementById('new-blacklist-url');
  const val = input?.value.trim();
  if (!val) return;

  const updated = [...(currentSettings.blacklisted_urls || []), val];
  if (await saveSetting('blacklisted_urls', updated)) {
    bindBlacklist('blacklist-urls', 'blacklisted_urls');
    input.value = '';
  }
});

// ── Purge all ─────────────────────────────────────────────
document.getElementById('btn-purge-all')?.addEventListener('click', async () => {
  const confirmed = confirm(
    t('Delete everything Reseen saved? This cannot be undone.')
  );
  if (!confirmed) return;

  const result = await API.request('DELETE', '/api/settings/purge');
  if (result !== null) {
    // These hold words from the captures. The main window reloads without them.
    for (const key of ['omni_search_history', 'omni_cmd_history', 'omni_workspaces']) localStorage.removeItem(key);
    localStorage.setItem('reseen.wiped', String(Date.now()));
    alert(result.pending_file_deletions
      ? t('Everything is deleted, except {n} pictures still on the disk. Reseen will try again.', { n: result.pending_file_deletions })
      : t('Everything is deleted.'));
  } else {
    alert(t('Nothing was deleted. Check that Reseen is running, then try again.'));
  }
});

// ── Close ─────────────────────────────────────────────────

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') window.close();
});

// ── Launch at startup (Electron native — Windows registry) ────────────────────
(async () => {
  const toggle = document.getElementById('toggle-launch-startup');
  if (!toggle) return;
  try {
    const enabled = await window.omni.getStartupEnabled();
    toggle.checked = !!enabled;
  } catch (_) {}
  toggle.addEventListener('change', () => {
    window.omni.send('toggle-startup', toggle.checked);
  });
})();

// ── Boot ──────────────────────────────────────────────────
loadSettings();

async function loadPrivacyInventory() {
  const data = await API.request('GET', '/api/settings/privacy/inventory');
  const target = document.getElementById('privacy-inventory');
  if (!target) return;
  target.textContent = data
    ? [...(data.sources.length ? data.sources.map(s => t('{label}: {n}', { label: I18n.source(s.source), n: I18n.number(s.count) })) : [t('No capture')]),
      t('{label}: {n}', { label: t('Clipboard'), n: I18n.number(data.clipboard_entries) }),
      data.pending_file_deletions ? t('{label}: {n}', { label: t('Pictures still to remove'), n: data.pending_file_deletions }) : ''].filter(Boolean).join(' · ')
    : t('Reseen is not responding.');
}

async function loadPrivacyKeywords() {
  const zones = await API.getPrivacyZones() || [];
  renderTagList('privacy-keywords', zones.filter(z => z.type === 'keyword').map(z => z.pattern), async pattern => {
    const zone = zones.find(z => z.type === 'keyword' && z.pattern === pattern);
    if (!zone) return;
    const deleted = await API.request('DELETE', `/api/settings/privacy/zones/${zone.id}`);
    if (deleted?.deleted) {
      settingStatus(t('Removed'));
      loadPrivacyKeywords();
    } else settingStatus(t('Could not remove it. Try again.'), true);
  });
}

document.getElementById('btn-add-privacy-keyword')?.addEventListener('click', async () => {
  const input = document.getElementById('new-privacy-keyword');
  const pattern = input.value.trim();
  if (!pattern) return;
  const saved = await API.request('POST', '/api/settings/privacy/zones', { type: 'keyword', pattern });
  if (saved?.added) {
    input.value = '';
    settingStatus(t('Saved'));
    loadPrivacyKeywords();
  } else settingStatus(t('Could not save it. Try again.'), true);
});

document.getElementById('btn-privacy-preview')?.addEventListener('click', async () => {
  const title = document.getElementById('privacy-preview-title').value;
  const result = await API.request('POST', '/api/settings/privacy/preview', { window_title: title });
  document.getElementById('privacy-preview-result').textContent = result
    ? result.capture_allowed ? t('This window would be captured.') : t('This window would not be captured.')
    : t('Reseen is not responding.');
});

loadPrivacyInventory();
loadPrivacyKeywords();

document.getElementById('btn-copy-extension-key')?.addEventListener('click', async () => {
  const key = await window.omni.getExtensionToken();
  const status = document.getElementById('extension-key-status');
  if (!key) { status.textContent = t('The key is not available. Check that Reseen is running.'); return; }
  try {
    await navigator.clipboard.writeText(key);
    status.textContent = t('Key copied. Paste it into the Reseen extension.');
  } catch (_) {
    status.textContent = t('Could not copy. Try again.');
  }
});
